# -*- coding: utf-8 -*-
"""PA-Strategy v1.1 配置加载与校验"""
import os
import json
from copy import deepcopy

DEFAULTS = {
    "enabled": False,
    "trading": {
        "0dte_window": {"start": "09:35", "end": "13:59"},
        "1dte_window": {"start": "14:00", "end": "15:50"},
        "no_open_after": "15:20",
        "force_close_0dte": "13:59",
        "force_close_all": "15:50",
        "opening_extra_bars": 2,
    },
    "option": {
        "0dte_offset": 3.0,
        "1dte_offset": 4.0,
        "iv_est_days": 10,
        "ask_markup_0dte": 0.15,
        "ask_markup_1dte": 0.12,
    },
    "signal": {
        "structure_lookback": 20,
        "swing_lookback": 2,
        "pullback_confirm_bars": 2,
        "safe_distance_pct": 0.0015,
        "confirmation_bars_main": 1,
        "confirmation_bars_reversal": 1,
        "max_shadow_to_body_ratio": 1.5,
        "key_level_shadow_ratio": 0.5,
        "volume_mult_confirm": 1.2,
        "confirmation_vol_min_ratio": 0.8,
        "volume_mult_exhaustion": 1.5,
        "stall_volume_ratio": 2.5,
        "min_amplitude": 0.0008,
        "opening_extra_confirmation": True,
        "opening_volume_mult": 1.5,
        "lunch_extra_confirmation": True,
        "low_volume_enabled": True,
        "low_volume_ratio": 0.6,
        "low_volume_min_body_pct": 0.0018,
        "low_volume_trend_require": True,
        "low_volume_keylevel_proximity_penalty": 0.003,
        "low_volume_extra_confirmation": 2,
        "low_volume_position_mult": 0.5,
        "low_volume_time_stop_reduce": 0.7,
    },
    "risk": {
        "risk_per_trade_pct": 0.01,
        "max_0dte_trades": 4,
        "max_1dte_trades": 3,
        "max_reversal_per_day": 1,
        "consecutive_loss_reduce": {"count": 2, "risk_to": 0.005},
        "max_consecutive_loss_stop": 4,
        "time_stop_0dte_main": 12,
        "time_stop_0dte_aux": 18,
        "time_stop_1dte_main": 25,
        "time_stop_1dte_aux": 35,
        "trail_activate_0dte": 0.20,
        "trail_drop_0dte": 0.0015,
        "trail_activate_1dte": 0.25,
        "trail_drop_1dte": 0.0020,
        "breakeven_active_0dte": 0.10,
        "breakeven_active_1dte": 0.15,
        "daily_loss_limit_pct": 0.05,
    },
    "direction_stability": {
        "enabled": True,
        "history_window": 3,
        "consistency_required": 2,
        "cooldown_seconds": 120,
        "history_minutes": 5,
    },

    # ===== v7.2 修复新增配置 =====
    "freeze_on_open": {
        "enabled": True,
        "start_seconds": 0,
        "end_seconds": 300,
    },
    "rapid_move_filter": {
        "enabled": True,
        "lookback_bars": 10,
        "threshold_pct": 0.8,
    },
    "direction_exposure": {
        "enabled": True,
        "max_exposure_ratio": 0.65,
    },
    "contract_limits": {
        "enabled": True,
        "max_contracts_per_trade": 150,
        "min_option_price": 0.70,
        "half_position_price_threshold": 1.00,
        "daily_fee_limit": 2000,
    },
    "time_decay": {
        "enabled": True,
        "slots": [
            {"start": "11:00", "end": "12:00", "multiplier": 0.75},
            {"start": "12:00", "end": "14:00", "multiplier": 0.50},
            {"start": "14:00", "end": "15:45", "multiplier": 0.30},
        ],
    },
    "tail_meltdown": {
        "enabled": True,
        "start": "15:45:00",
    },
    "order_handling": {
        "max_retries": 12,
        "retry_interval_seconds": 3,
        "max_wait_seconds": 45,
    },

    # ===== v7.4 修复新增配置 =====
    "profit_protection": {
        "enabled": True,
        "daily_target": 15000,
        "protect_mode_pos_multiplier": 0.3,
        "drawdown_stop_pct": 0.30,
        "reverse_trade_block": True,
    },
    "reverse_cooldown": {
        "enabled": True,
        "cooldown_seconds": 300,
        "direction_loss_cooldown_seconds": 600,
        "consecutive_losses_threshold": 2,
    },
    "consecutive_loss_breaker": {
        "enabled": True,
        "loss_count": 3,
        "breaker_minutes": 15,
        "daily_loss_limit": 5000,
    },
    "afternoon_restriction": {
        "enabled": True,
        "slots": [
            {"start": "12:00", "end": "12:30", "pos_multiplier": 0.4, "require_consecutive": 2},
            {"start": "12:30", "end": "14:00", "pos_multiplier": 0.3, "score_bonus": 15},
            {"start": "14:00", "end": "15:45", "pos_multiplier": 0.2},
        ],
    },
    "dynamic_stop_loss": {
        "enabled": True,
        "atr_lookback": 10,
        "high_vol_stop_pct": 0.35,
        "mid_high_vol_stop_pct": 0.32,
        "mid_vol_stop_pct": 0.26,
        "low_vol_stop_pct": 0.22,
        "min_stop_pct": 0.20,
        "max_stop_pct": 0.40,
    },
    "dynamic_pulse_threshold": {
        "enabled": True,
        "put_trend_threshold": 0.50,
        "put_high_vol_threshold": 0.40,
        "put_default_threshold": 0.30,
        "call_threshold": 0.30,
    },
    "weekly_option": {
        "enabled": True,
        "weekly_ratio": 0.20,
        "thursday_friday_ratio": 0.30,
    },
    "pa_phase_out": {
        "enabled": True,
        "phase": "p0_protect",
        "daily_max_trades": 8,
        "max_contracts_per_trade": 150,
    },

    # ===== v7.4: 固定张数模式配置 =====
    "position_sizing": {
        "base_contracts": 5,
        "max_contracts": 150,
        "min_contracts": 1,
        "daily_open_contracts_limit": 800,
    },

    # ===== v7.5: 趋势对齐检查 =====
    "trend_alignment": {
        "enabled": True,
    },

    # ===== v7.5: 回撤跟踪止损 =====
    "trailing_stop": {
        "activation_mult": 1.5,
        "drawdown_pct": 0.30,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    result = deepcopy(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = deepcopy(v)
    return result


def _time_to_minutes(t: str) -> int:
    h, m = t.split(":")
    return int(h) * 60 + int(m)


class PAConfig:
    """PA-Strategy 配置对象，属性访问式读取"""

    def __init__(self, raw: dict = None):
        cfg = _deep_merge(DEFAULTS, raw or {})
        self._raw = cfg

        # 顶层
        self.enabled: bool = cfg["enabled"]

        # trading
        t = cfg["trading"]
        self.window_0dte_start = _time_to_minutes(t["0dte_window"]["start"])
        self.window_0dte_end = _time_to_minutes(t["0dte_window"]["end"])
        self.window_1dte_start = _time_to_minutes(t["1dte_window"]["start"])
        self.window_1dte_end = _time_to_minutes(t["1dte_window"]["end"])
        self.no_open_after = _time_to_minutes(t["no_open_after"])
        self.force_close_0dte = _time_to_minutes(t["force_close_0dte"])
        self.force_close_all = _time_to_minutes(t["force_close_all"])
        self.opening_extra_bars: int = t["opening_extra_bars"]

        # option
        o = cfg["option"]
        self.offset_0dte: float = o["0dte_offset"]
        self.offset_1dte: float = o["1dte_offset"]
        self.iv_est_days: int = o["iv_est_days"]
        self.ask_markup_0dte: float = o["ask_markup_0dte"]
        self.ask_markup_1dte: float = o["ask_markup_1dte"]

        # signal
        s = cfg["signal"]
        for k, v in s.items():
            setattr(self, k, v)

        # risk
        r = cfg["risk"]
        for k, v in r.items():
            setattr(self, f"risk_{k}" if not k.startswith("risk_") else k, v)
        # 直接挂 risk 子属性

        # direction_stability (Fix#3)
        ds = cfg.get("direction_stability", {})
        for k, v in ds.items():
            k_attr = f"direction_{k}" if not k.startswith("direction_") else k
            setattr(self, k_attr, v)

        # ===== v7.2 修复配置绑定 =====
        # freeze_on_open
        fo = cfg.get("freeze_on_open", {})
        for k, v in fo.items():
            setattr(self, f"freeze_{k}", v)

        # rapid_move_filter
        rm = cfg.get("rapid_move_filter", {})
        for k, v in rm.items():
            setattr(self, f"rapid_move_{k}", v)

        # direction_exposure
        de = cfg.get("direction_exposure", {})
        for k, v in de.items():
            setattr(self, f"dir_exp_{k}", v)

        # contract_limits
        cl = cfg.get("contract_limits", {})
        for k, v in cl.items():
            setattr(self, f"contract_limit_{k}", v)

        # time_decay
        td = cfg.get("time_decay", {})
        setattr(self, "time_decay_enabled", td.get("enabled", True))
        setattr(self, "time_decay_slots", td.get("slots", []))

        # tail_meltdown
        tm = cfg.get("tail_meltdown", {})
        for k, v in tm.items():
            setattr(self, f"tail_{k}", v)

        # order_handling
        oh = cfg.get("order_handling", {})
        for k, v in oh.items():
            setattr(self, f"order_{k}", v)

        # ===== v7.4 配置绑定 =====
        # profit_protection
        pp = cfg.get("profit_protection", {})
        for k, v in pp.items():
            setattr(self, f"profit_protect_{k}", v)

        # reverse_cooldown
        rc = cfg.get("reverse_cooldown", {})
        for k, v in rc.items():
            setattr(self, f"reverse_cooldown_{k}", v)

        # consecutive_loss_breaker
        clb = cfg.get("consecutive_loss_breaker", {})
        for k, v in clb.items():
            setattr(self, f"breaker_{k}", v)

        # afternoon_restriction
        ar = cfg.get("afternoon_restriction", {})
        setattr(self, "afternoon_restriction_enabled", ar.get("enabled", True))
        setattr(self, "afternoon_restriction_slots", ar.get("slots", []))

        # dynamic_stop_loss
        dsl = cfg.get("dynamic_stop_loss", {})
        for k, v in dsl.items():
            setattr(self, f"dynamic_sl_{k}", v)

        # dynamic_pulse_threshold
        dpt = cfg.get("dynamic_pulse_threshold", {})
        for k, v in dpt.items():
            setattr(self, f"dynamic_pulse_{k}", v)

        # weekly_option
        wo = cfg.get("weekly_option", {})
        for k, v in wo.items():
            setattr(self, f"weekly_{k}", v)

        # pa_phase_out
        ppo = cfg.get("pa_phase_out", {})
        for k, v in ppo.items():
            setattr(self, f"phase_out_{k}", v)

        # ===== v7.5 配置绑定 =====
        # trend_alignment
        ta = cfg.get("trend_alignment", {})
        for k, v in ta.items():
            setattr(self, f"trend_alignment_{k}", v)

        # trailing_stop (用于PARiskManager)
        ts = cfg.get("trailing_stop", {})
        for k, v in ts.items():
            setattr(self, f"trailing_stop_{k}", v)

        self.risk = r

    def get(self, section: str, key: str = None, default=None):
        if key is None:
            return self._raw.get(section, default)
        return self._raw.get(section, {}).get(key, default)
