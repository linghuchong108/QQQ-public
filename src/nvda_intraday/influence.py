# -*- coding: utf-8 -*-
"""NVDA → QQQ 影响评分（P0 方案 4.16 + P1.11 Shadow Mode）

Influence Score (-100 ~ +100) = (Bull − Bear) × Confidence/100
Dynamic Weight = Base Weight × Confidence Factor × Market Impact Factor
  - Base Weight = NVDA 在纳指100权重（默认 8%）
  - Confidence Factor = Confidence / 100
  - Market Impact Factor = 1.0 普通；Short DTE Dominance>80 或极端量 → 1.5~2.0

Shadow Mode：评分只记录、不传入 QQQ 主系统（qqq_integrated=False）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from .config import load_config


def influence_score(bull: float, bear: float, confidence: float,
                    short_dte_score: Optional[float] = None,
                    cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.11 影响评分主入口。"""
    cfg = cfg or load_config()
    q = cfg.get("qqq_influence", {})
    p1 = cfg.get("p1", {})
    base_weight = float(q.get("base_weight", 0.08))
    thr_high = float(q.get("market_impact_high_threshold", 80))
    mult_high = float(q.get("market_impact_multiplier_high", 2.0))
    mult_norm = float(q.get("market_impact_multiplier_normal", 1.0))

    net = float(bull) - float(bear)
    conf_factor = max(0.0, min(1.0, float(confidence) / 100.0))
    score = net * conf_factor

    # Market Impact Factor：极端信号放大
    impact = mult_norm
    impact_reason = "普通"
    if short_dte_score is not None and short_dte_score > thr_high:
        impact = mult_high
        impact_reason = f"Short DTE Dominance {short_dte_score:.0f} > {thr_high:.0f}"
    elif short_dte_score is not None and short_dte_score > thr_high - 10:
        impact = (mult_high + mult_norm) / 2.0
        impact_reason = f"Short DTE Dominance {short_dte_score:.0f} 接近极值"

    shadow = bool(p1.get("shadow_mode", True))
    return {
        "influence_score": round(score, 1),
        "direction": "bullish" if score > 0 else ("bearish" if score < 0 else "neutral"),
        "net_bull_bear": round(net, 1),
        "confidence_factor": round(conf_factor, 4),
        "market_impact_factor": round(impact, 2),
        "market_impact_reason": impact_reason,
        "base_weight": base_weight,
        "dynamic_weight": round(base_weight * conf_factor * impact, 6),
        "shadow_mode": shadow,
        "qqq_integrated": False,
        "note": "Shadow Mode：仅记录，不参与 QQQ 主信号" if shadow
                else "已接入 QQQ 主系统（P2 集成后启用）",
    }
