# -*- coding: utf-8 -*-
"""PA-Strategy v1.1 内部状态管理"""
import json
import os
import tempfile
import shutil
from datetime import datetime
from typing import Optional, List, Dict


class PAState:
    """持仓、交易记录、计数器及序列化"""

    def __init__(self, state_dir: str = "."):
        self.state_file = os.path.join(state_dir, "pa_state.json")

        # 持仓
        self.position: Optional[Dict] = None  # {symbol, dir, entry_price, qty, entry_time, ...}

        # 交易记录
        self.trades_today: List[Dict] = []

        # 计数器
        self.trades_0dte_count: int = 0
        self.trades_1dte_count: int = 0
        self.reversal_count_today: int = 0
        self.consecutive_losses: int = 0
        self.daily_pnl: float = 0.0
        self.daily_peak_pnl: float = 0.0  # v7.4: 日盈利峰值

        # 信号等待队列
        self.pending_signals: Dict[str, Dict] = {}  # key -> signal info

        # 优化#3：同方向连胜跟踪
        self.consecutive_wins_by_dir: Dict[str, int] = {"call": 0, "put": 0}
        self.last_trade_dir: Optional[str] = None  # 上笔交易方向
        self.win_streak_cooldown_until: float = 0.0  # 连胜冷却截止时间戳

        # v7.2: 日手续费累计
        self.daily_fee: float = 0.0

        # 当前日期
        self.current_date: str = ""

    def reset_daily(self, today: str):
        """日初重置"""
        if self.current_date != today:
            self.current_date = today
            self.trades_today.clear()
            self.trades_0dte_count = 0
            self.trades_1dte_count = 0
            self.reversal_count_today = 0
            self.consecutive_losses = 0
            self.daily_pnl = 0.0
            self.daily_peak_pnl = 0.0
            self.pending_signals.clear()
            self.consecutive_wins_by_dir = {"call": 0, "put": 0}
            self.last_trade_dir = None
            self.win_streak_cooldown_until = 0.0
            self.daily_fee = 0.0
            self.position = None

    def record_trade(self, trade: Dict):
        self.trades_today.append(trade)
        pnl = trade.get("pnl", 0)
        trade_dir = trade.get("dir", "")
        self.daily_pnl += pnl
        # v7.4: 更新盈利峰值
        if self.daily_pnl > self.daily_peak_pnl:
            self.daily_peak_pnl = self.daily_pnl

        if pnl < 0:
            self.consecutive_losses += 1
            # 亏损中断所有方向连胜
            self.consecutive_wins_by_dir["call"] = 0
            self.consecutive_wins_by_dir["put"] = 0
        else:
            self.consecutive_losses = 0
            # 更新同方向连胜计数
            if trade_dir in self.consecutive_wins_by_dir:
                if trade_dir == self.last_trade_dir:
                    self.consecutive_wins_by_dir[trade_dir] += 1
                else:
                    # 不同方向，重置对方方向连胜
                    for d in self.consecutive_wins_by_dir:
                        if d != trade_dir:
                            self.consecutive_wins_by_dir[d] = 0
                    self.consecutive_wins_by_dir[trade_dir] = 1
        self.last_trade_dir = trade_dir

    def can_open_new(self, risk_cfg: dict, is_1dte: bool) -> tuple:
        """返回 (bool, reason)"""
        if self.position:
            return False, "已有PA持仓"
        max_trades = risk_cfg.get("max_1dte_trades", 3) if is_1dte else risk_cfg.get("max_0dte_trades", 4)
        count = self.trades_1dte_count if is_1dte else self.trades_0dte_count
        if count >= max_trades:
            return False, f"{'1DTE' if is_1dte else '0DTE'}已达上限{max_trades}"
        if self.consecutive_losses >= risk_cfg.get("max_consecutive_loss_stop", 4):
            return False, f"连亏{self.consecutive_losses}次暂停"
        daily_limit = risk_cfg.get("daily_loss_limit_pct", 0.05)
        # daily_pnl 是绝对金额，需要传入资金量比较
        return True, "OK"

    def to_dict(self) -> dict:
        return {
            "position": self.position,
            "trades_today": self.trades_today,
            "trades_0dte_count": self.trades_0dte_count,
            "trades_1dte_count": self.trades_1dte_count,
            "reversal_count_today": self.reversal_count_today,
            "consecutive_losses": self.consecutive_losses,
            "daily_pnl": self.daily_pnl,
            "daily_peak_pnl": self.daily_peak_pnl,
            "current_date": self.current_date,
            "consecutive_wins_by_dir": self.consecutive_wins_by_dir,
            "last_trade_dir": self.last_trade_dir,
            "win_streak_cooldown_until": self.win_streak_cooldown_until,
            "daily_fee": self.daily_fee,
        }

    def save(self):
        """v7.5: 原子写入，避免文件占用导致写入失败"""
        try:
            tmp = self.state_file + ".tmp." + str(os.getpid())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.state_file)  # 原子替换
        except Exception as e:
            # 静默失败，主逻辑不受影响
            pass

    def load(self):
        if not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file, encoding="utf-8") as f:
                d = json.load(f)
            self.position = d.get("position")
            self.trades_today = d.get("trades_today", [])
            self.trades_0dte_count = d.get("trades_0dte_count", 0)
            self.trades_1dte_count = d.get("trades_1dte_count", 0)
            self.reversal_count_today = d.get("reversal_count_today", 0)
            self.consecutive_losses = d.get("consecutive_losses", 0)
            self.daily_pnl = d.get("daily_pnl", 0)
            self.daily_peak_pnl = d.get("daily_peak_pnl", 0.0)
            self.current_date = d.get("current_date", "")
            self.consecutive_wins_by_dir = d.get("consecutive_wins_by_dir", {"call": 0, "put": 0})
            self.last_trade_dir = d.get("last_trade_dir", None)
            self.win_streak_cooldown_until = d.get("win_streak_cooldown_until", 0.0)
            self.daily_fee = d.get("daily_fee", 0.0)
        except Exception:
            pass
