# -*- coding: utf-8 -*-
"""交易执行器 — Alpaca / IB TWS 双通道"""
import os
import logging
import asyncio
from datetime import datetime
from typing import Optional
from pathlib import Path

from .models import Order, OrderStatus, OrderType, Side, ExecutionResult, SlippageReport
from .order_manager import OrderManager

logger = logging.getLogger("execution.executor")


# ====================================================================== #
#  执行通道适配器基类
# ====================================================================== #
class BrokerBase:
    """券商适配器基类"""

    def __init__(self, name: str):
        self.name = name
        self.connected = False

    async def connect(self) -> bool:
        raise NotImplementedError

    async def disconnect(self):
        raise NotImplementedError

    async def submit_order(self, order: Order) -> Optional[str]:
        """提交订单，返回 broker_order_id"""
        raise NotImplementedError

    async def cancel_order(self, broker_order_id: str) -> bool:
        raise NotImplementedError

    async def get_order_status(self, broker_order_id: str) -> Optional[dict]:
        raise NotImplementedError

    async def get_positions(self) -> list[dict]:
        raise NotImplementedError

    async def get_account(self) -> Optional[dict]:
        raise NotImplementedError


# ====================================================================== #
#  Alpaca 适配器
# ====================================================================== #
class AlpacaBroker(BrokerBase):
    """Alpaca Paper/Live Trading"""

    def __init__(self, api_key: str = None, secret_key: str = None,
                 base_url: str = None, **kwargs):
        super().__init__(name="alpaca")
        self.api_key = api_key or os.getenv("ALPACA_API_KEY", "")
        self.secret_key = secret_key or os.getenv("ALPACA_SECRET_KEY", "")
        self.base_url = base_url or "https://paper-api.alpaca.markets"
        self._client = None

    async def connect(self) -> bool:
        try:
            from alpaca_trade_api import REST
            self._client = REST(self.api_key, self.secret_key, self.base_url)
            account = self._client.get_account()
            logger.info(f"[alpaca] 连接成功, 账户状态: {account.status}")
            self.connected = True
            return True
        except Exception as e:
            logger.error(f"[alpaca] 连接失败: {e}")
            self.connected = False
            return False

    async def disconnect(self):
        self._client = None
        self.connected = False

    async def submit_order(self, order: Order) -> Optional[str]:
        if not self._client:
            logger.error("[alpaca] 未连接")
            return None

        try:
            side_map = {"buy": "buy", "sell": "sell"}
            type_map = {
                "market": "market",
                "limit": "limit",
                "stop": "stop",
                "stop_limit": "stop_limit",
            }

            params = {
                "symbol": order.symbol,
                "qty": order.quantity,
                "side": side_map.get(order.side, "buy"),
                "type": type_map.get(order.order_type, "market"),
                "time_in_force": order.time_in_force or "day",
            }

            if order.order_type == "limit" and order.limit_price:
                params["limit_price"] = str(order.limit_price)
            if order.order_type in ("stop", "stop_limit") and order.stop_price:
                params["stop_price"] = str(order.stop_price)

            result = self._client.submit_order(**params)
            broker_id = result.id
            logger.info(f"[alpaca] 订单提交 {broker_id}: {order.side} {order.symbol} "
                       f"x{order.quantity}")
            return broker_id

        except Exception as e:
            logger.error(f"[alpaca] 提交失败: {e}")
            return None

    async def cancel_order(self, broker_order_id: str) -> bool:
        try:
            self._client.cancel_order(broker_order_id)
            return True
        except Exception as e:
            logger.error(f"[alpaca] 取消失败: {e}")
            return False

    async def get_order_status(self, broker_order_id: str) -> Optional[dict]:
        try:
            o = self._client.get_order(broker_order_id)
            return {
                "id": o.id,
                "status": o.status,
                "filled_qty": int(o.filled_qty or 0),
                "filled_avg_price": float(o.filled_avg_price or 0),
            }
        except Exception:
            return None

    async def get_positions(self) -> list[dict]:
        try:
            positions = self._client.list_positions()
            return [
                {
                    "symbol": p.symbol,
                    "qty": int(p.qty),
                    "avg_entry": float(p.avg_entry_price),
                    "market_value": float(p.market_value),
                    "unrealized_pl": float(p.unrealized_pl),
                }
                for p in positions
            ]
        except Exception:
            return []

    async def get_account(self) -> Optional[dict]:
        try:
            a = self._client.get_account()
            return {
                "equity": float(a.equity),
                "cash": float(a.cash),
                "buying_power": float(a.buying_power),
                "portfolio_value": float(a.portfolio_value),
            }
        except Exception:
            return None


