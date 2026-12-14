# -*- coding: utf-8 -*-
"""日志管理 — 轮转、归档、审计"""
import os
import gzip
import shutil
import logging
from datetime import datetime, timedelta
from pathlib import Path


class LogManager:
    """
    日志管理器
    - 日志轮转
    - 过期清理
    - 审计日志
    """

    def __init__(self, log_dir: str = "./logs", keep_days: int = 30,
                 max_size_mb: int = 100):
        self.log_dir = Path(log_dir)
        self.keep_days = keep_days
        self.max_size_mb = max_size_mb
        self.log_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    #  轮转
    # ------------------------------------------------------------------ #
    def rotate_logs(self):
        """轮转所有日志文件"""
        rotated = 0
        for log_file in self.log_dir.glob("*.log"):
            size_mb = log_file.stat().st_size / (1024 * 1024)
            if size_mb > self.max_size_mb:
                self._rotate_file(log_file)
                rotated += 1

        if rotated > 0:
            logging.info(f"[log_manager] 轮转 {rotated} 个日志文件")

    def _rotate_file(self, path: Path):
        """轮转单个文件"""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        archive_name = path.with_suffix(f".{timestamp}.log.gz")
        archive_path = path.parent / archive_name

        with open(path, "rb") as f_in:
            with gzip.open(archive_path, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)

        # 清空原文件
        path.write_text("", encoding="utf-8")

    # ------------------------------------------------------------------ #
    #  清理
    # ------------------------------------------------------------------ #
    def cleanup_expired(self):
        """清理过期日志"""
        cutoff = datetime.now() - timedelta(days=self.keep_days)
        cleaned = 0

        for log_file in self.log_dir.glob("*.gz"):
            mtime = datetime.fromtimestamp(log_file.stat().st_mtime)
            if mtime < cutoff:
                log_file.unlink()
                cleaned += 1

        if cleaned > 0:
            logging.info(f"[log_manager] 清理 {cleaned} 个过期日志")

    # ------------------------------------------------------------------ #
    #  审计日志
    # ------------------------------------------------------------------ #
    def audit_log(self, action: str, detail: str, user: str = "system"):
        """写入审计日志（不可删除）"""
        audit_path = self.log_dir / "audit.log"
        timestamp = datetime.now().isoformat()
        line = f"{timestamp} | {user} | {action} | {detail}\n"
        with open(audit_path, "a", encoding="utf-8") as f:
            f.write(line)

    # ------------------------------------------------------------------ #
    #  查询
    # ------------------------------------------------------------------ #
    def get_log_stats(self) -> dict:
        """获取日志目录统计"""
        total_size = 0
        file_count = 0
        for f in self.log_dir.rglob("*"):
            if f.is_file():
                total_size += f.stat().st_size
                file_count += 1

        return {
            "log_dir": str(self.log_dir),
            "file_count": file_count,
            "total_size_mb": round(total_size / (1024 * 1024), 2),
            "keep_days": self.keep_days,
        }

    def get_recent_logs(self, name: str = "trading", lines: int = 100) -> list[str]:
        """读取最近的日志行"""
        log_file = self.log_dir / f"{name}.log"
        if not log_file.exists():
            return []

        with open(log_file, "r", encoding="utf-8") as f:
            all_lines = f.readlines()
        return all_lines[-lines:]
