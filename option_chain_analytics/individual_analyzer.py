#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
个股期权深度分析
关键价位、预期波动、Gamma暴露、Skew分析、异常检测
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple, Optional

from data_fetcher import StockOptionChain, OptionContract
from options_calculator import fill_greeks


@dataclass
class KeyLevels:
    """关键价位"""
    call_wall: float = 0.0          # Call墙（强阻力）
    call_wall_oi: int = 0
    put_wall: float = 0.0           # Put墙（强支撑）
    put_wall_oi: int = 0
    vol_weighted_resistance: float = 0.0  # 成交量加权阻力
    vol_weighted_support: float = 0.0     # 成交量加权支撑
    max_pain: float = 0.0
    # 强度
    call_wall_strength: str = ""    # "强" / "中" / "弱"
    put_wall_strength: str = ""


@dataclass
class ExpectedMove:
    """预期波动"""
    daily_move: float = 0.0         # 日内预期移动（绝对值）
    weekly_move: float = 0.0        # 本周预期移动
    daily_pct: float = 0.0          # 日内百分比
    weekly_pct: float = 0.0
    resistance_band: Tuple[float, float] = (0.0, 0.0)
    support_band: Tuple[float, float] = (0.0, 0.0)


@dataclass
class GammaProfile:
    """Gamma暴露"""
    max_positive_gamma_strike: float = 0.0
    max_negative_gamma_strike: float = 0.0
    net_gamma: float = 0.0
    gamma_tendency: str = "中性"   # "稳定" / "中性" / "放大"


@dataclass
class SkewAnalysis:
    """偏斜分析"""
    put_skew: float = 0.0           # 25D Put IV - 25D Call IV
    call_skew: float = 0.0          # 10D Call IV - 25D Call IV
    iv_term_structure: float = 0.0  # 近端IV - 远端IV
    put_skew_label: str = ""
    call_skew_label: str = ""
    iv_dispersion: float = 0.0     # IV离散度
    skew_direction: str = "中性"   # 偏度方向


@dataclass
class Anomaly:
    """异常活动"""
    strike: float = 0.0
    cp: str = ""
    type: str = ""         # "volume_spike" / "oi_change" / "spread_warning"
    detail: str = ""
    severity: str = "中"   # "高" / "中" / "低"


@dataclass
class DeltaExposure:
    """Delta暴露分析"""
    net_delta: float = 0.0              # 净Delta敞口
    net_delta_pct: float = 0.0          # 净Delta占总OI比例
    call_delta_sum: float = 0.0         # Call总Delta
    put_delta_sum: float = 0.0          # Put总Delta
    delta_weighted_price: float = 0.0   # Delta加权价格（持仓重心）
    directional_bias: str = "中性"      # 方向性偏向
    total_call_oi: int = 0
    total_put_oi: int = 0


@dataclass
class VolumeProfile:
    """成交量分布分析"""
    top_strikes: List[Tuple[float, int, str]] = field(default_factory=list)  # (strike, volume, cp)
    vwap_strike: float = 0.0            # 成交量加权平均行权价
    call_concentration: float = 0.0     # Call成交量集中度（Top5占比）
    put_concentration: float = 0.0      # Put成交量集中度（Top5占比）
    call_vwap: float = 0.0              # Call成交量加权行权价
    put_vwap: float = 0.0               # Put成交量加权行权价
    total_call_volume: int = 0
    total_put_volume: int = 0
    volume_pcr: float = 0.0             # 成交量PCR


@dataclass
class StockAnalysis:
    """单只股票完整分析"""
    symbol: str
    spot_price: float
    expiry: str
    key_levels: KeyLevels = field(default_factory=KeyLevels)
    expected_move: ExpectedMove = field(default_factory=ExpectedMove)
    gamma_profile: GammaProfile = field(default_factory=GammaProfile)
    skew: SkewAnalysis = field(default_factory=SkewAnalysis)
    delta_exposure: DeltaExposure = field(default_factory=DeltaExposure)
    volume_profile: VolumeProfile = field(default_factory=VolumeProfile)
    anomalies: List[Anomaly] = field(default_factory=list)
    atm_iv: float = 0.0
    atm_call_volume: int = 0
    atm_put_volume: int = 0


def _strength(oi: int, total_oi: int) -> str:
    """评估OI强度"""
    if total_oi <= 0:
        return "弱"
    ratio = oi / total_oi
    if ratio > 0.10:
        return "强"
    elif ratio > 0.05:
        return "中"
    return "弱"