# ====================================================================== #
#  IB TWS 适配器
# ====================================================================== #
class IBBroker(BrokerBase):
    """Interactive Brokers TWS"""

    def __init__(self, host: str = "127.0.0.1", port: int = 7497,
                 client_id: int = 1, account: str = None, **kwargs):
        super().__init__(name="ib")
        self.host = host
        self.port = port
        self.client_id = client_id
        self.account = account or os.getenv("IB_ACCOUNT", "")
        self._ib = None

    async def connect(self) -> bool:
        try:
            from ib_insync import IB
            self._ib = IB()
            await self._ib.connectAsync(self.host, self.port, clientId=self.client_id)
            logger.info(f"[ib] 连接成功 {self.host}:{self.port}")
            self.connected = True
            return True
        except Exception as e:
            logger.error(f"[ib] 连接失败: {e}")
            self.connected = False
            return False

    async def disconnect(self):
        if self._ib:
            self._ib.disconnect()
        self.connected = False

    async def submit_order(self, order: Order) -> Optional[str]:
        if not self._ib:
            return None

        try:
            from ib_insync import Stock, Option, MarketOrder, LimitOrder, StopOrder

            # 构建合约
            contract = self._build_contract(order)

            # 构建订单
            action = "BUY" if order.side == "buy" else "SELL"
            if order.order_type == "market":
                ib_order = MarketOrder(action, order.quantity)
            elif order.order_type == "limit":
                ib_order = LimitOrder(action, order.quantity, order.limit_price)
            elif order.order_type == "stop":
                ib_order = StopOrder(action, order.quantity, order.stop_price)
            else:
                ib_order = MarketOrder(action, order.quantity)

            ib_order.tif = order.time_in_force.upper() if order.time_in_force else "DAY"

            trade = self._ib.placeOrder(contract, ib_order)
            broker_id = str(trade.order.orderId)
            logger.info(f"[ib] 订单提交 #{broker_id}: {action} {order.symbol} "
                       f"x{order.quantity}")
            return broker_id

        except Exception as e:
            logger.error(f"[ib] 提交失败: {e}")
            return None

    def _build_contract(self, order: Order):
        """根据 symbol 构建 IB 合约"""
        from ib_insync import Stock, Option

        symbol = order.symbol
        # 简单解析：如果包含日期和行权价信息，认为是期权
        if len(symbol) > 6 and any(c.isdigit() for c in symbol[3:]):
            # 尝试解析为期权: QQQ 240119 C 480
            try:
                parts = symbol.split(" ")
                if len(parts) >= 4:
                    return Option(parts[0], parts[1], parts[3], parts[2], "100", exchange="SMART")
            except Exception:
                pass

        # 默认为股票
        return Stock(symbol, "SMART", "USD")

    async def cancel_order(self, broker_order_id: str) -> bool:
        try:
            # IB 需要通过 orderId 找到 trade 对象
            for trade in self._ib.openTrades():
                if str(trade.order.orderId) == broker_order_id:
                    self._ib.cancelOrder(trade.order)
                    return True
            return False
        except Exception as e:
            logger.error(f"[ib] 取消失败: {e}")
            return False

    async def get_order_status(self, broker_order_id: str) -> Optional[dict]:
        for trade in self._ib.openTrades():
            if str(trade.order.orderId) == broker_order_id:
                return {
                    "id": str(trade.order.orderId),
                    "status": trade.orderStatus.status,
                    "filled_qty": int(trade.orderStatus.filled or 0),
                    "filled_avg_price": float(trade.orderStatus.avgFillPrice or 0),
                }
        return None

    async def get_positions(self) -> list[dict]:
        try:
            positions = self._ib.positions()
            return [
                {
                    "symbol": p.contract.symbol,
                    "qty": int(p.position),
                    "avg_entry": float(p.avgCost),
                    "market_value": float(p.position) * float(p.avgCost),
                }
                for p in positions
            ]
        except Exception:
            return []

    async def get_account(self) -> Optional[dict]:
        try:
            account_values = self._ib.accountValues()
            result = {}
            for av in account_values:
                if av.tag in ("TotalCashValue", "NetLiquidation", "BuyingPower"):
                    result[av.tag] = float(av.value)
            return {
                "equity": result.get("NetLiquidation", 0),
                "cash": result.get("TotalCashValue", 0),
                "buying_power": result.get("BuyingPower", 0),
            }
        except Exception:
            return None


