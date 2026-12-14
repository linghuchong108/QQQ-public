# -*- coding: utf-8 -*-
"""P1.5 Flow Probability（替代 bid/ask，规范 v1.1）

核心纪律：
- 无 bid/ask，禁止把 Volume 直接解读为买盘/卖盘
- 每一笔成交都有买卖双方 → Direction Confidence 恒为 LOW
- 三因素模型（Call/Put 分别计算）：
    Volume Z-score 40% | IV Change 30% | OI Change 30%（历史缺失时降权重归一）
- 语义矩阵（side 级聚合）：
    Spot↑ + Call Vol↑ + Call OI↑ + Call IV↑ → 真实买盘概率高
    Spot↑ + Call Vol↑ + Call OI↓          → 空头回补，反弹持续性存疑
    Spot↓ + Put Vol↑ + Put OI↑ + Put IV↑  → 真实卖盘概率高
    Spot↓ + Put Vol↑ + Put OI↓            → 多头平仓，恐慌释放信号
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from .history import load_history

_EPS = 1e-9
Z_LOOKBACK = 10          # Volume Z-score 回看天数（配置 flow.volume_zscore_lookback）
Z_CLIP = 3.0             # Z 归一化除数：Z=3 → 满分
IV_CHANGE_FULL = 0.20    # IV 相对变化 20% → 满分
OI_CHANGE_FULL = 0.30    # OI 相对变化 30% → 满分


def _side_stats(snapshot: Dict[str, Any], cp: str) -> Dict[str, float]:
    """从快照聚合某侧(总成交量/总OI/平均IV)。"""
    contracts = snapshot.get("contracts", [])
    sub = [c for c in contracts if c.get("cp") == cp and c.get("dte", -1) >= 0]
    vol = sum(c.get("volume", 0) or 0 for c in sub)
    oi = sum(c.get("open_interest", 0) or 0 for c in sub)
    ivs = [c["iv"] for c in sub if c.get("iv")]
    return {"volume": float(vol), "oi": float(oi),
            "mean_iv": sum(ivs) / len(ivs) if ivs else None}


def _activity_label(score: float) -> str:
    if score >= 80:
        return "EXTREME"
    if score >= 60:
        return "HIGH"
    if score >= 40:
        return "MODERATE"
    return "LOW"


def _semantics(spot_up: bool, call: Dict[str, Any], put: Dict[str, Any]) -> str:
    """语义判定（side 级，见模块头矩阵）。"""
    c_bull = (call.get("volume_z", 0) or 0) > 1.0
    p_bull = (put.get("volume_z", 0) or 0) > 1.0
    if spot_up and c_bull and call.get("oi_change", 0) > 0 and call.get("iv_change", 0) > 0:
        return "Bullish Flow Probability: HIGH（真实买盘概率高）"
    if spot_up and c_bull and call.get("oi_change", 0) < 0:
        return "空头回补，反弹持续性存疑"
    if not spot_up and p_bull and put.get("oi_change", 0) > 0 and put.get("iv_change", 0) > 0:
        return "Bearish Flow Probability: HIGH（真实卖盘概率高）"
    if not spot_up and p_bull and put.get("oi_change", 0) < 0:
        return "多头平仓，恐慌释放信号"
    return "成交量未达阈值或方向信号不完整，无法确认主动方向"


def flow_engine(contracts: List[Dict[str, Any]], spot: float, prev_close: float,
                cfg: Optional[Dict[str, Any]] = None,
                history: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """P1.5 主入口。history 不传则自动从缓存目录加载（用于 10 日均量/前日 OI/IV）。"""
    cfg = cfg or {}
    p1 = cfg.get("p1", {})
    lookback = int(p1.get("flow", {}).get("volume_zscore_lookback", Z_LOOKBACK))

    hist = history if history is not None else load_history()
    prev_snap = hist[-1]["snapshot"] if hist else None
    vol_series = {cp: [] for cp in ("call", "put")}
    for h in hist:
        for cp in ("call", "put"):
            vol_series[cp].append(_side_stats(h["snapshot"], cp)["volume"])
    vol_series["call"] = vol_series["call"][-lookback:]
    vol_series["put"] = vol_series["put"][-lookback:]

    today_snap = {"contracts": contracts}
    out = {}
    for cp in ("call", "put"):
        t = _side_stats(today_snap, cp)
        prev = _side_stats(prev_snap, cp) if prev_snap else None

        series = vol_series[cp]
        mean_v = sum(series) / len(series) if series else None
        std_v = (math.sqrt(sum((v - mean_v) ** 2 for v in series) / len(series))
                 if len(series) > 1 and mean_v else 0.0)
        z = (t["volume"] - mean_v) / std_v if mean_v is not None and std_v > _EPS else 0.0
        z_norm = max(0.0, min(1.0, z / Z_CLIP))

        oi_change = t["oi"] - prev["oi"] if prev else None
        iv_change = (t["mean_iv"] - prev["mean_iv"]) if (prev and prev["mean_iv"] and t["mean_iv"]) else None
        iv_change_norm = (max(0.0, min(1.0, abs(iv_change) / prev["mean_iv"] / OI_CHANGE_FULL))
                          if iv_change is not None and prev and prev["mean_iv"] else None)
        oi_change_norm = (max(0.0, min(1.0, abs(oi_change) / prev["oi"] / OI_CHANGE_FULL))
                          if oi_change is not None and prev and prev["oi"] > _EPS else None)

        # 加权求和，缺失因子降权重归一
        weights = {"z": 0.40, "iv": 0.30, "oi": 0.30}
        avail = {"z": True, "iv": iv_change_norm is not None, "oi": oi_change_norm is not None}
        w_sum = sum(w for k, w in weights.items() if avail[k])
        if w_sum <= _EPS:
            score = 0.0
        else:
            score = 100.0 * (
                (weights["z"] * z_norm if avail["z"] else 0.0)
                + (weights["iv"] * iv_change_norm if avail["iv"] else 0.0)
                + (weights["oi"] * oi_change_norm if avail["oi"] else 0.0)
            ) / w_sum

        out[cp] = {
            "activity": _activity_label(score),
            "score": round(score, 1),
            "volume": t["volume"],
            "volume_mean_10d": round(mean_v, 1) if mean_v is not None else None,
            "volume_z": round(z, 2),
            "oi_change": oi_change if oi_change is not None else None,
            "iv_change": round(iv_change, 4) if iv_change is not None else None,
            "data_note": "无前日快照" if prev is None else "",
        }

    spot_up = spot > prev_close if prev_close > 0 else None
    semantics = _semantics(spot_up, out["call"], out["put"]) if spot_up is not None \
        else "缺少昨收价，无法做价格方向语义判定"

    return {
        "bid_ask_available": False,
        "method": "volume_iv_oi_probability",
        "direction_confidence": "LOW",
        "direction_confidence_note": "bid/ask unavailable，无法确认主动方向",
        "spot_direction": "up" if spot_up else ("down" if spot_up is False else "unknown"),
        "call": out["call"],
        "put": out["put"],
        "semantics": semantics,
    }
