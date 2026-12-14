# -*- coding: utf-8 -*-
"""数据质量校验层（方案第 9 节）

规则：
- 现货价 <= 0 / 无合约 / 无有效到期日 → CRITICAL → 模块 FAIL
- 合约级违规（IV 越界 / 行权价距现价 > 50% / OI/Volume<0 / DTE<0）→ 剔除该合约并计数
- bid/ask：LongBridge USOption LV1 不提供盘口 → spread 检查自动降级为 unavailable
  （Boss 决策 2026-08-18：自动降级，不整体 FAIL）
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

TZ_ET = ZoneInfo("America/New_York")


def check_quality(snapshot: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """对快照做质量校验，返回报告 + 过滤后的有效合约列表。"""
    issues: List[str] = []
    spot = float(snapshot.get("spot", {}).get("last", 0.0) or 0.0)
    contracts: List[Dict] = snapshot.get("contracts", [])
    thr = cfg["data_quality_thresholds"]
    today = datetime.now(TZ_ET).date()

    # ── CRITICAL 级 ──
    if spot <= 0:
        issues.append("CRITICAL spot_price<=0")
    if not contracts:
        issues.append("CRITICAL 无合约数据")
    if contracts and not any(c.get("dte", -1) >= 0 for c in contracts):
        issues.append("CRITICAL 无有效到期日(dte>=0)")

    # ── 合约级过滤 ──
    valid: List[Dict] = []
    invalid: List[Dict] = []
    for c in contracts:
        problems: List[str] = []
        strike = float(c.get("strike", 0.0) or 0.0)
        iv = c.get("iv")
        oi = c.get("open_interest")
        vol = c.get("volume")
        dte = c.get("dte")

        if strike <= 0:
            problems.append("strike<=0")
        elif spot > 0 and abs(strike - spot) / spot > thr["max_strike_distance_pct"]:
            problems.append(f"strike_dist>{thr['max_strike_distance_pct']:.0%}")
        if iv is None or iv <= 0:
            problems.append("iv<=0")
        elif not (thr["min_iv"] <= iv <= thr["max_iv"]):
            problems.append(f"iv_out_of_range({iv:.3f})")
        if oi is None or oi < 0:
            problems.append("oi<0")
        if vol is None or vol < 0:
            problems.append("vol<0")
        if dte is None or dte < 0:
            problems.append("dte<0")

        if problems:
            invalid.append({"symbol": c.get("symbol"), "problems": problems})
        else:
            valid.append(c)

    if invalid:
        issues.append(f"{len(invalid)}/{len(contracts)} 合约被剔除(IV/距离/OI等)")

    # 到期日有效性
    valid_expiries = sorted({c["expiry"] for c in contracts if c.get("dte", -1) >= 0})

    status = "FAIL" if any(i.startswith("CRITICAL") for i in issues) else (
        "WARN" if (issues or invalid) else "PASS"
    )

    return {
        "status": status,
        "issues": issues,
        "contracts_total": len(contracts),
        "contracts_valid": len(valid),
        "contracts_invalid": len(invalid),
        "invalid_samples": invalid[:10],  # 只留前 10 条便于排查
        "valid_expiries": valid_expiries,
        "spread_check": "unavailable",  # LongBridge LV1 无盘口，自动降级
        "greeks_source": "black_scholes",
        "checked_at_et": datetime.now(TZ_ET).strftime("%Y-%m-%d %H:%M:%S ET"),
        "valid_contracts": valid,  # 供下游直接使用
    }
