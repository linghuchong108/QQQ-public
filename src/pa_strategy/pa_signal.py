# -*- coding: utf-8 -*-
"""PA-Strategy v1.1 信号检测器"""
from typing import Optional, Dict, List, Tuple
from datetime import datetime
from .pa_config import PAConfig
import math


class KeyLevels:
    """关键价位容器"""
    __slots__ = ("vwap", "open_price", "swing_high", "swing_low",
                 "range_high", "range_low")

    def __init__(self):
        self.vwap = 0.0
        self.open_price = 0.0
        self.swing_high = 0.0
        self.swing_low = 0.0
        self.range_high = 0.0
        self.range_low = 0.0


class PASignalDetector:
    """信号检测器"""

    # market structure
    STRUCT_UP = "uptrend"
    STRUCT_DOWN = "downtrend"
    STRUCT_RANGE = "ranging"

    def __init__(self, cfg: PAConfig):
        self.cfg = cfg
        self.bars: List[Dict] = []        # 最近K线 (list of dict)
        self.levels = KeyLevels()
        self.structure: str = self.STRUCT_RANGE
        self._vwap_cum_tp_vol = 0.0
        self._vwap_cum_vol = 0.0
        # [Fix#3] 方向稳定性跟踪
        self._signal_history: List[tuple] = []  # [(timestamp, direction), ...]
        self._direction_cooldown_until: Optional[datetime] = None

    # ------------------------------------------------------------------ #
    #  K线更新
    # ------------------------------------------------------------------ #
    def on_bar(self, bar: Dict, bar_index: int = 0):
        """
        接收新完成的1min K线
        bar: {open, high, low, close, volume, time}
        bar_index: 日内第几根 (0-based)
        """
        self.bars.append(bar)
        max_keep = max(self.cfg.structure_lookback + 10, 60)
        if len(self.bars) > max_keep:
            self.bars = self.bars[-max_keep:]

        # VWAP
        tp = (bar["high"] + bar["low"] + bar["close"]) / 3.0
        self._vwap_cum_tp_vol += tp * bar["volume"]
        self._vwap_cum_vol += bar["volume"]
        if self._vwap_cum_vol > 0:
            self.levels.vwap = self._vwap_cum_tp_vol / self._vwap_cum_vol

        # open_price (第一根)
        if bar_index == 0:
            self.levels.open_price = bar["open"]

        # 更新结构 & swing
        self._update_structure()
        self._update_range()

    def _update_range(self):
        """最近5根K线高低点"""
        recent = self.bars[-5:]
        if recent:
            self.levels.range_high = max(b["high"] for b in recent)
            self.levels.range_low = min(b["low"] for b in recent)

    # ------------------------------------------------------------------ #
    #  市场结构判定
    # ------------------------------------------------------------------ #
    def _update_structure(self):
        lookback = self.cfg.structure_lookback
        sl = self.cfg.swing_lookback
        if len(self.bars) < lookback:
            return

        seg = self.bars[-lookback:]
        swing_highs, swing_lows = self._find_swings(seg, sl)
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            self.structure = self.STRUCT_RANGE
            return

        h1, h2 = swing_highs[-2], swing_highs[-1]
        l1, l2 = swing_lows[-2], swing_lows[-1]

        if h2 > h1 and l2 > l1:
            self.structure = self.STRUCT_UP
        elif h2 < h1 and l2 < l1:
            self.structure = self.STRUCT_DOWN
        else:
            self.structure = self.STRUCT_RANGE

        self.levels.swing_high = h2
        self.levels.swing_low = l2

    def _find_swings(self, bars: List[Dict], sl: int):
        highs, lows = [], []
        for i in range(sl, len(bars) - sl):
            hi = bars[i]["high"]
            lo = bars[i]["low"]
            is_high = all(bars[j]["high"] <= hi for j in range(i - sl, i + sl + 1) if j != i)
            is_low = all(bars[j]["low"] >= lo for j in range(i - sl, i + sl + 1) if j != i)
            if is_high:
                highs.append(hi)
            if is_low:
                lows.append(lo)
        return highs, lows

    # ------------------------------------------------------------------ #
    #  均量 / 振幅
    # ------------------------------------------------------------------ #
    def _vol_avg(self, n: int = 5) -> float:
        recent = self.bars[-n:]
        if not recent:
            return 0
        return sum(b["volume"] for b in recent) / len(recent)

    def _avg_amplitude(self, n: int = 20) -> float:
        recent = self.bars[-n:]
        if not recent:
            return 0
        amps = []
        for b in recent:
            if b["open"] > 0:
                amps.append((b["high"] - b["low"]) / b["open"])
        return sum(amps) / len(amps) if amps else 0

    def _body_pct(self, bar: Dict) -> float:
        if bar["open"] <= 0:
            return 0
        return abs(bar["close"] - bar["open"]) / bar["open"]

    # ------------------------------------------------------------------ #
    #  防毛刺核心
    # ------------------------------------------------------------------ #
    def _shadow_ok(self, bar: Dict, at_key_level: bool = False) -> bool:
        body = abs(bar["close"] - bar["open"])
        if body <= 0:
            return False
        upper = bar["high"] - max(bar["open"], bar["close"])
        lower = min(bar["open"], bar["close"]) - bar["low"]
        ratio = self.cfg.key_level_shadow_ratio if at_key_level else self.cfg.max_shadow_to_body_ratio
        return (upper / body <= ratio) and (lower / body <= ratio)

    def _stall_ok(self, bar: Dict) -> bool:
        """True=通过，False=滞涨滞跌（拒绝）"""
        vol_avg = self._vol_avg()
        if vol_avg <= 0:
            return True
        body = abs(bar["close"] - bar["open"])
        amp = self._avg_amplitude()
        if bar["volume"] > vol_avg * self.cfg.stall_volume_ratio:
            if body < amp * 0.5 * bar.get("open", 1):
                return False
        return True

    def _low_vol_ok(self) -> bool:
        """True=波动足够，False=低波动暂停"""
        return self._avg_amplitude() >= self.cfg.min_amplitude

    def _at_key_level(self, price: float) -> bool:
        """价格是否在关键位 ±0.05% 内"""
        levels = [self.levels.vwap, self.levels.open_price,
                  self.levels.swing_high, self.levels.swing_low,
                  self.levels.range_high, self.levels.range_low]
        for lv in levels:
            if lv > 0 and abs(price - lv) / lv <= 0.0005:
                return True
        return False

    def _distance_to_nearest_key(self, price: float) -> float:
        """到最近关键位的距离比例"""
        levels = [self.levels.vwap, self.levels.open_price,
                  self.levels.swing_high, self.levels.swing_low,
                  self.levels.range_high, self.levels.range_low]
        min_dist = 1.0
        for lv in levels:
            if lv > 0:
                d = abs(price - lv) / lv
                if d < min_dist:
                    min_dist = d
        return min_dist

    # ------------------------------------------------------------------ #
    #  成交量持续性
    # ------------------------------------------------------------------ #
    def _vol_confirm(self, bar: Dict, mult: float = None) -> bool:
        if mult is None:
            mult = self.cfg.volume_mult_confirm
        vol_avg = self._vol_avg()
        return vol_avg <= 0 or bar["volume"] >= vol_avg * mult

    def _vol_confirm_min(self, bar: Dict) -> bool:
        return self._vol_confirm(bar, self.cfg.confirmation_vol_min_ratio)

    # ------------------------------------------------------------------ #
    #  无量行情智能处理
    # ------------------------------------------------------------------ #
    def _is_low_volume(self, bar: Dict) -> bool:
        if not self.cfg.low_volume_enabled:
            return False
        vol_avg = self._vol_avg()
        body_pct = self._body_pct(bar)
        return (vol_avg > 0
                and bar["volume"] < vol_avg * self.cfg.low_volume_ratio
                and body_pct >= self.cfg.low_volume_min_body_pct)

    def _low_volume_trap(self, bar: Dict) -> bool:
        """True=陷阱（拒绝），False=可以继续"""
        # 关键位附近
        if self._distance_to_nearest_key(bar["close"]) < self.cfg.low_volume_keylevel_proximity_penalty:
            return True
        # 震荡+趋势要求
        if self.structure == self.STRUCT_RANGE and self.cfg.low_volume_trend_require:
            return True
        # 影线过长
        if not self._shadow_ok(bar):
            return True
        return False

    def _low_volume_extra_confirm(self) -> bool:
        """检查无量信号的额外确认K线"""
        need = self.cfg.low_volume_extra_confirmation
        if len(self.bars) < need + 1:
            return False
        confirm_bars = self.bars[-(need + 1):-1]  # 信号K线之前的N根
        got_vol_recovery = False
        for cb in confirm_bars:
            if not self._vol_confirm_min(cb):
                return False
            if self._vol_avg() > 0 and cb["volume"] >= self._vol_avg() * self.cfg.confirmation_vol_min_ratio:
                got_vol_recovery = True
            if self._at_key_level(cb["close"]):
                return False
        return got_vol_recovery

    # ------------------------------------------------------------------ #
    #  双K线确认
    # ------------------------------------------------------------------ #
    def _check_confirmation(self, direction: str, confirm_bars_count: int) -> bool:
        """
        检查信号确认K线
        direction: 'call' / 'put'
        confirm_bars_count: 需要的确认K线数
        """
        if confirm_bars_count <= 0:
            return True
        if len(self.bars) < confirm_bars_count + 1:
            return False

        confirm_bars = self.bars[-(confirm_bars_count + 1):-1]
        for cb in confirm_bars:
            if direction == "call":
                if cb["close"] <= cb["open"]:
                    return False
            else:
                if cb["close"] >= cb["open"]:
                    return False
            if not self._vol_confirm_min(cb):
                return False
            if not self._shadow_ok(cb):
                return False
        return True

    # ------------------------------------------------------------------ #
    #  主信号：趋势回踩确认
    # ------------------------------------------------------------------ #
    def detect_main_signal(self, bar_index: int = 0, et_minute: int = 0) -> Optional[Dict]:
        """
        返回 None 或 {direction, low_volume, position_mult, time_stop_mult}
        """
        if len(self.bars) < self.cfg.structure_lookback:
            return None
        if not self._low_vol_ok():
            return None

        bar = self.bars[-1]
        if len(self.bars) < 3:
            return None

        # 时段收紧
        extra_confirm = 0
        vol_mult = self.cfg.volume_mult_confirm
        if self.cfg.opening_extra_confirmation and et_minute < 9 * 60 + 50:
            extra_confirm = self.cfg.opening_extra_bars
            vol_mult = self.cfg.opening_volume_mult
        elif self.cfg.lunch_extra_confirmation and 12 * 60 <= et_minute <= 13 * 60:
            extra_confirm += 1

        # 震荡收紧
        is_ranging = self.structure == self.STRUCT_RANGE
        if is_ranging:
            extra_confirm += 1

        total_confirm = self.cfg.confirmation_bars_main + extra_confirm
        is_lv = self._is_low_volume(bar)

        # --- 做多 ---
        if self.structure in (self.STRUCT_UP, self.STRUCT_RANGE):
            sig = self._check_pullback_long(bar, vol_mult, total_confirm, is_lv)
            if sig:
                return sig

        # --- 做空 ---
        if self.structure in (self.STRUCT_DOWN, self.STRUCT_RANGE):
            sig = self._check_pullback_short(bar, vol_mult, total_confirm, is_lv)
            if sig:
                return sig

        return None

    def _check_pullback_long(self, bar, vol_mult, confirm_count, is_lv) -> Optional[Dict]:
        """检查做多回踩"""
        prev = self.bars[-2]
        # 有效回踩：前1-2根跌到关键支撑，当前阳线反弹
        supports = [self.levels.vwap, self.levels.open_price,
                    self.levels.range_low, self.levels.swing_low]
        supports = [s for s in supports if s > 0]
        if not supports:
            return None

        min_support = min(supports)
        # 前根触及支撑
        if prev["low"] > min_support * (1 + self.cfg.safe_distance_pct):
            return None
        # 当前阳线反弹
        if bar["close"] <= bar["open"]:
            return None
        if bar["close"] <= prev["high"]:
            return None

        # 滞涨检查
        if not self._stall_ok(bar):
            return None

        # 影线
        at_key = self._at_key_level(bar["close"])
        if not self._shadow_ok(bar, at_key):
            return None

        # 量能
        position_mult = 1.0
        time_stop_mult = 1.0
        if is_lv:
            if self._low_volume_trap(bar):
                return None
            if not self._low_volume_extra_confirm():
                return None
            position_mult = self.cfg.low_volume_position_mult
            time_stop_mult = self.cfg.low_volume_time_stop_reduce
        else:
            vol_avg = self._vol_avg()
            if vol_avg > 0 and bar["volume"] < vol_avg * vol_mult:
                return None

        # 双K线确认
        if not self._check_confirmation("call", confirm_count):
            return None

        return {"direction": "call", "low_volume": is_lv,
                "position_mult": position_mult, "time_stop_mult": time_stop_mult}

    def _check_pullback_short(self, bar, vol_mult, confirm_count, is_lv) -> Optional[Dict]:
        """检查做空回踩"""
        prev = self.bars[-2]
        resists = [self.levels.vwap, self.levels.open_price,
                   self.levels.range_high, self.levels.swing_high]
        resists = [r for r in resists if r > 0]
        if not resists:
            return None

        max_resist = max(resists)
        if prev["high"] < max_resist * (1 - self.cfg.safe_distance_pct):
            return None
        if bar["close"] >= bar["open"]:
            return None
        if bar["close"] >= prev["low"]:
            return None

        if not self._stall_ok(bar):
            return None

        at_key = self._at_key_level(bar["close"])
        if not self._shadow_ok(bar, at_key):
            return None

        position_mult = 1.0
        time_stop_mult = 1.0
        if is_lv:
            if self._low_volume_trap(bar):
                return None
            if not self._low_volume_extra_confirm():
                return None
            position_mult = self.cfg.low_volume_position_mult
            time_stop_mult = self.cfg.low_volume_time_stop_reduce
        else:
            vol_avg = self._vol_avg()
            if vol_avg > 0 and bar["volume"] < vol_avg * vol_mult:
                return None

        if not self._check_confirmation("put", confirm_count):
            return None

        return {"direction": "put", "low_volume": is_lv,
                "position_mult": position_mult, "time_stop_mult": time_stop_mult}

    # ------------------------------------------------------------------ #
    #  加速度引擎检测（优化#1：提升为默认）
    # ------------------------------------------------------------------ #
    def detect_acceleration_signal(self) -> Optional[Dict]:
        """
        检测加速度触发的信号（即实时突破/闪崩加速模式）。
        基于最近 5 根 1 分钟 K 线的价格速度变化率（二阶导数）。
        如果速度持续增大（加速度为正/负），返回信号，跳过确认型过滤。

        返回 None 或 {direction, low_volume, position_mult, time_stop_mult, is_acceleration}
        """
        if len(self.bars) < 5:
            return None

        # 计算速度：每根 K 线的价格变化
        closes = [b["close"] for b in self.bars[-6:]]
        velocities = [closes[i] - closes[i-1] for i in range(1, len(closes))]

        if len(velocities) < 3:
            return None

        v1, v2, v3 = velocities[-3], velocities[-2], velocities[-1]

        # 做多加速度：速度持续增大且方向向上
        # v1 > 0, v2 > v1, v3 > v2（向上的速度越来越快）
        if v1 > 0 and v2 > v1 and v3 > v2:
            return {
                "direction": "call",
                "low_volume": False,
                "position_mult": 0.8,    # 加速度模式 80% 仓位（保护措施）
                "time_stop_mult": 0.7,   # 加速度模式更快的时间止损
                "is_acceleration": True,
            }

        # 做空加速度：速度持续增大且方向向下
        # v1 < 0, v2 < v1, v3 < v2（向下的速度越来越快）
        if v1 < 0 and v2 < v1 and v3 < v2:
            return {
                "direction": "put",
                "low_volume": False,
                "position_mult": 0.8,
                "time_stop_mult": 0.7,
                "is_acceleration": True,
            }

        return None

    # ------------------------------------------------------------------ #
    #  辅助信号：关键位衰竭反转
    # ------------------------------------------------------------------ #
    def detect_reversal_signal(self) -> Optional[Dict]:
        """关键位衰竭反转"""
        if len(self.bars) < 6:
            return None

        bar = self.bars[-1]
        if not self._low_vol_ok():
            return None

        # --- 做多衰竭 ---
        if self.levels.swing_low > 0:
            sig = self._check_exhaustion_long(bar)
            if sig:
                return sig

        # --- 做空衰竭 ---
        if self.levels.swing_high > 0:
            sig = self._check_exhaustion_short(bar)
            if sig:
                return sig

        return None

    def _check_exhaustion_long(self, bar) -> Optional[Dict]:
        lv = self.levels.swing_low
        recent = self.bars[-6:-1]

        # 2次新低但收盘在关键位之上
        probe_count = sum(1 for b in recent
                         if b["low"] < lv and b["close"] > lv)
        if probe_count < 2:
            return None

        # 看涨吞没 或 锤子线
        body = abs(bar["close"] - bar["open"])
        if body <= 0:
            return None
        lower_shadow = min(bar["open"], bar["close"]) - bar["low"]
        upper_shadow = bar["high"] - max(bar["open"], bar["close"])

        is_hammer = (lower_shadow >= body * 3 and upper_shadow <= body * 0.5)
        prev = self.bars[-2]
        is_engulfing = (bar["close"] > bar["open"]
                        and bar["close"] > prev["open"]
                        and bar["open"] < prev["close"]
                        and prev["close"] < prev["open"])

        if not (is_hammer or is_engulfing):
            return None

        # 上影线确认
        if upper_shadow > body * self.cfg.key_level_shadow_ratio:
            return None

        # 量能
        vol_avg = self._vol_avg()
        if vol_avg > 0 and bar["volume"] < vol_avg * self.cfg.volume_mult_exhaustion:
            return None

        # 双K线确认
        confirm_count = self.cfg.confirmation_bars_reversal
        if not self._check_confirmation("call", confirm_count):
            return None

        is_lv = self._is_low_volume(bar)
        return {"direction": "call", "low_volume": is_lv,
                "position_mult": self.cfg.low_volume_position_mult if is_lv else 1.0,
                "time_stop_mult": self.cfg.low_volume_time_stop_reduce if is_lv else 1.0,
                "is_reversal": True}

    def _check_exhaustion_short(self, bar) -> Optional[Dict]:
        lv = self.levels.swing_high
        recent = self.bars[-6:-1]

        probe_count = sum(1 for b in recent
                         if b["high"] > lv and b["close"] < lv)
        if probe_count < 2:
            return None

        body = abs(bar["close"] - bar["open"])
        if body <= 0:
            return None
        upper_shadow = bar["high"] - max(bar["open"], bar["close"])
        lower_shadow = min(bar["open"], bar["close"]) - bar["low"]

        is_shooting = (upper_shadow >= body * 3 and lower_shadow <= body * 0.5)
        prev = self.bars[-2]
        is_engulfing = (bar["close"] < bar["open"]
                        and bar["close"] < prev["open"]
                        and bar["open"] > prev["close"]
                        and prev["close"] > prev["open"])

        if not (is_shooting or is_engulfing):
            return None

        if lower_shadow > body * self.cfg.key_level_shadow_ratio:
            return None

        vol_avg = self._vol_avg()
        if vol_avg > 0 and bar["volume"] < vol_avg * self.cfg.volume_mult_exhaustion:
            return None

        confirm_count = self.cfg.confirmation_bars_reversal
        if not self._check_confirmation("put", confirm_count):
            return None

        is_lv = self._is_low_volume(bar)
        return {"direction": "put", "low_volume": is_lv,
                "position_mult": self.cfg.low_volume_position_mult if is_lv else 1.0,
                "time_stop_mult": self.cfg.low_volume_time_stop_reduce if is_lv else 1.0,
                "is_reversal": True}

    # ------------------------------------------------------------------ #
    #  日初重置
    # ------------------------------------------------------------------ #
    # ------------------------------------------------------------------ #
    #  方向稳定性检查 (Fix#3)
    # ------------------------------------------------------------------ #
    def is_direction_stable(self, new_direction: str) -> tuple:
        """
        检查信号方向是否稳定。
        返回: (is_stable: bool, reason: str)
        """
        now = datetime.now()

        # 清除超过5分钟的历史记录
        cleanup_sec = self.cfg.direction_history_minutes * 60 if hasattr(self.cfg, 'direction_history_minutes') else 300
        self._signal_history = [
            (t, d) for t, d in self._signal_history
            if (now - t).seconds < cleanup_sec
        ]

        # 检查是否在方向切换冷却期内
        if self._direction_cooldown_until and now < self._direction_cooldown_until:
            remaining = int((self._direction_cooldown_until - now).total_seconds())
            return False, f"方向切换冷却中({new_direction})，剩余{remaining}秒"

        # 检查最近N次信号的方向一致性
        consistency_req = getattr(self.cfg, 'direction_consistency_required', 2)
        history_window = getattr(self.cfg, 'direction_history_window', 3)

        if len(self._signal_history) >= history_window:
            recent = self._signal_history[-history_window:]
            same_count = sum(1 for _, d in recent if d == new_direction)

            if same_count < consistency_req:
                # 方向不稳定 → 触发冷却
                cooldown_sec = getattr(self.cfg, 'direction_cooldown_seconds', 120)
                self._direction_cooldown_until = now + timedelta(seconds=cooldown_sec)
                recent_dirs = [d for _, d in recent]
                return False, f"方向不稳定(最近{history_window}次:{recent_dirs})，冷却{cooldown_sec}秒"

        # 记录本次信号
        self._signal_history.append((now, new_direction))
        return True, "方向稳定"

    def reset(self):
        self.bars.clear()
        self.levels = KeyLevels()
        self.structure = self.STRUCT_RANGE
        self._vwap_cum_tp_vol = 0.0
        self._vwap_cum_vol = 0.0
        self._signal_history.clear()
        self._direction_cooldown_until = None
