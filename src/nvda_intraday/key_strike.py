# -*- coding: utf-8 -*-
"""P1.6 Key Strike Engine（规范 v1.1）

Strike Importance Score 因子（min-max 归一化后加权）：
  OI 25% | Gamma 25% | Volume 15% | OI Change 15% | Distance(反向) 10% | IV 10%

输出：
- Gamma Magnet: 综合重要性最高且距现价 < 1×预期移动
- Support: Put 侧重要性 Top2
- Resistance: Call 侧重要性 Top2
- Breakout: Resistance 上方最近的高重要性 Call Strike
- Breakdown: Support 下方最近的高重要性 Put Strike
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

_EPS = 1e-9

WEIGHTS = {"oi": 0.25, "gamma": 0.25, "volume": 0.15, "oi_change": 0.15,
           "distance": 0.10, "iv": 0.10}


def _minmax(values: Dict[Any, float]) -> Dict[Any, float]:
    """min-max 归一化到 [0,1]；全相等 → 全 1.0。"""
    if not values:
        return {}
    lo, hi = min(values.values()), max(values.values())
    if hi - lo < _EPS:
        return {k: 1.0 for k in values}
    return {k: (v - lo) / (hi - lo) for k, v in values.items()}


def _importance_table(contracts: List[Dict[str, Any]], spot: float,
                      cp: Optional[str], prev_oi: Optional[Dict[str, float]] = None,
                      oi_change_neutral: bool = True) -> Dict[float, float]:
    """按行权价聚合重要性（0-100）。cp=None 时聚合 Call+Put。"""
    sub = [c for c in contracts if (cp is None or c["cp"] == cp) and c.get("dte", -1) >= 0]
    if not sub:
        return {}

    strikes = sorted({c["strike"] for c in sub})
    agg = {s: {"oi": 0.0, "gamma": 0.0, "volume": 0.0, "oi_change": 0.0, "ivs": []}
           for s in strikes}
    for c in sub:
        a = agg[c["strike"]]
        oi = c.get("open_interest", 0) or 0
        a["oi"] += oi
        g = c.get("gamma")
        if g is not None:
            a["gamma"] += abs(g) * oi
        a["volume"] += c.get("volume", 0) or 0
        if prev_oi:
            a["oi_change"] += oi - prev_oi.get(c["symbol"], oi)
        if c.get("iv"):
            a["ivs"].append(c["iv"])

    factors = {
        "oi": {s: a["oi"] for s, a in agg.items()},
        "gamma": {s: a["gamma"] for s, a in agg.items()},
        "volume": {s: a["volume"] for s, a in agg.items()},
        "iv": {s: (sum(a["ivs"]) / len(a["ivs"]) if a["ivs"] else 0.0) for s, a in agg.items()},
    }
    # Distance: 越近越高
    factors["distance"] = {s: 1.0 / (1.0 + abs(s - spot) / spot) for s in strikes}
    # OI Change: 无历史 → 中性 0.5
    if prev_oi and any(abs(a["oi_change"]) > _EPS for a in agg.values()):
        factors["oi_change"] = {s: max(0.0, a["oi_change"]) for s, a in agg.items()}
    else:
        factors["oi_change"] = {s: 0.5 for s in strikes}

    norms = {k: _minmax(v) for k, v in factors.items()}
    scores = {}
    for s in strikes:
        scores[s] = sum(WEIGHTS[k] * norms[k][s] for k in WEIGHTS) * 100.0
    return scores


def key_strike_engine(contracts: List[Dict[str, Any]], spot: float,
                      expected_move: Optional[float] = None,
                      prev_contracts: Optional[List[Dict[str, Any]]] = None,
                      cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.6 主入口。expected_move 缺省 = spot×1%（可用 ATR 覆盖）。"""
    cfg = cfg or {}
    if expected_move is None:
        expected_move = spot * 0.01

    prev_oi = ({c["symbol"]: c.get("open_interest", 0) or 0 for c in prev_contracts}
               if prev_contracts else None)

    combined = _importance_table(contracts, spot, None, prev_oi)
    call_tbl = _importance_table(contracts, spot, "call", prev_oi)
    put_tbl = _importance_table(contracts, spot, "put", prev_oi)

    # Gamma Magnet: 综合重要性最高且距现价 < 1×预期移动
    in_range = {s: v for s, v in combined.items() if abs(s - spot) < expected_move}
    magnet = max(in_range, key=in_range.get) if in_range else None

    # Resistance: Call 侧 Top2（仅取现货上方，ATM 不算阻力）
    resistance = [s for s, _ in sorted(call_tbl.items(), key=lambda kv: kv[1], reverse=True)
                  if s > spot][:2]
    # Support: Put 侧 Top2（仅取现货下方，ATM 不算支撑）
    support = [s for s, _ in sorted(put_tbl.items(), key=lambda kv: kv[1], reverse=True)
               if s < spot][:2]

    # Breakout: Resistance 最高位上方、重要性最高的 Call Strike
    breakout = None
    if resistance:
        top_r = max(resistance)
        above = {s: v for s, v in call_tbl.items() if s > top_r}
        if above:
            breakout = max(above, key=above.get)
    # Breakdown: Support 最低位下方、重要性最高的 Put Strike
    breakdown = None
    if support:
        low_s = min(support)
        below = {s: v for s, v in put_tbl.items() if s < low_s}
        if below:
            breakdown = max(below, key=below.get)

    return {
        "gamma_magnet": magnet,
        "support": support,
        "resistance": resistance,
        "breakout": breakout,
        "breakdown": breakdown,
        "expected_move": round(expected_move, 2),
        "importance": {
            "combined": {str(k): round(v, 1) for k, v in sorted(combined.items())},
            "call": {str(k): round(v, 1) for k, v in sorted(call_tbl.items())},
            "put": {str(k): round(v, 1) for k, v in sorted(put_tbl.items())},
        },
        "note": "Strike Importance = OI25%+Gamma25%+Vol15%+OIChg15%+Dist10%+IV10% (min-max归一化)",
    }
