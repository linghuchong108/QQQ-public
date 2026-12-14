# -*- coding: utf-8 -*-
"""DTE 引擎：分类、最近到期日、Top5 OI、DTE 结构汇总（方案 4.1/4.2）"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

TZ_ET = ZoneInfo("America/New_York")


def classify_dte(dte: int, windows: List[int]) -> str:
    """按 dte_windows 上界归类。windows=[0,1,3,7,30,60] → 0DTE/1DTE/2-3DTE/4-7DTE/8-30DTE/31-60DTE"""
    if dte < 0:
        return "EXPIRED"
    prev = -1
    for w in windows:
        if dte <= w:
            lo = prev + 1
            return f"{lo}-{w}DTE" if lo < w else (f"{w}DTE" if w > 0 else "0DTE")
        prev = w
    return f"{windows[-1] + 1}+DTE"


def nearest_expiry(contracts: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """最近到期日：优先 DTE=0，其次 1，以此类推。"""
    today = datetime.now(TZ_ET).date()
    active = [c for c in contracts if c.get("dte", -1) >= 0]
    if not active:
        return None
    min_dte = min(c["dte"] for c in active)
    expiry = next(c["expiry"] for c in active if c["dte"] == min_dte)
    return {"date": expiry, "dte": min_dte, "type": f"{min_dte}DTE" if min_dte == 0 else f"{min_dte}DTE"}


def top5_oi(
    contracts: List[Dict[str, Any]],
    expiry: str,
    cp: str,
    spot: float,
    windows: List[int],
) -> List[Dict[str, Any]]:
    """最近到期日 Call/Put 按 OI 降序 Top5（含 Volume 区分存量/新资金）。"""
    subset = [c for c in contracts if c.get("expiry") == expiry and c.get("cp") == cp]
    subset.sort(key=lambda c: c.get("open_interest", 0) or 0, reverse=True)
    out = []
    for rank, c in enumerate(subset[:5], 1):
        strike = c["strike"]
        dist_pct = (strike - spot) / spot if spot > 0 else 0.0
        out.append({
            "rank": rank,
            "strike": strike,
            "oi": c.get("open_interest", 0) or 0,
            "volume": c.get("volume", 0) or 0,
            "iv": c.get("iv"),
            "delta": c.get("delta"),
            "dist_pct": dist_pct,
        })
    return out


def dte_summary(contracts: List[Dict[str, Any]], windows: List[int]) -> List[Dict[str, Any]]:
    """按 DTE 窗口汇总：合约数 / Call-Put OI / Volume / 平均 IV。"""
    buckets: Dict[str, List[Dict]] = {}
    for c in contracts:
        if c.get("dte", -1) < 0:
            continue
        b = classify_dte(c["dte"], windows)
        buckets.setdefault(b, []).append(c)
    out = []
    for b, items in buckets.items():
        out.append({
            "bucket": b,
            "n_contracts": len(items),
            "call_oi": sum(c["open_interest"] for c in items if c["cp"] == "call"),
            "put_oi": sum(c["open_interest"] for c in items if c["cp"] == "put"),
            "call_volume": sum(c["volume"] for c in items if c["cp"] == "call"),
            "put_volume": sum(c["volume"] for c in items if c["cp"] == "put"),
            "mean_iv": round(sum(c["iv"] for c in items if c.get("iv")) / max(
                1, sum(1 for c in items if c.get("iv"))), 4),
        })
    return out
