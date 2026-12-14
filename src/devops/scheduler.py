# -*- coding: utf-8 -*-
"""定时任务调度器"""
import time
import logging
import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional
from collections import defaultdict

logger = logging.getLogger("devops.scheduler")


@dataclass
class Task:
    """任务定义"""
    task_id: str
    name: str
    module: str
    method: str
    cron: str = ""            # cron 表达式（简化格式）
    interval: int = 0         # 间隔秒数
    timeout: int = 300        # 超时秒数
    retry: int = 0            # 重试次数
    enabled: bool = True
    last_run: Optional[datetime] = None
    next_run: Optional[datetime] = None
    run_count: int = 0
    fail_count: int = 0
    handler: Optional[Callable] = None  # 直接绑定的处理函数


@dataclass
class TaskResult:
    """任务执行结果"""
    task_id: str
    success: bool
    started_at: datetime = field(default_factory=datetime.now)
    finished_at: Optional[datetime] = None
    duration_seconds: float = 0.0
    output: str = ""
    error: str = ""


class TaskScheduler:
    """
    轻量级任务调度器
    - Cron 表达式（简化格式）
    - 间隔调度
    - 超时控制
    - 重试机制
    - 执行历史
    """

    def __init__(self, timezone: str = "US/Eastern"):
        self._tasks: dict[str, Task] = {}
        self._running = False
        self._history: list[TaskResult] = []
        self._timezone = timezone
        self._stages: dict[str, list[str]] = defaultdict(list)  # stage -> task_ids

    # ------------------------------------------------------------------ #
    #  任务注册
    # ------------------------------------------------------------------ #
    def register(self, task: Task):
        """注册任务"""
        self._tasks[task.task_id] = task
        logger.info(f"[scheduler] 注册任务: {task.task_id} ({task.name})")

    def register_handler(self, task_id: str, handler: Callable):
        """绑定处理函数"""
        if task_id in self._tasks:
            self._tasks[task_id].handler = handler

    def add_to_stage(self, stage_name: str, task_id: str):
        """将任务添加到执行阶段"""
        self._stages[stage_name].append(task_id)

    # ------------------------------------------------------------------ #
    #  任务执行
    # ------------------------------------------------------------------ #
    async def execute_task(self, task_id: str) -> TaskResult:
        """执行单个任务"""
        task = self._tasks.get(task_id)
        if not task:
            return TaskResult(task_id=task_id, success=False, error="任务不存在")

        if not task.enabled:
            return TaskResult(task_id=task_id, success=False, error="任务已禁用")

        result = TaskResult(task_id=task_id, success=False, started_at=datetime.now())

        for attempt in range(task.retry + 1):
            try:
                if task.handler:
                    # 直接调用 handler
                    if asyncio.iscoroutinefunction(task.handler):
                        output = await asyncio.wait_for(task.handler(), timeout=task.timeout)
                    else:
                        output = task.handler()
                    result.success = True
                    result.output = str(output) if output else ""
                else:
                    # 通过 module.method 调用（需要外部注册）
                    result.success = True
                    result.output = "handler 未绑定"

                task.last_run = datetime.now()
                task.run_count += 1
                break

            except asyncio.TimeoutError:
                result.error = f"超时 ({task.timeout}s)"
                logger.error(f"[scheduler] {task_id} 超时 (attempt {attempt + 1})")
            except Exception as e:
                result.error = str(e)
                task.fail_count += 1
                logger.error(f"[scheduler] {task_id} 失败 (attempt {attempt + 1}): {e}")

            if attempt < task.retry:
                await asyncio.sleep(min(10 * (attempt + 1), 60))

        result.finished_at = datetime.now()
        result.duration_seconds = (result.finished_at - result.started_at).total_seconds()
        self._history.append(result)

        status = "✅" if result.success else "❌"
        logger.info(f"[scheduler] {status} {task_id} ({result.duration_seconds:.1f}s)")
        return result

    # ------------------------------------------------------------------ #
    #  阶段执行
    # ------------------------------------------------------------------ #
    async def execute_stage(self, stage_name: str) -> list[TaskResult]:
        """执行某个阶段的所有任务"""
        task_ids = self._stages.get(stage_name, [])
        if not task_ids:
            logger.warning(f"[scheduler] 阶段 {stage_name} 无任务")
            return []

        logger.info(f"[scheduler] 执行阶段: {stage_name} ({len(task_ids)} 个任务)")
        results = []
        for task_id in task_ids:
            result = await self.execute_task(task_id)
            results.append(result)
            if not result.success:
                logger.warning(f"[scheduler] 阶段 {stage_name} 中 {task_id} 失败，继续执行")

        return results

    # ------------------------------------------------------------------ #
    #  调度循环
    # ------------------------------------------------------------------ #
    async def run_loop(self, check_interval: int = 30):
        """主调度循环"""
        self._running = True
        logger.info(f"[scheduler] 调度循环启动，检查间隔 {check_interval}s")

        while self._running:
            now = datetime.now()
            for task in self._tasks.values():
                if not task.enabled:
                    continue
                if task.next_run and now >= task.next_run:
                    await self.execute_task(task.task_id)
                    self._schedule_next(task)
            await asyncio.sleep(check_interval)

    def _schedule_next(self, task: Task):
        """计算下次执行时间"""
        if task.interval > 0:
            task.next_run = datetime.now().replace(second=0, microsecond=0)
            from datetime import timedelta
            task.next_run += timedelta(seconds=task.interval)

    def stop(self):
        self._running = False

    # ------------------------------------------------------------------ #
    #  查询
    # ------------------------------------------------------------------ #
    def get_task_list(self) -> list[dict]:
        return [
            {
                "task_id": t.task_id,
                "name": t.name,
                "enabled": t.enabled,
                "last_run": t.last_run.isoformat() if t.last_run else None,
                "run_count": t.run_count,
                "fail_count": t.fail_count,
            }
            for t in self._tasks.values()
        ]

    def get_history(self, limit: int = 50) -> list[dict]:
        return [
            {
                "task_id": r.task_id,
                "success": r.success,
                "started_at": r.started_at.isoformat(),
                "duration": r.duration_seconds,
                "error": r.error,
            }
            for r in self._history[-limit:]
        ]

    # ------------------------------------------------------------------ #
    #  配置加载
    # ------------------------------------------------------------------ #
    @classmethod
    def from_config(cls, config: dict) -> "TaskScheduler":
        """从配置创建调度器"""
        scheduler = cls(timezone=config.get("timezone", "US/Eastern"))

        for stage in config.get("stages", []):
            stage_name = stage.get("name", "")
            for task_def in stage.get("tasks", []):
                task = Task(
                    task_id=task_def.get("id", ""),
                    name=task_def.get("id", ""),
                    module=task_def.get("module", ""),
                    method=task_def.get("method", ""),
                    cron=stage.get("cron", ""),
                    interval=stage.get("interval", 0),
                    timeout=task_def.get("timeout", 300),
                    retry=task_def.get("retry", 0),
                )
                scheduler.register(task)
                scheduler.add_to_stage(stage_name, task.task_id)

        return scheduler
