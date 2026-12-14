# -*- coding: utf-8 -*-
"""订单和执行数据模型"""
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from typing import Optional


class OrderStatus(Enum):
    CREATED = "created"
    VALIDATED = "validated"
    SUBMITTED = "submitted"
    PARTIAL = "partial"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"
    EXPIRED = "expired"
    ERROR = "error"


class OrderType(Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"
    ICEBERG = "iceberg"
    TWAP = "twap"
    VWAP = "vwap"


class Side(Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass
class Fill:
    """单次成交记录"""
    fill_id: str = ""
    timestamp: Optional[datetime] = None
    quantity: int = 0
    price: float = 0.0
    commission: float = 0.0

    def __post_init__(self):
        if not self.fill_id:
            self.fill_id = f"F-{uuid.uuid4().hex[:8]}"


@dataclass
class Order:
    """订单对象"""
    order_id: str = ""
    strategy_id: str = ""
    symbol: str = ""
    side: str = "buy"           # buy / sell
    quantity: int = 0
    order_type: str = "market"  # market / limit / stop_limit / iceberg / twap
    limit_price: Optional[float] = None
    stop_price: Optional[float] = None
    time_in_force: str = "day"  # day / gtc / ioc / fok

    # 执行参数
    algo_params: dict = field(default_factory=dict)
    max_slippage_bps: int = 50

    # 状态追踪
    status: str = OrderStatus.CREATED.value
    filled_quantity: int = 0
    avg_fill_price: float = 0.0
    commission: float = 0.0
    submitted_at: Optional[datetime] = None
    filled_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None

    # 成本分析
    arrival_price: float = 0.0
    benchmark_vwap: float = 0.0
    slippage_bps: float = 0.0
    market_impact_bps: float = 0.0

    # 重试
    retry_count: int = 0
    max_retries: int = 3
    last_error: str = ""

    # 填充记录
    fills: list = field(default_factory=list)  # List[Fill]

    # 关联
    parent_order_id: Optional[str] = None
    broker_order_id: Optional[str] = None
    remark: str = ""

    def __post_init__(self):
        if not self.order_id:
            self.order_id = f"ORD-{uuid.uuid4().hex[:12]}"

    @property
    def is_active(self) -> bool:
        return self.status in [
            OrderStatus.CREATED.value,
            OrderStatus.VALIDATED.value,
            OrderStatus.SUBMITTED.value,
            OrderStatus.PARTIAL.value,
        ]

    @property
    def remaining_quantity(self) -> int:
        return self.quantity - self.filled_quantity

    @property
    def fill_ratio(self) -> float:
        return self.filled_quantity / self.quantity if self.quantity > 0 else 0.0

    @property
    def notional_value(self) -> float:
        return self.quantity * self.avg_fill_price * 100 if self.avg_fill_price > 0 else 0

    def to_dict(self) -> dict:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, datetime):
                d[k] = v.isoformat()
            elif isinstance(v, list):
                d[k] = [
                    {**item, "timestamp": item.get("timestamp", "").isoformat() if isinstance(item.get("timestamp"), datetime) else item.get("timestamp", "")}
                    if isinstance(item, dict) else (asdict(item) if hasattr(item, "__dataclass_fields__") else item)
                    for item in v
                ]
        return d


@dataclass
class SlippageReport:
    """滑点分析报告"""
    order_id: str = ""
    arrival_price: float = 0.0
    avg_fill_price: float = 0.0
    arrival_slippage_bps: float = 0.0
    vwap_slippage_bps: float = 0.0
    commission_per_contract: float = 0.0
    total_cost_bps: float = 0.0
    market_impact_bps: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExecutionResult:
    """执行结果"""
    success: bool = False
    order: Optional[Order] = None
    rejected: bool = False
    reject_reason: str = ""
    slippage: Optional[SlippageReport] = None

    def to_dict(self) -> dict:
        return {
            "success": self.success,
            "order": self.order.to_dict() if self.order else None,
            "rejected": self.rejected,
            "reject_reason": self.reject_reason,
            "slippage": self.slippage.to_dict() if self.slippage else None,
        }
