#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
市场整体情绪聚合器
汇总纳指前十分析结果
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Dict
from individual_analyzer import StockAnalysis, Anomaly


@dataclass
class MarketSentiment:
    """市场整体情绪"""
    date: str
    # 综合指标
    total_net_delta: float = 0.0
    avg_put_skew: float = 0.0
    skew_bullish_count: int = 0     # Put Skew > 0 的股票数
    avg_atm_iv: float = 0.0
    iv_dispersion: float = 0.0      # IV离散度
    gamma_tendency: str = "中性"
    # Delta暴露汇总
    weighted_net_delta_pct: float = 0.0  # 加权净Delta百分比
    delta_bullish_count: int = 0         # 偏多股票数
    delta_bearish_count: int = 0         # 偏空股票数
    # 成交量分布汇总
    weighted_volume_pcr: float = 0.0     # 加权成交量PCR
    # 汇总
    bullish_stocks: List[str] = field(default_factory=list)
    bearish_stocks: List[str] = field(default_factory=list)
    all_anomalies: List[Dict] = field(default_factory=list)
    # 一句话
    summary: str = ""
    # 个股详情
    stock_analyses: Dict[str, StockAnalysis] = field(default_factory=dict)


def aggregate(analyses: Dict[str, StockAnalysis], date_str: str) -> MarketSentiment:
    """聚合所有个股分析结果"""
    sentiment = MarketSentiment(date=date_str)

    if not analyses:
        sentiment.summary = "无数据"
        return sentiment

    sentiment.stock_analyses = analyses

    put_skews = []
    atm_ivs = []
    gamma_positive = 0
    gamma_negative = 0
    net_deltas = []
    volume_pcrs = []

    for sym, a in analyses.items():
        # Put Skew
        if a.skew.put_skew != 0:
            put_skews.append(a.skew.put_skew)
            if a.skew.put_skew > 0:
                sentiment.skew_bullish_count += 1

        # ATM IV
        if a.atm_iv > 0:
            atm_ivs.append(a.atm_iv)

        # Gamma倾向
        if a.gamma_profile.net_gamma > 0:
            gamma_positive += 1
        elif a.gamma_profile.net_gamma < 0:
            gamma_negative += 1

        # Delta暴露
        if a.delta_exposure.net_delta_pct != 0:
            net_deltas.append(a.delta_exposure.net_delta_pct)
            if a.delta_exposure.directional_bias == "偏多":
                sentiment.delta_bullish_count += 1
            elif a.delta_exposure.directional_bias == "偏空":
                sentiment.delta_bearish_count += 1

        # 成交量PCR
        if a.volume_profile.volume_pcr > 0:
            volume_pcrs.append(a.volume_profile.volume_pcr)

        # 分类
        if a.skew.put_skew < -3:
            sentiment.bullish_stocks.append(sym)
        elif a.skew.put_skew > 5:
            sentiment.bearish_stocks.append(sym)

        # 异常汇总
        for anom in a.anomalies:
            sentiment.all_anomalies.append({
                'symbol': sym,
                'strike': anom.strike,
                'cp': anom.cp,
                'type': anom.type,
                'detail': anom.detail,
                'severity': anom.severity,
            })

    # 汇总指标
    sentiment.avg_put_skew = sum(put_skews) / len(put_skews) if put_skews else 0
    sentiment.avg_atm_iv = sum(atm_ivs) / len(atm_ivs) if atm_ivs else 0

    if len(atm_ivs) > 1:
        mean_iv = sentiment.avg_atm_iv
        sentiment.iv_dispersion = (sum((v - mean_iv) ** 2 for v in atm_ivs) / len(atm_ivs)) ** 0.5

    if gamma_positive > gamma_negative:
        sentiment.gamma_tendency = "多数稳定"
    elif gamma_negative > gamma_positive:
        sentiment.gamma_tendency = "多数放大"
    else:
        sentiment.gamma_tendency = "中性"

    # Delta暴露汇总
    if net_deltas:
        sentiment.weighted_net_delta_pct = sum(net_deltas) / len(net_deltas) * 100

    # 成交量PCR汇总
    if volume_pcrs:
        sentiment.weighted_volume_pcr = sum(volume_pcrs) / len(volume_pcrs)

    # 一句话总结
    sentiment.summary = _generate_summary(sentiment)
    return sentiment


def _generate_summary(s: MarketSentiment) -> str:
    """生成一句话总结"""
    parts = []

    # 整体方向
    if s.avg_put_skew > 5:
        parts.append("市场整体偏防御")
    elif s.avg_put_skew > 2:
        parts.append("市场轻度防御")
    elif s.avg_put_skew > -2:
        parts.append("市场中性")
    elif s.avg_put_skew > -5:
        parts.append("市场偏贪婪")
    else:
        parts.append("市场极度贪婪")

    # Skew
    if s.skew_bullish_count >= 8:
        parts.append(f"Skew普遍走高({s.skew_bullish_count}/10)")
    elif s.skew_bullish_count <= 3:
        parts.append(f"Skew偏低({s.skew_bullish_count}/10)")

    # Delta暴露
    if s.weighted_net_delta_pct > 5:
        parts.append(f"Delta偏多({s.weighted_net_delta_pct:+.1f}%)")
    elif s.weighted_net_delta_pct < -5:
        parts.append(f"Delta偏空({s.weighted_net_delta_pct:+.1f}%)")

    # 成交量PCR
    if s.weighted_volume_pcr > 1.2:
        parts.append(f"成交PCR偏高({s.weighted_volume_pcr:.2f})")
    elif s.weighted_volume_pcr < 0.8 and s.weighted_volume_pcr > 0:
        parts.append(f"成交PCR偏低({s.weighted_volume_pcr:.2f})")

    # 异常
    high_anomalies = [a for a in s.all_anomalies if a['severity'] == '高']
    if high_anomalies:
        syms = list(set(a['symbol'] for a in high_anomalies))
        parts.append(f"{'、'.join(syms)}出现异常活动")

    # Gamma
    if "放大" in s.gamma_tendency:
        parts.append("警惕日内加速行情")

    # IV
    if s.avg_atm_iv > 0.40:
        parts.append(f"IV偏高({s.avg_atm_iv:.0%})")
    elif s.avg_atm_iv < 0.20:
        parts.append(f"IV偏低({s.avg_atm_iv:.0%})")

    return "，".join(parts) + "。"

