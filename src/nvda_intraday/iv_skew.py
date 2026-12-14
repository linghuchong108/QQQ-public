# -*- coding: utf-8 -*-
"""P1.4 IV / Skew / Term Structure（规范 v1.1）

- ATM IV: 最接近现货行权价的 Call/Put IV 均值
- 25Δ Put/Call IV: Delta 最接近 ±0.25 的合约 IV（优先用合约自带 delta，缺失走 BS）
- Put Skew = 25Δ Put IV − 25Δ Call IV
- IV Rank = (当前 ATM IV − 历史最低) / (历史最高 − 历史最低) × 100；历史不足 30 天 → N/A
- Term Structure: 按 DTE 桶输出 ATM IV（0/1/3/7/30DTE）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .bs import bs_greeks
from .config import load_config
from .dte import nearest_expiry
from .history import load_history

_EPS = 1e-9
MIN_HISTORY_DAYS = 30  # 规范：历史不足 30 天标 N/A


def _contract_delta(c: Dict[str, Any], spot: float, rate: float) -> Optional[float]:
    d = c.get("delta")
    if d is not None:
        return d
    iv = c.get("iv")
    dte = c.get("dte")
    if not iv or iv <= 0 or dte is None or dte < 0:
        return None
    g = bs_greeks(spot, c["strike"], max(dte, 0) / 365.0, rate, iv, c["cp"])
    return g["delta"] if g else None


def atm_iv_for(contracts: List[Dict[str, Any]], spot: float) -> Optional[float]:
    """最接近现货行权价的 Call/Put IV 均值。"""
    valid = [c for c in contracts if c.get("iv") and c["iv"] > 0]
    if not valid or spot <= 0:
        return None
    best = min(valid, key=lambda c: abs(c["strike"] - spot))
    atm_strike = best["strike"]
    ivs = [c["iv"] for c in valid if abs(c["strike"] - atm_strike) < 1e-9]
    return sum(ivs) / len(ivs) if ivs else None


def find_iv_at_delta(contracts: List[Dict[str, Any]], target_delta: float, cp: str,
                     spot: float, rate: float, expiry: Optional[str] = None) -> Optional[Dict]:
    """Delta 最接近目标的合约 IV。"""
    sub = [c for c in contracts if c["cp"] == cp and c.get("iv") and c["iv"] > 0]
    if expiry:
        sub = [c for c in sub if c.get("expiry") == expiry]
    if not sub:
        return None
    best, best_dist = None, float("inf")
    for c in sub:
        d = _contract_delta(c, spot, rate)
        if d is None:
            continue
        dist = abs(d - target_delta)
        if dist < best_dist:
            best, best_dist = c, dist
    if best is None:
        return None
    return {"strike": best["strike"], "iv": best["iv"], "delta": _contract_delta(best, spot, rate)}


def term_structure(contracts: List[Dict[str, Any]], spot: float,
                   buckets: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    """按 DTE 桶输出 ATM IV。buckets = 各桶上界 [0,1,3,7,30] → 0DTE/1DTE/3DTE/7DTE/30DTE。"""
    buckets = buckets or [0, 1, 3, 7, 30]
    out = []
    prev = -1
    for b in buckets:
        lo = prev + 1
        label = f"{b}DTE" if lo == b else f"{lo}-{b}DTE"
        sub = [c for c in contracts if lo <= c.get("dte", -1) <= b]
        iv = atm_iv_for(sub, spot)
        out.append({"bucket": label, "dte_max": b, "atm_iv": round(iv, 4) if iv else None})
        prev = b
    return out


def _term_interpretation(ts: List[Dict[str, Any]]) -> str:
    short = next((x["atm_iv"] for x in ts if x["dte_max"] == 1), None)
    long_ = next((x["atm_iv"] for x in ts if x["dte_max"] == 30), None)
    if short is None or long_ is None:
        return "期限数据不足"
    diff = short - long_
    if diff > 0.10:
        return "短期IV远高于长期：市场极度担心短期事件/日内波动"
    if diff > 0.03:
        return "短期IV高于长期：正常期限结构，短期略紧张"
    if diff < -0.05:
        return "长期IV高于短期：长期不确定性更高"
    return "期限结构平缓"


def iv_rank(current_atm_iv: float, history: List[Dict[str, Any]],
            min_days: int = MIN_HISTORY_DAYS) -> Dict[str, Any]:
    """IV Rank（基于历史逐日 ATM IV）。"""
    series = []
    for h in history:
        if "atm_iv" in h and h["atm_iv"]:
            series.append(float(h["atm_iv"]))
        else:
            iv = atm_iv_for(h.get("snapshot", {}).get("contracts", []),
                            h.get("snapshot", {}).get("spot_price", 0.0))
            if iv:
                series.append(iv)
    if len(series) < min_days:
        return {"rank": None, "days": len(series),
                "note": f"历史数据不足 ({len(series)}/{min_days} 天)"}
    lo, hi = min(series), max(series)
    if hi - lo < _EPS:
        return {"rank": 50.0, "days": len(series), "note": "历史 IV 无波动"}
    rank = (current_atm_iv - lo) / (hi - lo) * 100.0
    return {"rank": round(rank, 1), "days": len(series), "low": round(lo, 4),
            "high": round(hi, 4), "note": ""}


def iv_skew_engine(contracts: List[Dict[str, Any]], spot: float,
                   cfg: Optional[Dict[str, Any]] = None,
                   history: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """P1.4 主入口。history 不传则自动从缓存目录加载。"""
    cfg = cfg or load_config()
    rate = float(cfg.get("risk_free_rate", 0.05))
    ne = nearest_expiry(contracts)
    expiry = ne["date"] if ne else None

    atm = atm_iv_for(contracts, spot)
    put25 = find_iv_at_delta(contracts, -0.25, "put", spot, rate, expiry)
    call25 = find_iv_at_delta(contracts, +0.25, "call", spot, rate, expiry)

    skew = None
    if put25 and call25 and put25["iv"] and call25["iv"]:
        skew = put25["iv"] - call25["iv"]

    ts = term_structure(contracts, spot)
    hist = history if history is not None else load_history()
    rank = iv_rank(atm, hist) if atm else {"rank": None, "days": 0, "note": "无 ATM IV"}

    skew_label = "中性"
    if skew is not None:
        skew_label = "极端防御" if skew > 0.10 else ("轻度防御" if skew > 0.03 else (
            "极端贪婪" if skew < -0.10 else ("轻度贪婪" if skew < -0.03 else "中性")))

    return {
        "atm_iv": round(atm, 4) if atm else None,
        "iv_25d_put": {"iv": round(put25["iv"], 4), "strike": put25["strike"]} if put25 else None,
        "iv_25d_call": {"iv": round(call25["iv"], 4), "strike": call25["strike"]} if call25 else None,
        "put_skew": round(skew, 4) if skew is not None else None,
        "skew_label": skew_label,
        "iv_rank": rank,
        "term_structure": ts,
        "term_interpretation": _term_interpretation(ts),
        "history_days": rank["days"],
        "note": "IV 来自数据源，25Δ 选取基于合约 Delta 最近邻",
    }
