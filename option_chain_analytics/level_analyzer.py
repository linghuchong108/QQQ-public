#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
关键价位攻防推演模块
基于期权持仓结构推演多空双方在关键价位的博弈路径
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional
from individual_analyzer import StockAnalysis, KeyLevels


@dataclass
class LevelQuality:
    """价位质量评估"""
    level: float = 0.0
    level_type: str = ""        # "阻力" / "支撑"
    source: str = ""            # "Call墙" / "Put墙" / "成交量加权"
    oi_strength: float = 0.0    # OI强度（相对均值倍数）
    volume_strength: float = 0.0  # 成交量强度（相对均值倍数）
    quality: str = ""           # "静态防守" / "动态进攻" / "双重阻力" / "静态护盾" / "临时对冲" / "铁壁支撑"
    description: str = ""       # 描述
    breakthrough_implication: str = ""  # 突破后的含义


@dataclass
class BattleZone:
    """多空争夺区域"""
    price: float = 0.0
    call_volume: int = 0
    put_volume: int = 0
    call_oi: int = 0
    put_oi: int = 0
    battle_intensity: str = ""  # "激烈" / "温和" / "单向"
    battle_script: str = ""     # 推演剧本


@dataclass
class GammaAcceleration:
    """Gamma加速带"""
    trigger_price: float = 0.0      # 触发价位
    target_price: float = 0.0       # 目标价位
    direction: str = ""             # "上行" / "下行"
    acceleration_strength: str = "" # "强" / "中" / "弱"
    trigger_condition: str = ""     # 触发条件
    description: str = ""


@dataclass
class StockBattlePlan:
    """个股攻防推演"""
    symbol: str = ""
    spot_price: float = 0.0
    # 阻力评估
    resistance_levels: List[LevelQuality] = field(default_factory=list)
    # 支撑评估
    support_levels: List[LevelQuality] = field(default_factory=list)
    # 多空争夺区
    battle_zones: List[BattleZone] = field(default_factory=list)
    # Gamma加速带
    gamma_accelerations: List[GammaAcceleration] = field(default_factory=list)
    # 综合推演
    battle_summary: str = ""


@dataclass
class IntradayPath:
    """日内路径推演"""
    base_scenario: str = ""         # 基准情景
    base_probability: float = 0.0   # 基准概率
    bull_scenario: str = ""         # 多头加速情景
    bull_probability: float = 0.0
    bear_scenario: str = ""         # 空头加速情景
    bear_probability: float = 0.0
    key_time_windows: List[str] = field(default_factory=list)


@dataclass
class LevelBattleAnalysis:
    """完整攻防分析结果"""
    date: str = ""
    stock_battles: Dict[str, StockBattlePlan] = field(default_factory=dict)
    qqq_path: IntradayPath = field(default_factory=IntradayPath)
    battle_summary: str = ""


