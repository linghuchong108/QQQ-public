# -*- coding: utf-8 -*-
"""P1.9 Composite Score（规范 v1.1）

权重：DTE 20% | GEX 20% | Dealer Hedge 15% | Flow 15% | IV/Skew 10% |
      Key Strike 10% | Price Action 10% | Max Pain 5%（辅助）

每个引擎映射为 (bull, bear, vol) 子分 0-100，加权合成。
Confidence = 100 − |Bull − Bear|，再按规则打折：
- DTE Conflict HIGH → ×0.8
- Gamma Regime POSITIVE → ×0.9
- IV Rank > 80 → ×0.9
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .config import load_config


def _clip(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def _pair(bull: float) -> Dict[str, float]:
    """由 bull 推导 bear=100-bull。"""
    return {"bull": round(_clip(bull), 1), "bear": round(_clip(100.0 - bull), 1)}


def _dte_scores(dte: Dict[str, Any]) -> Dict[str, float]:
    short = dte.get("short_dte", {})
    score = short.get("score", 50.0) or 50.0
    direction = short.get("direction", "neutral")
    if direction == "bullish":
        return {"bull": _clip(50 + score / 2), "bear": _clip(50 - score / 2),
                "vol": _clip(50 + score / 2)}
    if direction == "bearish":
        return {"bull": _clip(50 - score / 2), "bear": _clip(50 + score / 2),
                "vol": _clip(50 + score / 2)}
    return {"bull": 50.0, "bear": 50.0, "vol": 50.0}


def _gex_scores(gex: Dict[str, Any]) -> Dict[str, float]:
    regime = gex.get("gamma_regime", "NEUTRAL")
    if regime == "POSITIVE":
        return {"bull": 55.0, "bear": 45.0, "vol": 30.0}
    if regime == "NEGATIVE":
        return {"bull": 45.0, "bear": 55.0, "vol": 80.0}
    return {"bull": 50.0, "bear": 50.0, "vol": 50.0}


def _dealer_scores(dealer: Dict[str, Any], spot: float) -> Dict[str, float]:
    up = dealer.get("scenario_up", {})
    down = dealer.get("scenario_down", {})
    up_amt = abs(up.get("amount", 0.0) or 0.0)
    down_amt = abs(down.get("amount", 0.0) or 0.0)
    strength = _clip((up_amt + down_amt) / max(spot * 1_000_000.0, 1.0), 0.0, 1.0)
    # up=BUY & down=SELL → 追涨杀跌（趋势放大）；反之为均值回归
    if up.get("action") == "BUY" and down.get("action") == "SELL":
        bull = 50 + strength * 20
        vol = 50 + strength * 40
    elif up.get("action") == "SELL" and down.get("action") == "BUY":
        bull = 50 - strength * 20
        vol = 50 - strength * 20
    else:
        bull, vol = 50.0, 50.0
    return {"bull": _clip(bull), "bear": _clip(100 - bull), "vol": _clip(vol)}


def _flow_scores(flow: Dict[str, Any]) -> Dict[str, float]:
    call_s = flow.get("call", {}).get("score", 0.0) or 0.0
    put_s = flow.get("put", {}).get("score", 0.0) or 0.0
    bull = _clip(50 + (call_s - put_s) / 2)
    return {"bull": bull, "bear": _clip(100 - bull), "vol": _clip((call_s + put_s) / 2)}


def _iv_scores(iv: Dict[str, Any]) -> Dict[str, float]:
    skew = iv.get("put_skew")
    rank = (iv.get("iv_rank") or {}).get("rank")
    bull = 50.0
    if skew is not None:
        bull = 50 - skew * 300.0  # 正偏斜(防御) → 偏空
    vol = rank if rank is not None else 50.0
    return {"bull": _clip(bull), "bear": _clip(100 - bull), "vol": _clip(vol)}


def _key_scores(keys: Dict[str, Any], spot: float) -> Dict[str, float]:
    res = keys.get("resistance") or []
    sup = keys.get("support") or []
    if res and spot > max(res):
        return {"bull": 65.0, "bear": 35.0, "vol": 55.0}
    if sup and spot < min(sup):
        return {"bull": 35.0, "bear": 65.0, "vol": 55.0}
    return {"bull": 50.0, "bear": 50.0, "vol": 50.0}


def _price_scores(pa: Dict[str, Any]) -> Dict[str, float]:
    status = pa.get("status", "NEUTRAL")
    table = {
        "BULL_CONFIRMED": (85.0, 60.0),
        "BEAR_CONFIRMED": (15.0, 60.0),
        "PENDING_BULL": (60.0, 50.0),
        "PENDING_BEAR": (40.0, 50.0),
        "NEUTRAL": (50.0, 50.0),
    }
    bull, vol = table.get(status, (50.0, 50.0))
    return {"bull": bull, "bear": _clip(100 - bull), "vol": vol}


def _maxpain_scores(mp: Dict[str, Any], spot: float) -> Dict[str, float]:
    strike = (mp.get("nearest_expiry") or {}).get("strike")
    if not strike or spot <= 0:
        return {"bull": 50.0, "bear": 50.0, "vol": 50.0}
    tilt = _clip((spot - strike) / spot / 0.03, -1.0, 1.0)
    bull = 50 - tilt * 30.0  # spot 在 Max Pain 上方 → 均值回归向下 → 偏空
    return {"bull": _clip(bull), "bear": _clip(100 - bull), "vol": 50.0}


def composite_score(inputs: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.9 主入口。inputs 需含各引擎输出（键：dte/gex/dealer/flow/iv/key_strike/price_action/max_pain/spot）。

    注意：规范 v1.1 原始权重合计 105%（Max Pain 5% 为追加项），计算时归一化到 100%。
    """
    cfg = cfg or load_config()
    raw_weights = cfg.get("p1", {}).get("composite_weights", {
        "dte_engine": 0.20, "gex_engine": 0.20, "dealer_hedge": 0.15, "flow": 0.15,
        "iv_skew": 0.10, "key_strike": 0.10, "price_action": 0.10, "max_pain": 0.05,
    })
    total_w = sum(raw_weights.values())
    weights = {k: v / total_w for k, v in raw_weights.items()} if total_w > 0 else raw_weights
    spot = inputs.get("spot", 0.0)

    subs = {
        "dte_engine": _dte_scores(inputs.get("dte", {})),
        "gex_engine": _gex_scores(inputs.get("gex", {})),
        "dealer_hedge": _dealer_scores(inputs.get("dealer", {}), spot),
        "flow": _flow_scores(inputs.get("flow", {})),
        "iv_skew": _iv_scores(inputs.get("iv", {})),
        "key_strike": _key_scores(inputs.get("key_strike", {}), spot),
        "price_action": _price_scores(inputs.get("price_action", {})),
        "max_pain": _maxpain_scores(inputs.get("max_pain", {}), spot),
    }
    bull = sum(weights[k] * v["bull"] for k, v in subs.items())
    bear = sum(weights[k] * v["bear"] for k, v in subs.items())
    vol = sum(weights[k] * v["vol"] for k, v in subs.items())

    confidence = 100.0 - abs(bull - bear)
    adj_notes: List[str] = []
    dte = inputs.get("dte", {})
    gex = inputs.get("gex", {})
    iv = inputs.get("iv", {})
    if dte.get("conflict") == "HIGH":
        confidence *= 0.8
        adj_notes.append("DTE Conflict HIGH → Confidence ×0.8")
    if gex.get("gamma_regime") == "POSITIVE":
        confidence *= 0.9
        adj_notes.append("Gamma POSITIVE → Confidence ×0.9")
    iv_rank = (iv.get("iv_rank") or {}).get("rank")
    if iv_rank is not None and iv_rank > 80:
        confidence *= 0.9
        adj_notes.append(f"IV Rank {iv_rank:.0f}>80 → Confidence ×0.9")

    return {
        "bull_score": round(_clip(bull), 1),
        "bear_score": round(_clip(bear), 1),
        "volatility_score": round(_clip(vol), 1),
        "confidence": round(_clip(confidence), 1),
        "adjustments": adj_notes,
        "factors": {k: {**v, "weight": weights[k]} for k, v in subs.items()},
    }