def analyze_stock(chain: StockOptionChain, r: float = 0.05) -> StockAnalysis:
    """对单只股票进行完整期权分析"""
    symbol = chain.symbol.replace('.US', '')
    spot = chain.spot_price
    contracts = chain.contracts

    if not contracts or spot <= 0:
        return StockAnalysis(symbol=symbol, spot_price=spot, expiry=chain.expiry)

    # 补充Greeks
    fill_greeks(contracts, spot, r)

    # 分离Call/Put
    calls = [c for c in contracts if c.cp == 'call']
    puts = [c for c in contracts if c.cp == 'put']

    analysis = StockAnalysis(
        symbol=symbol,
        spot_price=spot,
        expiry=chain.expiry,
    )

    # ─── 1. 关键价位 ───
    analysis.key_levels = _compute_key_levels(calls, puts, spot)

    # ─── 2. 预期波动 ───
    analysis.expected_move = _compute_expected_move(calls, puts, spot)

    # ─── 3. Gamma暴露 ───
    analysis.gamma_profile = _compute_gamma_profile(contracts, spot)

    # ─── 4. Skew分析 ───
    analysis.skew = _compute_skew(calls, puts, spot)

    # ─── 5. Delta暴露分析 ───
    analysis.delta_exposure = _compute_delta_exposure(calls, puts, spot)

    # ─── 6. 成交量分布分析 ───
    analysis.volume_profile = _compute_volume_profile(calls, puts, spot)

    # ─── 7. 异常检测 ───
    analysis.anomalies = _detect_anomalies(contracts)

    # ─── 8. ATM IV ───
    atm_calls = [c for c in calls if abs(c.strike - spot) < spot * 0.02]
    atm_puts = [c for c in puts if abs(c.strike - spot) < spot * 0.02]
    if atm_calls:
        analysis.atm_iv = sum(c.iv for c in atm_calls) / len(atm_calls)
        analysis.atm_call_volume = sum(c.volume for c in atm_calls)
    if atm_puts:
        if analysis.atm_iv == 0:
            analysis.atm_iv = sum(c.iv for c in atm_puts) / len(atm_puts)
        analysis.atm_put_volume = sum(c.volume for c in atm_puts)

    return analysis


def _compute_key_levels(calls: list, puts: list, spot: float) -> KeyLevels:
    """计算关键价位"""
    levels = KeyLevels()

    # Call墙: OI * |Delta| 最大的Call
    if calls:
        call_weighted = [(c.strike, c.open_interest * abs(c.delta), c.open_interest) for c in calls if c.open_interest > 0]
        if call_weighted:
            call_weighted.sort(key=lambda x: x[1], reverse=True)
            levels.call_wall = call_weighted[0][0]
            levels.call_wall_oi = call_weighted[0][2]

    # Put墙: OI * |Delta| 最大的Put
    if puts:
        put_weighted = [(c.strike, c.open_interest * abs(c.delta), c.open_interest) for c in puts if c.open_interest > 0]
        if put_weighted:
            put_weighted.sort(key=lambda x: x[1], reverse=True)
            levels.put_wall = put_weighted[0][0]
            levels.put_wall_oi = put_weighted[0][2]

    # 成交量加权阻力（OTM Calls）
    otm_calls = [c for c in calls if c.strike > spot and c.volume > 0]
    if otm_calls:
        total_vol = sum(c.volume for c in otm_calls)
        levels.vol_weighted_resistance = sum(c.strike * c.volume for c in otm_calls) / total_vol

    # 成交量加权支撑（OTM Puts）
    otm_puts = [c for c in puts if c.strike < spot and c.volume > 0]
    if otm_puts:
        total_vol = sum(c.volume for c in otm_puts)
        levels.vol_weighted_support = sum(c.strike * c.volume for c in otm_puts) / total_vol

    # Max Pain
    levels.max_pain = _calc_max_pain(calls, puts)

    # 强度评估
    total_call_oi = sum(c.open_interest for c in calls)
    total_put_oi = sum(c.open_interest for c in puts)
    levels.call_wall_strength = _strength(levels.call_wall_oi, total_call_oi)
    levels.put_wall_strength = _strength(levels.put_wall_oi, total_put_oi)

    return levels


def _calc_max_pain(calls: list, puts: list) -> float:
    """计算Max Pain"""
    all_strikes = sorted(set(c.strike for c in calls + puts))
    if not all_strikes:
        return 0.0

    min_pain = float('inf')
    max_pain_price = all_strikes[0]

    for target in all_strikes:
        pain = 0
        for c in calls:
            if target > c.strike:
                pain += c.open_interest * (target - c.strike)
        for p in puts:
            if target < p.strike:
                pain += p.open_interest * (p.strike - target)
        if pain < min_pain:
            min_pain = pain
            max_pain_price = target

    return max_pain_price