def analyze_level_quality(analysis: StockAnalysis) -> List[LevelQuality]:
    """分析关键价位的质量"""
    qualities = []
    spot = analysis.spot_price
    kl = analysis.key_levels
    vp = analysis.volume_profile

    if spot <= 0:
        return qualities

    # 计算平均OI和成交量作为基准
    avg_oi = (analysis.delta_exposure.total_call_oi + analysis.delta_exposure.total_put_oi) / 2
    avg_vol = (vp.total_call_volume + vp.total_put_volume) / 2

    # Call墙分析（阻力）
    if kl.call_wall > 0:
        quality = LevelQuality(
            level=kl.call_wall,
            level_type="阻力",
            source="Call墙",
            oi_strength=kl.call_wall_oi / avg_oi if avg_oi > 0 else 0,
        )

        # 判断质量
        if quality.oi_strength > 5 and quality.volume_strength < 3:
            quality.quality = "静态防守"
            quality.description = f"Call墙${kl.call_wall:.0f}由OI主导（{quality.oi_strength:.1f}倍均量），为做市商对冲盘，相对稳定"
            quality.breakthrough_implication = "突破难度大，需要强催化剂"
        elif quality.volume_strength > 5 and quality.oi_strength < 2:
            quality.quality = "动态进攻"
            quality.description = f"Call墙${kl.call_wall:.0f}由成交量主导（{quality.volume_strength:.1f}倍均量），为买方力量"
            quality.breakthrough_implication = "突破后可能触发逼空，价格加速上行"
        elif quality.oi_strength > 5 and quality.volume_strength > 5:
            quality.quality = "双重阻力"
            quality.description = f"Call墙${kl.call_wall:.0f}OI和成交量都高，为极强阻力"
            quality.breakthrough_implication = "极难突破，但一旦突破将剧烈加速"
        else:
            quality.quality = "普通阻力"
            quality.description = f"Call墙${kl.call_wall:.0f}强度一般"
            quality.breakthrough_implication = "可能被试探性突破"

        qualities.append(quality)

    # 成交量加权阻力
    if vp.call_vwap > 0 and vp.call_vwap != kl.call_wall:
        quality = LevelQuality(
            level=vp.call_vwap,
            level_type="阻力",
            source="成交量加权",
            volume_strength=vp.call_concentration,
        )
        quality.quality = "动态进攻"
        quality.description = f"Call成交量密集区${vp.call_vwap:.0f}，为近期买方成本区"
        quality.breakthrough_implication = "站上此价位将解放套牢盘，形成支撑"
        qualities.append(quality)

    return qualities


def analyze_support_quality(analysis: StockAnalysis) -> List[LevelQuality]:
    """分析支撑位的质量"""
    qualities = []
    spot = analysis.spot_price
    kl = analysis.key_levels
    vp = analysis.volume_profile

    if spot <= 0:
        return qualities

    avg_oi = (analysis.delta_exposure.total_call_oi + analysis.delta_exposure.total_put_oi) / 2
    avg_vol = (vp.total_call_volume + vp.total_put_volume) / 2

    # Put墙分析（支撑）
    if kl.put_wall > 0:
        quality = LevelQuality(
            level=kl.put_wall,
            level_type="支撑",
            source="Put墙",
            oi_strength=kl.put_wall_oi / avg_oi if avg_oi > 0 else 0,
        )

        if quality.oi_strength > 5:
            quality.quality = "静态护盾"
            quality.description = f"Put墙${kl.put_wall:.0f}由OI主导（{quality.oi_strength:.1f}倍均量），支撑稳固"
            quality.breakthrough_implication = "跌破难度大，需要强利空"
        elif avg_vol > 0:
            quality.quality = "临时对冲"
            quality.description = f"Put墙${kl.put_wall:.0f}为短期对冲盘，支撑力度有限"
            quality.breakthrough_implication = "一旦跌破可能引发踩踏"
        else:
            quality.quality = "普通支撑"
            quality.description = f"Put墙${kl.put_wall:.0f}强度一般"

        qualities.append(quality)

    # 成交量加权支撑
    if vp.put_vwap > 0 and vp.put_vwap != kl.put_wall:
        quality = LevelQuality(
            level=vp.put_vwap,
            level_type="支撑",
            source="成交量加权",
            volume_strength=vp.put_concentration,
        )
        quality.quality = "动态支撑"
        quality.description = f"Put成交量密集区${vp.put_vwap:.0f}，为近期空方成本区"
        quality.breakthrough_implication = "跌破此价位将触发止损盘"
        qualities.append(quality)

    return qualities


