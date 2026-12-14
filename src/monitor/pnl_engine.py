# -*- coding: utf-8 -*-
"""P&L 实时计算引擎"""
import logging
from datetime import datetime, date
from typing import Optional
from collections import defaultdict

from .models import PnLSnapshot

logger = logging.getLogger("monitor.pnl")


class PnLEngine:
    """
    实时 P&L 计算
    - 已实现 / 未实现盈亏
    - 日内 / 累计收益
    - 回撤计算
    - 策略归因
    """

    def __init__(self, initial_capital: float = 100000.0):
        self._initial_capital = initial_capital
        self._high_water_mark = initial_capital
        self._current_equity = initial_capital

        # 已实现
        self._realized_pnl = 0.0
        self._commission_total = 0.0
        self._daily_realized = 0.0
        self._daily_commission = 0.0

        # 按策略归因
        self._strategy_pnl: dict[str, float] = defaultdict(float)
        self._strategy_realized: dict[str, float] = defaultdict(float)

        # 持仓未实现
        self._positions: dict[str, dict] = {}  # symbol -> {qty, entry_price, current_price}

        # 历史
        self._daily_pnl_history: list[tuple[str, float]] = []
        self._last_date = ""

    # ------------------------------------------------------------------ #
    #  交易记录
    # ------------------------------------------------------------------ #
    def on_trade(self, symbol: str, side: str, quantity: int,
                 price: float, commission: float = 0.0,
                 strategy_id: str = "", entry_price: float = 0.0):
        """
        处理成交回报
        side: 'buy' / 'sell'
        """
        self._check_daily_reset()

        self._commission_total += commission
        self._daily_commission += commission

        if side == "sell" and symbol in self._positions:
            pos = self._positions[symbol]
            pnl = (price - pos["entry_price"]) * quantity * 100  # 期权乘数
            self._realized_pnl += pnl
            self._daily_realized += pnl
            self._strategy_pnl[strategy_id] += pnl - commission
            self._strategy_realized[strategy_id] += pnl

            # 清理持仓
            pos["qty"] -= quantity
            if pos["qty"] <= 0:
                del self._positions[symbol]

            logger.debug(f"[pnl] 平仓 {symbol} @{price} P&L=${pnl:.2f}")

        elif side == "buy":
            if symbol in self._positions:
                # 加仓
                pos = self._positions[symbol]
                total_qty = pos["qty"] + quantity
                pos["entry_price"] = (pos["entry_price"] * pos["qty"] + price * quantity) / total_qty
                pos["qty"] = total_qty
            else:
                self._positions[symbol] = {
                    "qty": quantity,
                    "entry_price": price,
                    "current_price": price,
                    "strategy_id": strategy_id,
                }

    # ------------------------------------------------------------------ #
    #  持仓价格更新
    # ------------------------------------------------------------------ #
    def update_price(self, symbol: str, current_price: float):
        """更新持仓市价"""
        if symbol in self._positions:
            self._positions[symbol]["current_price"] = current_price

    def update_all_prices(self, prices: dict[str, float]):
        """批量更新价格"""
        for symbol, price in prices.items():
            self.update_price(symbol, price)

    # ------------------------------------------------------------------ #
    #  P&L 计算
    # ------------------------------------------------------------------ #
    def get_snapshot(self, strategy_id: str = "total") -> PnLSnapshot:
        """获取当前 P&L 快照"""
        self._check_daily_reset()

        # 未实现盈亏
        unrealized = sum(
            (pos["current_price"] - pos["entry_price"]) * pos["qty"] * 100
            for pos in self._positions.values()
        )

        total = self._realized_pnl + unrealized - self._commission_total
        equity = self._initial_capital + total

        # 高水位和回撤
        if equity > self._high_water_mark:
            self._high_water_mark = equity
        drawdown = (self._high_water_mark - equity) / self._high_water_mark if self._high_water_mark > 0 else 0

        snapshot = PnLSnapshot(
            timestamp=datetime.now(),
            strategy_id=strategy_id,
            realized_pnl=self._realized_pnl,
            unrealized_pnl=unrealized,
            total_pnl=total,
            commission_total=self._commission_total,
            pnl_pct=total / self._initial_capital * 100 if self._initial_capital > 0 else 0,
            daily_pnl=self._daily_realized + unrealized - self._daily_commission,
            daily_pnl_pct=(self._daily_realized + unrealized - self._daily_commission) / self._initial_capital * 100,
            max_drawdown=self._max_drawdown_pct(),
            current_drawdown=drawdown * 100,
            high_water_mark=self._high_water_mark,
        )

        return snapshot

    def get_strategy_breakdown(self) -> dict[str, dict]:
        """按策略分解 P&L"""
        result = {}
        for sid, pnl in self._strategy_pnl.items():
            result[sid] = {
                "realized_pnl": self._strategy_realized.get(sid, 0),
                "total_pnl": pnl,
            }
        return result

    # ------------------------------------------------------------------ #
    #  回撤
    # ------------------------------------------------------------------ #
    def _max_drawdown_pct(self) -> float:
        """历史最大回撤 %"""
        if not self._daily_pnl_history:
            return 0.0
        cum_equity = self._initial_capital
        peak = cum_equity
        max_dd = 0.0
        for _, daily in self._daily_pnl_history:
            cum_equity += daily
            if cum_equity > peak:
                peak = cum_equity
            dd = (peak - cum_equity) / peak
            max_dd = max(max_dd, dd)
        return max_dd * 100

    # ------------------------------------------------------------------ #
    #  日初重置
    # ------------------------------------------------------------------ #
    def _check_daily_reset(self):
        today = date.today().isoformat()
        if today != self._last_date:
            if self._last_date:
                # 归档昨日 P&L
                self._daily_pnl_history.append((self._last_date, self._daily_realized))
            self._last_date = today
            self._daily_realized = 0.0
            self._daily_commission = 0.0

    # ------------------------------------------------------------------ #
    #  查询
    # ------------------------------------------------------------------ #
    def get_position_count(self) -> int:
        return len(self._positions)

    def get_positions(self) -> dict:
        return dict(self._positions)

    def get_equity(self) -> float:
        unrealized = sum(
            (pos["current_price"] - pos["entry_price"]) * pos["qty"] * 100
            for pos in self._positions.values()
        )
        return self._initial_capital + self._realized_pnl + unrealized - self._commission_total
