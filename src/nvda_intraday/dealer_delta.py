# -*- coding: utf-8 -*-
"""P1.3 Dealer Delta / Hedge Pressure（规范 v1.1）

核心纪律：
- 不直接声称知道 Dealer 方向，统一输出 "Model Estimated"
- 输出双情景（+1% / -1%）而非静态判断

⚠️ 规范内部矛盾处理（2026-08-18 已向 Boss 说明）：
  规范公式写 "ΔDealerDelta>0→BUY / <0→SELL"，但其自带示例（+1%→做市商追涨 BUY，
  dealer delta -8.34M 短 Call 重仓书）对应 ΔDealerDelta<0。
  实现采用与示例及市场真实逻辑一致的映射：
    ΔDealerDelta < 0 → BUY（期权 delta 更负 → 需买入股票对冲，追涨）
    ΔDealerDelta > 0 → SELL（期权 delta 更正 → 需卖出股票对冲）
  该映射在 Call 重仓与 Put 重仓两种书下均与示例一致。

公式：
  Customer Delta = Σ(CallΔ×OI×100) + Σ(PutΔ×OI×100)
  Dealer Delta   = -Customer Delta
  Scenario ±1%: 重算 BS Delta（IV 固定），ΔDealerDelta = D(S') - D(S)
  Amount ≈ |ΔDealerDelta| × S'
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .bs import bs_greeks
from .dte import nearest_expiry
from .max_pain import max_pain

_EPS = 1e-9


def _dealer_delta_at(contracts: List[Dict[str, Any]], s: float, rate: float) -> float:
    """在价格 S 处估算 Dealer 期权头寸 delta（股数当量，= -Customer Delta）。"""
    customer = 0.0
    for c in contracts:
        oi = c.get("open_interest", 0) or 0
        iv = c.get("iv")
        dte = c.get("dte")
        if oi <= 0 or not iv or iv <= 0 or dte is None or dte < 0:
            continue
        g = bs_greeks(s, c["strike"], max(dte, 0) / 365.0, rate, iv, c["cp"])
        if g is None:
            continue
        customer += g["delta"] * oi * 100
    return -customer


def _pin_risk(contracts: List[Dict[str, Any]], spot: float) -> Dict[str, Any]:
    """Pin Risk (0-100)：ATM OI 集中度(0-50) + Max Pain 贴近度(0-25) + 临近到期(0-25)。"""
    ne = nearest_expiry(contracts)
    if ne is None:
        return {"pin_risk": 0, "factors": {"atm_share": 0.0, "mp_proximity": 0.0, "near_expiry": 0},
                "note": "无有效到期日"}
    exp = ne["date"]
    sub = [c for c in contracts if c.get("expiry") == exp]
    total_oi = sum(c.get("open_interest", 0) or 0 for c in sub)
    atm_oi = sum(c.get("open_interest", 0) or 0 for c in sub
                 if spot > 0 and abs(c["strike"] - spot) / spot <= 0.01)
    atm_share = atm_oi / total_oi if total_oi > _EPS else 0.0
    atm_pts = atm_share * 50.0

    mp = max_pain(contracts, exp)
    mp_strike = mp.get("strike")
    if mp_strike and spot > 0:
        # 距 Max Pain 越近分越高：1% 以内满分，2% 以上 0
        prox = max(0.0, 1.0 - abs(spot - mp_strike) / (spot * 0.02))
        mp_pts = prox * 25.0
    else:
        mp_pts = 0.0

    dte = ne["dte"]
    near_pts = {0: 25.0, 1: 18.0, 2: 10.0, 3: 8.0}.get(dte, 5.0 if dte <= 7 else 0.0)

    total = min(100.0, atm_pts + mp_pts + near_pts)
    return {
        "pin_risk": round(total, 1),
        "factors": {"atm_share": round(atm_share, 4), "mp_proximity": round(mp_pts / 25.0, 4),
                    "near_expiry": near_pts},
        "note": f"最近到期 {exp} DTE={dte}",
    }


def dealer_delta_engine(contracts: List[Dict[str, Any]], spot: float,
                        cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.3 主入口：双情景 Hedge Pressure + Pin Risk。"""
    cfg = cfg or {}
    p1 = cfg.get("p1", {})
    dd_cfg = p1.get("dealer_delta", {})
    rate = float(cfg.get("risk_free_rate", 0.05))
    scn = float(dd_cfg.get("scenario_pct", 0.01))

    d0 = _dealer_delta_at(contracts, spot, rate)

    scenarios = {}
    for tag, mult in (("up", 1.0 + scn), ("down", 1.0 - scn)):
        s_p = spot * mult
        d_p = _dealer_delta_at(contracts, s_p, rate)
        delta_change = d_p - d0
        # 修正映射：ΔD<0 → BUY；ΔD>0 → SELL（见模块头注释）
        action = "BUY" if delta_change < 0 else ("SELL" if delta_change > 0 else "NEUTRAL")
        amount = abs(delta_change) * s_p
        scenarios[tag] = {
            "scenario_pct": round(scn, 4),
            "dealer_delta_at": round(d_p, 2),
            "delta_change": round(delta_change, 2),
            "action": action,
            "amount": round(amount, 2),
        }

    pin = _pin_risk(contracts, spot)

    return {
        "customer_delta": round(-d0, 2),
        "dealer_delta": round(d0, 2),
        "method": "model_estimated",
        "scenario_up": scenarios["up"],
        "scenario_down": scenarios["down"],
        "pin_risk": pin["pin_risk"],
        "pin_risk_factors": pin["factors"],
        "pin_note": pin["note"],
        "note": "Model Estimated · 不声称知道真实做市商持仓方向",
    }
