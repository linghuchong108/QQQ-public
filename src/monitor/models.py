# -*- coding: utf-8 -*-
"""监控数据模型"""
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from typing import Optional


class AlertLevel(Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertCategory(Enum):
    PNL = "pnl"
    GREEK = "greek"
    DATA = "data"
    SYSTEM = "system"
    RISK = "risk"
    EXECUTION = "execution"


@dataclass
class PnLSnapshot:
    """实时 P&L 快照"""
    timestamp: datetime = field(default_factory=datetime.now)
    strategy_id: str = "total"

    # 收益
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    total_pnl: float = 0.0
    commission_total: float = 0.0

    # 归一化
    pnl_pct: float = 0.0
    daily_pnl: float = 0.0
    daily_pnl_pct: float = 0.0

    # 风险
    max_drawdown: float = 0.0
    current_drawdown: float = 0.0
    high_water_mark: float = 0.0

    def __post_init__(self):
        self.total_pnl = self.realized_pnl + self.unrealized_pnl

    def to_dict(self) -> dict:
        d = asdict(self)
        d["timestamp"] = self.timestamp.isoformat()
        return d


@dataclass
class GreekExposure:
    """Greek 敞口聚合"""
    timestamp: datetime = field(default_factory=datetime.now)
    underlying: str = "QQQ"

    net_delta: float = 0.0
    net_gamma: float = 0.0
    net_theta: float = 0.0
    net_vega: float = 0.0

    delta_exposure_usd: float = 0.0
    gamma_exposure_usd: float = 0.0
    theta_decay_daily: float = 0.0

    gamma_flip_zone: bool = False
    vega_concentration: float = 0.0
    dte_weighted_avg: float = 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["timestamp"] = self.timestamp.isoformat()
        return d


@dataclass
class Alert:
    """告警对象"""
    alert_id: str = ""
    timestamp: datetime = field(default_factory=datetime.now)
    level: str = AlertLevel.INFO.value
    category: str = AlertCategory.SYSTEM.value
    title: str = ""
    message: str = ""
    metrics: dict = field(default_factory=dict)
    acknowledged: bool = False
    action_required: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["timestamp"] = self.timestamp.isoformat()
        return d


@dataclass
class DailyReport:
    """日终报告"""
    date: str = ""
    pnl: Optional[PnLSnapshot] = None
    greeks: Optional[GreekExposure] = None
    alert_count: int = 0
    alert_summary: dict = field(default_factory=dict)
    execution_stats: dict = field(default_factory=dict)
    system_health: dict = field(default_factory=dict)
    trades_count: int = 0
    win_rate: float = 0.0

    def to_dict(self) -> dict:
        return {
            "date": self.date,
            "pnl": self.pnl.to_dict() if self.pnl else None,
            "greeks": self.greeks.to_dict() if self.greeks else None,
            "alert_count": self.alert_count,
            "alert_summary": self.alert_summary,
            "execution_stats": self.execution_stats,
            "system_health": self.system_health,
            "trades_count": self.trades_count,
            "win_rate": self.win_rate,
        }
