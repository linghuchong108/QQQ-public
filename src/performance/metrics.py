# -*- coding: utf-8 -*-
"""绩效指标数据模型"""
from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class PerformanceMetrics:
    """收益指标"""
    # 绝对收益
    total_return: float = 0.0
    annualized_return: float = 0.0

    # 风险调整收益
    sharpe_ratio: float = 0.0
    sortino_ratio: float = 0.0
    calmar_ratio: float = 0.0
    information_ratio: float = 0.0

    # 回撤
    max_drawdown: float = 0.0
    max_drawdown_duration: int = 0  # 天
    current_drawdown: float = 0.0

    # 交易统计
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    avg_win: float = 0.0
    avg_loss: float = 0.0
    payoff_ratio: float = 0.0  # 盈亏比

    # 波动率
    daily_volatility: float = 0.0
    annualized_volatility: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FactorAttribution:
    """因子归因"""
    delta_pnl: float = 0.0
    gamma_pnl: float = 0.0
    theta_pnl: float = 0.0
    vega_pnl: float = 0.0
    residual_pnl: float = 0.0

    delta_pct: float = 0.0
    gamma_pct: float = 0.0
    theta_pct: float = 0.0
    vega_pct: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExecutionCosts:
    """执行成本"""
    total_commission: float = 0.0
    commission_per_trade: float = 0.0
    total_slippage: float = 0.0
    avg_slippage_bps: float = 0.0
    estimated_impact: float = 0.0
    opportunity_cost: float = 0.0
    timing_cost: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StrategyDecomposition:
    """策略分解"""
    strategy_id: str = ""
    pnl: float = 0.0
    return_pct: float = 0.0
    trades: int = 0
    win_rate: float = 0.0
    avg_pnl: float = 0.0
    sharpe: float = 0.0
    max_drawdown: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BacktestComparison:
    """回测 vs 实盘对比"""
    metric_name: str = ""
    backtest_value: float = 0.0
    live_value: float = 0.0
    deviation: float = 0.0
    deviation_pct: float = 0.0
    diagnosis: str = ""

    def to_dict(self) -> dict:
        return asdict(self)
