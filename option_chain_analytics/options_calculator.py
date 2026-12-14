#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Black-Scholes 期权计算器
反推IV、计算Greeks
"""
from __future__ import annotations

import math
from typing import Optional


def _norm_cdf(x: float) -> float:
    """标准正态CDF（Abramowitz近似）"""
    a1, a2, a3, a4, a5 = 0.254829592, -0.284496736, 1.421413741, -1.453152027, 1.061405429
    p = 0.3275911
    sign = 1 if x >= 0 else -1
    x = abs(x)
    t = 1.0 / (1.0 + p * x)
    y = 1.0 - (((((a5 * t + a4) * t) + a3) * t + a2) * t + a1) * t * math.exp(-x * x / 2)
    return 0.5 * (1.0 + sign * y)


def _norm_pdf(x: float) -> float:
    """标准正态PDF"""
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def bs_d1(S: float, K: float, T: float, r: float, sigma: float) -> float:
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return 0.0
    return (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * math.sqrt(T))


def bs_d2(S: float, K: float, T: float, r: float, sigma: float) -> float:
    return bs_d1(S, K, T, r, sigma) - sigma * math.sqrt(T)


def bs_price(S: float, K: float, T: float, r: float, sigma: float, cp: str) -> float:
    """BS理论价格"""
    if T <= 0:
        return max(S - K, 0) if cp == 'call' else max(K - S, 0)
    d1 = bs_d1(S, K, T, r, sigma)
    d2 = d1 - sigma * math.sqrt(T)
    if cp == 'call':
        return S * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    else:
        return K * math.exp(-r * T) * _norm_cdf(-d2) - S * _norm_cdf(-d1)


def implied_volatility(market_price: float, S: float, K: float, T: float,
                       r: float, cp: str, tol: float = 1e-6, max_iter: int = 100) -> float:
    """牛顿法反推隐含波动率"""
    if T <= 0 or market_price <= 0:
        return 0.0

    # 内在价值
    intrinsic = max(S - K, 0) if cp == 'call' else max(K - S, 0)
    if market_price < intrinsic * 0.5:
        return 0.0

    sigma = 0.30  # 初始猜测
    for _ in range(max_iter):
        price = bs_price(S, K, T, r, sigma, cp)
        diff = price - market_price

        vega = S * _norm_pdf(bs_d1(S, K, T, r, sigma)) * math.sqrt(T)
        if vega < 1e-10:
            break

        sigma -= diff / vega
        sigma = max(sigma, 0.001)
        sigma = min(sigma, 5.0)

        if abs(diff) < tol:
            break

    return max(sigma, 0.0)


def delta(S: float, K: float, T: float, r: float, sigma: float, cp: str) -> float:
    if T <= 0 or sigma <= 0:
        if cp == 'call':
            return 1.0 if S > K else 0.0
        return -1.0 if S < K else 0.0
    d1 = bs_d1(S, K, T, r, sigma)
    if cp == 'call':
        return _norm_cdf(d1)
    else:
        return _norm_cdf(d1) - 1.0


def gamma(S: float, K: float, T: float, r: float, sigma: float) -> float:
    if T <= 0 or sigma <= 0 or S <= 0:
        return 0.0
    d1 = bs_d1(S, K, T, r, sigma)
    return _norm_pdf(d1) / (S * sigma * math.sqrt(T))


def theta(S: float, K: float, T: float, r: float, sigma: float, cp: str) -> float:
    if T <= 0 or sigma <= 0:
        return 0.0
    d1 = bs_d1(S, K, T, r, sigma)
    d2 = d1 - sigma * math.sqrt(T)
    common = -(S * _norm_pdf(d1) * sigma) / (2 * math.sqrt(T))
    if cp == 'call':
        return common - r * K * math.exp(-r * T) * _norm_cdf(d2)
    else:
        return common + r * K * math.exp(-r * T) * _norm_cdf(-d2)


def vega(S: float, K: float, T: float, r: float, sigma: float) -> float:
    if T <= 0 or sigma <= 0:
        return 0.0
    d1 = bs_d1(S, K, T, r, sigma)
    return S * _norm_pdf(d1) * math.sqrt(T) / 100  # 每1% IV变化


def fill_greeks(contracts: list, spot: float, r: float = 0.05) -> None:
    """为合约列表补充缺失的IV和Greeks（原地修改）"""
    from datetime import datetime, date
    today = date.today()

    for c in contracts:
        # 计算到期时间（年）
        try:
            if isinstance(c.expiry, str):
                exp_date = datetime.strptime(c.expiry, '%Y-%m-%d').date()
            else:
                exp_date = c.expiry
            T = max((exp_date - today).days, 0) / 365.0
        except Exception:
            T = 1 / 365.0

        mid = (c.bid + c.ask) / 2 if (c.bid + c.ask) > 0 else c.last
        if mid <= 0:
            continue

        # 反推IV（如果没有）
        if c.iv <= 0:
            c.iv = implied_volatility(mid, spot, c.strike, T, r, c.cp)

        # 计算Greeks（如果没有）
        if c.iv > 0:
            if c.delta == 0:
                c.delta = delta(spot, c.strike, T, r, c.iv, c.cp)
            if c.gamma == 0:
                c.gamma = gamma(spot, c.strike, T, r, c.iv)
            if c.theta == 0:
                c.theta = theta(spot, c.strike, T, r, c.iv, c.cp)
            if c.vega == 0:
                c.vega = vega(spot, c.strike, T, r, c.iv)
