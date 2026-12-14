#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CompressionEngine — 价格压缩引擎

物理定律：横有多长，竖有多高。
在突破发生之前，通过量化 ATR 收缩 + 成交量枯竭 + Bollinger 带宽收窄，
识别"蓄力"状态，输出 compression_score (0-100)。

当 compression_score > 75 时，系统进入 Armed（待命）状态：
  - 只做 Setup（布防），绝不入场
  - 等待 Trigger 扣动扳机

输入：过去 20 根 1 分钟 K 线数据
输出：compression_score + 若干维度分项
"""

import numpy as np
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, field


@dataclass
class CompressionResult:
    """压缩检测结果"""
    score: float = 0.0               # 综合压缩评分 (0-100)
    armed: bool = False              # 是否进入Armed待命状态
    range_contraction: float = 1.0   # 振幅收缩比 (<0.6=高度压缩)
    volume_dry_up: float = 1.0       # 成交量枯竭比 (<0.7=缩量极致)
    bollinger_squeeze: float = 0.5   # Bollinger带宽分位 (0-1, 越低越压缩)
    detail: str = ""                 # 诊断文本
    breakout_direction_bias: Optional[str] = None  # 'up'/'down'/None 能量积蓄方向


class CompressionEngine:
    """
    压缩引擎 — 量化蓄力-爆发物理模型。

    核心公式:
      Range_Contraction = 近5根平均振幅 / 前15根平均振幅
      Volume_Dry_Up     = 近3根平均量 / 前20根平均量
      Bollinger_Squeeze = 当前BB带宽在20日历史中的分位

    评分权重:
      Range Contraction: 50%
      Volume Dry-Up:     30%
      Bollinger Squeeze: 20%
    """

    def __init__(self, contraction_threshold: float = 75.0):
        """
        Args:
            contraction_threshold: 进入Armed状态的综合评分阈值 (默认75)
        """
        self.threshold = contraction_threshold
        self._bb_width_history: List[float] = []  # Bollinger带宽历史
        self._scores_history: List[float] = []    # 评分历史（用于趋势判断）

    def evaluate(self,
                 bars: List[Dict],
                 closes: Optional[List[float]] = None,
                 sma20: Optional[float] = None) -> CompressionResult:
        """
        评估当前K线序列的压缩状态。

        Args:
            bars: 最近20根1分钟K线 [{'high','low','close','open','volume'}, ...]
            closes: 收盘价列表（如果bars不完整则使用此独立序列）
            sma20: 20周期均线（用于Bollinger计算）

        Returns:
            CompressionResult 包含综合评分和分项指标
        """
        result = CompressionResult()

        if len(bars) < 15:
            result.detail = f"数据不足(需≥15根, 当前{len(bars)}根)"
            return result

        recent_n = min(5, len(bars))
        older_n = min(15, len(bars) - recent_n)
        bars_recent = bars[-recent_n:]
        bars_older = bars[-recent_n-older_n:-recent_n] if len(bars) > recent_n else bars[:older_n]

        if not bars_older or not bars_recent:
            result.detail = "数据窗口不足"
            return result

        # ===== 维度1: Range Contraction (振幅收缩) — 权重50% =====
        amp_recent = np.mean([b['high'] - b['low'] for b in bars_recent])
        amp_older = np.mean([b['high'] - b['low'] for b in bars_older])
        if amp_older > 0:
            result.range_contraction = amp_recent / amp_older
        else:
            result.range_contraction = 1.0

        # 收缩得分: 越接近0分位越高
        # RC < 0.4 → 100分, RC在0.4-1.0线性映射, RC > 1.0 → 0分
        rc = result.range_contraction
        if rc <= 0.4:
            rc_score = 100.0
        elif rc >= 1.0:
            rc_score = 0.0
        else:
            rc_score = (1.0 - rc) / 0.6 * 100.0  # 线性映射 [0.4,1.0]→[100,0]

        # ===== 维度2: Volume Dry-Up (成交量枯竭) — 权重30% =====
        vol_recent = np.mean([b['volume'] for b in bars_recent])
        vol_older = np.mean([b['volume'] for b in bars[-20:] if b['volume'] > 0]) if len(bars) >= 20 else np.mean([b['volume'] for b in bars])

        if vol_older > 0:
            result.volume_dry_up = vol_recent / vol_older
        else:
            result.volume_dry_up = 1.0

        # 枯竭得分: 越接近0分位越高
        vd = result.volume_dry_up
        if vd <= 0.4:
            vd_score = 100.0
        elif vd >= 1.0:
            vd_score = 0.0
        else:
            vd_score = (1.0 - vd) / 0.6 * 100.0

        # ===== 维度3: Bollinger Band Squeeze (带宽收窄) — 权重20% =====
        if closes is None or sma20 is None:
            # 从bars提取closes
            if closes is None:
                closes = [b['close'] for b in bars]
            if sma20 is None:
                sma20 = np.mean(closes[-20:]) if len(closes) >= 20 else np.mean(closes)

        if len(closes) >= 20 and sma20 and sma20 > 0:
            std = np.std(closes[-20:])
            bb_upper = sma20 + 2 * std
            bb_lower = sma20 - 2 * std
            bb_width = (bb_upper - bb_lower) / sma20  # 归一化带宽

            self._bb_width_history.append(bb_width)
            if len(self._bb_width_history) > 100:
                self._bb_width_history = self._bb_width_history[-100:]

            if len(self._bb_width_history) >= 20:
                # 计算当前带宽在20日历史中的分位
                history = self._bb_width_history[-20:]
                rank = sum(1 for w in history if w <= bb_width)
                result.bollinger_squeeze = rank / len(history)
                # 分位越低越压缩 → 得分越高
                bs = result.bollinger_squeeze
                if bs <= 0.05:
                    bs_score = 100.0
                elif bs >= 0.5:
                    bs_score = 0.0
                else:
                    bs_score = (0.5 - bs) / 0.45 * 100.0
            else:
                result.bollinger_squeeze = 0.5
                bs_score = 50.0  # 数据不足给中间分
        else:
            result.bollinger_squeeze = 0.5
            bs_score = 50.0

        # ===== 综合评分 =====
        result.score = rc_score * 0.50 + vd_score * 0.30 + bs_score * 0.20
        result.armed = result.score >= self.threshold

        # ===== 方向偏向检测 =====
        # 压缩期间价格微涨→积蓄上行能量；微跌→积蓄下行能量
        if len(closes) >= 10 and closes[-1] > 0:
            recent_slope = (closes[-1] - closes[-10]) / closes[-10]
            if abs(recent_slope) < 0.001:
                result.breakout_direction_bias = None  # 真正压缩，无方向偏向
            elif recent_slope > 0:
                result.breakout_direction_bias = 'up'
            else:
                result.breakout_direction_bias = 'down'

        # ===== 诊断文本 =====
        parts = [
            f"RC={result.range_contraction:.2f}({rc_score:.0f})",
            f"VD={result.volume_dry_up:.2f}({vd_score:.0f})",
            f"BS={result.bollinger_squeeze:.2f}({bs_score:.0f})",
        ]
        armed = "ARMED" if result.armed else "IDLE"
        bias = f" bias:{result.breakout_direction_bias}" if result.breakout_direction_bias else ""
        result.detail = f"[{armed}] score={result.score:.0f} | {' '.join(parts)}{bias}"

        # 记录评分历史
        self._scores_history.append(result.score)
        if len(self._scores_history) > 100:
            self._scores_history = self._scores_history[-100:]

        return result

    def get_score_trend(self, lookback: int = 5) -> str:
        """获取压缩评分的趋势方向 ('rising', 'falling', 'stable')"""
        if len(self._scores_history) < lookback:
            return 'stable'
        recent = self._scores_history[-lookback:]
        if recent[-1] > recent[0] + 5:
            return 'rising'
        elif recent[-1] < recent[0] - 5:
            return 'falling'
        return 'stable'

    def reset(self):
        """重置日内状态"""
        self._bb_width_history = []
        self._scores_history = []
