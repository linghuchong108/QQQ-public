#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
StructureBreakoutEngine — 结构突破引擎 (PATCH V10.1)

核心理念：
  在单边下跌趋势中，捕捉"Higher Low + 缩量回踩 + 突破前高"的经典反转形态。
  对应 2026-07-07 705.4 场景：低点704.9→反弹708.5→缩量回踩705.4→突破708.5

输入：1分钟K线列表（每个元素含 open/high/low/close/volume）
输出：检测到结构突破时返回 (True, entry_price, stop_loss, confidence)
"""

import numpy as np
from typing import List, Dict, Tuple


class StructureBreakoutEngine:
    """结构突破检测引擎"""

    def __init__(self):
        self.swing_low = None
        self.swing_high = None

    def reset(self):
        """日初重置"""
        self.swing_low = None
        self.swing_high = None

    def detect_bullish_breakout(self, candles: List[Dict]) -> Tuple[bool, float, float, int]:
        """
        检测 Higher Low + 缩量回踩 + 突破前高 形态。

        参数:
            candles: 1分钟K线列表，每个元素是 {'open','high','low','close','volume'}

        返回:
            (is_setup, entry_price, stop_loss, confidence)
            is_setup=False 时后续值无效
        """
        if len(candles) < 10:
            return False, 0.0, 0.0, 0

        # 最近10根K线的高低点（不含最新一根作为当前检测）
        recent_low = min(c['low'] for c in candles[-10:-1])
        recent_high = max(c['high'] for c in candles[-10:-1])
        current = candles[-1]

        # 1. 当前价格必须高于近期低点（形成Higher Low）
        if current['close'] <= recent_low * 1.001:
            return False, 0.0, 0.0, 0

        # 2. 回踩必须缩量（量能 < 反弹均量的70%）
        vol_breakout = sum(c['volume'] for c in candles[-6:-1]) / 5
        vol_pullback = current['volume']
        if vol_pullback > vol_breakout * 0.7:
            return False, 0.0, 0.0, 0  # 放量回踩，说明抛压仍在

        # 3. 当前价格突破近期高点（突破确认）
        if current['close'] > recent_high:
            stop_loss = recent_low * 0.998  # 放在近期低点稍下方
            confidence = 70

            # 额外加分项：实体阳线突破
            if current['close'] - current['open'] > 0.001 * current['open']:
                confidence += 15
            # 极度缩量回踩再加分
            if vol_pullback < vol_breakout * 0.4:
                confidence += 10

            return True, current['close'], stop_loss, min(100, confidence)

        # 尚未突破，但结构形态存在
        # 记录当前的swing point用于后续判断
        if current['low'] < (self.swing_low or float('inf')):
            self.swing_low = current['low']
        if current['high'] > (self.swing_high or 0):
            self.swing_high = current['high']

        return False, 0.0, 0.0, 0
