#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
市场情绪深度诊断模块
诊断市场情绪的"质量"与"矛盾"，揭露隐藏在平均值下的致命细节
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional
from individual_analyzer import StockAnalysis, Anomaly


@dataclass
class ConsistencyRisk:
    """一致性风险诊断"""
    skew_bullish_count: int = 0
    skew_bearish_count: int = 0
    total_count: int = 0
    consistency_rate: float = 0.0  # 一致率 (0~1)
    risk_level: str = ""           # "高度一致" / "偏一致" / "分化" / "严重分化" / "极度割裂"
    diagnosis: str = ""
    implication: str = ""


@dataclass
class IVSkewDivergence:
    """情绪与波动背离诊断"""
    avg_iv: float = 0.0
    avg_skew: float = 0.0
    divergence_type: str = ""      # "高压锅" / "方向未跟随" / "方向明确恐慌" / "正常"
    diagnosis: str = ""
    implication: str = ""


@dataclass
class SpeculativeSignal:
    """极度投机信号"""
    symbol: str = ""
    strike: float = 0.0
    spot_price: float = 0.0
    otm_pct: float = 0.0           # 虚值程度
    volume: int = 0
    avg_volume: float = 0.0
    volume_ratio: float = 0.0      # 成交量倍数
    severity: str = ""             # "极度疯狂" / "高度投机" / "明显异动"
    diagnosis: str = ""


@dataclass
class DefenseQuality:
    """防御含金量分析"""
    symbol: str = ""
    put_skew: float = 0.0
    put_volume: int = 0
    put_volume_ratio: float = 0.0  # Put成交量相对平均
    defense_type: str = ""         # "主动防御" / "被动躺平" / "表面无防实际有" / "表面防御实际虚"
    diagnosis: str = ""


@dataclass
class Contradiction:
    """矛盾情绪"""
    symbol: str = ""
    contradiction_type: str = ""   # "多空对峙" / "观望等待" / "掩护操作"
    details: str = ""
    severity: str = "中"


@dataclass
class SentimentDiagnosis:
    """情绪诊断完整结果"""
    date: str = ""
    # 一致性风险
    consistency: ConsistencyRisk = field(default_factory=ConsistencyRisk)
    # 情绪波动背离
    iv_skew_divergence: IVSkewDivergence = field(default_factory=IVSkewDivergence)
    # 极度投机信号
    speculative_signals: List[SpeculativeSignal] = field(default_factory=list)
    # 防御含金量
    defense_analysis: List[DefenseQuality] = field(default_factory=list)
    # 矛盾情绪
    contradictions: List[Contradiction] = field(default_factory=list)
    # 综合诊断
    diagnosis_summary: str = ""
    # 交易建议
    trading_advice: str = ""


def diagnose_consistency(analyses: Dict[str, StockAnalysis]) -> ConsistencyRisk:
    """诊断一致性风险"""
    risk = ConsistencyRisk()
    risk.total_count = len(analyses)

    if risk.total_count == 0:
        risk.risk_level = "无数据"
        return risk

    for sym, a in analyses.items():
        if a.skew.put_skew < -2:  # 看涨偏斜
            risk.skew_bullish_count += 1
        elif a.skew.put_skew > 2:  # 看跌偏斜
            risk.skew_bearish_count += 1

    # 一致率 = max(看涨, 看跌) / 总数
    aligned_count = max(risk.skew_bullish_count, risk.skew_bearish_count)
    risk.consistency_rate = aligned_count / risk.total_count

    # 风险等级
    if risk.consistency_rate >= 0.8:
        risk.risk_level = "高度一致"
        risk.diagnosis = f"Skew一致率{aligned_count}/{risk.total_count}，市场方向高度一致"
        risk.implication = "单边行情概率大，顺势交易为主"
    elif risk.consistency_rate >= 0.6:
        risk.risk_level = "偏一致"
        risk.diagnosis = f"Skew一致率{aligned_count}/{risk.total_count}，市场偏向一致"
        risk.implication = "趋势延续概率较高，可适度跟随"
    elif risk.consistency_rate >= 0.4:
        risk.risk_level = "分化"
        risk.diagnosis = f"Skew一致率{aligned_count}/{risk.total_count}，市场出现分化"
        risk.implication = "震荡为主，不宜追涨杀跌"
    elif risk.consistency_rate >= 0.2:
        risk.risk_level = "严重分化"
        risk.diagnosis = f"Skew一致率仅{aligned_count}/{risk.total_count}，市场严重分化"
        risk.implication = "多空双杀风险高，控制仓位"
    else:
        risk.risk_level = "极度割裂"
        risk.diagnosis = f"Skew一致率仅{aligned_count}/{risk.total_count}，市场情绪极度割裂，指数难以形成合力"
        risk.implication = "警惕日内多空双杀，轻仓观望为宜"

    return risk