def _compute_expected_move(calls: list, puts: list, spot: float) -> ExpectedMove:
    """基于ATM跨式价格计算预期波动"""
    move = ExpectedMove()
    atm_range = spot * 0.03  # 3%范围

    # 按到期日分组，使用最近到期的
    from collections import defaultdict
    calls_by_exp = defaultdict(list)
    puts_by_exp = defaultdict(list)
    for c in calls:
        calls_by_exp[c.expiry].append(c)
    for p in puts:
        puts_by_exp[p.expiry].append(p)

    # 取最近到期日
    all_expiries = sorted(set(list(calls_by_exp.keys()) + list(puts_by_exp.keys())))
    if not all_expiries:
        return move

    nearest_exp = all_expiries[0]
    nearest_calls = calls_by_exp.get(nearest_exp, [])
    nearest_puts = puts_by_exp.get(nearest_exp, [])

    atm_calls = [c for c in nearest_calls if abs(c.strike - spot) < atm_range and ((c.bid + c.ask) > 0 or c.last > 0)]
    atm_puts = [p for p in nearest_puts if abs(p.strike - spot) < atm_range and ((p.bid + p.ask) > 0 or p.last > 0)]

    if atm_calls and atm_puts:
        closest_call = min(atm_calls, key=lambda c: abs(c.strike - spot))
        closest_put = min(atm_puts, key=lambda p: abs(p.strike - spot))
        call_mid = (closest_call.bid + closest_call.ask) / 2 if (closest_call.bid + closest_call.ask) > 0 else closest_call.last
        put_mid = (closest_put.bid + closest_put.ask) / 2 if (closest_put.bid + closest_put.ask) > 0 else closest_put.last
        straddle = call_mid + put_mid
        move.daily_move = straddle
        move.daily_pct = (straddle / spot * 100) if spot > 0 else 0

    # 周预期：如果有当周到期(<=7天)用其跨式，否则用日预期*sqrt(5)
    weekly_exp = None
    from datetime import datetime, date
    today = date.today()
    for exp in all_expiries:
        try:
            exp_d = datetime.strptime(exp, '%Y-%m-%d').date() if isinstance(exp, str) else exp
            if 1 <= (exp_d - today).days <= 7:
                weekly_exp = exp
                break
        except Exception:
            pass

    if weekly_exp and weekly_exp != nearest_exp:
        w_calls = [c for c in calls_by_exp.get(weekly_exp, []) if abs(c.strike - spot) < atm_range and ((c.bid + c.ask) > 0 or c.last > 0)]
        w_puts = [p for p in puts_by_exp.get(weekly_exp, []) if abs(p.strike - spot) < atm_range and ((p.bid + p.ask) > 0 or p.last > 0)]
        if w_calls and w_puts:
            wc = min(w_calls, key=lambda c: abs(c.strike - spot))
            wp = min(w_puts, key=lambda p: abs(p.strike - spot))
            wc_mid = (wc.bid + wc.ask) / 2 if (wc.bid + wc.ask) > 0 else wc.last
            wp_mid = (wp.bid + wp.ask) / 2 if (wp.bid + wp.ask) > 0 else wp.last
            w_straddle = wc_mid + wp_mid
            move.weekly_move = w_straddle
            move.weekly_pct = (w_straddle / spot * 100) if spot > 0 else 0

    if move.weekly_move == 0:
        move.weekly_move = move.daily_move * 2.236  # sqrt(5)
        move.weekly_pct = move.daily_pct * 2.236

    # 波动带
    half_daily = move.daily_move * 0.5
    one_half_daily = move.daily_move * 1.5
    move.resistance_band = (spot + half_daily, spot + one_half_daily)
    move.support_band = (spot - one_half_daily, spot - half_daily)

    return move


