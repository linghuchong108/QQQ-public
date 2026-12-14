# -*- coding: utf-8 -*-
"""P1.10 状态机（规范 v1.1）

允许状态：STRONG_BULL / BULL / BULLISH_RANGE / NEUTRAL / PINNED /
          BEARISH_RANGE / BEAR / STRONG_BEAR / EVENT / NO_TRADE

判定优先级：NO_TRADE > EVENT > PINNED > STRONG_* > 方向 > 区间 > NEUTRAL
PINNED 专门处理临近到期（0/1DTE）的 Gamma Pin "杀期权" 行情。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

# 阈值（规范 P1.10）
STRONG_BULL_MIN, STRONG_BEAR_MIN = 75.0, 75.0
COUNTER_MAX = 30.0
DIRECTION_MIN = 65.0
RANGE_MIN = 55.0
GAP_NEUTRAL = 15.0
GAP_DIRECTION = 20.0
PIN_RISK_THRESHOLD = 60.0
PINNED_MAX_DTE = 1


def state_machine(inputs: Dict[str, Any], cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.10 主入口。inputs 键：bull/bear/gamma_regime/price_status/pin_risk/dte/
    event_mode/quality_status/liquidity_ok。"""
    cfg = cfg or {}
    bull = float(inputs.get("bull", 50.0))
    bear = float(inputs.get("bear", 50.0))
    gamma = inputs.get("gamma_regime", "NEUTRAL")
    price_status = inputs.get("price_status", "NEUTRAL")
    pin_risk = float(inputs.get("pin_risk", 0.0) or 0.0)
    dte = inputs.get("dte")
    quality = inputs.get("quality_status", "PASS")
    liquidity_ok = inputs.get("liquidity_ok", True)
    event = bool(inputs.get("event_mode", False))
    gap = bull - bear

    reasons: list[str] = []

    # NO_TRADE：数据质量 FAIL 或流动性极差
    if quality == "FAIL" or not liquidity_ok:
        return {"state": "NO_TRADE", "reasons": ["数据质量 FAIL 或流动性不足"]}

    # EVENT：财报/重大事件日
    if event:
        return {"state": "EVENT", "reasons": ["财报/重大事件日，方向评分 ×0.5"]}

    # PINNED：正 Gamma + ATM OI 集中 + 临近到期（0/1DTE）
    if gamma == "POSITIVE" and pin_risk >= PIN_RISK_THRESHOLD and dte is not None and dte <= PINNED_MAX_DTE:
        return {"state": "PINNED",
                "reasons": [f"正Gamma + PinRisk {pin_risk:.0f} + {dte}DTE 临近到期"]}

    # STRONG_*
    if bull > STRONG_BULL_MIN and bear < COUNTER_MAX and gamma == "NEGATIVE" \
            and price_status == "BULL_CONFIRMED":
        return {"state": "STRONG_BULL", "reasons": ["Bull>75 & Bear<30 & 负Gamma & 趋势确认"]}
    if bear > STRONG_BEAR_MIN and bull < COUNTER_MAX and gamma == "NEGATIVE" \
            and price_status == "BEAR_CONFIRMED":
        return {"state": "STRONG_BEAR", "reasons": ["Bear>75 & Bull<30 & 负Gamma & 趋势确认"]}

    # 方向
    if bull > DIRECTION_MIN and gap > GAP_DIRECTION:
        return {"state": "BULL", "reasons": [f"Bull {bull:.0f}>65 & 差值 {gap:.0f}>20"]}
    if bear > DIRECTION_MIN and -gap > GAP_DIRECTION:
        return {"state": "BEAR", "reasons": [f"Bear {bear:.0f}>65 & 差值 {-gap:.0f}>20"]}

    # 区间
    if bull > RANGE_MIN and gamma == "POSITIVE":
        return {"state": "BULLISH_RANGE", "reasons": ["Bull>55 & 正Gamma 震荡偏多"]}
    if bear > RANGE_MIN and gamma == "POSITIVE":
        return {"state": "BEARISH_RANGE", "reasons": ["Bear>55 & 正Gamma 震荡偏空"]}

    # NEUTRAL：差距 < 15
    if abs(gap) < GAP_NEUTRAL:
        return {"state": "NEUTRAL", "reasons": [f"Bull/Bear 差值 {abs(gap):.0f}<15"]}

    # 兜底（如 Bull 60 但差 18：方向不足、区间不满足、非中性）
    lean = "偏多" if gap > 0 else "偏空"
    return {"state": "BULLISH_RANGE" if gap > 0 else "BEARISH_RANGE",
            "reasons": [f"兜底：{lean}但强度不足"]}
