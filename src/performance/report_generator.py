# -*- coding: utf-8 -*-
"""复盘报告生成器"""
import logging
from datetime import datetime, date
from typing import Optional

from .metrics import (
    PerformanceMetrics, FactorAttribution, ExecutionCosts,
    StrategyDecomposition, BacktestComparison,
)
from .analyzer import PerformanceAnalyzer

logger = logging.getLogger("performance.report")


class ReportGenerator:
    """
    复盘报告生成器
    - 周度 / 月度 / 季度报告
    - Markdown 格式输出
    - 飞书卡片适配
    """

    def __init__(self, analyzer: PerformanceAnalyzer):
        self._analyzer = analyzer

    # ------------------------------------------------------------------ #
    #  周度报告
    # ------------------------------------------------------------------ #
    def generate_weekly(self, week_label: str = None) -> str:
        """生成周度复盘报告"""
        metrics = self._analyzer.compute_metrics()
        strategies = self._analyzer.decompose_by_strategy()
        costs = self._analyzer.compute_execution_costs()
        time_decomp = self._analyzer.decompose_by_timeframe()
        dte_decomp = self._analyzer.decompose_by_dte()

        if not week_label:
            week_label = date.today().strftime("%Y-W%W")

        md = f"""# 📊 周度绩效复盘 - {week_label}

## 本周概览
| 指标 | 数值 |
|------|------|
| 总 P&L | ${metrics.total_return * self._analyzer._initial_capital / 100:,.2f} |
| 收益率 | {metrics.total_return:.2f}% |
| 胜率 | {metrics.win_rate:.1%} |
| 盈亏比 | {metrics.payoff_ratio:.2f} |
| Sharpe | {metrics.sharpe_ratio:.2f} |
| 最大回撤 | {metrics.max_drawdown:.2f}% |
| 交易笔数 | {metrics.total_trades} |

## 策略分解
| 策略 | P&L | 胜率 | 交易数 | Sharpe |
|------|-----|------|--------|--------|
"""
        for s in strategies:
            md += f"| {s.strategy_id} | ${s.pnl:,.0f} | {s.win_rate:.0%} | {s.trades} | {s.sharpe:.2f} |\n"

        md += f"""
## 因子归因
- Delta 收益: 归因数据需从交易日志补充

## 执行成本
| 指标 | 数值 |
|------|------|
| 总佣金 | ${costs.total_commission:,.2f} |
| 平均滑点 | {costs.avg_slippage_bps:.1f} bps |
| 总滑点成本 | ${costs.total_slippage:,.2f} |

## 时段分析
| 时段 | P&L | 交易数 | 平均 P&L |
|------|-----|--------|----------|
"""
        for period, data in time_decomp.items():
            md += f"| {period} | ${data['pnl']:,.0f} | {data['trades']} | ${data['avg_pnl']:,.0f} |\n"

        md += """
## DTE 分析
| DTE | P&L | 交易数 | 胜率 |
|-----|-----|--------|------|
"""
        for dte, data in dte_decomp.items():
            md += f"| {dte} | ${data['pnl']:,.0f} | {data['trades']} | {data['win_rate']:.0%} |\n"

        md += """
## 关键发现
- 需根据实际数据补充

## 下周计划
- 审查表现最差策略
- 优化执行成本
- 检查策略衰减指标
"""
        return md

    # ------------------------------------------------------------------ #
    #  月度报告
    # ------------------------------------------------------------------ #
    def generate_monthly(self, month_label: str = None) -> str:
        """生成月度复盘报告"""
        metrics = self._analyzer.compute_metrics()
        strategies = self._analyzer.decompose_by_strategy()
        decay = self._analyzer.detect_alpha_decay()

        if not month_label:
            month_label = date.today().strftime("%Y-%m")

        md = f"""# 📊 月度绩效复盘 - {month_label}

## 月度概览
| 指标 | 数值 |
|------|------|
| 总收益率 | {metrics.total_return:.2f}% |
| 年化收益率 | {metrics.annualized_return:.2f}% |
| Sharpe | {metrics.sharpe_ratio:.2f} |
| Sortino | {metrics.sortino_ratio:.2f} |
| Calmar | {metrics.calmar_ratio:.2f} |
| 最大回撤 | {metrics.max_drawdown:.2f}% |
| 回撤持续 | {metrics.max_drawdown_duration} 天 |
| 胜率 | {metrics.win_rate:.1%} |
| 盈亏比 | {metrics.payoff_ratio:.2f} |
| 年化波动率 | {metrics.annualized_volatility:.2f}% |

## 策略绩效排名
| 排名 | 策略 | P&L | 收益率 | 胜率 | 交易数 |
|------|------|-----|--------|------|--------|
"""
        for i, s in enumerate(strategies, 1):
            md += f"| {i} | {s.strategy_id} | ${s.pnl:,.0f} | {s.return_pct:.2f}% | {s.win_rate:.0%} | {s.trades} |\n"

        # Alpha 衰减
        md += "\n## Alpha 健康检查\n"
        if decay and decay.get("detected"):
            md += f"⚠️ **检测到 Alpha 衰减**\n"
            md += f"- 趋势斜率: {decay['slope']:.4f}\n"
            md += f"- R²: {decay['r_squared']:.3f}\n"
            md += f"- 建议: {decay['recommendation']}\n"
        else:
            md += "✅ Alpha 信号健康，未检测到显著衰减\n"

        md += """
## 优化建议
1. 审查低胜率策略的入场条件
2. 优化执行算法降低滑点
3. 关注 Theta 衰减对持仓的影响
"""
        return md

    # ------------------------------------------------------------------ #
    #  回测对比报告
    # ------------------------------------------------------------------ #
    def generate_backtest_comparison(self, backtest_metrics: PerformanceMetrics) -> str:
        """生成回测 vs 实盘对比报告"""
        live_metrics = self._analyzer.compute_metrics()
        comparisons = self._analyzer.compare_with_backtest(live_metrics, backtest_metrics)

        md = """# 📊 回测 vs 实盘对比报告

## 关键指标对比
| 指标 | 回测 | 实盘 | 偏差 | 诊断 |
|------|------|------|------|------|
"""
        for c in comparisons:
            dev_str = f"{c.deviation:+.2f}" if isinstance(c.deviation, float) else str(c.deviation)
            md += f"| {c.metric_name} | {c.backtest_value:.2f} | {c.live_value:.2f} | {dev_str} | {c.diagnosis} |\n"

        md += """
## 偏差分析
- 滑点影响: 实盘存在市场冲击，回测假设无摩擦
- 信号延迟: 信号生成到实际下单存在时间差
- 未成交订单: 限价单未触发的机会成本
- 数据差异: 回测数据源可能与实盘不同

## 优化方向
1. 优化执行算法（TWAP/VWAP）降低滑点
2. 缩短信号到下单的延迟
3. 调整限价单策略平衡成交率和成本
4. 在回测中加入更真实的摩擦模型

⚠️ **警告**: 不要根据实盘偏差调整回测参数，这会导致过拟合
"""
        return md

    # ------------------------------------------------------------------ #
    #  飞书卡片格式
    # ------------------------------------------------------------------ #
    def to_feishu_card(self, period: str = "weekly") -> dict:
        """生成飞书卡片格式"""
        metrics = self._analyzer.compute_metrics()
        strategies = self._analyzer.decompose_by_strategy()[:5]  # top 5

        emoji = "📊" if metrics.total_return >= 0 else "📉"
        color = "green" if metrics.total_return >= 0 else "red"

        elements = [
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": (
                        f"**收益率**: {metrics.total_return:.2f}%  |  "
                        f"**Sharpe**: {metrics.sharpe_ratio:.2f}  |  "
                        f"**胜率**: {metrics.win_rate:.0%}\n"
                        f"**最大回撤**: {metrics.max_drawdown:.2f}%  |  "
                        f"**交易数**: {metrics.total_trades}  |  "
                        f"**盈亏比**: {metrics.payoff_ratio:.2f}"
                    ),
                },
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": "**策略排名**:\n" + "\n".join(
                        f"• {s.strategy_id}: ${s.pnl:,.0f} ({s.win_rate:.0%} WR)"
                        for s in strategies
                    ),
                },
            },
        ]

        return {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": f"{emoji} {period.capitalize()} 绩效报告"},
                    "template": color,
                },
                "elements": elements,
            },
        }
