# -*- coding: utf-8 -*-
"""告警引擎 — 规则检测 + 告警管理"""
import uuid
import logging
from datetime import datetime, timedelta
from typing import Optional, Callable
from collections import defaultdict

from .models import Alert, AlertLevel, AlertCategory

logger = logging.getLogger("monitor.alerts")


class AlertRule:
    """单条告警规则"""

    def __init__(self, rule_id: str, name: str, category: AlertCategory,
                 level: AlertLevel, check_fn: Callable,
                 message_fn: Callable = None, cooldown_seconds: int = 300):
        self.rule_id = rule_id
        self.name = name
        self.category = category
        self.level = level
        self.check_fn = check_fn       # (context) -> bool
        self.message_fn = message_fn   # (context) -> str
        self.cooldown_seconds = cooldown_seconds
        self.last_triggered: Optional[datetime] = None


class AlertEngine:
    """
    告警引擎
    - 规则注册和评估
    - 告警去重和冷却
    - 多渠道通知
    - 告警历史
    """

    def __init__(self, max_per_hour: int = 20):
        self._rules: dict[str, AlertRule] = {}
        self._alerts: list[Alert] = []
        self._notifiers: list = []
        self._max_per_hour = max_per_hour
        self._hour_count = 0
        self._hour_start = datetime.now()
        self._handlers: dict[str, list[Callable]] = defaultdict(list)

        self._register_default_rules()

    # ------------------------------------------------------------------ #
    #  默认规则
    # ------------------------------------------------------------------ #
    def _register_default_rules(self):
        """注册默认告警规则"""
        self.register_rule(AlertRule(
            rule_id="pnl_daily_loss",
            name="日内亏损超限",
            category=AlertCategory.PNL,
            level=AlertLevel.WARNING,
            check_fn=lambda ctx: ctx.get("daily_pnl_pct", 0) < -2,
            message_fn=lambda ctx: f"日内亏损 {ctx.get('daily_pnl_pct', 0):.2f}% 超过 -2% 阈值",
            cooldown_seconds=600,
        ))

        self.register_rule(AlertRule(
            rule_id="pnl_daily_loss_critical",
            name="日内亏损严重",
            category=AlertCategory.PNL,
            level=AlertLevel.CRITICAL,
            check_fn=lambda ctx: ctx.get("daily_pnl_pct", 0) < -5,
            message_fn=lambda ctx: f"日内亏损 {ctx.get('daily_pnl_pct', 0):.2f}% 超过 -5% 阈值",
            cooldown_seconds=300,
        ))

        self.register_rule(AlertRule(
            rule_id="pnl_drawdown",
            name="累计回撤超限",
            category=AlertCategory.PNL,
            level=AlertLevel.CRITICAL,
            check_fn=lambda ctx: ctx.get("current_drawdown", 0) > 10,
            message_fn=lambda ctx: f"累计回撤 {ctx.get('current_drawdown', 0):.1f}% 超过 10%",
            cooldown_seconds=1800,
        ))

        self.register_rule(AlertRule(
            rule_id="greeks_delta",
            name="Delta 敞口超限",
            category=AlertCategory.GREEK,
            level=AlertLevel.WARNING,
            check_fn=lambda ctx: abs(ctx.get("delta_usd", 0)) > 50000,
            message_fn=lambda ctx: f"Delta 敞口 ${ctx.get('delta_usd', 0):,.0f} 超过 $50,000",
            cooldown_seconds=600,
        ))

        self.register_rule(AlertRule(
            rule_id="data_stale",
            name="数据过期",
            category=AlertCategory.DATA,
            level=AlertLevel.WARNING,
            check_fn=lambda ctx: ctx.get("data_age_min", 0) > 15,
            message_fn=lambda ctx: f"数据已 {ctx.get('data_age_min', 0):.0f} 分钟未更新",
            cooldown_seconds=300,
        ))

        self.register_rule(AlertRule(
            rule_id="system_disconnect",
            name="连接断开",
            category=AlertCategory.SYSTEM,
            level=AlertLevel.CRITICAL,
            check_fn=lambda ctx: not ctx.get("api_connected", True),
            message_fn=lambda ctx: f"API 连接断开: {ctx.get('api_name', 'unknown')}",
            cooldown_seconds=60,
        ))

    # ------------------------------------------------------------------ #
    #  规则管理
    # ------------------------------------------------------------------ #
    def register_rule(self, rule: AlertRule):
        self._rules[rule.rule_id] = rule

    def remove_rule(self, rule_id: str):
        self._rules.pop(rule_id, None)

    # ------------------------------------------------------------------ #
    #  评估
    # ------------------------------------------------------------------ #
    def evaluate(self, context: dict) -> list[Alert]:
        """
        评估所有规则
        context: 包含当前状态的字典
        返回: 触发的告警列表
        """
        # 检查速率限制
        now = datetime.now()
        if (now - self._hour_start).total_seconds() > 3600:
            self._hour_count = 0
            self._hour_start = now

        triggered = []
        for rule in self._rules.values():
            if self._hour_count >= self._max_per_hour:
                logger.warning("[alerts] 达到每小时告警上限")
                break

            # 冷却检查
            if rule.last_triggered:
                elapsed = (now - rule.last_triggered).total_seconds()
                if elapsed < rule.cooldown_seconds:
                    continue

            try:
                if rule.check_fn(context):
                    message = rule.message_fn(context) if rule.message_fn else rule.name
                    alert = Alert(
                        alert_id=f"ALT-{uuid.uuid4().hex[:8]}",
                        timestamp=now,
                        level=rule.level.value,
                        category=rule.category.value,
                        title=rule.name,
                        message=message,
                        metrics=context.copy(),
                        action_required=self._suggest_action(rule.rule_id, context),
                    )

                    triggered.append(alert)
                    self._alerts.append(alert)
                    rule.last_triggered = now
                    self._hour_count += 1

                    logger.warning(f"[alert] {rule.level.value.upper()}: {rule.name} - {message}")

                    # 触发回调
                    self._fire_handlers(alert)

            except Exception as e:
                logger.error(f"[alert] 规则 {rule.rule_id} 评估异常: {e}")

        return triggered

    # ------------------------------------------------------------------ #
    #  建议动作
    # ------------------------------------------------------------------ #
    def _suggest_action(self, rule_id: str, context: dict) -> str:
        actions = {
            "pnl_daily_loss": "检查策略信号，考虑减仓",
            "pnl_daily_loss_critical": "建议暂停所有策略，评估风险",
            "pnl_drawdown": "建议全部平仓，暂停交易，进行策略审查",
            "greeks_delta": "考虑对冲 Delta 敞口或减仓",
            "data_stale": "检查数据源连接，考虑切换备用源",
            "system_disconnect": "检查网络连接和 API 状态，尝试重连",
        }
        return actions.get(rule_id, "请检查系统状态")

    # ------------------------------------------------------------------ #
    #  通知
    # ------------------------------------------------------------------ #
    def add_notifier(self, notifier):
        """添加通知渠道"""
        self._notifiers.append(notifier)

    async def notify(self, alert: Alert):
        """推送告警到所有通知渠道"""
        for notifier in self._notifiers:
            try:
                await notifier.send(alert)
            except Exception as e:
                logger.error(f"[alert] 通知发送失败: {e}")

    # ------------------------------------------------------------------ #
    #  回调
    # ------------------------------------------------------------------ #
    def on_alert(self, level: str, callback: Callable):
        """注册告警回调"""
        self._handlers[level].append(callback)

    def _fire_handlers(self, alert: Alert):
        for cb in self._handlers.get(alert.level, []):
            try:
                cb(alert)
            except Exception:
                pass

    # ------------------------------------------------------------------ #
    #  查询
    # ------------------------------------------------------------------ #
    def get_recent_alerts(self, hours: int = 24, level: str = None) -> list[Alert]:
        cutoff = datetime.now() - timedelta(hours=hours)
        alerts = [a for a in self._alerts if a.timestamp > cutoff]
        if level:
            alerts = [a for a in alerts if a.level == level]
        return alerts

    def get_alert_stats(self) -> dict:
        today = datetime.now().date()
        today_alerts = [a for a in self._alerts if a.timestamp.date() == today]
        return {
            "total_today": len(today_alerts),
            "critical": sum(1 for a in today_alerts if a.level == AlertLevel.CRITICAL.value),
            "warning": sum(1 for a in today_alerts if a.level == AlertLevel.WARNING.value),
            "info": sum(1 for a in today_alerts if a.level == AlertLevel.INFO.value),
            "unacknowledged": sum(1 for a in today_alerts if not a.acknowledged),
        }

    def acknowledge(self, alert_id: str) -> bool:
        for alert in self._alerts:
            if alert.alert_id == alert_id:
                alert.acknowledged = True
                return True
        return False
