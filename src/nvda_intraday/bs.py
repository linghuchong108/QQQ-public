# -*- coding: utf-8 -*-
"""Black-Scholes 希腊字母计算（数据源不提供 greeks，本地主路径计算）"""
from __future__ import annotations

import math
from typing import Dict, Optional

_SQRT_2PI = math.sqrt(2.0 * math.pi)


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / _SQRT_2PI


def bs_greeks(
    spot: float,
    strike: float,
    t_years: float,
    rate: float,
    iv: float,
    cp: str,
) -> Optional[Dict[str, float]]:
    """
    计算欧式期权 BS 价格与 Greeks。
    返回 {price, delta, gamma, theta(年化/365), vega(/100)}；参数非法返回 None。
    """
    if spot <= 0 or strike <= 0 or t_years < 0 or iv <= 0:
        return None

    if t_years == 0:  # 到期日当天：内在价值 + 阶跃 delta
        if cp == "call":
            intrinsic = max(0.0, spot - strike)
            delta = 1.0 if spot > strike else (0.5 if abs(spot - strike) < 1e-9 else 0.0)
        else:
            intrinsic = max(0.0, strike - spot)
            delta = -1.0 if spot < strike else (-0.5 if abs(spot - strike) < 1e-9 else 0.0)
        return {"price": intrinsic, "delta": delta, "gamma": 0.0, "theta": 0.0, "vega": 0.0}

    sq = iv * math.sqrt(t_years)
    d1 = (math.log(spot / strike) + (rate + 0.5 * iv * iv) * t_years) / sq
    d2 = d1 - sq
    disc = math.exp(-rate * t_years)

    if cp == "call":
        price = spot * norm_cdf(d1) - strike * disc * norm_cdf(d2)
        delta = norm_cdf(d1)
        theta = (-(spot * norm_pdf(d1) * iv) / (2 * math.sqrt(t_years))
                 - rate * strike * disc * norm_cdf(d2))
    else:
        price = strike * disc * norm_cdf(-d2) - spot * norm_cdf(-d1)
        delta = norm_cdf(d1) - 1.0
        theta = (-(spot * norm_pdf(d1) * iv) / (2 * math.sqrt(t_years))
                 + rate * strike * disc * norm_cdf(-d2))

    gamma = norm_pdf(d1) / (spot * sq)
    vega = spot * norm_pdf(d1) * math.sqrt(t_years)

    return {
        "price": price,
        "delta": delta,
        "gamma": gamma,
        "theta": theta / 365.0,  # 每日衰减
        "vega": vega / 100.0,   # 每 1% IV 变化
    }
