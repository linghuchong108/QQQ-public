# -*- coding: utf-8 -*-
"""TrendIronRule 独立状态管理"""
import json
import os
import time
from typing import Optional, Dict, List


class IronState:
    """持仓、交易记录、计数器及序列化"""

    def __init__(self, state_dir: str = "."):
        self.state_file = os.path.join(state_dir, "iron_state.json")

        # 持仓
        self.position: Optional[Dict] = None

        # 交易记录
        self.trades_today: List[Dict] = []

        # 计数器
        self.trade_count: int = 0
        self.consecutive_losses: int = 0
        self.daily_pnl: float = 0.0

        # 暂停控制
        self.pause_until: float = 0.0  # timestamp, 0=未暂停

        # 当前日期
        self.current_date: str = ""

    def reset_daily(self, today: str):
        """日初重置"""
        if self.current_date != today:
            self.current_date = today
            self.trades_today.clear()
            self.trade_count = 0
            self.consecutive_losses = 0
            self.daily_pnl = 0.0
            self.pause_until = 0.0
            # 持仓不重置（跨日持仓保留）

    def record_trade(self, trade: Dict):
        """记录交易"""
        self.trades_today.append(trade)
        pnl = trade.get("pnl", 0)
        self.daily_pnl += pnl
        self.trade_count += 1
        if pnl < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

    def can_open(self, risk_cfg, capital: float) -> tuple:
        """返回 (bool, reason)"""
        if self.position:
            return False, "[IRON] 已有持仓"
        if self.pause_until > 0 and time.time() < self.pause_until:
            remaining = int(self.pause_until - time.time())
            return False, f"[IRON] 暂停中(剩{remaining}秒)"
        if self.pause_until > 0 and time.time() >= self.pause_until:
            self.pause_until = 0.0  # 暂停结束
        max_trades = risk_cfg.get("max_trades_per_day", 10)
        if self.trade_count >= max_trades:
            return False, f"[IRON] 日交易达上限{max_trades}"
        max_consec = risk_cfg.get("consecutive_loss_pause", 2)
        if self.consecutive_losses >= max_consec:
            pause_min = risk_cfg.get("pause_minutes", 30)
            self.pause_until = time.time() + pause_min * 60
            self.consecutive_losses = 0  # 重置，避免重复触发
            return False, f"[IRON] 连亏{max_consec}笔，暂停{pause_min}分钟"
        daily_limit = risk_cfg.get("daily_loss_limit_pct", 0.05)
        if self.daily_pnl <= -capital * daily_limit:
            return False, f"[IRON] 日亏损达{daily_limit*100:.0f}%熔断"
        return True, "OK"

    def to_dict(self) -> dict:
        return {
            "position": self.position,
            "trades_today": self.trades_today,
            "trade_count": self.trade_count,
            "consecutive_losses": self.consecutive_losses,
            "daily_pnl": self.daily_pnl,
            "pause_until": self.pause_until,
            "current_date": self.current_date,
        }

    def save(self):
        try:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.state_file)
        except Exception:
            pass

    def load(self):
        if not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file, encoding="utf-8") as f:
                d = json.load(f)
            self.position = d.get("position")
            self.trades_today = d.get("trades_today", [])
            self.trade_count = d.get("trade_count", 0)
            self.consecutive_losses = d.get("consecutive_losses", 0)
            self.daily_pnl = d.get("daily_pnl", 0)
            self.pause_until = d.get("pause_until", 0)
            self.current_date = d.get("current_date", "")
        except Exception:
            pass
