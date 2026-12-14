"""
SDK异步工作线程池（单例模式）
所有SDK同步调用通过 ThreadPoolExecutor 异步化，主线程永不阻塞
"""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, Future as ConcurrentFuture
from typing import Dict, Optional, Callable, Any
import logging

from .task_future import TaskFuture, TaskStatus

logger = logging.getLogger(__name__)


class SDKWorker:
    """单例模式，管理所有SDK异步调用

    使用方式:
        worker = SDKWorker()
        task = worker.submit(trade_ctx.submit_order, order, callback=on_done)
        # 主线程立即返回，后续通过轮询 task.is_done() 检查状态
    """

    _instance: Optional['SDKWorker'] = None
    _lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            with cls._lock:
                if not cls._instance:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, max_workers: int = 4):
        if hasattr(self, '_initialized'):
            return
        self._initialized = True
        self._executor: ThreadPoolExecutor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="SDKWorker"
        )
        self._pending_tasks: Dict[str, TaskFuture] = {}
        self._task_lock = threading.Lock()
        self._total_submitted: int = 0
        self._total_completed: int = 0
        logger.info(f"SDKWorker initialized with {max_workers} workers")

    def submit(self, func: Callable, *args, callback: Optional[Callable] = None,
               timeout: float = 30.0, **kwargs) -> TaskFuture:
        """提交异步任务，立即返回TaskFuture

        Args:
            func: 要异步执行的同步函数（如 trade_ctx.submit_order）
            *args: 函数位置参数
            callback: 主线程回调函数（在主线程轮询时调用）
            timeout: 任务超时时间（秒）
            **kwargs: 函数关键字参数

        Returns:
            TaskFuture: 立即返回的任务句柄，主线程可轮询其状态
        """
        task = TaskFuture(
            task_id=str(uuid.uuid4()),
            func_name=getattr(func, '__name__', str(func)),
            args=args,
            kwargs=kwargs,
            callback=callback,
            timeout=timeout
        )
        task.func = func  # 保存实际函数引用（用于工作线程调用）
        with self._task_lock:
            self._pending_tasks[task.task_id] = task
            self._total_submitted += 1

        # 提交到线程池执行
        concurrent_future = self._executor.submit(self._run_task, task)
        # 添加完成回调（在工作线程中执行，仅标记状态）
        concurrent_future.add_done_callback(
            lambda f: self._on_worker_done(task.task_id, f)
        )

        return task

    def _run_task(self, task: TaskFuture):
        """在工作线程中执行实际SDK调用"""
        try:
            task.status = TaskStatus.RUNNING
            task.started_at = time.time()
            result = task.func(*task.args, **task.kwargs)
            task.result = result
            task.status = TaskStatus.SUCCESS
        except Exception as e:
            task.status = TaskStatus.FAILED
            task.error = str(e)
            logger.error(f"Task {task.task_id} ({task.func_name}) failed: {e}")
        finally:
            task.finished_at = time.time()

    def _on_worker_done(self, task_id: str, _future: ConcurrentFuture):
        """工作线程中的线程池完成回调（仅统计，不做业务处理）"""
        with self._task_lock:
            self._total_completed += 1

    def get_task(self, task_id: str) -> Optional[TaskFuture]:
        """获取任务状态（主线程轮询使用）"""
        with self._task_lock:
            return self._pending_tasks.get(task_id)

    def pop_task(self, task_id: str) -> Optional[TaskFuture]:
        """获取并移除任务（用于内存清理）"""
        with self._task_lock:
            return self._pending_tasks.pop(task_id, None)

    def get_pending_count(self) -> int:
        """获取当前待处理任务数"""
        with self._task_lock:
            return len(self._pending_tasks)

    def get_stats(self) -> dict:
        """获取统计信息"""
        with self._task_lock:
            return {
                'pending': len(self._pending_tasks),
                'total_submitted': self._total_submitted,
                'total_completed': self._total_completed,
                'max_workers': self._executor._max_workers,
            }

    def check_timeouts(self) -> list:
        """检查所有任务是否超时，返回超时任务ID列表"""
        timed_out = []
        with self._task_lock:
            for task_id, task in list(self._pending_tasks.items()):
                if task.check_timeout():
                    timed_out.append(task_id)
                    logger.warning(f"Task {task_id} ({task.func_name}) timed out")
        return timed_out

    def cleanup_stale(self, max_age_seconds: float = 300):
        """清理超时的旧任务（内存回收）"""
        now = time.time()
        with self._task_lock:
            stale = [
                tid for tid, t in self._pending_tasks.items()
                if t.is_done() and now - (t.finished_at or t.created_at) > max_age_seconds
            ]
            for tid in stale:
                self._pending_tasks.pop(tid, None)
        if stale:
            logger.info(f"Cleaned up {len(stale)} stale tasks")

    def shutdown(self, wait: bool = True):
        """关闭线程池"""
        logger.info(f"SDKWorker shutting down (wait={wait})")
        self._executor.shutdown(wait=wait, cancel_futures=not wait)
