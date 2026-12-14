# -*- coding: utf-8 -*-
"""P1.8 Intraday Path Model（规范 v1.1）

三路径：Base 50% / Bull 25% / Bear 25% 起手，按以下规则校准：
- DTE Conflict HIGH      → 极端路径各 −5%，Base +10%
- IV Rank > 80           → 极端路径各 +5%，Base −10%
- Gamma POSITIVE         → 极端路径各 −10%，Base +20%（正 Gamma 震荡压制）
- Gamma NEGATIVE         → 极端路径各 +10%，Base −10%（负 Gamma 趋势放大）

约束：单路径下限 5%，归一化到 100%。
目标：Bull 触发=Breakout，T1/T2 = Breakout ± 0.5×/1.0× 预期移动。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

MIN_PROB = 5.0


def calibrate_probs(base: float, bull: float, bear: float,
                    dte_conflict: str = "NONE", iv_rank: Optional[float] = None,
                    gamma_regime: str = "NEUTRAL") -> Dict[str, Any]:
    """按规则校准概率，返回 (base, bull, bear) + 调整说明。"""
    notes: List[str] = []
    if dte_conflict == "HIGH":
        base += 10.0
        bull -= 5.0
        bear -= 5.0
        notes.append("DTE Conflict HIGH：极端路径 −5%，Base +10%")
    if iv_rank is not None and iv_rank > 80:
        base -= 10.0
        bull += 5.0
        bear += 5.0
        notes.append(f"IV Rank {iv_rank:.0f}>80：极端路径 +5%，Base −10%")
    if gamma_regime == "POSITIVE":
        base += 20.0
        bull -= 10.0
        bear -= 10.0
        notes.append("Gamma POSITIVE：极端路径 −10%，Base +20%")
    elif gamma_regime == "NEGATIVE":
        base -= 10.0
        bull += 10.0
        bear += 10.0
        notes.append("Gamma NEGATIVE：极端路径 +10%，Base −10%")

    base, bull, bear = max(MIN_PROB, base), max(MIN_PROB, bull), max(MIN_PROB, bear)
    total = base + bull + bear
    base, bull, bear = base / total * 100.0, bull / total * 100.0, bear / total * 100.0
    return {"base": round(base, 1), "bull": round(bull, 1), "bear": round(bear, 1),
            "notes": notes}


def path_model(spot: float, key_strikes: Dict[str, Any], expected_move: float,
               dte_conflict: str = "NONE", iv_rank: Optional[float] = None,
               gamma_regime: str = "NEUTRAL",
               cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.8 主入口。"""
    cfg = cfg or {}
    probs = calibrate_probs(50.0, 25.0, 25.0, dte_conflict, iv_rank, gamma_regime)

    support = key_strikes.get("support") or []
    resistance = key_strikes.get("resistance") or []
    if support and resistance:
        base_lo, base_hi = min(support), max(resistance)
    else:
        base_lo, base_hi = spot - expected_move, spot + expected_move

    breakout = key_strikes.get("breakout")
    breakdown = key_strikes.get("breakdown")

    bull = {"trigger": breakout, "targets": None}
    if breakout is not None:
        bull["targets"] = [round(breakout + 0.5 * expected_move, 2),
                           round(breakout + 1.0 * expected_move, 2)]
    bear = {"trigger": breakdown, "targets": None}
    if breakdown is not None:
        bear["targets"] = [round(breakdown - 0.5 * expected_move, 2),
                           round(breakdown - 1.0 * expected_move, 2)]

    return {
        "base": {"prob": probs["base"], "range": [round(base_lo, 2), round(base_hi, 2)],
                 "logic": "区间震荡" if probs["notes"] else "基准情形"},
        "bull": {"prob": probs["bull"], **bull},
        "bear": {"prob": probs["bear"], **bear},
        "calibration": probs["notes"],
        "calibrated": bool(probs["notes"]),
        "expected_move": round(expected_move, 2),
    }