# ====================================================================== #
#  交易执行器主类
# ====================================================================== #
class TradeExecutor:
    """
    统一交易执行器
    - 下单前校验
    - 智能路由
    - 滑点监控
    - 成交追踪
    """

    def __init__(self, config: dict = None):
        self._config = config or {}
        self._order_mgr = OrderManager(
            order_timeout_seconds=self._config.get("order_timeout_seconds", 300)
        )
        self._brokers: dict[str, BrokerBase] = {}
        self._active_broker: Optional[BrokerBase] = None
        self._trade_log: list[dict] = []

        self._init_brokers()

    def _init_brokers(self):
        channels = self._config.get("channels", {})
        defaults = self._config.get("defaults", {})

        # Alpaca
        alpaca_cfg = channels.get("alpaca", {})
        if alpaca_cfg.get("api_key") or os.getenv("ALPACA_API_KEY"):
            self._brokers["alpaca"] = AlpacaBroker(
                api_key=alpaca_cfg.get("api_key"),
                secret_key=alpaca_cfg.get("secret_key"),
                base_url=alpaca_cfg.get("base_url", "https://paper-api.alpaca.markets"),
            )

        # IB
        ib_cfg = channels.get("ib", {})
        if ib_cfg.get("host") or True:  # IB 总是尝试初始化
            self._brokers["ib"] = IBBroker(
                host=ib_cfg.get("host", "127.0.0.1"),
                port=ib_cfg.get("port", 7497),
                client_id=ib_cfg.get("client_id", 1),
                account=ib_cfg.get("account", ""),
            )

    # ------------------------------------------------------------------ #
    #  连接管理
    # ------------------------------------------------------------------ #
    async def connect(self, channel: str = None) -> bool:
        """连接到指定通道"""
        if channel:
            broker = self._brokers.get(channel)
            if broker:
                ok = await broker.connect()
                if ok:
                    self._active_broker = broker
                return ok
            return False

        # 自动选择可用通道
        for name, broker in self._brokers.items():
            if await broker.connect():
                self._active_broker = broker
                return True
        return False

    async def disconnect(self):
        for broker in self._brokers.values():
            await broker.disconnect()
        self._active_broker = None

    @property
    def is_connected(self) -> bool:
        return self._active_broker is not None and self._active_broker.connected

    # ------------------------------------------------------------------ #
    #  执行订单
    # ------------------------------------------------------------------ #
    async def execute(self, order: Order, channel: str = None) -> ExecutionResult:
        """
        完整执行流程：校验 → 记录arrival price → 提交 → 追踪 → 滑点分析
        """
        # 1. 下单前校验
        check = self._pre_trade_check(order)
        if not check[0]:
            order.status = OrderStatus.REJECTED.value
            return ExecutionResult(rejected=True, reject_reason=check[1], order=order)

        # 2. 注册到订单管理器
        self._order_mgr.register(order)

        # 3. 记录 arrival price
        order.arrival_price = await self._get_current_price(order.symbol)
        order.status = OrderStatus.SUBMITTED.value
        order.submitted_at = datetime.now()

        # 4. 选择通道
        broker = self._brokers.get(channel) if channel else self._active_broker
        if not broker or not broker.connected:
            order.status = OrderStatus.ERROR.value
            return ExecutionResult(order=order, reject_reason="无可用执行通道")

        # 5. 提交订单
        broker_id = await broker.submit_order(order)
        if not broker_id:
            order.status = OrderStatus.REJECTED.value
            self._order_mgr.transition(order.order_id, OrderStatus.REJECTED.value, "提交失败")
            return ExecutionResult(rejected=True, reject_reason="订单提交失败", order=order)

        order.broker_order_id = broker_id

        # 6. 轮询成交状态
        filled = await self._poll_fill(order, broker)

        # 7. 滑点分析
        slippage = self._compute_slippage(order)
        order.slippage_bps = slippage.arrival_slippage_bps

        # 8. 记录交易日志
        self._trade_log.append(order.to_dict())

        return ExecutionResult(
            success=filled,
            order=order,
            slippage=slippage,
        )

    # ------------------------------------------------------------------ #
    #  批量执行
    # ------------------------------------------------------------------ #
    async def execute_batch(self, orders: list[Order]) -> list[ExecutionResult]:
        """批量执行订单"""
        results = await asyncio.gather(
            *[self.execute(order) for order in orders],
            return_exceptions=True,
        )
        return [r if isinstance(r, ExecutionResult) else ExecutionResult(reject_reason=str(r))
                for r in results]

    # ------------------------------------------------------------------ #
    #  前置校验
    # ------------------------------------------------------------------ #
    def _pre_trade_check(self, order: Order) -> tuple[bool, str]:
        """下单前检查"""
        if not order.symbol:
            return False, "symbol 为空"
        if order.quantity <= 0:
            return False, f"数量无效: {order.quantity}"
        if order.order_type == "limit" and not order.limit_price:
            return False, "限价单缺少 limit_price"
        if order.order_type in ("stop", "stop_limit") and not order.stop_price:
            return False, "止损单缺少 stop_price"

        # 检查最大滑点
        if order.max_slippage_bps <= 0 or order.max_slippage_bps > 500:
            return False, f"最大滑点设置异常: {order.max_slippage_bps}bps"

        return True, ""

    # ------------------------------------------------------------------ #
    #  成交轮询
    # ------------------------------------------------------------------ #
    async def _poll_fill(self, order: Order, broker: BrokerBase,
                          timeout: float = 30.0) -> bool:
        """轮询订单成交状态"""
        import asyncio
        interval = 1.0
        elapsed = 0.0

        while elapsed < timeout:
            status = await broker.get_order_status(order.broker_order_id)
            if status:
                broker_status = status.get("status", "")
                filled_qty = status.get("filled_qty", 0)
                filled_price = status.get("filled_avg_price", 0)

                if filled_qty > order.filled_quantity:
                    new_fill_qty = filled_qty - order.filled_quantity
                    self._order_mgr.on_fill(order.order_id, new_fill_qty, filled_price)

                if broker_status in ("filled", "Filled"):
                    return True
                elif broker_status in ("cancelled", "Cancelled", "rejected", "Rejected"):
                    self._order_mgr.transition(order.order_id,
                                              OrderStatus.CANCELLED.value,
                                              f"券商状态: {broker_status}")
                    return False

            await asyncio.sleep(interval)
            elapsed += interval

        # 超时
        self._order_mgr.transition(order.order_id, OrderStatus.EXPIRED.value, "轮询超时")
        return False

    # ------------------------------------------------------------------ #
    #  滑点计算
    # ------------------------------------------------------------------ #
    def _compute_slippage(self, order: Order) -> SlippageReport:
        """计算滑点报告"""
        report = SlippageReport(order_id=order.order_id)

        if order.arrival_price > 0 and order.avg_fill_price > 0:
            report.arrival_price = order.arrival_price
            report.avg_fill_price = order.avg_fill_price

            # 买入时，成交价高于 arrival = 正滑点（不利）
            if order.side == "buy":
                report.arrival_slippage_bps = (
                    (order.avg_fill_price - order.arrival_price) / order.arrival_price * 10000
                )
            else:
                report.arrival_slippage_bps = (
                    (order.arrival_price - order.avg_fill_price) / order.arrival_price * 10000
                )

        if order.benchmark_vwap > 0 and order.avg_fill_price > 0:
            report.vwap_slippage_bps = (
                abs(order.avg_fill_price - order.benchmark_vwap) / order.benchmark_vwap * 10000
            )

        if order.filled_quantity > 0:
            report.commission_per_contract = order.commission / order.filled_quantity

        return report

    # ------------------------------------------------------------------ #
    #  辅助
    # ------------------------------------------------------------------ #
    async def _get_current_price(self, symbol: str) -> float:
        """获取当前市场价格"""
        # 从 broker 获取或回退
        return 0.0

    def select_algo(self, order: Order, spread_bps: float = 0) -> str:
        """智能选择执行算法"""
        if order.quantity <= 10:
            return "market"
        elif order.quantity <= 50:
            return "limit"
        elif spread_bps > 20:
            return "twap"
        else:
            return "iceberg"

    # ------------------------------------------------------------------ #
    #  查询接口
    # ------------------------------------------------------------------ #
    def get_active_orders(self) -> list[Order]:
        return self._order_mgr.get_active_orders()

    def get_order_stats(self) -> dict:
        return self._order_mgr.get_stats()

    def get_trade_log(self, limit: int = 100) -> list[dict]:
        return self._trade_log[-limit:]