def diagnose_iv_skew_divergence(analyses: Dict[str, StockAnalysis]) -> IVSkewDivergence:
    """诊断情绪与波动背离"""
    div = IVSkewDivergence()

    ivs = [a.atm_iv for a in analyses.values() if a.atm_iv > 0]
    skews = [a.skew.put_skew for a in analyses.values() if a.skew.put_skew != 0]

    if not ivs or not skews:
        div.divergence_type = "数据不足"
        return div

    div.avg_iv = sum(ivs) / len(ivs)
    div.avg_skew = sum(skews) / len(skews)

    # 判断背离类型
    if div.avg_iv > 0.40 and abs(div.avg_skew) < 2:
        div.divergence_type = "高压锅"
        div.diagnosis = f"市场处于高压状态：平均IV={div.avg_iv:.0%}要求大波动，但Skew={div.avg_skew:+.1f}%未指明方向"
        div.implication = "任何突发消息都可能引发剧烈单边走势，方向无法预测，策略上必须轻仓"
    elif div.avg_iv > 0.40 and abs(div.avg_skew) >= 5:
        div.divergence_type = "方向明确恐慌"
        direction = "看跌" if div.avg_skew > 0 else "看涨"
        div.diagnosis = f"高IV({div.avg_iv:.0%})配合极端Skew({div.avg_skew:+.1f}%)，市场明确{direction}"
        div.implication = f"{direction}方向已确认，但IV过高意味着期权成本昂贵，考虑卖权策略"
    elif div.avg_iv < 0.25 and abs(div.avg_skew) >= 5:
        div.divergence_type = "方向未跟随"
        div.diagnosis = f"低IV({div.avg_iv:.0%})但极端Skew({div.avg_skew:+.1f}%)，方向信号强但波动率未跟随"
        div.implication = "市场已选定方向但尚未开始大幅波动，可能是布局时机"
    else:
        div.divergence_type = "正常"
        div.diagnosis = f"IV({div.avg_iv:.0%})与Skew({div.avg_skew:+.1f}%)关系正常"
        div.implication = "无特殊信号"

    return div


def diagnose_speculative_frenzy(analyses: Dict[str, StockAnalysis]) -> List[SpeculativeSignal]:
    """检测极度投机信号"""
    signals = []

    for sym, a in analyses.items():
        spot = a.spot_price
        if spot <= 0:
            continue

        # 扫描深度虚值 Call（行权价 > 现价 20% 以上）
        for contract in _get_all_contracts(a):
            if contract.cp != 'call':
                continue
            if contract.strike <= spot * 1.20:  # 至少虚值20%
                continue
            if contract.volume <= 0:
                continue

            otm_pct = (contract.strike - spot) / spot * 100

            # 计算成交量倍数（相对于该股票所有合约平均）
            avg_vol = _get_avg_volume(a)
            if avg_vol <= 0:
                continue

            vol_ratio = contract.volume / avg_vol

            if vol_ratio >= 5:  # 至少5倍才记录
                severity = "极度疯狂" if vol_ratio >= 20 else "高度投机" if vol_ratio >= 10 else "明显异动"

                signal = SpeculativeSignal(
                    symbol=sym,
                    strike=contract.strike,
                    spot_price=spot,
                    otm_pct=otm_pct,
                    volume=contract.volume,
                    avg_volume=avg_vol,
                    volume_ratio=vol_ratio,
                    severity=severity,
                    diagnosis=f"{sym} ${contract.strike:.0f} Call 成交量是均量的{vol_ratio:.0f}倍（虚值{otm_pct:.0f}%），"
                              f"这是非理性投机信号。历史上此类信号出现后，股价短期见顶的概率较高。"
                              f"该合约的买方大概率全部归零，但其平仓过程可能引发标的剧烈波动。"
                )
                signals.append(signal)

    # 按成交量倍数排序，取前5
    signals.sort(key=lambda x: x.volume_ratio, reverse=True)
    return signals[:5]


