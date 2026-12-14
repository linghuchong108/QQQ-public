# -*- coding: utf-8 -*-
"""数据备份与恢复"""
import os
import json
import shutil
import logging
from datetime import datetime, timedelta
from pathlib import Path

logger = logging.getLogger("devops.backup")


class BackupManager:
    """
    数据备份管理
    - 每日备份
    - 每周备份
    - 过期清理
    - 恢复
    """

    def __init__(self, backup_dir: str = "./backups",
                 daily_retention_days: int = 30,
                 weekly_retention_weeks: int = 12):
        self.backup_dir = Path(backup_dir)
        self.daily_retention_days = daily_retention_days
        self.weekly_retention_weeks = weekly_retention_weeks
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        (self.backup_dir / "daily").mkdir(exist_ok=True)
        (self.backup_dir / "weekly").mkdir(exist_ok=True)

    # ------------------------------------------------------------------ #
    #  每日备份
    # ------------------------------------------------------------------ #
    def backup_daily(self, targets: list[str], compression: bool = True) -> str:
        """
        执行每日备份
        targets: 要备份的目录/文件列表
        返回: 备份路径
        """
        today = datetime.now().strftime("%Y-%m-%d")
        out_dir = self.backup_dir / "daily" / today
        out_dir.mkdir(parents=True, exist_ok=True)

        # 忽略被锁定的文件（Windows兼容）
        def _copy2_safe(src, dst):
            try:
                shutil.copy2(src, dst)
            except PermissionError:
                logger.warning(f"[backup] 跳过被锁定的文件: {src}")
            except OSError as e:
                logger.warning(f"[backup] 跳过文件 {src}: {e}")

        def _copytree_safe(src, dst, **kwargs):
            """copytree with ignore for locked files"""
            try:
                shutil.copytree(
                    src, dst,
                    copy_function=_copy2_safe,
                    dirs_exist_ok=True,
                    **kwargs
                )
            except Exception as e:
                logger.warning(f"[backup] 目录备份部分失败 {src}: {e}")

        backed_up = 0
        for target in targets:
            target_path = Path(target)
            if not target_path.exists():
                logger.warning(f"[backup] 目标不存在: {target}")
                continue

            dest = out_dir / target_path.name
            try:
                if target_path.is_dir():
                    _copytree_safe(target_path, dest)
                else:
                    _copy2_safe(target_path, dest)
                backed_up += 1
            except Exception as e:
                logger.error(f"[backup] 备份失败 {target}: {e}")

        # 压缩
        if compression:
            archive = shutil.make_archive(str(out_dir), "gztar", str(out_dir))
            shutil.rmtree(out_dir)
            logger.info(f"[backup] 每日备份完成: {archive} ({backed_up} 个目标)")
            return archive

        logger.info(f"[backup] 每日备份完成: {out_dir} ({backed_up} 个目标)")
        return str(out_dir)

    # ------------------------------------------------------------------ #
    #  每周备份
    # ------------------------------------------------------------------ #
    def backup_weekly(self, targets: list[str]) -> str:
        """执行每周备份"""
        week_str = datetime.now().strftime("%Y-W%W")
        out_dir = self.backup_dir / "weekly" / week_str
        out_dir.mkdir(parents=True, exist_ok=True)

        for target in targets:
            target_path = Path(target)
            if not target_path.exists():
                continue
            dest = out_dir / target_path.name
            try:
                if target_path.is_dir():
                    shutil.copytree(target_path, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(target_path, dest)
            except Exception as e:
                logger.error(f"[backup] 周备份失败 {target}: {e}")

        archive = shutil.make_archive(str(out_dir), "gztar", str(out_dir))
        shutil.rmtree(out_dir)
        logger.info(f"[backup] 周备份完成: {archive}")
        return archive

    # ------------------------------------------------------------------ #
    #  清理
    # ------------------------------------------------------------------ #
    def cleanup_expired(self):
        """清理过期备份"""
        cleaned = 0

        # 清理每日备份
        daily_dir = self.backup_dir / "daily"
        if daily_dir.exists():
            cutoff = datetime.now() - timedelta(days=self.daily_retention_days)
            for item in daily_dir.iterdir():
                mtime = datetime.fromtimestamp(item.stat().st_mtime)
                if mtime < cutoff:
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                    cleaned += 1

        # 清理周备份
        weekly_dir = self.backup_dir / "weekly"
        if weekly_dir.exists():
            cutoff = datetime.now() - timedelta(weeks=self.weekly_retention_weeks)
            for item in weekly_dir.iterdir():
                mtime = datetime.fromtimestamp(item.stat().st_mtime)
                if mtime < cutoff:
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
                    cleaned += 1

        if cleaned > 0:
            logger.info(f"[backup] 清理 {cleaned} 个过期备份")

    # ------------------------------------------------------------------ #
    #  恢复
    # ------------------------------------------------------------------ #
    def restore(self, backup_path: str, restore_to: str = ".") -> bool:
        """从备份恢复"""
        source = Path(backup_path)
        if not source.exists():
            logger.error(f"[backup] 备份不存在: {backup_path}")
            return False

        try:
            if source.suffix == ".gz":
                shutil.unpack_archive(str(source), restore_to)
            elif source.is_dir():
                shutil.copytree(source, Path(restore_to) / source.name, dirs_exist_ok=True)
            else:
                shutil.copy2(source, restore_to)

            logger.info(f"[backup] 恢复完成: {backup_path} → {restore_to}")
            return True
        except Exception as e:
            logger.error(f"[backup] 恢复失败: {e}")
            return False

    # ------------------------------------------------------------------ #
    #  查询
    # ------------------------------------------------------------------ #
    def list_backups(self) -> dict:
        """列出所有备份"""
        result = {"daily": [], "weekly": []}

        for category in ["daily", "weekly"]:
            cat_dir = self.backup_dir / category
            if cat_dir.exists():
                for item in sorted(cat_dir.iterdir(), reverse=True):
                    size = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                    result[category].append({
                        "name": item.name,
                        "path": str(item),
                        "size_mb": round(size / (1024 * 1024), 2),
                        "created": datetime.fromtimestamp(item.stat().st_mtime).isoformat(),
                    })

        return result