def _compute_gamma_profile(contracts: list, spot: float) -> GammaProfile:
    """Gamma暴露分析"""
    profile = GammaProfile()

    gamma_by_strike = {}
    for c in contracts:
        # Dollar Gamma = Gamma * OI * S * 1% (每1%价格变动的delta变化金额)
        g_exposure = c.gamma * c.open_interest * spot * 0.01
        # 做市商通常short options：
        #   - Short Call → 负Gamma（追涨杀跌，放大波动）
        #   - Short Put  → 负Gamma（同上）
        # 所以所有OI对MM都是负向Gamma暴露
        # 但Put有内在的正Gamma（下跌时delta趋近-1，gamma下降），
        # 实际中Put Wall处MM对冲会产生正Gamma磁吸效应（稳定）
        # 按标准GEX模型：Call OI为负Gamma暴露，Put OI为正Gamma暴露
        if c.cp == 'call':
            g_exposure = -g_exposure  # Call OI → MM short → 负Gamma
        # Put OI → MM short → 但对冲行为产生正Gamma磁吸
        gamma_by_strike[c.strike] = gamma_by_strike.get(c.strike, 0) + g_exposure

    if not gamma_by_strike:
        return profile

    sorted_by_gamma = sorted(gamma_by_strike.items(), key=lambda x: x[1])
    if sorted_by_gamma:
        profile.max_negative_gamma_strike = sorted_by_gamma[0][0]
        profile.max_positive_gamma_strike = sorted_by_gamma[-1][0]

    profile.net_gamma = sum(gamma_by_strike.values())

    if profile.net_gamma > 0:
        profile.gamma_tendency = "稳定"  # 正净Gamma → MM对冲平抑波动
    elif profile.net_gamma < 0:
        profile.gamma_tendency = "放大"  # 负净Gamma → MM对冲放大波动
    else:
        profile.gamma_tendency = "中性"

    return profile


def _compute_skew(calls: list, puts: list, spot: float) -> SkewAnalysis:
    """偏斜分析"""
    skew = SkewAnalysis()

    # 找25 Delta的期权
    put_25d = [p for p in puts if 0.20 <= abs(p.delta) <= 0.30 and p.iv > 0]
    call_25d = [c for c in calls if 0.20 <= abs(c.delta) <= 0.30 and c.iv > 0]
    call_10d = [c for c in calls if 0.08 <= abs(c.delta) <= 0.15 and c.iv > 0]

    if put_25d and call_25d:
        avg_put_iv = sum(p.iv for p in put_25d) / len(put_25d)
        avg_call_iv = sum(c.iv for c in call_25d) / len(call_25d)
        skew.put_skew = (avg_put_iv - avg_call_iv) * 100  # 百分比

    if call_10d and call_25d:
        avg_10d_iv = sum(c.iv for c in call_10d) / len(call_10d)
        avg_25d_iv = sum(c.iv for c in call_25d) / len(call_25d)
        skew.call_skew = (avg_10d_iv - avg_25d_iv) * 100

    # Put Skew标签
    if skew.put_skew > 5:
        skew.put_skew_label = "防御性强"
    elif skew.put_skew > 2:
        skew.put_skew_label = "轻度防御"
    elif skew.put_skew > 0:
        skew.put_skew_label = "中性偏防"
    elif skew.put_skew > -3:
        skew.put_skew_label = "中性偏贪"
    else:
        skew.put_skew_label = "极度追涨"

    # Call Skew标签
    if skew.call_skew > 5:
        skew.call_skew_label = "投机泡沫"
    elif skew.call_skew > 2:
        skew.call_skew_label = "看涨投机"
    else:
        skew.call_skew_label = "正常"

    # IV离散度（所有合约IV的标准差）
    all_ivs = [c.iv for c in calls + puts if c.iv > 0]
    if len(all_ivs) > 1:
        mean_iv = sum(all_ivs) / len(all_ivs)
        skew.iv_dispersion = (sum((v - mean_iv) ** 2 for v in all_ivs) / len(all_ivs)) ** 0.5

    # 偏度方向
    if skew.put_skew > 2:
        skew.skew_direction = "防御偏斜"
    elif skew.put_skew < -2:
        skew.skew_direction = "追涨偏斜"
    else:
        skew.skew_direction = "中性"

    return skew


def _detect_anomalies(contracts: list) -> List[Anomaly]:
    """异常活动检测"""
    anomalies = []

    # 计算平均值
    all_volumes = [c.volume for c in contracts if c.volume > 0]
    all_oi = [c.open_interest for c in contracts if c.open_interest > 0]

    if not all_volumes:
        return anomalies

    avg_volume = sum(all_volumes) / len(all_volumes)

    for c in contracts:
        # 成交量异常：超过平均值3倍
        if c.volume > avg_volume * 3 and c.volume > 100:
            mid = (c.bid + c.ask) / 2 if (c.bid + c.ask) > 0 else c.last
            anomalies.append(Anomaly(
                strike=c.strike, cp=c.cp,
                type="volume_spike",
                detail=f"{c.cp.upper()} ${c.strike:.0f} Vol={c.volume:,} (avg={avg_volume:,.0f})",
                severity="高" if c.volume > avg_volume * 5 else "中",
            ))

        # 价差异常
        if c.bid > 0 and c.ask > 0:
            spread_pct = (c.ask - c.bid) / ((c.bid + c.ask) / 2)
            if spread_pct > 0.30 and c.volume > 0:
                anomalies.append(Anomaly(
                    strike=c.strike, cp=c.cp,
                    type="spread_warning",
                    detail=f"{c.cp.upper()} ${c.strike:.0f} Spread={spread_pct:.0%}",
                    severity="中",
                ))

    return anomalies