def identify_battle_zones(analysis: StockAnalysis) -> List[BattleZone]:
    """识别多空争夺区域"""
    zones = []
    spot = analysis.spot_price
    vp = analysis.volume_profile

    if spot <= 0:
        return zones

    # 从top_strikes中寻找Call和Put都放量的价位
    call_strikes = {s: v for s, v, cp in vp.top_strikes if cp == 'call'}
    put_strikes = {s: v for s, v, cp in vp.top_strikes if cp == 'put'}

    # 寻找相近价位的Call和Put都放量
    for strike, call_vol in call_strikes.items():
        for put_strike, put_vol in put_strikes.items():
            # 相邻行权价（差距在2%以内）
            if abs(strike - put_strike) / spot < 0.02:
                # 计算战斗强度
                avg_vol = (vp.total_call_volume + vp.total_put_volume) / 50  # 估算均量
                call_ratio = call_vol / avg_vol if avg_vol > 0 else 0
                put_ratio = put_vol / avg_vol if avg_vol > 0 else 0

                if call_ratio > 3 and put_ratio > 3:
                    intensity = "激烈" if min(call_ratio, put_ratio) > 10 else "温和"

                    zone = BattleZone(
                        price=(strike + put_strike) / 2,
                        call_volume=call_vol,
                        put_volume=put_vol,
                        battle_intensity=intensity,
                    )

                    # 生成推演剧本
                    if zone.price > spot:
                        zone.battle_script = (
                            f"${zone.price:.0f}是多空决战点（Call {call_vol:,}张 vs Put {put_vol:,}张）。"
                            f"价格一旦触及将遭遇激烈争夺，若站稳则打开上行空间，若受阻则回落。"
                        )
                    else:
                        zone.battle_script = (
                            f"${zone.price:.0f}是多空决战点（Call {call_vol:,}张 vs Put {put_vol:,}张）。"
                            f"价格若跌破此位将触发多头止损，若守住则形成反弹基础。"
                        )

                    zones.append(zone)

    # 按距离现价排序
    zones.sort(key=lambda z: abs(z.price - spot))
    return zones[:3]  # 最多返回3个争夺区


def identify_gamma_acceleration(analysis: StockAnalysis) -> List[GammaAcceleration]:
    """识别Gamma加速带"""
    accelerations = []
    spot = analysis.spot_price
    gp = analysis.gamma_profile

    if spot <= 0 or gp.net_gamma >= 0:
        return accelerations  # 正Gamma不会加速

    # 负Gamma状态下，突破关键价位可能触发加速
    kl = analysis.key_levels

    # 上行加速：突破Call墙后
    if kl.call_wall > spot:
        target = kl.call_wall * 1.05  # 目标：Call墙上方5%
        accelerations.append(GammaAcceleration(
            trigger_price=kl.call_wall,
            target_price=target,
            direction="上行",
            acceleration_strength="强" if abs(gp.net_gamma) > 0.01 else "中",
            trigger_condition=f"价格有效突破${kl.call_wall:.0f}（连续2根1分钟K线站稳）",
            description=f"突破${kl.call_wall:.0f}后进入Gamma加速，做市商被迫delta对冲买入，价格可能在几分钟内冲击${target:.0f}",
        ))

    # 下行加速：跌破Put墙后
    if kl.put_wall < spot and kl.put_wall > 0:
        target = kl.put_wall * 0.95  # 目标：Put墙下方5%
        accelerations.append(GammaAcceleration(
            trigger_price=kl.put_wall,
            target_price=target,
            direction="下行",
            acceleration_strength="强" if abs(gp.net_gamma) > 0.01 else "中",
            trigger_condition=f"价格有效跌破${kl.put_wall:.0f}（连续2根1分钟K线破位）",
            description=f"跌破${kl.put_wall:.0f}后进入Gamma加速，做市商被迫delta对冲卖出，价格可能在几分钟内冲击${target:.0f}",
        ))

    return accelerations


