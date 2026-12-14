# -*- coding: utf-8 -*-
"""通知渠道 — 飞书 / Slack / 日志"""
import json
import logging
from datetime import datetime
from typing import Optional

from .models import Alert, AlertLevel

logger = logging.getLogger("monitor.notifier")


class NotifierBase:
    """通知基类"""
    def __init__(self, name: str, levels: list[str] = None):
        self.name = name
        self.enabled = True
        self.levels = levels or [AlertLevel.WARNING.value, AlertLevel.CRITICAL.value]

    async def send(self, alert: Alert) -> bool:
        if not self.enabled:
            return False
        if alert.level not in self.levels:
            return False
        return await self._do_send(alert)

    async def _do_send(self, alert: Alert) -> bool:
        raise NotImplementedError


class FeishuNotifier(NotifierBase):
    """飞书 Webhook 通知"""

    def __init__(self, webhook_url: str = None, **kwargs):
        super().__init__(name="feishu", **kwargs)
        self.webhook_url = webhook_url

    async def _do_send(self, alert: Alert) -> bool:
        if not self.webhook_url:
            logger.warning("[feishu] webhook URL 未配置")
            return False

        try:
            import aiohttp
            template = "red" if alert.level == AlertLevel.CRITICAL.value else "orange"
            card = {
                "msg_type": "interactive",
                "card": {
                    "header": {
                        "title": {"tag": "plain_text", "content": f"{'🔴' if alert.level == 'critical' else '⚠️'} {alert.title}"},
                        "template": template,
                    },
                    "elements": [
                        {
                            "tag": "div",
                            "text": {
                                "tag": "lark_md",
                                "content": (
                                    f"**级别**: {alert.level.upper()}\n"
                                    f"**类别**: {alert.category}\n"
                                    f"**时间**: {alert.timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
                                    f"**详情**: {alert.message}\n\n"
                                    f"**建议**: {alert.action_required}"
                                ),
                            },
                        },
                    ],
                },
            }

            async with aiohttp.ClientSession() as session:
                async with session.post(self.webhook_url, json=card) as resp:
                    if resp.status == 200:
                        logger.info(f"[feishu] 告警已推送: {alert.title}")
                        return True
                    else:
                        logger.error(f"[feishu] 推送失败 HTTP {resp.status}")
                        return False

        except Exception as e:
            logger.error(f"[feishu] 推送异常: {e}")
            return False


class SlackNotifier(NotifierBase):
    """Slack Webhook 通知"""

    def __init__(self, webhook_url: str = None, **kwargs):
        super().__init__(name="slack", **kwargs)
        self.webhook_url = webhook_url

    async def _do_send(self, alert: Alert) -> bool:
        if not self.webhook_url:
            return False

        try:
            import aiohttp
            emoji = "🔴" if alert.level == AlertLevel.CRITICAL.value else "⚠️"
            payload = {
                "text": (
                    f"{emoji} *{alert.title}*\n"
                    f"Level: {alert.level.upper()} | Category: {alert.category}\n"
                    f"Time: {alert.timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n\n"
                    f"{alert.message}\n\n"
                    f"_Action: {alert.action_required}_"
                ),
            }

            async with aiohttp.ClientSession() as session:
                async with session.post(self.webhook_url, json=payload) as resp:
                    return resp.status == 200

        except Exception as e:
            logger.error(f"[slack] 推送异常: {e}")
            return False


class LogNotifier(NotifierBase):
    """日志文件通知"""

    def __init__(self, log_path: str = "./logs/monitor_alerts.log", **kwargs):
        super().__init__(name="log", levels=[AlertLevel.INFO.value, AlertLevel.WARNING.value, AlertLevel.CRITICAL.value])
        self._alert_logger = logging.getLogger("monitor.alerts.file")
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        self._alert_logger.addHandler(handler)
        self._alert_logger.setLevel(logging.INFO)

    async def _do_send(self, alert: Alert) -> bool:
        level_map = {
            AlertLevel.INFO.value: logging.INFO,
            AlertLevel.WARNING.value: logging.WARNING,
            AlertLevel.CRITICAL.value: logging.CRITICAL,
        }
        log_level = level_map.get(alert.level, logging.INFO)
        self._alert_logger.log(log_level, f"[{alert.category}] {alert.title}: {alert.message}")
        return True
