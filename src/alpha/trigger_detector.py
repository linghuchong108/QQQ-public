#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TriggerDetector — 微观加速度触发器

替代原有的 _detect_realtime_breakout，不再看K线突破，
而是基于 Tick 流的二阶导数（加速度）检测爆发的瞬间。

核心理念:
  价格突破K线高低点是"事后确认"（Lagging）。
  真正的Alpha来自Tick级别的加速度变化——在突破发生前0.5-1秒捕捉。

输入：最近N个Tick的 (price, volume, timestamp)
输出：trigger_signal (方向 + 置信度 + 时间戳)

触发条件:
  - 价格二阶导数 V2 > 0（正加速度）
  - 价格一阶导数 V1 连续3次递增
  - 当前成交量Tick > 前5个Tick均量 × 3（放量爆发）
"""

import time
from typing import List, Optional, Dict, Tuple
from dataclasses import dataclass, field
from collections import deque
import numpy as np


@dataclass
class TickRecord:
    """单个Tick记录"""
    price: float
    volume: int
    timestamp: float  # Unix时间戳


@dataclass
class TriggerSignal:
    """触发信号"""
    direction: Optional[str] = None   # 'call' / 'put' / None
    price: float = 0.0
    confidence: float = 0.0           # 0-1 置信度
    acceleration_score: float = 0.0   # 加速度得分
    velocity_score: float = 0.0       # 速度得分
    volume_score: float = 0.0         # 量能得分
    timestamp: float = 0.0            # Unix时间戳（毫秒级精度）
    active: bool = False              # 是否触发
    detail: str = ""


@dataclass
class VelocityState:
    """速度/加速度状态（内部使用）"""
    v1: float = 0.0          # 一阶导数 (price_t - price_t-1)
    v2: float = 0.0          # 二阶导数 (v1_t - v1_t-1)
    v1_history: List[float] = field(default_factory=list)  # 最近N个V1值


class TriggerDetector:
    """
    微观加速度触发器。

    使用Tick缓存检测爆发瞬间：
    1. 计算价格二阶导数（加速度）
    2. 连续速度递增确认
    3. 成交量爆发确认
    """

    def __init__(self,
                 tick_cache_size: int = 20,
                 acceleration_window: int = 3,
                 volume_burst_mult: float = 3.0,
                 cooldown_seconds: float = 30.0,
                 min_confidence: float = 0.6):
        """
        Args:
            tick_cache_size: Tick缓存数量
            acceleration_window: 加速度检测窗口（连续多少个V1递增）
            volume_burst_mult: 量能爆发倍数
            cooldown_seconds: 同方向冷却时间（秒）
            min_confidence: 最低置信度阈值
        """
        self.tick_cache: deque = deque(maxlen=tick_cache_size)
        self.accel_window = acceleration_window
        self.vol_burst_mult = volume_burst_mult
        self.cooldown_sec = cooldown_seconds
        self.min_confidence = min_confidence

        # 方向冷却
        self._last_trigger_time: Dict[str, float] = {'call': 0, 'put': 0}

        # V1/V2状态缓存
        self._v1_cache: List[float] = []
        self._v2_cache: List[float] = []

    def on_tick(self, price: float, volume: int, timestamp: Optional[float] = None) -> TriggerSignal:
        """
        处理一个新Tick，返回是否触发信号。

        Args:
            price: 最新成交价
            volume: 该Tick成交量
            timestamp: Unix时间戳（None则自动生成）

        Returns:
            TriggerSignal 对象
        """
        if timestamp is None:
            timestamp = time.time()

        self.tick_cache.append(TickRecord(
            price=price,
            volume=volume,
            timestamp=timestamp
        ))

        return self.evaluate(price, timestamp)

    def evaluate(self, current_price: float, current_time: float) -> TriggerSignal:
        """
        评估当前Tick是否满足触发条件。

        核心逻辑:
          1. 计算 V1（速度） = price_t - price_t-1
          2. 计算 V2（加速度）= V1_t - V1_t-1
          3. 检查 V2 > 0 且 V1 连续递增
          4. 检查成交量爆发
        """
        result = TriggerSignal(
            price=current_price,
            timestamp=current_time,
        )

        ticks = list(self.tick_cache)
        if len(ticks) < 4:
            result.detail = f"Tick不足({len(ticks)}<4)"
            return result

        prices = [t.price for t in ticks]

        # ===== 1. 计算速度 V1 =====
        v1_latest = prices[-1] - prices[-2] if len(prices) >= 2 else 0

        self._v1_cache.append(v1_latest)
        if len(self._v1_cache) > 50:
            self._v1_cache = self._v1_cache[-50:]

        # ===== 2. 计算加速度 V2 =====
        v2_latest = 0.0
        if len(self._v1_cache) >= 2:
            v2_latest = self._v1_cache[-1] - self._v1_cache[-2]

        self._v2_cache.append(v2_latest)
        if len(self._v2_cache) > 50:
            self._v2_cache = self._v2_cache[-50:]

        # ===== 3. 检查连续速度递增/递减（双向加速度）=====
        accel_ok = False
        accel_score = 0.0
        direction = None

        if len(self._v1_cache) >= self.accel_window + 1:
            recent_v1 = self._v1_cache[-self.accel_window-1:]

            # 正向加速度：V1连续递增且V2>0 → call
            increasing = all(recent_v1[i] > recent_v1[i-1] for i in range(1, len(recent_v1)))
            # 负向加速度：V1连续递减(越来越负)且V2<0 → put
            decreasing = all(recent_v1[i] < recent_v1[i-1] for i in range(1, len(recent_v1)))

            if increasing and v2_latest > 0:
                accel_ok = True
                direction = 'call'
                if prices[-1] > 0:
                    accel_score = min(1.0, abs(v2_latest) / prices[-1] * 10000)
            elif decreasing and v2_latest < 0:
                accel_ok = True
                direction = 'put'
                if prices[-1] > 0:
                    accel_score = min(1.0, abs(v2_latest) / prices[-1] * 10000)

        if not accel_ok:
            result.detail = "V2不满足: 连续递增失败"
            return result

        # ===== 4. 成交量爆发检查 =====
        vol_scores = []
        recent_vols = [t.volume for t in ticks[-self.accel_window:]]
        older_vols = [t.volume for t in ticks[-self.accel_window*2:-self.accel_window]] if len(ticks) >= self.accel_window*2 else [t.volume for t in ticks[:-self.accel_window]]

        if len(older_vols) >= 1 and len(recent_vols) >= 1:
            recent_vol_avg = np.mean(recent_vols)
            older_vol_avg = np.mean(older_vols) if older_vols else recent_vol_avg

            if older_vol_avg > 0:
                vol_ratio = recent_vol_avg / older_vol_avg
                if vol_ratio >= self.vol_burst_mult:
                    vol_scores.append(1.0)
                elif vol_ratio >= self.vol_burst_mult * 0.7:
                    vol_scores.append(0.7)
                elif vol_ratio >= self.vol_burst_mult * 0.5:
                    vol_scores.append(0.4)
                else:
                    vol_scores.append(0.0)
            else:
                vol_scores.append(0.5)
        else:
            vol_scores.append(0.5)

        # 当前Tick量 vs 前5个Tick均量
        if len(ticks) >= 5:
            prev_5_avg = np.mean([t.volume for t in ticks[-6:-1]])
            cur_tick_vol = ticks[-1].volume if ticks else 0
            if prev_5_avg > 0 and cur_tick_vol > prev_5_avg * self.vol_burst_mult:
                vol_scores.append(1.0)
            else:
                vol_scores.append(0.0)

        volume_score = np.mean(vol_scores) if vol_scores else 0.0

        # ===== 5. 速度方向得分 =====
        velocity_score = 0.0
        if len(self._v1_cache) >= 3:
            recent_v1_vals = self._v1_cache[-3:]
            if direction == 'call':
                velocity_score = min(1.0, sum(1 for v in recent_v1_vals if v > 0) / 3.0)
            elif direction == 'put':
                velocity_score = min(1.0, sum(1 for v in recent_v1_vals if v < 0) / 3.0)

        # ===== 6. 综合置信度 =====
        result.direction = direction
        result.acceleration_score = accel_score
        result.velocity_score = velocity_score
        result.volume_score = volume_score

        # 加权综合
        result.confidence = (
            accel_score * 0.40 +
            velocity_score * 0.25 +
            volume_score * 0.35
        )

        result.active = result.confidence >= self.min_confidence

        # 冷却检查
        if result.active and direction:
            now = time.time()
            last = self._last_trigger_time.get(direction, 0)
            if now - last < self.cooldown_sec:
                result.active = False
                result.detail = f"{direction}冷却中({now-last:.1f}s<{self.cooldown_sec}s)"
                return result
            self._last_trigger_time[direction] = now

        if result.active:
            result.detail = (
                f"[TRIGGER] {direction.upper()} "
                f"acc={accel_score:.2f} vel={velocity_score:.2f} "
                f"vol={volume_score:.2f} conf={result.confidence:.2f}"
            )
        else:
            result.detail = (
                f"conf={result.confidence:.2f}<{self.min_confidence} "
                f"(acc={accel_score:.2f} vel={velocity_score:.2f} vol={volume_score:.2f})"
            )

        return result

    def get_tick_prices(self) -> List[float]:
        """获取缓存的Tick价格序列"""
        return [t.price for t in self.tick_cache]

    def get_tick_volumes(self) -> List[int]:
        """获取缓存的Tick成交量序列"""
        return [t.volume for t in self.tick_cache]

    def reset(self):
        """重置日内状态"""
        self.tick_cache.clear()
        self._v1_cache.clear()
        self._v2_cache.clear()
        self._last_trigger_time = {'call': 0, 'put': 0}
