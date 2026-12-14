#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多因子分析主控制器

协调各组件：
1. DataCollector → 采集原始数据
2. Factor 模块 → 计算各因子
3. MultiFactorScorer → 综合评分
4. TradePlanGenerator → 交易计划
5. CardReporter → 飞书卡片
"""

import logging
from typing import Dict, Any, Optional

from .factors import (
    MaxPainCalculator,
    GammaExposureCalculator,
    DealerDeltaCalculator,
    TrendFilter,
    BiasStandardizer,
)
from .collector import DataCollector
from .scorer import MultiFactorScorer
from .plan_generator import TradePlanGenerator
from .reporter import CardReporter

logger = logging.getLogger(__name__)


class MultiFactorAnalyzer:
    """多因子分析主控制器"""

    def __init__(self, config: Dict, data_provider: Any = None):
        """
        Args:
            config: 完整配置字典
            data_provider: 数据提供者（可选，用于替换默认）
        """
        self.config = config

        # 数据采集器
        self.collector = DataCollector(config, data_provider)

        # 因子计算器
        self.max_pain_calc = MaxPainCalculator()
        self.gex_calc = GammaExposureCalculator()
        self.dealer_calc = DealerDeltaCalculator()
        self.trend_calc = TrendFilter()
        self.bias_calc = BiasStandardizer()

        # 评分/计划/报告
        self.scorer = MultiFactorScorer(config)
        self.plan_gen = TradePlanGenerator(config)
        self.reporter = CardReporter(config)

    def analyze(self, session: str = 'open') -> Dict[str, Any]:
        """
        执行完整分析

        Args:
            session: 分析时段 (open/mid_morning/noon/close)

        Returns:
            dict: 完整分析结果（含因子、评分、交易计划）
        """
        logger.info(f"[Analyzer] 开始 {session} 分析...")

        # 1. 采集数据
        collected_data = self.collector.collect(session)

        # 2. 提取 QQQ 数据
        qqq_price_data = collected_data.get('qqq', {})
        spot_price = qqq_price_data.get('price', {}).get('price', 0)
        option_chain = qqq_price_data.get('option_chain', {})
        kline_data = qqq_price_data.get('kline', [])

        if spot_price <= 0:
            logger.error("[Analyzer] 无法获取 QQQ 价格，中止分析")
            return self._error_result(session, "QQQ 价格数据不可用")

        # 3. 计算各因子
        factors = {}

        # 3a. Max Pain
        try:
            factors['max_pain'] = self.max_pain_calc.calculate(
                spot_price, option_chain)
        except Exception as e:
            logger.error(f"[Analyzer] Max Pain 计算失败: {e}")
            factors['max_pain'] = self.max_pain_calc._default_result()

        # 3b. Gamma Exposure
        try:
            factors['gamma_exposure'] = self.gex_calc.calculate(
                spot_price, option_chain)
        except Exception as e:
            logger.error(f"[Analyzer] GEX 计算失败: {e}")
            factors['gamma_exposure'] = self.gex_calc._default_result()

        # 3c. Dealer Delta
        try:
            factors['dealer_delta'] = self.dealer_calc.calculate(
                spot_price, option_chain)
        except Exception as e:
            logger.error(f"[Analyzer] Dealer Delta 计算失败: {e}")
            factors['dealer_delta'] = self.dealer_calc._default_result()

        # 3d. 趋势过滤器
        try:
            vwap = qqq_price_data.get('price', {}).get('vwap', None)
            factors['trend_filter'] = self.trend_calc.calculate(
                kline_data, vwap)
        except Exception as e:
            logger.error(f"[Analyzer] 趋势过滤计算失败: {e}")
            factors['trend_filter'] = self.trend_calc._default_result()

        # 3e. 标准化 Bias
        try:
            open_price = qqq_price_data.get('price', {}).get('open', 0)
            expected_move = self._estimate_expected_move(option_chain, spot_price)
            if factors.get('max_pain') and open_price and expected_move:
                factors['bias'] = self.bias_calc.calculate(
                    factors['max_pain'].get('max_pain', 0),
                    open_price,
                    expected_move,
                )
        except Exception as e:
            logger.error(f"[Analyzer] Bias 计算失败: {e}")
            factors['bias'] = {'z_score': 0, 'interpretation': 'neutral', 'strength': 0}

        # 3f. 波动率环境
        factors['iv_percentile'] = self._estimate_iv_percentile(option_chain)
        factors['volatility_regime'] = self._classify_vol_regime(factors['iv_percentile'])
        factors['event_risk'] = self._check_event_risk(session)

        # 4. 计算个股因子（前20权重股的简化趋势）
        individual_factors = self._compute_individual_factors(collected_data)

        # 5. 综合评分
        score_result = self.scorer.score(factors, individual_factors)

        # 6. 交易计划
        trade_plan = self.plan_gen.generate(
            score_result, factors, expected_move, spot_price)

        # 7. 构建完整结果
        result = {
            'session': session,
            'timestamp': collected_data.get('collected_at', ''),
            'score': score_result,
            'factors': factors,
            'trade_plan': trade_plan,
            'collected_data': collected_data,
        }

        logger.info(f"[Analyzer] {session} 分析完成: "
                     f"方向={score_result['direction']} "
                     f"评分={score_result['direction_score']:+.3f} "
                     f"置信={score_result['confidence']:.0%}")

        return result

    def build_card(self, result: Dict[str, Any]) -> Dict:
        """构建飞书卡片"""
        return self.reporter.build_card(result)

    def build_text(self, result: Dict[str, Any]) -> str:
        """构建纯文本版本"""
        return self.reporter.build_markdown_text(result)

    def _compute_individual_factors(self, collected: Dict) -> Dict[str, Dict]:
        """计算前20权重股的简化因子"""
        factors = {}
        top20 = collected.get('top_20', {})
        for ticker, info in top20.items():
            trend = info.get('trend', 'neutral')
            strength = info.get('strength', 'neutral')
            factors[ticker] = {
                'trend': trend,
                'strength': strength,
                'price': info.get('price', 0),
                'change_pct': info.get('change_pct', 0),
            }
        return factors

    @staticmethod
    def _estimate_expected_move(option_chain: Dict, spot: float) -> float:
        """估算预期波动幅度（基于 IV 或价格的百分比）"""
        if spot <= 0:
            return 5.0

        # 尝试从 ATM 期权 IV 推算（如果数据中有 iv 字段）
        if option_chain:
            nearest_strike = min(option_chain.keys(), key=lambda k: abs(k - spot))
            data = option_chain.get(nearest_strike, {})
            call_iv = data.get('call', {}).get('iv', 0) or 0
            put_iv = data.get('put', {}).get('iv', 0) or 0
            avg_iv = max(call_iv, put_iv)
            if 0.1 <= avg_iv <= 1.0:
                # IV-based: spot × IV × sqrt(1/365)
                daily_move = spot * avg_iv * (1 / 365) ** 0.5
                return max(round(daily_move, 2), 2.0)

        # Fallback: QQQ 典型日波动约 1.0%~1.5%
        return round(spot * 0.012, 2)

    @staticmethod
    def _estimate_iv_percentile(option_chain: Dict) -> float:
        """估算 IV 百分位"""
        if not option_chain:
            return 50.0
        ivs = []
        for data in option_chain.values():
            iv = data.get('call', {}).get('iv', 0) or 0
            if iv > 0:
                ivs.append(iv)
        if not ivs:
            return 50.0
        avg_iv = sum(ivs) / len(ivs)
        # 简单映射：假设 IV 正常范围 0.2~0.5，映射到 0~100 百分位
        raw_pct = (avg_iv - 0.15) / 0.40 * 100
        return max(0, min(100, round(raw_pct, 1)))

    @staticmethod
    def _classify_vol_regime(percentile: float) -> str:
        if percentile > 80:
            return '高波动'
        elif percentile > 60:
            return '中等偏高'
        elif percentile > 40:
            return '中等'
        elif percentile > 20:
            return '低波动'
        return '极低波动'

    @staticmethod
    def _check_event_risk(session: str) -> bool:
        """检查事件风险（简化实现，后续可配置经济日历）"""
        return False

    @staticmethod
    def _error_result(session: str, reason: str) -> Dict:
        return {
            'session': session,
            'timestamp': '',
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