def _compute_delta_exposure(calls: list, puts: list, spot: float) -> DeltaExposure:
    """计算Delta暴露分析"""
    exposure = DeltaExposure()
    
    # Call Delta暴露
    call_delta_sum = 0.0
    call_oi_total = 0
    delta_weighted_price_sum = 0.0
    delta_weight_sum = 0.0
    
    for c in calls:
        if c.open_interest > 0 and abs(c.delta) > 0:
            # Call Delta为正
            call_delta_sum += c.open_interest * c.delta
            call_oi_total += c.open_interest
            weight = c.open_interest * abs(c.delta)
            delta_weighted_price_sum += c.strike * weight
            delta_weight_sum += weight
    
    # Put Delta暴露
    put_delta_sum = 0.0
    put_oi_total = 0
    
    for p in puts:
        if p.open_interest > 0 and abs(p.delta) > 0:
            # Put Delta为负
            put_delta_sum += p.open_interest * p.delta
            put_oi_total += p.open_interest
            weight = p.open_interest * abs(p.delta)
            delta_weighted_price_sum += p.strike * weight
            delta_weight_sum += weight
    
    exposure.call_delta_sum = call_delta_sum
    exposure.put_delta_sum = put_delta_sum
    exposure.net_delta = call_delta_sum + put_delta_sum
    exposure.total_call_oi = call_oi_total
    exposure.total_put_oi = put_oi_total
    
    total_oi = call_oi_total + put_oi_total
    if total_oi > 0:
        exposure.net_delta_pct = exposure.net_delta / total_oi
    
    # Delta加权价格
    if delta_weight_sum > 0:
        exposure.delta_weighted_price = delta_weighted_price_sum / delta_weight_sum
    
    # 方向性偏向
    if exposure.net_delta_pct > 0.05:
        exposure.directional_bias = "偏多"
    elif exposure.net_delta_pct < -0.05:
        exposure.directional_bias = "偏空"
    else:
        exposure.directional_bias = "中性"
    
    return exposure


def _compute_volume_profile(calls: list, puts: list, spot: float) -> VolumeProfile:
    """计算成交量分布分析"""
    profile = VolumeProfile()
    
    # 收集所有有成交量的合约
    vol_contracts = []
    for c in calls + puts:
        if c.volume > 0:
            vol_contracts.append((c.strike, c.volume, c.cp))
    
    if not vol_contracts:
        return profile
    
    # 按成交量排序，取Top 10
    vol_contracts.sort(key=lambda x: x[1], reverse=True)
    profile.top_strikes = vol_contracts[:10]
    
    # 成交量加权平均行权价
    total_volume = sum(v for _, v, _ in vol_contracts)
    if total_volume > 0:
        profile.vwap_strike = sum(s * v for s, v, _ in vol_contracts) / total_volume
    
    # Call/Put分离分析
    call_vols = [(s, v) for s, v, cp in vol_contracts if cp == 'call']
    put_vols = [(s, v) for s, v, cp in vol_contracts if cp == 'put']
    
    profile.total_call_volume = sum(v for _, v in call_vols)
    profile.total_put_volume = sum(v for _, v in put_vols)
    
    # Call VWAP
    if profile.total_call_volume > 0:
        profile.call_vwap = sum(s * v for s, v in call_vols) / profile.total_call_volume
    
    # Put VWAP
    if profile.total_put_volume > 0:
        profile.put_vwap = sum(s * v for s, v in put_vols) / profile.total_put_volume
    
    # 成交量PCR
    if profile.total_call_volume > 0:
        profile.volume_pcr = profile.total_put_volume / profile.total_call_volume
    
    # 集中度分析（Top5占比）
    if call_vols:
        call_vols_sorted = sorted(call_vols, key=lambda x: x[1], reverse=True)
        top5_call_vol = sum(v for _, v in call_vols_sorted[:5])
        profile.call_concentration = top5_call_vol / profile.total_call_volume if profile.total_call_volume > 0 else 0
    
    if put_vols:
        put_vols_sorted = sorted(put_vols, key=lambda x: x[1], reverse=True)
        top5_put_vol = sum(v for _, v in put_vols_sorted[:5])
        profile.put_concentration = top5_put_vol / profile.total_put_volume if profile.total_put_volume > 0 else 0
    
    return profile
