#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
标准化 Bias (Z-score) 计算器

将 Max Pain 偏离转换为 Z-score：z = (Max Pain - Open Price) / Expected Move
使得不同股票、不同日期的偏离程度可以在同一量纲下比较

阈值：
  z >  0.5 → bullish
  z < -0.5 → bearish
  中间值 → neutral
"""

import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


class BiasStandardizer:
    """标准化 Bias 计算器"""

    BULLISH_THRESHOLD = 0.5
    BEARISH_THRESHOLD = -0.5

    def calculate(self, max_pain: float, open_price: float,
                  expected_move: float) -> Dict[str, Any]:
        """
        计算 Bias Z-score

        Args:
            max_pain: 最大痛点价格
            open_price: 开盘价
            expected_move: 预期波动幅度（如 ATM Straddle 价格 × 0.8）

        Returns:
            dict: z_score, interpretation, strength
        """
        if expected_move <= 0:
            logger.warning(f"[Bias] Expected move <= 0 ({expected_move})，返回中性")
            return {'z_score': 0.0, 'interpretation': 'neutral', 'strength': 0.0}

        z_score = (max_pain - open_price) / expected_move

        if z_score > self.BULLISH_THRESHOLD:
            interpretation = 'bullish'
            detail = f'Max Pain显著高于开盘价 (z={z_score:.2f}) → 看涨引力'
        elif z_score < self.BEARISH_THRESHOLD:
            interpretation = 'bearish'
            detail = f'Max Pain显著低于开盘价 (z={z_score:.2f}) → 看跌引力'
        else:
            interpretation = 'neutral'
            detail = f'Max Pain接近开盘价 (z={z_score:.2f}) → 中性'

        return {
            'z_score': round(z_score, 3),
            'interpretation': interpretation,
            'strength': round(abs(z_score), 2),
            'detail': detail,
            'max_pain': max_pain,
            'open_price': open_price,
            'expected_move': expected_move,
        }