def diagnose_defense_quality(analyses: Dict[str, StockAnalysis]) -> List[DefenseQuality]:
    """诊断防御含金量"""
    results = []

    for sym, a in analyses.items():
        put_skew = a.skew.put_skew
        put_volume = a.atm_put_volume
        put_vol_ratio = a.volume_profile.volume_pcr  # Put/Call成交量比

        # 判断防御类型
        if put_skew > 2 and put_vol_ratio > 1.0:
            defense_type = "主动防御"
            diagnosis = f"{sym} Put Skew={put_skew:+.1f}%且Put成交量活跃(PCR={put_vol_ratio:.2f})，市场在积极避险"
        elif abs(put_skew) <= 2 and put_vol_ratio < 0.8:
            defense_type = "被动躺平"
            diagnosis = f"{sym} Put Skew={put_skew:+.1f}%中性且Put成交量低迷(PCR={put_vol_ratio:.2f})，无明确防御意愿"
        elif put_skew <= 0 and put_vol_ratio > 1.2:
            defense_type = "表面无防实际有"
            diagnosis = f"{sym} Put Skew={put_skew:+.1f}%无防御但Put成交量极高(PCR={put_vol_ratio:.2f})，隐性避险需求存在，可能是聪明钱在行动"
        elif put_skew > 2 and put_vol_ratio < 0.6:
            defense_type = "表面防御实际虚"
            diagnosis = f"{sym} Put Skew={put_skew:+.1f}%显示防御但Put成交量极低(PCR={put_vol_ratio:.2f})，口头防御无实际行动"
        else:
            defense_type = "中性"
            diagnosis = f"{sym} Put Skew={put_skew:+.1f}%, PCR={put_vol_ratio:.2f}，防御状态正常"

        results.append(DefenseQuality(
            symbol=sym,
            put_skew=put_skew,
            put_volume=put_volume,
            put_volume_ratio=put_vol_ratio,
            defense_type=defense_type,
            diagnosis=diagnosis,
        ))

    return results


def diagnose_contradictions(analyses: Dict[str, StockAnalysis]) -> List[Contradiction]:
    """检测矛盾情绪"""
    contradictions = []

    for sym, a in analyses.items():
        # 检测多空对峙：Call和Put都异常放量
        call_anomalies = [an for an in a.anomalies if an.cp == 'call' and an.severity == '高']
        put_anomalies = [an for an in a.anomalies if an.cp == 'put' and an.severity == '高']

        if call_anomalies and put_anomalies:
            contradictions.append(Contradiction(
                symbol=sym,
                contradiction_type="多空对峙",
                details=f"{sym} Call端和Put端同时出现巨量异动，多空激烈对峙，预示大幅波动即将到来",
                severity="高",
            ))

        # 检测观望等待：高IV + 低成交量
        if a.atm_iv > 0.40 and a.volume_profile.total_call_volume + a.volume_profile.total_put_volume < 100:
            contradictions.append(Contradiction(
                symbol=sym,
                contradiction_type="观望等待",
                details=f"{sym} IV={a.atm_iv:.0%}偏高但成交量低迷，市场在等待催化剂",
                severity="中",
            ))

        # 检测掩护操作：极端Skew + Call异常放量
        if a.skew.put_skew > 5 and call_anomalies:
            contradictions.append(Contradiction(
                symbol=sym,
                contradiction_type="掩护操作",
                details=f"{sym} Put Skew={a.skew.put_skew:+.1f}%显示防御但Call端出现巨量，可能是表面看空实际做多的掩护性操作",
                severity="高",
            ))

    return contradictions


