# -*- coding: utf-8 -*-
"""NVDA Intraday Engine 定时调度器（独立进程，不侵入 QQQ 调度器）

任务表（美东时间，周一~周五）：
  09:25 盘前分析   premarket
  10:30 盘中分析 I  mid_morning
  12:00 盘中分析 II noon
  14:00 盘中分析 III afternoon
  16:05 盘后总结   close

特性：
- 每个时点每天只执行一次（持久化标记，跨重启去重）
- 周末自动跳过（节假日暂不处理）
- 支持手动 --once / --next

用法：
  python -m src.nvda_intraday.scheduler          # 常驻调度（全时点）
  python -m src.nvda_intraday.scheduler --once   # 立即跑一次
  python -m src.nvda_intraday.scheduler --next   # 打印下次运行时间
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import WORKSPACE

TZ_ET = ZoneInfo("America/New_York")
LOG_PATH = os.path.join(WORKSPACE, "logs", "nvda_scheduler.log")
RUNS_DIR = os.path.join(WORKSPACE, "data", "nvda_intraday", "runs")

# 触发时点表：HH:MM (ET) -> (session, label)
TRIGGERS = [
    ("09:25", "premarket", "盘前分析"),
    ("10:30", "mid_morning", "盘中分析 I"),
    ("12:00", "noon", "盘中分析 II"),
    ("14:00", "afternoon", "盘中分析 III"),
    ("16:05", "close", "盘后总结"),
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("nvda_scheduler")


def _ensure_dirs() -> None:
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    os.makedirs(RUNS_DIR, exist_ok=True)


def _today_et() -> str:
    return datetime.now(TZ_ET).strftime("%Y-%m-%d")


def _mark_path(date_str: str, session: str) -> str:
    return os.path.join(RUNS_DIR, f"{date_str}_{session}.json")


def _is_done(session: str, date_str: str | None = None) -> bool:
    """该时点当日是否已执行（持久化标记）。"""
    date_str = date_str or _today_et()
    return os.path.exists(_mark_path(date_str, session))


def _mark_done(session: str, exit_code: int) -> None:
    """写入当日该时点的执行标记。"""
    date_str = _today_et()
    path = _mark_path(date_str, session)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"date": date_str, "session": session,
                   "ts": datetime.now(TZ_ET).isoformat(),
                   "exit_code": exit_code}, f, ensure_ascii=False, indent=2)
    log.info("marked done: %s", path)


def _is_trading_day(now_et: datetime) -> bool:
    """周一~周五为交易日（节假日暂不处理）。"""
    return now_et.weekday() < 5


def next_run(now_et: datetime | None = None) -> tuple[datetime, str, str]:
    """下一个未执行的工作日触发时点。

    Returns:
        (target_datetime, session, label)
    """
    now_et = now_et or datetime.now(TZ_ET)
    # 从当天 09:25 起，逐时点找最近未执行的；跨天则从次日起
    base = now_et.replace(hour=0, minute=0, second=0, microsecond=0)
    for day_offset in range(0, 14):  # 最多看两周
        day = base + timedelta(days=day_offset)
        if day.weekday() >= 5:
            continue
        date_str = day.strftime("%Y-%m-%d")
        for hhmm, session, label in TRIGGERS:
            h, m = map(int, hhmm.split(":"))
            target = day.replace(hour=h, minute=m, second=0, microsecond=0)
            if target <= now_et:
                continue
            if not _is_done(session, date_str):
                return target, session, label
    # 兜底（理论上不会走到）：下一个工作日 09:25
    cand = now_et.replace(hour=9, minute=25, second=0, microsecond=0)
    if cand <= now_et:
        cand += timedelta(days=1)
    while cand.weekday() >= 5:
        cand += timedelta(days=1)
    return cand, "premarket", "盘前分析"


def run_analysis() -> bool:
    """执行一次完整 NVDA 分析流水线（在线抓取 + 全流程 + 推送）。"""
    proc = subprocess.run(
        [sys.executable, "-m", "src.nvda_intraday.run"],
        cwd=WORKSPACE, capture_output=True, text=True, timeout=1800,
    )
    log.info("analysis exit=%s", proc.returncode)
    if proc.stdout:
        log.info("stdout: %s", proc.stdout[-2000:])
    if proc.stderr:
        log.warning("stderr: %s", proc.stderr[-2000:])
    return proc.returncode == 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="立即跑一次分析")
    parser.add_argument("--next", action="store_true", help="打印下次运行时间并退出")
    parser.add_argument("--due", type=str, default=None,
                        help="仅当日该时点未执行时运行并写标记（cron 保底用）")
    args = parser.parse_args()
    _ensure_dirs()

    if args.next:
        target, session, label = next_run()
        print(f"next run (ET): {target.strftime('%Y-%m-%d %H:%M:%S')} [{label}]")
        return 0

    if args.due:
        # cron 保底模式：常驻调度器已跑过则跳过，避免重复执行
        session = args.due
        valid = [s for _, s, _ in TRIGGERS]
        if session not in valid:
            print(f"invalid session: {session}", flush=True)
            return 2
        if _is_done(session):
            print(f"already done today: {session}, skip", flush=True)
            return 0
        log.info("due-run %s: executing (cron fallback)", session)
        try:
            ok = run_analysis()
        except Exception as e:
            log.exception("due-run crashed: %s", e)
            ok = False
        _mark_done(session, 0 if ok else 1)
        return 0 if ok else 1

    if args.once:
        return 0 if run_analysis() else 1

    log.info("NVDA scheduler started. triggers=%s",
             [t[0] for t in TRIGGERS])
    # 启动时打印当前各时点状态
    today = _today_et()
    for hhmm, session, label in TRIGGERS:
        status = "done" if _is_done(session, today) else "pending"
        log.info("  %s ET %-12s %s", hhmm, label, status)

    while True:
        try:
            now = datetime.now(TZ_ET)
            if _is_trading_day(now):
                current_time = now.strftime("%H:%M")
                for hhmm, session, label in TRIGGERS:
                    if current_time == hhmm and not _is_done(session):
                        log.info("⏰ triggering %s (%s ET)", label, hhmm)
                        try:
                            ok = run_analysis()
                        except Exception as e:
                            log.exception("analysis crashed: %s", e)
                            ok = False
                        _mark_done(session, 0 if ok else 1)
            time.sleep(30)
        except KeyboardInterrupt:
            log.info("scheduler stopped by user")
            return 0
        except Exception as e:
            log.error("loop error: %s", e)
            time.sleep(60)


if __name__ == "__main__":
    sys.exit(main())
