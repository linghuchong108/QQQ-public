# -*- coding: utf-8 -*-
"""实时监控主控"""
import logging
import asyncio
from datetime import datetime, date
from typing import Optional

from .models import PnLSnapshot, GreekExposure, Alert, DailyReport, AlertLevel
from .pnl_engine import PnLEngine
from .greek_monitor import GreekMonitor
from .alert_engine import AlertEngine
from .notifier import FeishuNotifier, SlackNotifier, LogNotifier

logger = logging.getLogger("monitor")


class LiveMonitor:
    """
    实时监控主控
    - 整合 P&L、Greek、告警
    - 定时评估
    - 日终结算
    """

    def __init__(self, config: dict = None):
        self._config = config or {}
        initial_capital = self._config.get("initial_capital", 100000)

        self.pnl = PnLEngine(initial_capital=initial_capital)
        self.greeks = GreekMonitor()
        self.alerts = AlertEngine(
            max_per_hour=self._config.get("max_alerts_per_hour", 20)
        )

        # 配置通知
        self._setup_notifiers()

        # 运行状态
        self._running = False
        self._eval_interval = self._config.get("eval_interval_seconds", 30)

    def _setup_notifiers(self):
        notify_cfg = self._config.get("notifications", {})

        # 飞书
        feishu_url = notify_cfg.get("feishu_webhook", "")
        if feishu_url:
            self.alerts.add_notifier(FeishuNotifier(webhook_url=feishu_url))

        # Slack
        slack_url = notify_cfg.get("slack_webhook", "")
        if slack_url:
            self.alerts.add_notifier(SlackNotifier(webhook_url=slack_url))

        # 日志
        log_path = notify_cfg.get("log_path", "./logs/monitor_alerts.log")
        self.alerts.add_notifier(LogNotifier(log_path=log_path))

    # ------------------------------------------------------------------ #
    #  数据输入
    # ------------------------------------------------------------------ #
    def on_trade(self, symbol: str, side: str, quantity: int,
                 price: float, commission: float = 0.0,
                 strategy_id: str = "", entry_price: float = 0.0):
        """处理交易事件"""
        self.pnl.on_trade(symbol, side, quantity, price, commission,
                          strategy_id, entry_price)

    def on_price_update(self, symbol: str, price: float):
        """处理价格更新"""
        self.pnl.update_price(symbol, price)

    def on_position_update(self, positions: list[dict]):
        """更新持仓 Greeks"""
        self.greeks.update_positions(positions)

    # ------------------------------------------------------------------ #
    #  定时评估
    # ------------------------------------------------------------------ #
    async def evaluate(self) -> dict:
        """
        执行一轮监控评估
        返回: {pnl, greeks, alerts, violations}
        """
        # P&L 快照
        pnl_snapshot = self.pnl.get_snapshot()

        # Greek 敞口
        greek_exposure = self.greeks.compute_exposure()
        violations = self.greeks.check_thresholds(greek_exposure)

        # 构建上下文
        context = {
            "daily_pnl": pnl_snapshot.daily_pnl,
            "daily_pnl_pct": pnl_snapshot.daily_pnl_pct,
            "total_pnl": pnl_snapshot.total_pnl,
            "current_drawdown": pnl_snapshot.current_drawdown,
            "delta_usd": greek_exposure.delta_exposure_usd,
            "gamma_usd": greek_exposure.gamma_exposure_usd,
            "theta_daily": greek_exposure.theta_decay_daily,
            "vega": greek_exposure.net_vega,
            "vega_concentration": greek_exposure.vega_concentration,
            "data_age_min": 0,
            "api_connected": True,
        }

        # 评估告警规则
        triggered_alerts = self.alerts.evaluate(context)

        # 推送告警
        for alert in triggered_alerts:
            await self.alerts.notify(alert)

        return {
            "pnl": pnl_snapshot.to_dict(),
            "greeks": greek_exposure.to_dict(),
            "alerts": [a.to_dict() for a in triggered_alerts],
            "violations": violations,
        }

    # ------------------------------------------------------------------ #
    #  自动运行循环
    # ------------------------------------------------------------------ #
    async def start(self):
        """启动监控循环"""
        self._running = True
        logger.info(f"[monitor] 启动，评估间隔 {self._eval_interval}s")

        while self._running:
            try:
                result = await self.evaluate()
                if result["alerts"]:
                    logger.warning(f"[monitor] 触发 {len(result['alerts'])} 条告警")
            except Exception as e:
                logger.error(f"[monitor] 评估异常: {e}")

            await asyncio.sleep(self._eval_interval)

    def stop(self):
        """停止监控"""
        self._running = False
        logger.info("[monitor] 停止")

    # ------------------------------------------------------------------ #
    #  日终报告
    # ------------------------------------------------------------------ #
    def generate_daily_report(self) -> DailyReport:
        """生成日终报告"""
        pnl = self.pnl.get_snapshot()
        greeks = self.greeks.compute_exposure()
        alert_stats = self.alerts.get_alert_stats()

        report = DailyReport(
            date=date.today().isoformat(),
            pnl=pnl,
            greeks=greeks,
            alert_count=alert_stats["total_today"],
            alert_summary=alert_stats,
            execution_stats={},  # 由 executor 提供
            system_health={},    # 由 devops 提供
            trades_count=self.pnl.get_position_count(),
        )

        return report

    def format_daily_report_markdown(self) -> str:
        """格式化日终报告为 Markdown"""
        report = self.generate_daily_report()
        pnl = report.pnl
        greeks = report.greeks
        stats = report.alert_summary

        md = f"""# 📊 日终监控报告 - {report.date}

## P&L 概览
| 指标 | 今日 | 累计 |
|------|------|------|
| 总盈亏 | ${pnl.daily_pnl:,.2f} | ${pnl.total_pnl:,.2f} |
| 收益率 | {pnl.daily_pnl_pct:.2f}% | {pnl.pnl_pct:.2f}% |
| 已实现 | ${pnl.realized_pnl:,.2f} | - |
| 未实现 | ${pnl.unrealized_pnl:,.2f} | - |
| 佣金 | ${pnl.commission_total:,.2f} | - |
| 最大回撤 | {pnl.max_drawdown:.2f}% | - |

## 持仓敞口
| Greek | 敞口 | 状态 |
|-------|------|------|
| Delta | ${greeks.delta_exposure_usd:,.0f} | {'✅' if abs(greeks.delta_exposure_usd) < 50000 else '⚠️'} |
| Gamma | ${greeks.gamma_exposure_usd:,.0f} | ✅ |
| Theta | ${greeks.theta_decay_daily:,.0f}/日 | ✅ |
| Vega | ${greeks.net_vega:,.0f} | {'✅' if abs(greeks.net_vega) < 10000 else '⚠️'} |

## 告警统计
- 总告警: {stats.get('total_today', 0)}
- Critical: {stats.get('critical', 0)}
- Warning: {stats.get('warning', 0)}
- 未处理: {stats.get('unacknowledged', 0)}
"""
        return md