def generate_diagnosis(analyses: Dict[str, StockAnalysis], date_str: str) -> SentimentDiagnosis:
    """生成完整情绪诊断"""
    diagnosis = SentimentDiagnosis(date=date_str)

    # 1. 一致性风险
    diagnosis.consistency = diagnose_consistency(analyses)

    # 2. 情绪波动背离
    diagnosis.iv_skew_divergence = diagnose_iv_skew_divergence(analyses)

    # 3. 极度投机信号
    diagnosis.speculative_signals = diagnose_speculative_frenzy(analyses)

    # 4. 防御含金量
    diagnosis.defense_analysis = diagnose_defense_quality(analyses)

    # 5. 矛盾情绪
    diagnosis.contradictions = diagnose_contradictions(analyses)

    # 6. 综合诊断
    diagnosis.diagnosis_summary = _build_summary(diagnosis)

    # 7. 交易建议
    diagnosis.trading_advice = _build_trading_advice(diagnosis)

    return diagnosis


def _build_summary(d: SentimentDiagnosis) -> str:
    """构建综合诊断摘要"""
    parts = []

    # 一致性诊断
    if d.consistency.risk_level in ["严重分化", "极度割裂"]:
        parts.append(d.consistency.diagnosis)

    # IV-Skew背离
    if d.iv_skew_divergence.divergence_type in ["高压锅", "方向明确恐慌"]:
        parts.append(d.iv_skew_divergence.diagnosis)

    # 极度投机
    if d.speculative_signals:
        top = d.speculative_signals[0]
        parts.append(top.diagnosis)

    # 矛盾情绪
    if d.contradictions:
        high_contradictions = [c for c in d.contradictions if c.severity == "高"]
        if high_contradictions:
            parts.append(high_contradictions[0].details)

    if not parts:
        parts.append("市场情绪状态正常，无特殊诊断信号")

    return "；".join(parts) + "。"


def _build_trading_advice(d: SentimentDiagnosis) -> str:
    """构建交易建议"""
    advices = []

    # 基于一致性
    if d.consistency.risk_level in ["严重分化", "极度割裂"]:
        advices.append("控制仓位，避免追涨杀跌")
    elif d.consistency.risk_level == "高度一致":
        advices.append("可适度跟随趋势方向")

    # 基于IV-Skew背离
    if d.iv_skew_divergence.divergence_type == "高压锅":
        advices.append("必须轻仓，设置宽止损")
    elif d.iv_skew_divergence.divergence_type == "方向明确恐慌":
        advices.append("考虑卖权策略，利用高IV获利")

    # 基于投机信号
    if d.speculative_signals:
        if d.speculative_signals[0].severity == "极度疯狂":
            advices.append("警惕投机退潮引发的回调风险")

    # 基于矛盾情绪
    if d.contradictions:
        high_contradictions = [c for c in d.contradictions if c.severity == "高"]
        if high_contradictions:
            advices.append("多空对峙预示大幅波动，做好双向风控")

    if not advices:
        advices.append("维持常规交易策略")

    return "；".join(advices) + "。"


def _get_all_contracts(analysis: StockAnalysis) -> list:
    """获取所有合约（从volume_profile推断，或需要传入原始数据）"""
    # 注意：这里需要从analysis中获取原始合约数据
    # 由于StockAnalysis没有保存原始contracts，我们需要从其他途径获取
    # 暂时返回空列表，实际实现需要修改数据流
    return []


def _get_avg_volume(analysis: StockAnalysis) -> float:
    """获取平均成交量"""
    # 从volume_profile中估算
    total_vol = analysis.volume_profile.total_call_volume + analysis.volume_profile.total_put_volume
    if total_vol > 0:
        # 假设有约50个活跃合约
        return total_vol / 50
    return 0
