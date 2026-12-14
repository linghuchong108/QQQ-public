#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gamma Exposure (GEX) Calculator

Total GEX > 0 → oscillating mode (dealers stabilize)
Total GEX < 0 → trending mode (dealers amplify)
Gamma Flip → strike where GEX crosses zero (key support/resistance)
"""

import logging
from typing import Dict, List, Any, Optional

logger = logging.getLogger(__name__)


class GammaExposureCalculator:
    """Gamma Exposure 计算器"""

    def __init__(self, price_bands: int = 50):
        """
        Args:
            price_bands: 价格范围 ±price_bands 美元（从当前价算起）
        """
        self.price_bands = price_bands

    def calculate(self, spot_price: float,
                  option_chain: Dict[float, Dict]) -> Dict[str, Any]:
        """
        计算总 GEX

        Args:
            spot_price: 当前标的现货价格
            option_chain: 期权链数据，格式：
                {strike: {
                    'call': {'gamma': float, 'open_interest': int, 'volume': int},
                    'put':  {'gamma': float, 'open_interest': int, 'volume': int}
                }}

        Returns:
            dict 包含 total_gex, mode, interpretation, flip_price, gex_profile
        """
        if not option_chain:
            logger.warning("[GEX] 期权链为空，返回默认值")
            return self._default_result()

        total_gex = 0.0
        gex_by_strike: List[Dict] = []
        strikes_in_range = 0

        for strike, data in option_chain.items():
            if abs(strike - spot_price) > self.price_bands:
                continue
            strikes_in_range += 1

            call_gamma = data.get('call', {}).get('gamma', 0.0) or 0.0
            call_oi = data.get('call', {}).get('open_interest', 0) or 0
            call_gex = call_gamma * call_oi * spot_price * 100

            put_gamma = data.get('put', {}).get('gamma', 0.0) or 0.0
            put_oi = data.get('put', {}).get('open_interest', 0) or 0
            put_gex = put_gamma * put_oi * spot_price * 100

            strike_gex = call_gex - put_gex
            total_gex += strike_gex
            gex_by_strike.append({
                'strike': strike,
                'gex': round(strike_gex, 2),
                'call_gex': round(call_gex, 2),
                'put_gex': round(put_gex, 2),
            })

        if strikes_in_range == 0:
            logger.warning("[GEX] 价格范围内无有效行权价数据")
            return self._default_result()

        # 判断市场模式
        gex_pct = (total_gex / max(abs(total_gex), 1))  # 归一化符号
        if total_gex > 0:
            mode = 'oscillating'
            interpretation = '正Gamma → 做市商对冲抑制波动，倾向震荡'
        else:
            mode = 'trending'
            interpretation = '负Gamma → 做市商对冲放大波动，倾向趋势'

        # 找 Gamma Flip 价位（GEX 过零处）
        flip_price = self._find_gamma_flip(gex_by_strike)

        return {
            'total_gex': round(total_gex, 2),
            'mode': mode,
            'interpretation': interpretation,
            'flip_price': flip_price,
            'gex_strength': 'strong' if abs(total_gex) > 500_000 else 'moderate',
            'gex_profile': sorted(gex_by_strike, key=lambda x: x['strike']),
        }

    def _find_gamma_flip(self, gex_by_strike: List[Dict]) -> Optional[float]:
        """找到 Gamma 从正转负或负转正的价位"""
        sorted_gex = sorted(gex_by_strike, key=lambda x: x['strike'])
        for i in range(len(sorted_gex) - 1):
            g0, g1 = sorted_gex[i]['gex'], sorted_gex[i + 1]['gex']
            # g0 > 0 and g1 < 0 → 阻力 (Gamma 从正变负)
            # g0 < 0 and g1 > 0 → 支撑 (Gamma 从负变正)
            if g0 * g1 < 0:
                flip = round((sorted_gex[i]['strike'] + sorted_gex[i + 1]['strike']) / 2, 2)
                return flip
        return None

    def _default_result(self) -> Dict[str, Any]:
        return {
            'total_gex': 0.0,
            'mode': 'unknown',
            'interpretation': '数据不足，无法计算 GEX',
            'flip_price': None,
            'gex_strength': 'unknown',
            'gex_profile': [],
        }
