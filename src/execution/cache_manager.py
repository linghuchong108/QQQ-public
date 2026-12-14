"""
轻量级缓存管理器
用于缓存报价、持仓等数据，避免重复SDK调用
"""
import time
import threading
from typing import Any, Optional, Dict, Tuple


class CacheEntry:
    __slots__ = ('value', 'timestamp', 'ttl')

    def __init__(self, value: Any, ttl: float):
        self.value = value
        self.timestamp = time.time()
        self.ttl = ttl

    def is_valid(self) -> bool:
        return (time.time() - self.timestamp) < self.ttl


class CacheManager:
    """线程安全的TTL缓存

    Args:
        ttl_seconds: 默认缓存有效期（秒）
    """

    def __init__(self, ttl_seconds: float = 2.0):
        self._cache: Dict[str, CacheEntry] = {}
        self._lock = threading.Lock()
        self._default_ttl = ttl_seconds

    def get(self, key: str) -> Optional[Any]:
        """获取缓存值，过期返回None"""
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            if not entry.is_valid():
                del self._cache[key]
                return None
            return entry.value

    def get_with_age(self, key: str) -> Tuple[Optional[Any], float]:
        """获取缓存值及其年龄（秒）；过期返回(None, 0)"""
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None, 0
            age = time.time() - entry.timestamp
            if age >= entry.ttl:
                del self._cache[key]
                return None, 0
            return entry.value, age

    def set(self, key: str, value: Any, ttl: Optional[float] = None):
        """设置缓存值"""
        with self._lock:
            self._cache[key] = CacheEntry(value, ttl or self._default_ttl)

    def delete(self, key: str):
        """删除缓存项"""
        with self._lock:
            self._cache.pop(key, None)

    def clear(self):
        """清空所有缓存"""
        with self._lock:
            self._cache.clear()

    def cleanup(self):
        """清理过期缓存项"""
        with self._lock:
            stale = [k for k, v in self._cache.items() if not v.is_valid()]
            for k in stale:
                del self._cache[k]
            return len(stale)

    def __len__(self) -> int:
        with self._lock:
            return len(self._cache)

    def __contains__(self, key: str) -> bool:
        return self.get(key) is not None
