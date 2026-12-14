# -*- coding: utf-8 -*-
"""P1.1 DTE Engine — 分层统计 + Short/Long Dominance + Conflict

规范 v1.1：
- Short DTE 定义: 0-3 DTE；Long DTE 定义: 8-60 DTE
- Short DTE Dominance 因子: Gamma 35% / Volume 25% / OI 20% / ATM±1%集中度 10% / Delta 10%
- Long DTE Score 因子: OI / OI Change / Volume / IV / Call-Put 结构，各 20%
- DTE Conflict: NONE / LOW / HIGH（反向 = HIGH，禁止追单提示）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .dte import classify_dte, dte_summary

_EPS = 1e-9


def _subset(contracts: List[Dict[str, Any]], dte_lo: int, dte_hi: int) -> List[Dict[str, Any]]:
    return [c for c in contracts if dte_lo <= c.get("dte", -1) <= dte_hi]


def _net_delta_exposure(bucket: List[Dict[str, Any]]) -> float:
    """客户侧净 Delta 敞口（股数当量）：Call +，Put −。"""
    net = 0.0
    for c in bucket:
        oi = c.get("open_interest", 0) or 0
        d = c.get("delta")
        if d is None:
            continue
        net += d * oi * 100
    return net


def _direction(bucket: List[Dict[str, Any]], threshold_pct: float = 0.05) -> str:
    """净 Delta 敞口方向：|net| < 总绝对敞口×threshold → neutral。"""
    net = _net_delta_exposure(bucket)
    total_abs = sum(abs(c.get("delta", 0.0) or 0.0) * (c.get("open_interest", 0) or 0) * 100
                    for c in bucket if c.get("delta") is not None)
    if total_abs <= _EPS:
        return "neutral"
    ratio = net / total_abs
    if ratio > threshold_pct:
        return "bullish"
    if ratio < -threshold_pct:
        return "bearish"
    return "neutral"


def short_dte_dominance(contracts: List[Dict[str, Any]], spot: float,
                        short_max: int = 3) -> Dict[str, Any]:
    """Short DTE (0-3) Dominance Score (0-100) 与因子分解。"""
    short = _subset(contracts, 0, short_max)
    n = len(contracts)

    def _share(bucket: List[Dict], key: str) -> float:
        num = sum(c.get(key, 0) or 0 for c in bucket)
        den = sum(c.get(key, 0) or 0 for c in contracts)
        return num / den if den > _EPS else 0.0

    # Gamma 敞口: Σ|gamma×OI×S²|
    def _gamma_exposure(bucket: List[Dict]) -> float:
        return sum(abs(c.get("gamma", 0.0) or 0.0) * (c.get("open_interest", 0) or 0) * spot * spot
                   for c in bucket if c.get("gamma") is not None)

    # Delta 敞口: Σ|delta×OI×100|
    def _delta_exposure(bucket: List[Dict]) -> float:
        return sum(abs(c.get("delta", 0.0) or 0.0) * (c.get("open_interest", 0) or 0) * 100
                   for c in bucket if c.get("delta") is not None)

    gamma_total, delta_total = _gamma_exposure(contracts), _delta_exposure(contracts)
    gamma_share = _gamma_exposure(short) / gamma_total if gamma_total > _EPS else 0.0
    delta_share = _delta_exposure(short) / delta_total if delta_total > _EPS else 0.0

    # ATM±1% OI 集中度（占全链 OI）
    atm_oi_short = sum(c.get("open_interest", 0) or 0 for c in short
                       if spot > 0 and abs(c["strike"] - spot) / spot <= 0.01)
    atm_share = atm_oi_short / sum(c.get("open_interest", 0) or 0 for c in contracts) if n else 0.0

    vol_share = _share(short, "volume")
    oi_share = _share(short, "open_interest")

    score = 100.0 * (0.35 * gamma_share + 0.25 * vol_share + 0.20 * oi_share
                     + 0.10 * atm_share + 0.10 * delta_share)
    return {
        "score": round(score, 1),
        "factors": {
            "gamma_share": round(gamma_share, 4),
            "volume_share": round(vol_share, 4),
            "oi_share": round(oi_share, 4),
            "atm_oi_share": round(atm_share, 4),
            "delta_share": round(delta_share, 4),
        },
        "n_short": len(short),
        "n_total": n,
        "direction": _direction(short),
    }


def long_dte_score(contracts: List[Dict[str, Any]], spot: float,
                   prev_contracts: Optional[List[Dict[str, Any]]] = None,
                   long_min: int = 8, long_max: int = 60) -> Dict[str, Any]:
    """Long DTE (8-60) Score (0-100)：OI / OI Change / Volume / IV / Call-Put 结构 各 20%。"""
    long_ = _subset(contracts, long_min, long_max)
    n = len(contracts)
    if n == 0:
        return {"score": 0.0, "factors": {}, "n_long": 0, "n_total": 0, "direction": "neutral",
                "data_note": "无 8-60DTE 合约"}

    oi_share = sum(c.get("open_interest", 0) or 0 for c in long_) / max(
        sum(c.get("open_interest", 0) or 0 for c in contracts), _EPS)
    vol_share = sum(c.get("volume", 0) or 0 for c in long_) / max(
        sum(c.get("volume", 0) or 0 for c in contracts), _EPS)

    # IV 因子: 长期 IV / 短期(0-3) IV，期限结构平缓度
    ivs_long = [c["iv"] for c in long_ if c.get("iv")]
    ivs_short = [c["iv"] for c in _subset(contracts, 0, 3) if c.get("iv")]
    iv_factor = ((sum(ivs_long) / len(ivs_long)) / (sum(ivs_short) / len(ivs_short))
                 if ivs_long and ivs_short else 0.5)
    iv_factor = max(0.0, min(1.0, iv_factor))

    # Call/Put 结构: |call占比 − 0.5| × 2，0=中性 1=单边
    call_oi = sum(c.get("open_interest", 0) or 0 for c in long_ if c["cp"] == "call")
    put_oi = sum(c.get("open_interest", 0) or 0 for c in long_ if c["cp"] == "put")
    cp_total = call_oi + put_oi
    cp_factor = abs(call_oi / cp_total - 0.5) * 2.0 if cp_total > _EPS else 0.0

    # OI Change 因子: 长期桶 |ΔOI| / 全链 |ΔOI|（无历史则 0.5 中性）
    oi_change_factor = 0.5
    data_note = "prev_contracts 未提供，OI Change 因子取中性 0.5"
    if prev_contracts:
        prev_oi = {c["symbol"]: c.get("open_interest", 0) or 0 for c in prev_contracts}
        diff_all = sum(abs((c.get("open_interest", 0) or 0) - prev_oi.get(c["symbol"], 0))
                       for c in contracts)
        diff_long = sum(abs((c.get("open_interest", 0) or 0) - prev_oi.get(c["symbol"], 0))
                        for c in long_)
        if diff_all > _EPS:
            oi_change_factor = diff_long / diff_all
            data_note = ""

    score = 100.0 * (0.2 * oi_share + 0.2 * oi_change_factor + 0.2 * vol_share
                     + 0.2 * iv_factor + 0.2 * cp_factor)
    return {
        "score": round(score, 1),
        "factors": {
            "oi_share": round(oi_share, 4),
            "oi_change_factor": round(oi_change_factor, 4),
            "volume_share": round(vol_share, 4),
            "iv_factor": round(iv_factor, 4),
            "cp_factor": round(cp_factor, 4),
        },
        "n_long": len(long_),
        "n_total": n,
        "direction": _direction(long_),
        "data_note": data_note,
    }


def dte_conflict(short_dir: str, long_dir: str) -> Dict[str, str]:
    """NONE / LOW / HIGH + 解读。"""
    if short_dir == "bullish" and long_dir == "bearish":
        return {"conflict": "HIGH",
                "interpretation": "短线偏多但长线偏空：日内反弹可做，但禁止追多"}
    if short_dir == "bearish" and long_dir == "bullish":
        return {"conflict": "HIGH",
                "interpretation": "日内压力存在但中长期资金未转空：反弹做空可以，但禁止追空"}
    if short_dir == "neutral" or long_dir == "neutral":
        return {"conflict": "LOW",
                "interpretation": "一侧方向未明，冲突不显著，按原信号执行"}
    return {"conflict": "NONE", "interpretation": "短线与长线方向一致"}


def dte_engine(contracts: List[Dict[str, Any]], spot: float, cfg: Dict[str, Any],
               prev_contracts: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """P1.1 主入口：分层统计 + Dominance + Conflict。"""
    p1 = cfg.get("p1", {})
    windows = p1.get("dte_windows", cfg.get("dte_windows", [0, 1, 3, 7, 30, 60]))
    short_max = 3  # 规范固定 0-3 DTE
    long_min, long_max = 8, 60

    short_res = short_dte_dominance(contracts, spot, short_max)
    long_res = long_dte_score(contracts, spot, prev_contracts, long_min, long_max)

    diff = short_res["score"] - long_res["score"]
    dominance = "SHORT" if diff > 15 else ("LONG" if diff < -15 else "BALANCED")
    conflict = dte_conflict(short_res["direction"], long_res["direction"])

    return {
        "dte_summary": dte_summary(contracts, windows),
        "short_dte": short_res,
        "long_dte": long_res,
        "dominance": dominance,
        "short_long_gap": round(diff, 1),
        "conflict": conflict["conflict"],
        "conflict_interpretation": conflict["interpretation"],
        "direction": f"Short-term {short_res['direction'].title()} / Long-term {long_res['direction'].title()}",
    }
