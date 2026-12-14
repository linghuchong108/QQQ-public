# -*- coding: utf-8 -*-
"""P1.11 Shadow Mode：反馈数据库 + 归因统计（方案第 10 节）

- 每日保存预测快照 → data/nvda_intraday/feedback/YYYYMMDD.json
- 盘后回填实际高低收 → 标记 prediction_result
- 满 20 交易日后生成归因报告：Bull/Bear IC、Regime 准确率、Flip 命中率、
  DTE Conflict 有效性、Key Strike 命中率
"""
from __future__ import annotations

import json
import os
import statistics
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from .config import load_config

TZ_ET = ZoneInfo("America/New_York")


def _feedback_dir(cfg: Dict[str, Any]) -> str:
    d = os.path.join(cfg["paths"]["history_dir"], "feedback")
    os.makedirs(d, exist_ok=True)
    return d


def _date_str() -> str:
    return datetime.now(TZ_ET).strftime("%Y-%m-%d")


def build_prediction(report: Dict[str, Any], composite: Dict[str, Any],
                     dte: Dict[str, Any], gex: Dict[str, Any],
                     dealer: Dict[str, Any], key_strikes: Dict[str, Any],
                     paths: Dict[str, Any]) -> Dict[str, Any]:
    """从 P1 报告组装预测记录（与方案第 10 节字段对齐）。"""
    spot = report.get("spot", {}).get("last", 0.0)
    ne = report.get("nearest_expiry") or {}
    bull = composite.get("bull_score", 0.0)
    bear = composite.get("bear_score", 0.0)
    return {
        "date": _date_str(),
        "spot": spot,
        "nearest_expiry": ne.get("date"),
        "dte": ne.get("dte"),
        "bull_score": bull,
        "bear_score": bear,
        "confidence": composite.get("confidence", 0.0),
        "volatility_score": composite.get("volatility_score", 0.0),
        "state": "",  # 由调用方填充
        "short_dte_score": (dte.get("short_dte") or {}).get("score"),
        "long_dte_score": (dte.get("long_dte") or {}).get("score"),
        "dte_dominance": dte.get("dominance"),
        "dte_conflict": dte.get("conflict"),
        "gex": gex.get("gex"),
        "gamma_regime": gex.get("gamma_regime"),
        "gamma_flip": gex.get("gamma_flip"),
        "dealer_delta": dealer.get("dealer_delta"),
        "pin_risk": dealer.get("pin_risk"),
        "support": key_strikes.get("support"),
        "resistance": key_strikes.get("resistance"),
        "gamma_magnet": key_strikes.get("gamma_magnet"),
        "path_base": (paths.get("base") or {}).get("range"),
        "path_bull_prob": (paths.get("bull") or {}).get("prob"),
        "path_bear_prob": (paths.get("bear") or {}).get("prob"),
        "predicted_direction": "bull" if bull > bear else ("bear" if bear > bull else "neutral"),
        "predicted_range": str((paths.get("base") or {}).get("range")),
        "actual_high": 0,
        "actual_low": 0,
        "actual_close": 0,
        "prediction_result": "pending",
    }


