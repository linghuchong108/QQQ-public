"""
轻量级异步任务未来对象
用于包装SDK调用，支持主线程轮询和回调
"""
import time
import uuid
from enum import Enum
from dataclasses import dataclass, field
from typing import Any, Optional, Callable


class TaskStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"


@dataclass
class TaskFuture:
    """轻量级未来对象，封装一次异步SDK调用"""
    task_id: str
    func_name: str  # 'submit_order', 'get_quote', 'sync_positions', 'get_order_status'
    args: tuple
    kwargs: dict
    status: TaskStatus = TaskStatus.PENDING
    result: Any = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    func: Optional[Callable] = field(default=None, repr=False, compare=False)  # 实际执行函数
    callback: Optional[Callable] = None  # 主线程回调函数
    timeout: float = 30.0  # 默认30秒超时

    def is_done(self) -> bool:
        """任务是否已完成（无论成功、失败还是超时）"""
        return self.status in (TaskStatus.SUCCESS, TaskStatus.FAILED, TaskStatus.TIMEOUT)

    def is_success(self) -> bool:
        """任务是否成功完成"""
        return self.status == TaskStatus.SUCCESS

    def is_pending(self) -> bool:
        """任务是否仍在等待/执行中"""
        return self.status in (TaskStatus.PENDING, TaskStatus.RUNNING)

    def elapsed(self) -> float:
        """任务已消耗时间（秒）"""
        return time.time() - self.created_at

    def check_timeout(self) -> bool:
        """检查任务是否超时，若超时则标记"""
        if self.is_done():
            return False
        if self.elapsed() > self.timeout:
            self.status = TaskStatus.TIMEOUT
            self.error = f"Task timed out after {self.timeout}s"
            self.finished_at = time.time()
            return True
        return False