def generate_intraday_path(qqq_analysis: StockAnalysis, stock_battles: Dict[str, StockBattlePlan]) -> IntradayPath:
    """生成日内路径推演"""
    path = IntradayPath()

    if not qqq_analysis or qqq_analysis.spot_price <= 0:
        return path

    spot = qqq_analysis.spot_price
    kl = qqq_analysis.key_levels
    em = qqq_analysis.expected_move

    # 识别关键阻力和支撑
    resistance = kl.call_wall if kl.call_wall > spot else kl.vol_weighted_resistance
    support = kl.put_wall if kl.put_wall < spot else kl.vol_weighted_support

    # 基准情景
    if em.daily_move > 0:
        path.base_scenario = (
            f"QQQ在${support:.0f}-${resistance:.0f}区间震荡。"
            f"预期日波动±${em.daily_move:.1f}（{em.daily_pct:.1f}%）。"
            f"价格在关键价位附近反复试探，等待方向选择。"
        )
        path.base_probability = 0.5

    # 多头加速情景
    if resistance > 0:
        path.bull_scenario = (
            f"若开盘后站上${resistance:.0f}，触发空头回补，"
            f"价格可能加速冲击${resistance * 1.02:.0f}-${resistance * 1.05:.0f}。"
            f"关注开盘30分钟内能否有效突破。"
        )
        path.bull_probability = 0.25

    # 空头加速情景
    if support > 0:
        path.bear_scenario = (
            f"若跌破${support:.0f}，触发多头止损，"
            f"价格可能加速下探${support * 0.98:.0f}-${support * 0.95:.0f}。"
            f"关注成交量是否放大确认破位有效。"
        )
        path.bear_probability = 0.25

    # 关键时间窗口
    path.key_time_windows = [
        "开盘30分钟：多空决战，确定日内方向",
        "午盘11:00-13:00：方向确认或反转",
        "尾盘14:00-16:00：趋势延续或获利了结",
    ]

    return path


def generate_battle_plan(analysis: StockAnalysis) -> StockBattlePlan:
    """生成个股攻防推演"""
    plan = StockBattlePlan(
        symbol=analysis.symbol,
        spot_price=analysis.spot_price,
    )

    # 阻力质量评估
    plan.resistance_levels = analyze_level_quality(analysis)

    # 支撑硬度评估
    plan.support_levels = analyze_support_quality(analysis)

    # 多空争夺区
    plan.battle_zones = identify_battle_zones(analysis)

    # Gamma加速带
    plan.gamma_accelerations = identify_gamma_acceleration(analysis)

    # 综合推演
    plan.battle_summary = _build_stock_summary(plan)

    return plan


def _build_stock_summary(plan: StockBattlePlan) -> str:
    """构建个股推演摘要"""
    parts = []

    # 阻力推演
    for r in plan.resistance_levels[:2]:
        if r.quality in ["动态进攻", "双重阻力"]:
            parts.append(r.description + "。" + r.breakthrough_implication)

    # 支撑推演
    for s in plan.support_levels[:1]:
        if s.quality in ["临时对冲", "铁壁支撑"]:
            parts.append(s.description + "。" + s.breakthrough_implication)

    # 争夺区
    for z in plan.battle_zones[:1]:
        parts.append(z.battle_script)

    # Gamma加速
    for g in plan.gamma_accelerations[:1]:
        parts.append(g.description)

    if not parts:
        parts.append(f"{plan.symbol}无特殊攻防信号")

    return "；".join(parts) + "。"


def generate_level_battle_analysis(
    analyses: Dict[str, StockAnalysis],
    qqq_analysis: Optional[StockAnalysis],
    date_str: str
) -> LevelBattleAnalysis:
    """生成完整攻防分析"""
    result = LevelBattleAnalysis(date=date_str)

    # 个股攻防推演
    for sym, analysis in analyses.items():
        result.stock_battles[sym] = generate_battle_plan(analysis)

    # QQQ日内路径推演
    if qqq_analysis:
        result.qqq_path = generate_intraday_path(qqq_analysis, result.stock_battles)

    # 总结
    result.battle_summary = _build_overall_summary(result)

    return result


def _build_overall_summary(result: LevelBattleAnalysis) -> str:
    """构建整体攻防摘要"""
    parts = []

    # QQQ路径推演
    if result.qqq_path.base_scenario:
        parts.append(f"【基准情景】{result.qqq_path.base_scenario}")
    if result.qqq_path.bull_scenario:
        parts.append(f"【多头加速】{result.qqq_path.bull_scenario}")
    if result.qqq_path.bear_scenario:
        parts.append(f"【空头加速】{result.qqq_path.bear_scenario}")

    # 关键股票推演
    key_stocks = ["NVDA", "TSLA", "AAPL", "MSFT"]
    for sym in key_stocks:
        if sym in result.stock_battles:
            battle = result.stock_battles[sym]
            if battle.battle_summary and "无特殊" not in battle.battle_summary:
                parts.append(f"【{sym}】{battle.battle_summary}")

    return "\n".join(parts)
