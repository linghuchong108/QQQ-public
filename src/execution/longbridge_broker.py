# -*- coding: utf-8 -*-
"""LongBridge SDK 执行通道适配器"""
import time
import logging
from decimal import Decimal
from datetime import datetime
from typing import Optional

from .models import Order, OrderStatus
from .executor import BrokerBase

logger = logging.getLogger("execution.longbridge")


class LongBridgeBroker(BrokerBase):
    """
    LongBridge SDK 适配器
    - 封装 quote_ctx / trade_ctx
    - 支持股票和期权下单
    - 订单状态查询
    - 持仓同步
    """

    def __init__(self, quote_ctx=None, trade_ctx=None, **kwargs):
        super().__init__(name="longbridge")
        self._quote_ctx = quote_ctx
        self._trade_ctx = trade_ctx
        self._order_map: dict[str, str] = {}  # internal_order_id -> broker_order_id

    def update_context(self, quote_ctx, trade_ctx):
        """更新 SDK 上下文（重连后调用）"""
        self._quote_ctx = quote_ctx
        self._trade_ctx = trade_ctx

    # ------------------------------------------------------------------ #
    #  连接
    # ------------------------------------------------------------------ #
    async def connect(self) -> bool:
        if self._trade_ctx and self._quote_ctx:
            self.connected = True
            logger.info("[longbridge] 已连接")
            return True
        logger.error("[longbridge] trade_ctx/quote_ctx 未设置")
        return False

    async def disconnect(self):
        self.connected = False

    # ------------------------------------------------------------------ #
    #  下单
    # ------------------------------------------------------------------ #
    async def submit_order(self, order: Order) -> Optional[str]:
        """提交订单到 LongBridge，返回 broker_order_id"""
        if not self._trade_ctx:
            logger.error("[longbridge] trade_ctx 未初始化")
            return None

        try:
            from longbridge.openapi import (
                OrderSide, OrderType, TimeInForceType, OutsideRTH
            )

            side = OrderSide.Buy if order.side == "buy" else OrderSide.Sell

            # 选择订单类型
            type_map = {
                "market": OrderType.MO,
                "limit": OrderType.LO,
                "stop": OrderType.MIT,
                "stop_limit": OrderType.LO,
            }
            order_type = type_map.get(order.order_type, OrderType.MO)

            params = {
                "symbol": order.symbol,
                "order_type": order_type,
                "side": side,
                "submitted_quantity": Decimal(str(order.quantity)),
                "time_in_force": TimeInForceType.Day,
                "outside_rth": OutsideRTH.AnyTime,
                "remark": order.remark or f"executor_{order.strategy_id}",
            }

            # 限价单需要价格
            if order.order_type in ("limit", "stop_limit") and order.limit_price:
                params["trigger_price"] = Decimal(str(order.limit_price))
                if order.order_type == "stop_limit":
                    params["order_type"] = OrderType.MIT

            resp = self._trade_ctx.submit_order(**params)
            broker_id = str(resp.order_id) if resp else None

            if broker_id:
                self._order_map[order.order_id] = broker_id
                logger.info(f"[longbridge] 订单提交 {broker_id}: {order.side} "
                           f"{order.symbol} x{order.quantity}")
            else:
                logger.error("[longbridge] 订单提交返回空 ID")

            return broker_id

        except Exception as e:
            logger.error(f"[longbridge] 订单提交异常: {e}")
            return None

    # ------------------------------------------------------------------ #
    #  取消
    # ------------------------------------------------------------------ #
    async def cancel_order(self, broker_order_id: str) -> bool:
        if not self._trade_ctx:
            return False
        try:
            # LongBridge 用 order_id 取消
            # 需要从 today_orders 中找到对应订单
            orders = self._trade_ctx.today_orders()
            for o in orders:
                if str(getattr(o, 'order_id', '')) == broker_order_id:
                    self._trade_ctx.cancel_order(broker_order_id)
                    logger.info(f"[longbridge] 取消订单 {broker_order_id}")
                    return True
            logger.warning(f"[longbridge] 未找到订单 {broker_order_id}")
            return False
        except Exception as e:
            logger.error(f"[longbridge] 取消失败: {e}")
            return False

    # ------------------------------------------------------------------ #
    #  状态查询
    # ------------------------------------------------------------------ #
    async def get_order_status(self, broker_order_id: str) -> Optional[dict]:
        if not self._trade_ctx:
            return None
        try:
            orders = self._trade_ctx.today_orders()
            for o in orders:
                o_id = str(getattr(o, 'order_id', ''))
                if o_id == broker_order_id:
                    return {
                        "id": o_id,
                        "status": str(getattr(o, 'status', '')),
                        "filled_qty": int(float(getattr(o, 'executed_quantity', 0) or 0)),
                        "filled_avg_price": float(getattr(o, 'executed_price', 0) or 0),
                    }
            return None
        except Exception as e:
            logger.error(f"[longbridge] 查询订单状态失败: {e}")
            return None

    # ------------------------------------------------------------------ #
    #  持仓
    # ------------------------------------------------------------------ #
    async def get_positions(self) -> list[dict]:
        if not self._trade_ctx:
            return []
        try:
            positions = []
            stock_positions = self._trade_ctx.stock_positions()
            if stock_positions and hasattr(stock_positions, 'channels'):
                for channel in stock_positions.channels:
                    if hasattr(channel, 'positions'):
                        for p in channel.positions:
                            qty = int(getattr(p, 'quantity', 0) or 0)
                            if qty > 0:
                                positions.append({
                                    "symbol": str(getattr(p, 'symbol', '')),
                                    "qty": qty,
                                    "avg_entry": float(getattr(p, 'cost_price', 0) or 0),
                                })
            return positions
        except Exception as e:
            logger.error(f"[longbridge] 获取持仓失败: {e}")
            return []

    # ------------------------------------------------------------------ #
    #  账户
    # ------------------------------------------------------------------ #
    async def get_account(self) -> Optional[dict]:
        if not self._trade_ctx:
            return None
        try:
            assets = self._trade_ctx.account_balance()
            total_cash = 0
            currency = 'USD'
            if assets:
                for asset in assets:
                    if hasattr(asset, 'total_cash') and asset.total_cash:
                        total_cash += float(asset.total_cash)
                    if hasattr(asset, 'currency') and asset.currency:
                        currency = str(asset.currency)
            # HKD 转 USD
            if currency == 'HKD':
                total_cash = total_cash / 7.8
            return {
                "cash": total_cash,
                "equity": total_cash,
                "currency": currency,
            }
        except Exception as e:
            logger.error(f"[longbridge] 获取账户失败: {e}")
            return None

    # ------------------------------------------------------------------ #
    #  报价辅助
    # ------------------------------------------------------------------ #
    def get_quote(self, symbol: str) -> Optional[dict]:
        """获取实时报价（同步）"""
        if not self._quote_ctx:
            return None
        try:
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                future = ex.submit(self._quote_ctx.quote, [symbol])
                quotes = future.result(timeout=8)
            if quotes and len(quotes) > 0:
                q = quotes[0]
                return {
                    "last": float(q.last_done) if q.last_done else 0,
                    "bid": float(getattr(q, 'bid', 0) or 0),
                    "ask": float(getattr(q, 'ask', 0) or 0),
                    "volume": int(getattr(q, 'volume', 0) or 0),
                }
            return None
        except Exception:
            return None

    def get_option_bid_ask(self, symbol: str) -> tuple[float, float, float, float]:
        """获取期权 bid/ask/mid/spread_pct"""
        quote = self.get_quote(symbol)
        if not quote:
            return 0, 0, 0, 0
        bid = quote.get("bid", 0)
        ask = quote.get("ask", 0)
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else quote.get("last", 0)
        spread_pct = (ask - bid) / mid * 100 if mid > 0 else 0
        return bid, ask, mid, spread_pct

    # ------------------------------------------------------------------ #
    #  内部映射
    # ------------------------------------------------------------------ #
    def get_internal_order_id(self, broker_order_id: str) -> Optional[str]:
        for internal, broker in self._order_map.items():
            if broker == broker_order_id:
                return internal
        return None

    def submit_order_sync(self, order: 'Order') -> Optional[str]:
        """同步版本的 submit_order（兼容现有同步代码）"""
        import asyncio
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # 在已有 event loop 中，用新线程执行
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    future = ex.submit(asyncio.run, self.submit_order(order))
                    return future.result(timeout=30)
            else:
                return loop.run_until_complete(self.submit_order(order))
        except Exception as e:
            logger.error(f"[longbridge] 同步下单失败: {e}")
            return None
