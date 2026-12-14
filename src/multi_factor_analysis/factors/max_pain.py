#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Max Pain (最大痛点) 计算器 — 支持加权 OI

基础逻辑：
Max Pain = 总期权买方亏损最小的行权价
对于每个行权价：Pain = Call端价内价值 + Put端价内价值

加权改进：使用 0.7*OI + 0.3*Volume 作为权重，降低到期前老仓位的干扰
"""

import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


class MaxPainCalculator:
    """最大痛点计算器（支持加权OI）"""

    def __init__(self, oi_weight: float = 0.7, vol_weight: float = 0.3):
        """
        Args:
            oi_weight: Open Interest 权重
            vol_weight: Volume 权重
        """
        self.oi_weight = oi_weight
        self.vol_weight = vol_weight

    def calculate(self, spot_price: float,
                  option_chain: Dict[float, Dict]) -> Dict[str, Any]:
        """
        计算 Max Pain

        Args:
            spot_price: 当前标的现货价格
            option_chain: 期权链数据 {strike: {call/put: {open_interest, volume}}}

        Returns:
            dict: max_pain, distance_pct, direction, strength, pain_curve
        """
        if not option_chain:
            logger.warning("[MaxPain] 期权链为空")
            return self._default_result()

        strikes = sorted(option_chain.keys())
        pain_values = []

        for strike in strikes:
            call_data = option_chain[strike].get('call', {})
            put_data = option_chain[strike].get('put', {})

            call_weighted_oi = self._get_weighted_oi(call_data)
            put_weighted_oi = self._get_weighted_oi(put_data)

            pain = self._calculate_pain(strike, spot_price,
                                        call_weighted_oi, put_weighted_oi)
            pain_values.append((strike, pain))

        if not pain_values:
            return self._default_result()

        # Max Pain = pain 最小的行权价
        max_pain_strike = min(pain_values, key=lambda x: x[1])[0]
        distance = spot_price - max_pain_strike
        distance_pct = (distance / spot_price) * 100 if spot_price else 0

        # 方向：价格高于 Max Pain → 看涨引力
        direction = 'bullish' if distance_pct > 0 else 'bearish'
        # 强度：偏离百分比（但不超过合理上限）
        strength = min(abs(distance_pct), 5.0)

        return {
            'max_pain': max_pain_strike,
            'distance_pct': round(distance_pct, 2),
            'direction': direction,
            'strength': round(strength, 2),
            'spot_price': spot_price,
            'distance_abs': round(distance, 2),
        }

    def _get_weighted_oi(self, data: Dict) -> float:
        """计算加权 OI"""
        oi = data.get('open_interest', 0) or 0
        vol = data.get('volume', 0) or 0
        return self.oi_weight * oi + self.vol_weight * vol

    def _calculate_pain(self, strike: float, spot: float,
                        call_oi_weighted: float,
                        put_oi_weighted: float) -> float:
        """
        计算某个行权价的 pain value
        买方损失 = 内在价值 × OI
        """
        # Call 买方损失：当 spot > strike 时，买方有内在价值
        call_intrinsic = max(spot - strike, 0)
        # Put 买方损失：当 spot < strike 时，买方有内在价值
        put_intrinsic = max(strike - spot, 0)

        return call_intrinsic * call_oi_weighted + put_intrinsic * put_oi_weighted

    def _default_result(self) -> Dict[str, Any]:
        return {
            'max_pain': 0.0,
            'distance_pct': 0.0,
            'direction': 'neutral',
            'strength': 0.0,
            'spot_price': 0.0,
            'distance_abs': 0.0,
        }
