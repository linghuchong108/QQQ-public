# -*- coding: utf-8 -*-
"""绩效分析引擎"""
import logging
from datetime import datetime, date, timedelta
from typing import Optional
from collections import defaultdict

from .metrics import (
    PerformanceMetrics, FactorAttribution, ExecutionCosts,
    StrategyDecomposition, BacktestComparison,
)

logger = logging.getLogger("performance.analyzer")


class PerformanceAnalyzer:
    """
    绩效归因与分析引擎
    - 收益归因
    - 成本分析
    - 策略分解
    - 回测对比
    - 策略衰减检测
    """

    def __init__(self, initial_capital: float = 100000.0,
                 risk_free_rate: float = 0.05):
        self._initial_capital = initial_capital
        self._risk_free_rate = risk_free_rate
        self._trades: list[dict] = []
        self._daily_returns: list[tuple[str, float]] = []
        self._positions: dict = {}

    # ------------------------------------------------------------------ #
    #  数据输入
    # ------------------------------------------------------------------ #
    def load_trades(self, trades: list[dict]):
        """
        加载交易记录
        trades: [{"time", "symbol", "side", "qty", "price", "commission",
                  "strategy_id", "entry_price", "pnl", ...}]
        """
        self._trades = sorted(trades, key=lambda t: t.get("time", ""))

    def load_daily_returns(self, returns: list[tuple[str, float]]):
        """加载每日收益率 [(date_str, return_pct), ...]"""
        self._daily_returns = sorted(returns, key=lambda x: x[0])

    # ------------------------------------------------------------------ #
    #  核心指标计算
    # ------------------------------------------------------------------ #
    def compute_metrics(self) -> PerformanceMetrics:
        """计算核心绩效指标"""
        metrics = PerformanceMetrics()

        if not self._trades:
            return metrics

        # 交易统计
        pnls = [t.get("pnl", 0) for t in self._trades]
        metrics.total_trades = len(pnls)
        metrics.winning_trades = sum(1 for p in pnls if p > 0)
        metrics.losing_trades = sum(1 for p in pnls if p < 0)
        metrics.win_rate = metrics.winning_trades / metrics.total_trades if metrics.total_trades > 0 else 0

        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]

        metrics.avg_win = sum(wins) / len(wins) if wins else 0
        metrics.avg_loss = sum(losses) / len(losses) if losses else 0
        metrics.payroll_ratio = abs(metrics.avg_win / metrics.avg_loss) if metrics.avg_loss != 0 else 0

        total_wins = sum(wins)
        total_losses = abs(sum(losses))
        metrics.profit_factor = total_wins / total_losses if total_losses > 0 else float("inf")

        # 总收益
        total_pnl = sum(pnls)
        metrics.total_return = total_pnl / self._initial_capital * 100

        # 波动率和 Sharpe
        if self._daily_returns:
            daily_rets = [r[1] for r in self._daily_returns]
            n_days = len(daily_rets)

            if n_days > 1:
                import numpy as np
                rets = np.array(daily_rets)
                metrics.daily_volatility = float(np.std(rets))
                metrics.annualized_volatility = metrics.daily_volatility * (252 ** 0.5)

                daily_rf = self._risk_free_rate / 252
                excess = rets - daily_rf
                if metrics.daily_volatility > 0:
                    metrics.sharpe_ratio = float(np.mean(excess) / np.std(excess) * (252 ** 0.5))

                # Sortino
                downside = rets[rets < 0]
                if len(downside) > 0:
                    downside_std = float(np.std(downside))
                    if downside_std > 0:
                        metrics.sortino_ratio = float(np.mean(excess) / downside_std * (252 ** 0.5))

                # 年化收益
                cum_return = 1.0
                for r in daily_rets:
                    cum_return *= (1 + r)
                metrics.annualized_return = (cum_return ** (252 / n_days) - 1) * 100

                # 回撤
                cum_equity = [self._initial_capital]
                for r in daily_rets:
                    cum_equity.append(cum_equity[-1] * (1 + r))
                peak = cum_equity[0]
                max_dd = 0
                dd_start = 0
                max_dd_duration = 0
                for i, eq in enumerate(cum_equity):
                    if eq > peak:
                        peak = eq
                        dd_start = i
                    dd = (peak - eq) / peak
                    if dd > max_dd:
                        max_dd = dd
                        max_dd_duration = i - dd_start

                metrics.max_drawdown = max_dd * 100
                metrics.max_drawdown_duration = max_dd_duration
                metrics.current_drawdown = (peak - cum_equity[-1]) / peak * 100

                # Calmar
                if metrics.max_drawdown > 0:
                    metrics.calmar_ratio = metrics.annualized_return / metrics.max_drawdown

        return metrics

    # ------------------------------------------------------------------ #
    #  因子归因
    # ------------------------------------------------------------------ #
    def compute_factor_attribution(self, trades: list[dict] = None) -> FactorAttribution:
        """
        计算 Greek 因子归因
        trades 中需要包含 greek_pnl 分解
        """
        trades = trades or self._trades
        attr = FactorAttribution()

        total = 0
        for t in trades:
            greeks = t.get("greek_pnl", {})
            attr.delta_pnl += greeks.get("delta", 0)
            attr.gamma_pnl += greeks.get("gamma", 0)
            attr.theta_pnl += greeks.get("theta", 0)
            attr.vega_pnl += greeks.get("vega", 0)

        total = attr.delta_pnl + attr.gamma_pnl + attr.theta_pnl + attr.vega_pnl
        if total != 0:
            attr.delta_pct = attr.delta_pnl / total * 100
            attr.gamma_pct = attr.gamma_pnl / total * 100
            attr.theta_pct = attr.theta_pnl / total * 100
            attr.vega_pct = attr.vega_pnl / total * 100

        attr.residual_pnl = sum(t.get("pnl", 0) for t in trades) - total
        return attr

    # ------------------------------------------------------------------ #
    #  执行成本分析
    # ------------------------------------------------------------------ #
    def compute_execution_costs(self, trades: list[dict] = None) -> ExecutionCosts:
        """计算执行成本"""
        trades = trades or self._trades
        costs = ExecutionCosts()

        commissions = [t.get("commission", 0) for t in trades]
        slippages = [t.get("slippage_bps", 0) for t in trades if t.get("slippage_bps")]

        costs.total_commission = sum(commissions)
        costs.commission_per_trade = costs.total_commission / len(trades) if trades else 0
        costs.avg_slippage_bps = sum(slippages) / len(slippages) if slippages else 0

        # 估算总滑点金额
        for t in trades:
            if t.get("slippage_bps") and t.get("price") and t.get("qty"):
                slippage_amount = t["price"] * t["qty"] * 100 * t["slippage_bps"] / 10000
                costs.total_slippage += slippage_amount

        costs.estimated_impact = costs.total_slippage * 0.3  # 粗估
        return costs

    # ------------------------------------------------------------------ #
    #  策略分解
    # ------------------------------------------------------------------ #
    def decompose_by_strategy(self, trades: list[dict] = None) -> list[StrategyDecomposition]:
        """按策略分解绩效"""
        trades = trades or self._trades
        strategy_trades = defaultdict(list)

        for t in trades:
            sid = t.get("strategy_id", "unknown")
            strategy_trades[sid].append(t)

        results = []
        for sid, strades in strategy_trades.items():
            pnls = [t.get("pnl", 0) for t in strades]
            total_pnl = sum(pnls)
            wins = sum(1 for p in pnls if p > 0)
            total = len(pnls)

            decomp = StrategyDecomposition(
                strategy_id=sid,
                pnl=total_pnl,
                return_pct=total_pnl / self._initial_capital * 100,
                trades=total,
                win_rate=wins / total if total > 0 else 0,
                avg_pnl=total_pnl / total if total > 0 else 0,
            )

            # 简化 Sharpe
            if total > 1:
                import numpy as np
                arr = np.array(pnls)
                std = float(np.std(arr))
                if std > 0:
                    decomp.sharpe = float(np.mean(arr) / std)

            results.append(decomp)

        return sorted(results, key=lambda d: d.pnl, reverse=True)

    def decompose_by_timeframe(self, trades: list[dict] = None) -> dict:
        """按时段分解"""
        trades = trades or self._trades
        periods = defaultdict(list)

        for t in trades:
            time_str = t.get("time", "")
            if not time_str:
                continue
            try:
                dt = datetime.fromisoformat(time_str) if "T" in time_str else datetime.strptime(time_str, "%H:%M:%S")
                hour = dt.hour
                if 9 <= hour < 10:
                    periods["开盘30min"].append(t.get("pnl", 0))
                elif 12 <= hour < 13:
                    periods["午盘"].append(t.get("pnl", 0))
                elif 15 <= hour < 16:
                    periods["尾盘30min"].append(t.get("pnl", 0))
                else:
                    periods["其他时段"].append(t.get("pnl", 0))
            except Exception:
                periods["未知"].append(t.get("pnl", 0))

        return {
            k: {"pnl": sum(v), "trades": len(v), "avg_pnl": sum(v) / len(v) if v else 0}
            for k, v in periods.items()
        }

    def decompose_by_dte(self, trades: list[dict] = None) -> dict:
        """按 DTE 分解"""
        trades = trades or self._trades
        dte_groups = defaultdict(list)

        for t in trades:
            dte = t.get("dte", t.get("is_1dte", None))
            if dte is None:
                dte_groups["unknown"].append(t.get("pnl", 0))
            elif dte == 0 or dte is True:
                dte_groups["0DTE"].append(t.get("pnl", 0))
            elif dte <= 7:
                dte_groups["1-7DTE"].append(t.get("pnl", 0))
            else:
                dte_groups["7+DTE"].append(t.get("pnl", 0))

        return {
            k: {"pnl": sum(v), "trades": len(v), "win_rate": sum(1 for p in v if p > 0) / len(v) if v else 0}
            for k, v in dte_groups.items()
        }

    # ------------------------------------------------------------------ #
    #  回测对比
    # ------------------------------------------------------------------ #
    def compare_with_backtest(self, live_metrics: PerformanceMetrics,
                                backtest_metrics: PerformanceMetrics) -> list[BacktestComparison]:
        """回测 vs 实盘对比"""
        comparisons = []
        fields = [
            ("总收益率", "total_return", "%"),
            ("Sharpe", "sharpe_ratio", ""),
            ("胜率", "win_rate", "%"),
            ("盈亏比", "payoff_ratio", ""),
            ("最大回撤", "max_drawdown", "%"),
        ]

        for name, field, unit in fields:
            bt_val = getattr(backtest_metrics, field, 0)
            live_val = getattr(live_metrics, field, 0)
            dev = live_val - bt_val

            diagnosis = ""
            if abs(dev) > 0.1 * abs(bt_val) if bt_val else 0:
                if field == "total_return" and dev < 0:
                    diagnosis = "滑点和执行成本侵蚀收益"
                elif field == "win_rate" and dev < 0:
                    diagnosis = "信号延迟或滑点导致部分盈利交易变亏损"
                elif field == "max_drawdown" and dev > 0:
                    diagnosis = "实盘遭遇极端滑点或流动性问题"

            comparisons.append(BacktestComparison(
                metric_name=name,
                backtest_value=bt_val,
                live_value=live_val,
                deviation=dev,
                deviation_pct=dev / bt_val * 100 if bt_val else 0,
                diagnosis=diagnosis,
            ))

        return comparisons

    # ------------------------------------------------------------------ #
    #  策略衰减检测
    # ------------------------------------------------------------------ #
    def detect_alpha_decay(self, lookback_days: int = 60,
                            threshold: float = -0.001) -> Optional[dict]:
        """
        检测策略 alpha 衰减
        基于滚动胜率和盈亏比的趋势
        """
        if len(self._trades) < lookback_days:
            return None

        import numpy as np
        recent = self._trades[-lookback_days:]

        # 按日期分组
        daily_pnl = defaultdict(list)
        for t in recent:
            d = t.get("time", "")[:10]
            daily_pnl[d].append(t.get("pnl", 0))

        # 滚动胜率
        dates = sorted(daily_pnl.keys())
        win_rates = []
        for d in dates:
            pnls = daily_pnl[d]
            wr = sum(1 for p in pnls if p > 0) / len(pnls) if pnls else 0
            win_rates.append(wr)

        if len(win_rates) < 20:
            return None

        # 线性回归检测趋势
        from scipy import stats
        x = np.arange(len(win_rates))
        slope, intercept, r_value, p_value, std_err = stats.linregress(x, win_rates)

        if slope < threshold:
            return {
                "detected": True,
                "slope": float(slope),
                "r_squared": float(r_value ** 2),
                "message": f"Alpha 衰减检测：胜率趋势斜率 = {slope:.4f} (R²={r_value**2:.3f})",
                "recommendation": "建议审查策略逻辑，考虑参数更新或策略轮换",
            }

        return {"detected": False, "slope": float(slope)}

    # ------------------------------------------------------------------ #
    #  基准对比
    # ------------------------------------------------------------------ #
    def compare_with_benchmark(self, benchmark_returns: list[tuple[str, float]]) -> dict:
        """与基准对比"""
        if not self._daily_returns or not benchmark_returns:
            return {}

        import numpy as np

        # 对齐日期
        live_dict = dict(self._daily_returns)
        bench_dict = dict(benchmark_returns)
        common_dates = sorted(set(live_dict.keys()) & set(bench_dict.keys()))

        if len(common_dates) < 10:
            return {}

        live_rets = np.array([live_dict[d] for d in common_dates])
        bench_rets = np.array([bench_dict[d] for d in common_dates])

        excess = live_rets - bench_rets
        tracking_error = float(np.std(excess) * (252 ** 0.5))
        info_ratio = float(np.mean(excess) / np.std(excess) * (252 ** 0.5)) if np.std(excess) > 0 else 0

        # Beta
        cov = np.cov(live_rets, bench_rets)
        beta = float(cov[0, 1] / cov[1, 1]) if cov[1, 1] > 0 else 0
        alpha = float((np.mean(live_rets) - beta * np.mean(bench_rets)) * 252)

        return {
            "alpha": alpha,
            "beta": beta,
            "information_ratio": info_ratio,
            "tracking_error": tracking_error,
            "correlation": float(np.corrcoef(live_rets, bench_rets)[0, 1]),
            "excess_return_annual": float(np.mean(excess) * 252),
        }
