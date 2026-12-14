# -*- coding: utf-8 -*-
"""NVDA 独立 Max Pain（方案 P0；仅辅助，不单独触发信号）"""
from __future__ import annotations

from typing import Any, Dict, List


def _payout_at(contracts: List[Dict[str, Any]], candidate: float) -> float:
    """候选价 S 下，全链看涨/看跌期权到期总赔付（做市商角度）。"""
    total = 0.0
    for c in contracts:
        oi = c.get("open_interest", 0) or 0
        if oi <= 0:
            continue
        strike = c["strike"]
        if c["cp"] == "call" and candidate > strike:
            total += oi * (candidate - strike)
        elif c["cp"] == "put" and candidate < strike:
            total += oi * (strike - candidate)
    return total


def max_pain(contracts: List[Dict[str, Any]], expiry: str) -> Dict[str, Any]:
    """指定到期日的 Max Pain：在所有行权价候选中最小化总赔付。"""
    subset = [c for c in contracts if c.get("expiry") == expiry and c.get("open_interest", 0) or 0 > 0]
    subset = [c for c in contracts if c.get("expiry") == expiry and (c.get("open_interest", 0) or 0) > 0]
    strikes = sorted({c["strike"] for c in subset})
    if not strikes:
        return {"expiry": expiry, "strike": None, "total_payout": None}
    best_s, best_v = strikes[0], float("inf")
    for s in strikes:
        v = _payout_at(subset, s)
        if v < best_v:
            best_v, best_s = v, s
    return {"expiry": expiry, "strike": best_s, "total_payout": round(best_v, 2)}


def max_pain_all(contracts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """全链聚合 Max Pain（跨到期日，参考用）。"""
    strikes = sorted({c["strike"] for c in contracts if (c.get("open_interest", 0) or 0) > 0})
    if not strikes:
        return {"strike": None, "total_payout": None, "expiry": "ALL"}
    best_s, best_v = strikes[0], float("inf")
    for s in strikes:
        v = _payout_at(contracts, s)
        if v < best_v:
            best_v, best_s = v, s
    return {"strike": best_s, "total_payout": round(best_v, 2), "expiry": "ALL"}
