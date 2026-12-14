#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
趋势过滤器 — VWAP + 价格结构

VWAP: 日内成交量加权均价，机构定价基准
价格结构: HH/HL (higher highs/higher lows) 或 LL/LH (lower lows/lower highs)

组合判断：
- VWAP上方 + HH/HL → 强势上升趋势
- VWAP上方 + 无结构 → 弱势偏多
- VWAP下方 + LL/LH → 强势下降趋势
- VWAP下方 + 无结构 → 弱势偏空
"""

import logging
from typing import Dict, List, Any

logger = logging.getLogger(__name__)


class TrendFilter:
    """动态趋势过滤器"""

    def __init__(self, vwap_lookback: int = 20, structure_lookback: int = 5):
        """
        Args:
            vwap_lookback: VWAP 回溯周期（K线数）
            structure_lookback: 价格结构判断回溯 K线数
        """
        self.vwap_lookback = vwap_lookback
        self.structure_lookback = structure_lookback

    def calculate(self, price_data: List[Dict], vwap: float = None) -> Dict[str, Any]:
        """
        判断趋势方向

        Args:
            price_data: 价格数据列表，每项含 open/high/low/close
            vwap: 当前 VWAP 值（自动计算则为 None）

        Returns:
            dict: trend, strength, above_vwap, vwap, current_price, details
        """
        if not price_data or len(price_data) < self.structure_lookback + 1:
            logger.warning("[TrendFilter] 价格数据不足")
            return self._default_result()

        current_price = price_data[-1]['close']

        # 计算 VWAP（如果未提供）
        if vwap is None:
            vwap = self._calculate_vwap(price_data)

        above_vwap = current_price > vwap

        # 价格结构判断（最近 structure_lookback 根K线）
        lookback = min(self.structure_lookback + 1, len(price_data))
        recent = price_data[-lookback:]
        highs = [p['high'] for p in recent]
        lows = [p['low'] for p in recent]

        # HH/HL: 最后低点 > 第一个低点 AND 最后高点 > 第一个高点
        hh_hl = highs[-1] > highs[0] and lows[-1] > lows[0]
        # LL/LH: 最后高点 < 第一个高点 AND 最后低点 < 第一个低点
        ll_lh = highs[-1] < highs[0] and lows[-1] < lows[0]

        # 组合判断
        if above_vwap and hh_hl:
            trend = 'bullish'
            strength = 'strong'
            summary = '强势上升趋势 — VWAP上方 + HH/HL结构'
        elif above_vwap and not hh_hl:
            trend = 'bullish'
            strength = 'weak'
            summary = '弱势偏多 — VWAP上方但无上涨结构'
        elif not above_vwap and ll_lh:
            trend = 'bearish'
            strength = 'strong'
            summary = '强势下降趋势 — VWAP下方 + LL/LH结构'
        elif not above_vwap and not ll_lh:
            trend = 'bearish'
            strength = 'weak'
            summary = '弱势偏空 — VWAP下方但无下跌结构'
        else:
            trend = 'neutral'
            strength = 'neutral'
            summary = '趋势不明朗'

        return {
            'trend': trend,
            'strength': strength,
            'above_vwap': above_vwap,
            'vwap': round(vwap, 2),
            'current_price': current_price,
            'summary': summary,
            'hh_hl': hh_hl,
            'll_lh': ll_lh,
        }

    def _calculate_vwap(self, price_data: List[Dict]) -> float:
        """计算 VWAP（典型价格 × 成交量加权）"""
        total_pv = 0.0
        total_vol = 0.0
        lookback = min(self.vwap_lookback, len(price_data))
        for p in price_data[-lookback:]:
            typical_price = (p['high'] + p['low'] + p['close']) / 3
            vol = p.get('volume', 0) or 0
            total_pv += typical_price * vol
            total_vol += vol
        return total_pv / total_vol if total_vol > 0 else price_data[-1]['close']

    def _default_result(self) -> Dict[str, Any]:
        return {
            'trend': 'neutral',
            'strength': 'neutral',
            'above_vwap': False,
            'vwap': 0.0,
            'current_price': 0.0,
            'summary': '数据不足，无法判断趋势',
            'hh_hl': False,
            'll_lh': False,
        }

    def calculate_single_ticker(self, ticker: str, price_data: List[Dict],
                                vwap: float = None) -> Dict[str, Any]:
        """单个股票趋势（外部调用用）"""
        result = self.calculate(price_data, vwap)
        result['ticker'] = ticker
        return result
