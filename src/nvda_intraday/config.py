# -*- coding: utf-8 -*-
"""NVDA Intraday Engine - 配置加载 (settings.json 的 nvda_intraday_engine 块)"""
from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict

WORKSPACE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SETTINGS_PATH = os.path.join(WORKSPACE, "settings.json")

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "symbol": "NVDA",
    # 抓取上限：只抓 DTE <= 60 的合约（Boss 决策 2026-08-18）
    "dte_windows": [0, 1, 3, 7, 30, 60],
    "fetch_max_dte": 60,
    "risk_free_rate": 0.05,
    "short_dte_dominance_weights": {
        "gamma": 0.30,
        "volume": 0.25,
        "delta": 0.20,
        "atm_oi": 0.15,
        "flow": 0.10,
    },
    "factor_weights": {
        "dealer_gamma_hedge": 0.25,
        "short_dte_flow": 0.20,
        "long_dte_positioning": 0.10,
        "oi_oi_change": 0.10,
        "trend_vwap": 0.10,
        "iv_skew": 0.10,
        "key_strike": 0.10,
        "max_pain": 0.05,
    },
    "data_quality_thresholds": {
        "max_spread_pct": 0.30,
        "min_iv": 0.05,
        "max_iv": 2.0,
        "max_strike_distance_pct": 0.50,
    },
    "qqq_influence": {
        "base_weight": 0.08,
        "confidence_factor": 0.01,
        "market_impact_high_threshold": 80,
        "market_impact_multiplier_high": 2.0,
        "market_impact_multiplier_normal": 1.0,
    },
    "output": {
        "feishu_card_enabled": True,
        "save_to_file": True,
        "open_id": "ou_....",
    },
    "p1": {
        "enabled": True,
        "shadow_mode": True,
        "min_shadow_days": 20,
        "dte_windows": [0, 1, 3, 7, 30, 60],
        "short_dte_definition": "0-3 DTE",
        "long_dte_definition": "8-60 DTE",
        "gex": {
            "method": "estimated_from_oi",
            "price_grid_range": [0.85, 1.15],
            "price_grid_step": 0.005,
            "gamma_regime_threshold_pct": 0.10,
        },
        "dealer_delta": {
            "method": "model_estimated",
            "scenario_pct": 0.01,
        },
        "flow": {
            "bid_ask_available": False,
            "method": "volume_iv_oi_probability",
            "volume_zscore_lookback": 10,
        },
        "iv_rank_lookback_days": 252,
        "composite_weights": {
            "dte_engine": 0.20,
            "gex_engine": 0.20,
            "dealer_hedge": 0.15,
            "flow": 0.15,
            "iv_skew": 0.10,
            "key_strike": 0.10,
            "price_action": 0.10,
            "max_pain": 0.05,
        },
        "state_machine": {
            "pinned_detection_enabled": True,
            "event_detection_enabled": True,
            "no_trade_enabled": True,
        },
    },
    "paths": {
        "cache_dir": "data/nvda_intraday/cache",
        "report_dir": "reports/nvda_intraday",
        "history_dir": "data/nvda_intraday/history",
    },
}


def _deep_merge(base: Dict, override: Dict) -> Dict:
    """递归合并 override 到 base 的副本上。"""
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_config() -> Dict[str, Any]:
    """从 settings.json 读取 nvda_intraday_engine 块，与默认配置合并。"""
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if os.path.exists(SETTINGS_PATH):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            block = data.get("nvda_intraday_engine", {})
            if isinstance(block, dict) and block:
                cfg = _deep_merge(cfg, block)
        except Exception as e:  # 配置损坏不致命，退回默认
            print(f"⚠️ settings.json 读取失败({e})，使用默认配置", flush=True)
    # 路径转绝对路径
    for key in ("cache_dir", "report_dir", "history_dir"):
        p = cfg["paths"][key]
        if not os.path.isabs(p):
            cfg["paths"][key] = os.path.join(WORKSPACE, p)
        os.makedirs(cfg["paths"][key], exist_ok=True)
    return cfg
