#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
多因子综合评分器

将 4 个因子（Max Pain、GEX、Dealer Delta、趋势过滤器）按配置权重加权，
结合前20权重股的加权方向修正，输出：

- direction_score: -1~+1（负=偏空，正=偏多）
- confidence: 0~1（因子一致性越高越好）
- direction: bullish/bearish/neutral
- factor_scores: 各因子明细
"""

import logging
from typing import Dict, Any, List, Optional

logger = logging.getLogger(__name__)


class MultiFactorScorer:
    """多因子综合评分器（含前20权重股加权）"""

    # 默认权重
    DEFAULT_WEIGHTS = {
        'max_pain': 0.30,
        'gamma_exposure': 0.30,
        'dealer_delta': 0.20,
        'trend_filter': 0.20,
    }

    def __init__(self, config: Optional[Dict] = None):
        """
        Args:
            config: 配置字典，至少包含 'weights' 和 'top_20_weights'
        """
        config = config or {}
        self.weights = config.get('weights', self.DEFAULT_WEIGHTS.copy())
        self.top_20_weights = config.get('top_20_weights', {})

        # 权重归一化
        total_w = sum(self.weights.values())
        if total_w > 0:
            self.weights = {k: v / total_w for k, v in self.weights.items()}

    def score(self, qqq_factors: Dict[str, Any],
              individual_factors: Optional[Dict[str, Dict]] = None) -> Dict[str, Any]:
        """
        计算综合评分

        Args:
            qqq_factors: QQQ 自身的因子计算结果
                {
                    'max_pain': {...},
                    'gamma_exposure': {...},
                    'dealer_delta': {...},
                    'trend_filter': {...},
                    'bias': {...},
                }
            individual_factors: dict {ticker: {因子值}}，用于权重股加权方向修正

        Returns:
            dict: direction_score, confidence, direction, factor_scores, weighted_direction
        """
        individual_factors = individual_factors or {}

        # 1. 计算各因子方向得分 (-1 ~ +1)
        scores = {
            'max_pain': self._max_pain_score(qqq_factors.get('max_pain', {})),
            'gamma_exposure': self._gamma_score(qqq_factors.get('gamma_exposure', {})),
            'dealer_delta': self._dealer_score(qqq_factors.get('dealer_delta', {})),
            'trend_filter': self._trend_score(qqq_factors.get('trend_filter', {})),
        }

        # 2. 加权平均
        raw_direction = sum(
            scores[factor] * self.weights.get(factor, 0)
            for factor in scores
        )

        # 3. 置信度（因子一致性）
        confidence = self._calculate_confidence(scores)

        # 4. 前20权重股加权汇总（修正 QQQ 方向）
        weighted_direction = self._calculate_weighted_direction(individual_factors)

        # 5. 最终方向 = QQQ × 0.7 + 权重股 × 0.3
        final_score = raw_direction * 0.7 + weighted_direction * 0.3

        # 6. 方向标签
        direction = self._classify_direction(final_score)

        return {
            'direction_score': round(final_score, 4),
            'confidence': round(confidence, 4),
            'direction': direction,
            'factor_scores': scores,
            'weighted_direction': round(weighted_direction, 4),
            'raw_qqq_score': round(raw_direction, 4),
            'factor_details': {
                'weights': self.weights,
                'max_pain': qqq_factors.get('max_pain', {}),
                'gamma_exposure': qqq_factors.get('gamma_exposure', {}),
                'dealer_delta': qqq_factors.get('dealer_delta', {}),
                'trend_filter': qqq_factors.get('trend_filter', {}),
            },
        }

    def _max_pain_score(self, mp: Dict) -> float:
        """Max Pain → 分项得分"""
        direction = mp.get('direction', 'neutral')
        strength = mp.get('strength', 0) or 0
        # strength 范围 0~5%，映射到 0~1
        normalized = min(strength / 2.0, 1.0)

        if direction == 'bullish':
            return normalized
        elif direction == 'bearish':
            return -normalized
        return 0.0

    def _gamma_score(self, gex: Dict) -> float:
        """GEX → 分项得分
        负Gamma（趋势模式）→ 方向强度高
        正Gamma（震荡模式）→ 方向强度低（做市商抑制单边）
        """
        mode = gex.get('mode', 'unknown')
        total_gex = gex.get('total_gex', 0) or 0
        strength = gex.get('gex_strength', 'moderate')

        strength_mult = 1.0 if strength == 'strong' else 0.5
        if strength == 'unknown':
            return 0.0

        if mode == 'trending':
            # 负Gamma → 趋势方向 = GEX 的相反方向
            # Call GEX 负值越大 → bullish
            # Put GEX 正值越大 → bearish
            # 简化：检查 Call/Put 哪侧 GEX 更负
            profile = gex.get('gex_profile', [])
            if profile:
                total_call_gex = sum(abs(s['call_gex']) for s in profile if s['call_gex'] < 0)
                total_put_gex = sum(abs(s['put_gex']) for s in profile if s['put_gex'] < 0)
                if total_call_gex > total_put_gex:
                    return 0.8 * strength_mult
                elif total_put_gex > total_call_gex:
                    return -0.8 * strength_mult
            return 0.0
        elif mode == 'oscillating':
            # 正Gamma → 震荡，方向信号弱
            return 0.3 * strength_mult * (1 if total_gex > 0 else -1)
        return 0.0

    def _dealer_score(self, dd: Dict) -> float:
        """Dealer Delta → 分项得分
        Net Delta < 0（净空头）→ 看涨（做市商卖股票对冲压力）
        Net Delta > 0（净多头）→ 看跌（做市商买股票对冲压力）
        """
        net_delta = dd.get('net_delta', 0) or 0
        gamma_squeeze = dd.get('gamma_squeeze_risk', False)

        # 映射：net_delta 范围（假设合理范围 ±500,000）
        normalized = max(min(net_delta / 500_000, 1.0), -1.0)
        score = -normalized  # Net Delta 负值 → bullish（正分）

        # Gamma squeeze 风险放大信号
        if gamma_squeeze:
            score *= 1.5

        return max(min(score, 1.0), -1.0)

    def _trend_score(self, tf: Dict) -> float:
        """趋势过滤器 → 分项得分"""
        trend = tf.get('trend', 'neutral')
        strength = tf.get('strength', 'neutral')

        strength_map = {'strong': 1.0, 'weak': 0.4, 'neutral': 0.0}
        s = strength_map.get(strength, 0.0)

        if trend == 'bullish':
            return s
        elif trend == 'bearish':
            return -s
        return 0.0

    def _calculate_confidence(self, scores: Dict[str, float]) -> float:
        """计算置信度：因子一致性的度量"""
        values = list(scores.values())
        if not values:
            return 0.0

        # 方向一致的比例
        non_zero = [v for v in values if abs(v) > 0.05]
        if not non_zero:
            return 0.0

        bullish = sum(1 for v in non_zero if v > 0.05)
        bearish = sum(1 for v in non_zero if v < -0.05)
        max_aligned = max(bullish, bearish)

        # 一致性比例
        return max_aligned / len(non_zero)

    def _calculate_weighted_direction(self,
                                      individual_factors: Dict[str, Dict]) -> float:
        """按前20权重股加权计算综合方向"""
        if not individual_factors or not self.top_20_weights:
            return 0.0

        total_score = 0.0
        total_weight = 0.0

        for ticker, weight in self.top_20_weights.items():
            if ticker not in individual_factors:
                continue

            factor = individual_factors[ticker]
            trend = factor.get('trend', 'neutral')
            strength = factor.get('strength', 'neutral')

            if trend == 'bullish':
                s = 0.8 if strength == 'strong' else 0.4
            elif trend == 'bearish':
                s = -0.8 if strength == 'strong' else -0.4
            else:
                s = 0.0

            w = weight / 100.0
            total_score += s * w
            total_weight += w

        return total_score / total_weight if total_weight > 0 else 0.0

    @staticmethod
    def _classify_direction(score: float) -> str:
        if score > 0.15:
            return 'bullish'
        elif score < -0.15:
            return 'bearish'
        return 'neutral'
