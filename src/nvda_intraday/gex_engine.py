# -*- coding: utf-8 -*-
"""P1.2 GEX / Gamma Flip Engine（规范 v1.1）

核心纪律：
- 区分 Option Gamma（BS 计算）与 Estimated Dealer GEX（模型估算）
- 输出必须标注 gex_method = "estimated_from_oi"
- 禁止输出"Dealer 一定做多/做空"

公式（客户买 Call/Put、Dealer 承担对手方假设）：
  Call GEX 贡献 = -OI × Gamma × S² × 0.01   （Dealer 卖出 Call，负 Gamma）
  Put  GEX 贡献 = +OI × Gamma × S² × 0.01   （Dealer 卖出 Put，正 Gamma）
  Total GEX = Σ Call + Σ Put

Gamma Flip：价格网格 S ∈ [0.85×Spot, 1.15×Spot]，步长 0.5%，重算 GEX(S)，
线性插值求 GEX 符号变化点。

Gamma Regime：GEX > +thr → POSITIVE；GEX < -thr → NEGATIVE；否则 NEUTRAL。
  thr = max|GEX(网格)| × gamma_regime_threshold_pct (默认 10%)
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .bs import bs_greeks
from .config import load_config


def _gex_contrib(oi: int, gamma: float, s: float, cp: str) -> float:
    """单合约 Dealer GEX 贡献（美元/Gamma 敞口）。"""
    g = gamma * s * s * 0.01
    return -oi * g if cp == "call" else +oi * g


def gex_at(contracts: List[Dict[str, Any]], s: float, rate: float) -> float:
    """在价格 S 处重算全链 Total GEX（IV 固定近似）。"""
    total = 0.0
    for c in contracts:
        oi = c.get("open_interest", 0) or 0
        iv = c.get("iv")
        dte = c.get("dte")
        if oi <= 0 or not iv or iv <= 0 or dte is None or dte < 0:
            continue
        g = bs_greeks(s, c["strike"], max(dte, 0) / 365.0, rate, iv, c["cp"])
        if g is None:
            continue
        total += _gex_contrib(oi, g["gamma"], s, c["cp"])
    return total


def find_flips(prices: List[float], gex_values: List[float]) -> List[float]:
    """符号变化点（线性插值求 GEX=0）。长度不匹配时按短者截断。"""
    flips = []
    for p1, p2, g1, g2 in zip(prices, prices[1:], gex_values, gex_values[1:]):
        if g1 == 0 or g2 == 0:
            flips.append(p1 if g1 == 0 else p2)
        elif (g1 > 0) != (g2 > 0):
            w = abs(g1) / (abs(g1) + abs(g2))
            flips.append(p1 + (p2 - p1) * w)
    return flips


def classify_regime(gex_at_spot: float, grid_gex: List[float],
                    threshold_pct: float = 0.10) -> Dict[str, Any]:
    max_abs = max((abs(g) for g in grid_gex), default=0.0)
    thr = max_abs * threshold_pct
    if gex_at_spot > thr:
        regime = "POSITIVE"
    elif gex_at_spot < -thr:
        regime = "NEGATIVE"
    else:
        regime = "NEUTRAL"
    return {"regime": regime, "threshold": thr}


def concentration(contracts: List[Dict[str, Any]], s: float, rate: float,
                  top_n: int = 5) -> List[Dict[str, Any]]:
    """按行权价聚合 GEX 贡献（当前价格处），取 |值| 最大的 top_n。"""
    agg: Dict[float, float] = {}
    for c in contracts:
        oi = c.get("open_interest", 0) or 0
        iv = c.get("iv")
        dte = c.get("dte")
        if oi <= 0 or not iv or iv <= 0 or dte is None or dte < 0:
            continue
        g = bs_greeks(s, c["strike"], max(dte, 0) / 365.0, rate, iv, c["cp"])
        if g is None:
            continue
        agg[c["strike"]] = agg.get(c["strike"], 0.0) + _gex_contrib(oi, g["gamma"], s, c["cp"])
    top = sorted(agg.items(), key=lambda kv: abs(kv[1]), reverse=True)[:top_n]
    return [{"strike": k, "gex_contrib": round(v, 2)} for k, v in top]


def gex_engine(contracts: List[Dict[str, Any]], spot: float,
               cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.2 主入口。"""
    cfg = cfg or load_config()
    p1 = cfg.get("p1", {})
    gex_cfg = p1.get("gex", {})
    rate = float(cfg.get("risk_free_rate", 0.05))
    lo, hi = gex_cfg.get("price_grid_range", [0.85, 1.15])
    step = gex_cfg.get("price_grid_step", 0.005)
    thr_pct = float(gex_cfg.get("gamma_regime_threshold_pct", 0.10))

    n_points = int(round((hi - lo) / step)) + 1
    prices = [spot * (lo + i * step) for i in range(n_points)]
    grid_gex = [gex_at(contracts, p, rate) for p in prices]

    gex_now = grid_gex[n_points // 2]  # 最接近 spot 的网格点（0.85~1.15 中点为 1.00×spot）
    flips = find_flips(prices, grid_gex)
    nearest_flip = min(flips, key=lambda f: abs(f - spot)) if flips else None

    regime = classify_regime(gex_now, grid_gex, thr_pct)

    return {
        "gex": round(gex_now, 2),
        "gex_method": "estimated_from_oi",
        "gamma_regime": regime["regime"],
        "regime_threshold": round(regime["threshold"], 2),
        "gamma_flip": round(nearest_flip, 2) if nearest_flip else None,
        "gamma_flips": [round(f, 2) for f in flips],
        "flip_distance_pct": round((spot - nearest_flip) / spot, 4) if nearest_flip else None,
        "concentration": concentration(contracts, spot, rate),
        "grid_points": n_points,
        "note": "Model Estimated（estimated_from_oi）· 禁止伪造成真实持仓方向",
    }