def save_prediction(pred: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    path = os.path.join(_feedback_dir(cfg), f"{pred['date']}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(pred, f, ensure_ascii=False, indent=2)
    return path


def load_predictions(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    d = _feedback_dir(cfg)
    out = []
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.endswith(".json"):
                try:
                    with open(os.path.join(d, f), "r", encoding="utf-8") as fh:
                        out.append(json.load(fh))
                except Exception:
                    continue
    return out


def update_actual(actual_high: float, actual_low: float, actual_close: float,
                  cfg: Dict[str, Any], date_str: Optional[str] = None) -> bool:
    """盘后回填实际数据，标记 prediction_result。"""
    ds = date_str or _date_str()
    path = os.path.join(_feedback_dir(cfg), f"{ds}.json")
    if not os.path.exists(path):
        return False
    with open(path, "r", encoding="utf-8") as f:
        pred = json.load(f)
    pred["actual_high"] = actual_high
    pred["actual_low"] = actual_low
    pred["actual_close"] = actual_close
    spot = pred.get("spot") or 0.0
    direction = pred.get("predicted_direction")
    if direction == "bull" and actual_close > spot:
        pred["prediction_result"] = "hit"
    elif direction == "bear" and actual_close < spot:
        pred["prediction_result"] = "hit"
    elif direction == "neutral":
        pred["prediction_result"] = "neutral"
    else:
        pred["prediction_result"] = "miss"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(pred, f, ensure_ascii=False, indent=2)
    return True


def _pearson(xs: List[float], ys: List[float]) -> Optional[float]:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    try:
        return statistics.correlation(xs, ys)
    except Exception:
        return None


def attribution_report(predictions: List[Dict[str, Any]],
                       min_days: int = 20) -> Dict[str, Any]:
    """因子归因（满 min_days 天且回填实际数据后调用）。"""
    done = [p for p in predictions if p.get("prediction_result") in ("hit", "miss")]
    n = len(done)
    if n < min_days:
        return {"status": "insufficient", "days_with_result": n,
                "min_days": min_days,
                "note": f"需 {min_days} 个已回填交易日（当前 {n}）"}

    # Bull/Bear IC：评分 vs 实际收益（(close-spot)/spot）
    rets, bulls, bears = [], [], []
    for p in done:
        spot = p.get("spot") or 0.0
        close = p.get("actual_close") or 0.0
        if spot > 0 and close > 0:
            rets.append((close - spot) / spot)
            bulls.append(p.get("bull_score", 0.0))
            bears.append(p.get("bear_score", 0.0))
    bull_ic = _pearson(bulls, rets)
    bear_ic = _pearson(bears, rets)

    # Gamma Regime 准确率：NEGATIVE(趋势) 应伴随大波动，POSITIVE(震荡) 应小波动
    regime_ok = 0
    regime_total = 0
    for p in done:
        ret = abs((p.get("actual_close", 0.0) - p.get("spot", 0.0)) / max(p.get("spot", 0.0), 1e-9))
        regime = p.get("gamma_regime")
        if regime in ("POSITIVE", "NEGATIVE"):
            regime_total += 1
            expected_trend = regime == "NEGATIVE"
            is_big_move = ret > 0.01  # 1% 为界（NVDA 日常波动）
            if expected_trend == is_big_move:
                regime_ok += 1

    # DTE Conflict 有效性：Conflict=HIGH 时预测方向命中率
    conflict_hits = sum(1 for p in done
                        if p.get("dte_conflict") == "HIGH" and p.get("prediction_result") == "hit")
    conflict_total = sum(1 for p in done if p.get("dte_conflict") == "HIGH")

    # Key Strike 命中率：实际低点 >= 支撑低点 → 支撑守住；实际高点 <= 阻力高点 → 阻力守住
    strike_hits = sum(
        1 for p in done
        if ((p.get("support") and p.get("actual_low", 0) >= min(p["support"]))
            or (p.get("resistance") and p.get("actual_high", 0) <= max(p["resistance"])))
    )

    hit_rate = sum(1 for p in done if p.get("prediction_result") == "hit") / n

    return {
        "status": "ready",
        "days": n,
        "direction_hit_rate": round(hit_rate, 3),
        "bull_ic": round(bull_ic, 3) if bull_ic is not None else None,
        "bear_ic": round(bear_ic, 3) if bear_ic is not None else None,
        "gamma_regime_accuracy": (round(regime_ok / regime_total, 3) if regime_total else None),
        "dte_conflict_effectiveness": (round(conflict_hits / conflict_total, 3)
                                       if conflict_total else None),
        "key_strike_hit_rate": round(strike_hits / n, 3),
        "conclusion": _conclusion(bull_ic, bear_ic),
    }


def _conclusion(bull_ic: Optional[float], bear_ic: Optional[float]) -> str:
    parts = []
    if bull_ic is not None and bull_ic > 0.1:
        parts.append("Bull Score 有效，可考虑纳入 QQQ")
    elif bull_ic is not None:
        parts.append("Bull Score 需校准因子权重")
    if bear_ic is not None and bear_ic > 0.1:
        parts.append("Bear Score 有效")
    elif bear_ic is not None:
        parts.append("Bear Score 无效，需重新校准因子权重")
    return "；".join(parts) if parts else "数据不足，暂不下结论"
