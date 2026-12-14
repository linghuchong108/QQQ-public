# -*- coding: utf-8 -*-
"""进程健康检查"""
import os
import time
import logging
import asyncio
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Callable

logger = logging.getLogger("devops.health")


@dataclass
class HealthCheckResult:
    """单项检查结果"""
    name: str
    healthy: bool
    message: str = ""
    metrics: dict = field(default_factory=dict)
    checked_at: datetime = field(default_factory=datetime.now)


@dataclass
class HealthStatus:
    """整体健康状态"""
    overall_healthy: bool = True
    checks: list = field(default_factory=list)
    checked_at: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict:
        return {
            "overall_healthy": self.overall_healthy,
            "checked_at": self.checked_at.isoformat(),
            "checks": [
                {"name": c.name, "healthy": c.healthy, "message": c.message}
                for c in self.checks
            ],
        }


class HealthChecker:
    """
    系统健康检查
    - 进程存活
    - API 连接
    - 数据新鲜度
    - 磁盘/内存使用
    - 自动重启
    """

    def __init__(self, config: dict = None):
        self._config = config or {}
        self._checks: dict[str, Callable] = {}
        self._history: list[HealthStatus] = []
        self._restart_callbacks: list[Callable] = []

        self._register_default_checks()

    def _register_default_checks(self):
        self._checks["disk_space"] = self._check_disk_space
        self._checks["memory_usage"] = self._check_memory_usage
        self._checks["process_count"] = self._check_process_count

    # ------------------------------------------------------------------ #
    #  自定义检查注册
    # ------------------------------------------------------------------ #
    def register_check(self, name: str, check_fn: Callable):
        self._checks[name] = check_fn

    def register_restart_callback(self, callback: Callable):
        self._restart_callbacks.append(callback)

    # ------------------------------------------------------------------ #
    #  执行检查
    # ------------------------------------------------------------------ #
    async def run_all_checks(self) -> HealthStatus:
        """执行所有健康检查"""
        status = HealthStatus()

        for name, check_fn in self._checks.items():
            try:
                if asyncio.iscoroutinefunction(check_fn):
                    result = await check_fn()
                else:
                    result = check_fn()

                if not isinstance(result, HealthCheckResult):
                    result = HealthCheckResult(name=name, healthy=True, message=str(result))

                status.checks.append(result)
                if not result.healthy:
                    status.overall_healthy = False

            except Exception as e:
                status.checks.append(HealthCheckResult(
                    name=name, healthy=False, message=f"检查异常: {e}"
                ))
                status.overall_healthy = False

        self._history.append(status)
        return status

    # ------------------------------------------------------------------ #
    #  内置检查
    # ------------------------------------------------------------------ #
    def _check_disk_space(self) -> HealthCheckResult:
        """检查磁盘使用率"""
        try:
            import shutil
            total, used, free = shutil.disk_usage("/")
            usage_pct = used / total * 100
            threshold = self._config.get("disk_threshold_pct", 90)

            return HealthCheckResult(
                name="disk_space",
                healthy=usage_pct < threshold,
                message=f"磁盘使用 {usage_pct:.1f}% (阈值 {threshold}%)",
                metrics={"usage_pct": usage_pct, "free_gb": free / (1024**3)},
            )
        except Exception as e:
            return HealthCheckResult(name="disk_space", healthy=False, message=str(e))

    def _check_memory_usage(self) -> HealthCheckResult:
        """检查内存使用率"""
        try:
            import psutil
            mem = psutil.virtual_memory()
            threshold = self._config.get("memory_threshold_pct", 85)

            return HealthCheckResult(
                name="memory_usage",
                healthy=mem.percent < threshold,
                message=f"内存使用 {mem.percent}% (阈值 {threshold}%)",
                metrics={"usage_pct": mem.percent, "available_gb": mem.available / (1024**3)},
            )
        except ImportError:
            return HealthCheckResult(
                name="memory_usage",
                healthy=True,
                message="psutil 未安装，跳过内存检查",
            )

    def _check_process_count(self) -> HealthCheckResult:
        """检查 Python 进程数"""
        try:
            result = subprocess.run(
                ["powershell", "-Command",
                 "(Get-Process python* -ErrorAction SilentlyContinue | Measure-Object).Count"],
                capture_output=True, text=True, timeout=10,
            )
            count = int(result.stdout.strip() or 0)
            return HealthCheckResult(
                name="process_count",
                healthy=True,
                message=f"Python 进程数: {count}",
                metrics={"count": count},
            )
        except Exception:
            return HealthCheckResult(name="process_count", healthy=True, message="无法检查")

    # ------------------------------------------------------------------ #
    #  API 连接检查
    # ------------------------------------------------------------------ #
    def check_api_connection(self, name: str, url: str,
                              timeout: int = 10) -> HealthCheckResult:
        """检查 HTTP API 可达性"""
        try:
            import urllib.request
            start = time.time()
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                latency = (time.time() - start) * 1000
                return HealthCheckResult(
                    name=f"api_{name}",
                    healthy=resp.status < 500,
                    message=f"{name} 延迟 {latency:.0f}ms",
                    metrics={"latency_ms": latency, "status": resp.status},
                )
        except Exception as e:
            return HealthCheckResult(
                name=f"api_{name}",
                healthy=False,
                message=f"{name} 连接失败: {e}",
            )

    # ------------------------------------------------------------------ #
    #  自动重启
    # ------------------------------------------------------------------ #
    async def attempt_restart(self, component: str) -> bool:
        """尝试重启组件"""
        logger.warning(f"[health] 尝试重启: {component}")
        for callback in self._restart_callbacks:
            try:
                if asyncio.iscoroutinefunction(callback):
                    result = await callback(component)
                else:
                    result = callback(component)
                if result:
                    logger.info(f"[health] 重启成功: {component}")
                    return True
            except Exception as e:
                logger.error(f"[health] 重启失败: {e}")
        return False

    # ------------------------------------------------------------------ #
    #  查询
    # ------------------------------------------------------------------ #
    def get_latest_status(self) -> Optional[HealthStatus]:
        return self._history[-1] if self._history else None

    def get_history(self, limit: int = 100) -> list[dict]:
        return [s.to_dict() for s in self._history[-limit:]]
