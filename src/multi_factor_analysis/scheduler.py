#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
定时调度器

管理 4 个分析触发时点（ET 时区）：
- 09:30 → 开盘分析
- 10:30 → 盘中分析 I
- 12:00 → 盘中分析 II
- 16:05 → 收盘分析

支持：
- 交易日检查
- 节假期跳过
- 飞书推送
- 结果持久化
"""

import json
import os
import logging
import threading
import time as time_module
from datetime import datetime, date
from typing import Dict, Any, Optional, List, Callable
from zoneinfo import ZoneInfo

from .analyzer import MultiFactorAnalyzer

logger = logging.getLogger(__name__)

TZ_ET = ZoneInfo("America/New_York")

# 默认触发时间配置
DEFAULT_TRIGGERS = [
    {"session": "open", "time": "09:30", "label": "开盘分析"},
    {"session": "mid_morning", "time": "10:30", "label": "盘中分析 I"},
    {"session": "noon", "time": "12:00", "label": "盘中分析 II"},
    {"session": "close", "time": "16:05", "label": "收盘分析"},
]


class AnalysisScheduler:
    """多因子分析定时调度器"""

    def __init__(self, config: Dict, data_provider: Any = None,
                 feishu_sender: Any = None):
        """
        Args:
            config: 完整配置字典
            data_provider: 数据提供者实例
            feishu_sender: 飞书发送器实例（需有 send_card 或 send_report 方法）
        """
        self.config = config
        self.data_provider = data_provider
        self.feishu_sender = feishu_sender
        self.enabled = config.get('enabled', True)
        self.triggers = config.get('triggers', DEFAULT_TRIGGERS)
        self.results_dir = config.get('results_dir', 'data/analysis_results')

        # 分析器（延迟初始化）
        self._analyzer = None

        # 运行状态
        self._running = False
        self._thread = None

        # 存储最近一次分析结果
        self.last_results: Dict[str, Any] = {}

    @property
    def analyzer(self) -> MultiFactorAnalyzer:
        if self._analyzer is None:
            self._analyzer = MultiFactorAnalyzer(self.config, self.data_provider)
        return self._analyzer

    def start(self):
        """启动调度器（需要在主线程调用）"""
        if not self.enabled:
            logger.info("[Scheduler] 调度器已禁用")
            return

        if self._running:
            logger.warning("[Scheduler] 调度器已在运行")
            return

        self._running = True
        self._thread = threading.Thread(target=self._scheduler_loop,
                                        daemon=True, name="analysis-scheduler")
        self._thread.start()
        logger.info(f"[Scheduler] 调度器已启动，触发时间: "
                     f"{[t['time'] for t in self.triggers]}")

    def stop(self):
        """停止调度器"""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("[Scheduler] 调度器已停止")

    def run_now(self, session: str = 'open') -> Dict[str, Any]:
        """立即执行指定 session 的分析（用于手动触发）"""
        logger.info(f"[Scheduler] 手动触发 {session} 分析")

        if not self._is_trading_day():
            logger.info("[Scheduler] 非交易日，跳过")
            return self._empty_result(session, '非交易日')

        return self._execute_analysis(session)

    def run_all(self) -> List[Dict[str, Any]]:
        """执行所有session的分析（用于初始化/测试）"""
        results = []
        for trigger in self.triggers:
            result = self.run_now(trigger['session'])
            results.append(result)
        return results

    def _scheduler_loop(self):
        """调度主循环（每分钟检查一次）"""
        while self._running:
            try:
                now_et = datetime.now(TZ_ET)

                # 检查是否交易日
                if not self._is_trading_day():
                    time_module.sleep(300)  # 每5分钟检查
                    continue

                current_time = now_et.strftime('%H:%M')

                for trigger in self.triggers:
                    trigger_time = trigger['time']
                    session = trigger['session']

                    # 检查是否到触发时间且未执行
                    if current_time == trigger_time and not self._is_analyzed(session, now_et):
                        logger.info(f"[Scheduler] 触发 {session} ({trigger_time} ET)")
                        self._execute_analysis(session)

                # 每分钟检查一次
                time_module.sleep(30)

            except Exception as e:
                logger.error(f"[Scheduler] 循环异常: {e}")
                time_module.sleep(60)

    def _execute_analysis(self, session: str) -> Dict[str, Any]:
        """执行一次分析和推送"""
        try:
            # 1. 执行分析
            logger.info(f"[Scheduler] 开始 {session} 分析...")
            result = self.analyzer.analyze(session)

            # 2. 保存结果
            self.last_results[session] = result
            self._save_result(result, session)

            # 3. 发送飞书报告
            self._send_report(result, session)

            logger.info(f"[Scheduler] {session} 分析完成并推送")
            return result

        except Exception as e:
            logger.error(f"[Scheduler] {session} 分析执行失败: {e}", exc_info=True)
            return self._empty_result(session, str(e))

    def _send_report(self, result: Dict, session: str):
        """发送飞书报告"""
        if not self.feishu_sender:
            logger.info("[Scheduler] 无飞书发送器，跳过推送")
            return

        if result.get('error'):
            logger.warning(f"[Scheduler] 分析含错误，跳过推送: {result['error']}")
            return

        try:
            # 使用 CardReporter 生成的富文本卡片发送
            card_payload = self.analyzer.build_card(result)
            if hasattr(self.feishu_sender, 'send_card_payload'):
                self.feishu_sender.send_card_payload(card_payload)
            elif hasattr(self.feishu_sender, 'send_card'):
                # fallback: 旧版 send_card(title, content)
                markdown = self.analyzer.build_text(result)
                self.feishu_sender.send_card(
                    f'📊 QQQ 多因子分析 - {session}', markdown
                )
            elif hasattr(self.feishu_sender, 'send_report'):
                markdown = self.analyzer.build_text(result)
                self.feishu_sender.send_report(
                    card={'title': f'📊 QQQ 多因子分析 - {session}', 'sections': []},
                    markdown=markdown
                )
            elif hasattr(self.feishu_sender, 'send_text'):
                text = self.analyzer.build_text(result)
                self.feishu_sender.send_text(text)
            else:
                logger.warning("[Scheduler] 飞书发送器不支持已知的推送方法")
        except Exception as e:
            logger.error(f"[Scheduler] 推送飞书失败: {e}")

    def _save_result(self, result: Dict, session: str):
        """持久化分析结果"""
        try:
            results_dir = os.path.join(
                os.path.dirname(os.path.dirname(__file__)),
                '..', self.results_dir
            )
            os.makedirs(results_dir, exist_ok=True)

            today_str = date.today().isoformat()
            filename = f"{today_str}_{session}.json"
            filepath = os.path.join(results_dir, filename)

            # 精简保存（去重 collected_data 中的原始数据以减小体积）
            save_data = {
                'session': session,
                'timestamp': result.get('timestamp', ''),
                'score': result.get('score', {}),
                'factors': {k: v for k, v in result.get('factors', {}).items()
                            if k != 'collected_data'},
                'trade_plan': result.get('trade_plan', {}),
            }

            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(save_data, f, ensure_ascii=False, indent=2)

            logger.info(f"[Scheduler] 结果已保存: {filepath}")
        except Exception as e:
            logger.error(f"[Scheduler] 保存结果失败: {e}")

    def _is_trading_day(self) -> bool:
        """判断今日是否为交易日"""
        today = date.today()
        # 跳过周末
        if today.weekday() >= 5:
            return False

        # 简单的美国节假日检查（可扩展）
        holidays = self.config.get('holidays', [])
        if today.isoformat() in holidays:
            return False

        return True

    def _is_analyzed(self, session: str, now: datetime) -> bool:
        """检查该 session 今日是否已执行"""
        today = now.strftime('%Y-%m-%d')
        key = f"{today}_{session}"
        # 检查内存或文件
        if key in self.last_results:
            return True

        # 检查是否有保存文件
        results_dir = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            '..', self.results_dir
        )
        filename = f"{today}_{session}.json"
        return os.path.exists(os.path.join(results_dir, filename))

    @staticmethod
    def _empty_result(session: str, reason: str) -> Dict:
        return {
            'session': session,
            'timestamp': datetime.now(TZ_ET).isoformat(),
            'score': {
                'direction_score': 0.0,
                'confidence': 0.0,
                'direction': 'neutral',
                'factor_scores': {},
            },
            'factors': {},
            'trade_plan': {},
            'error': reason,
        }

    @property
    def is_running(self) -> bool:
        return self._running
