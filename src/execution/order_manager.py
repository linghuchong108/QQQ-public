# -*- coding: utf-8 -*-
"""订单状态机管理"""
import logging
from datetime import datetime
from typing import Optional, Callable
from collections import defaultdict

from .models import Order, OrderStatus, Fill

logger = logging.getLogger("execution.order_manager")


class OrderManager:
    """
    订单生命周期管理
    - 状态机转换
    - 部分成交追踪
    - 超时处理
    - 历史记录
    """

    VALID_TRANSITIONS = {
        OrderStatus.CREATED.value: [OrderStatus.VALIDATED.value, OrderStatus.REJECTED.value, OrderStatus.ERROR.value],
        OrderStatus.VALIDATED.value: [OrderStatus.SUBMITTED.value, OrderStatus.REJECTED.value, OrderStatus.ERROR.value],
        OrderStatus.SUBMITTED.value: [OrderStatus.PARTIAL.value, OrderStatus.FILLED.value, OrderStatus.CANCELLED.value, OrderStatus.REJECTED.value, OrderStatus.EXPIRED.value, OrderStatus.ERROR.value],
        OrderStatus.PARTIAL.value: [OrderStatus.FILLED.value, OrderStatus.CANCELLED.value, OrderStatus.EXPIRED.value, OrderStatus.ERROR.value],
        OrderStatus.FILLED.value: [],
        OrderStatus.CANCELLED.value: [],
        OrderStatus.REJECTED.value: [],
        OrderStatus.EXPIRED.value: [],
        OrderStatus.ERROR.value: [],
    }

    def __init__(self, order_timeout_seconds: int = 300):
        self._orders: dict[str, Order] = {}
        self._history: list[Order] = []
        self._callbacks: dict[str, list[Callable]] = defaultdict(list)
        self._order_timeout = order_timeout_seconds

    # ------------------------------------------------------------------ #
    #  订单注册
    # ------------------------------------------------------------------ #
    def register(self, order: Order) -> Order:
        """注册新订单"""
        self._orders[order.order_id] = order
        logger.info(f"[order] 注册 {order.order_id} {order.side} {order.symbol} "
                    f"x{order.quantity} @{order.order_type}")
        return order

    def get(self, order_id: str) -> Optional[Order]:
        return self._orders.get(order_id)

    def get_active_orders(self) -> list[Order]:
        return [o for o in self._orders.values() if o.is_active]

    def get_orders_by_strategy(self, strategy_id: str) -> list[Order]:
        return [o for o in self._orders.values() if o.strategy_id == strategy_id]

    # ------------------------------------------------------------------ #
    #  状态转换
    # ------------------------------------------------------------------ #
    def transition(self, order_id: str, new_status: str, reason: str = "") -> bool:
        """执行状态转换"""
        order = self._orders.get(order_id)
        if not order:
            logger.error(f"[order] 未找到 {order_id}")
            return False

        valid_next = self.VALID_TRANSITIONS.get(order.status, [])
        if new_status not in valid_next:
            logger.error(f"[order] 非法转换 {order.status} → {new_status} (允许: {valid_next})")
            return False

        old_status = order.status
        order.status = new_status

        # 时间戳
        now = datetime.now()
        if new_status == OrderStatus.SUBMITTED.value:
            order.submitted_at = now
        elif new_status == OrderStatus.FILLED.value:
            order.filled_at = now
        elif new_status == OrderStatus.CANCELLED.value:
            order.cancelled_at = now

        logger.info(f"[order] {order_id} {old_status} → {new_status}"
                    f" {f'({reason})' if reason else ''}")

        # 触发回调
        self._fire_callbacks(new_status, order, reason)

        # 终态归档
        if new_status in [OrderStatus.FILLED.value, OrderStatus.CANCELLED.value,
                          OrderStatus.REJECTED.value, OrderStatus.EXPIRED.value,
                          OrderStatus.ERROR.value]:
            self._archive(order)

        return True

    # ------------------------------------------------------------------ #
    #  成交处理
    # ------------------------------------------------------------------ #
    def on_fill(self, order_id: str, quantity: int, price: float,
                commission: float = 0.0) -> bool:
        """处理成交回报"""
        order = self._orders.get(order_id)
        if not order:
            return False

        fill = Fill(
            timestamp=datetime.now(),
            quantity=quantity,
            price=price,
            commission=commission,
        )
        order.fills.append(fill)
        order.filled_quantity += quantity
        order.commission += commission

        # 更新均价
        total_notional = sum(f.price * f.quantity for f in order.fills)
        total_qty = sum(f.quantity for f in order.fills)
        order.avg_fill_price = total_notional / total_qty if total_qty > 0 else 0

        # 状态转换
        if order.filled_quantity >= order.quantity:
            self.transition(order_id, OrderStatus.FILLED.value, "全部成交")
        else:
            self.transition(order_id, OrderStatus.PARTIAL.value,
                          f"部分成交 {order.filled_quantity}/{order.quantity}")

        return True

    # ------------------------------------------------------------------ #
    #  超时检查
    # ------------------------------------------------------------------ #
    def check_timeouts(self) -> list[str]:
        """检查超时订单，返回被取消的 order_id 列表"""
        now = datetime.now()
        timed_out = []

        for order in list(self._orders.values()):
            if not order.is_active:
                continue
            if order.submitted_at:
                elapsed = (now - order.submitted_at).total_seconds()
                if elapsed > self._order_timeout:
                    self.transition(order.order_id, OrderStatus.EXPIRED.value,
                                  f"超时 {elapsed:.0f}s > {self._order_timeout}s")
                    timed_out.append(order.order_id)

        return timed_out

    # ------------------------------------------------------------------ #
    #  取消订单
    # ------------------------------------------------------------------ #
    def cancel(self, order_id: str, reason: str = "用户取消") -> bool:
        """取消订单"""
        return self.transition(order_id, OrderStatus.CANCELLED.value, reason)

    def cancel_all(self, strategy_id: str = None, reason: str = "批量取消") -> int:
        """取消所有活跃订单"""
        count = 0
        for order in self.get_active_orders():
            if strategy_id and order.strategy_id != strategy_id:
                continue
            if self.cancel(order.order_id, reason):
                count += 1
        return count

    # ------------------------------------------------------------------ #
    #  回调注册
    # ------------------------------------------------------------------ #
    def on(self, status: str, callback: Callable):
        """注册状态回调"""
        self._callbacks[status].append(callback)

    def _fire_callbacks(self, status: str, order: Order, reason: str):
        for cb in self._callbacks.get(status, []):
            try:
                cb(order, reason)
            except Exception as e:
                logger.error(f"[order] 回调异常: {e}")

    # ------------------------------------------------------------------ #
    #  归档
    # ------------------------------------------------------------------ #
    def _archive(self, order: Order):
        self._history.append(order)
        del self._orders[order.order_id]

    def get_history(self, limit: int = 100) -> list[Order]:
        return self._history[-limit:]

    def get_stats(self) -> dict:
        """订单统计"""
        all_orders = self._history + list(self._orders.values())
        filled = [o for o in all_orders if o.status == OrderStatus.FILLED.value]
        cancelled = [o for o in all_orders if o.status == OrderStatus.CANCELLED.value]
        rejected = [o for o in all_orders if o.status == OrderStatus.REJECTED.value]

        return {
            "total": len(all_orders),
            "filled": len(filled),
            "cancelled": len(cancelled),
            "rejected": len(rejected),
            "active": len(self._orders),
            "fill_rate": len(filled) / len(all_orders) if all_orders else 0,
            "avg_slippage_bps": sum(o.slippage_bps for o in filled) / len(filled) if filled else 0,
            "total_commission": sum(o.commission for o in filled),
        }
