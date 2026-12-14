#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
异常行为深度解读模块
解读异常成交量背后的可能意图
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional
from individual_analyzer import StockAnalysis, Anomaly


@dataclass
class AnomalyInterpretation:
    """异常行为解读"""
    symbol: str = ""
    strike: float = 0.0
    cp: str = ""                    # "call" / "put"
    volume: int = 0
    avg_volume: float = 0.0
    volume_ratio: float = 0.0       # 成交量倍数
    spot_price: float = 0.0
    otm_pct: float = 0.0            # 虚值程度
    spot_change_pct: float = 0.0    # 正股涨跌幅
    iv: float = 0.0
    # 解读结果
    intent: str = ""                # 意图分类
    interpretation: str = ""        # 解读描述
    risk_alert: str = ""            # 风险提示
    follow_up: str = ""             # 后续关注要点
    severity: str = "中"            # "高" / "中" / "低"


@dataclass
class AnomalyAnalysis:
    """异常行为分析完整结果"""
    date: str = ""
    interpretations: List[AnomalyInterpretation] = field(default_factory=list)
    high_severity_count: int = 0
    summary: str = ""


def interpret_anomaly(
    anomaly: Anomaly,
    analysis: StockAnalysis,
    avg_volume: float
) -> Optional[AnomalyInterpretation]:
    """解读单个异常行为"""
    spot = analysis.spot_price
    if spot <= 0 or avg_volume <= 0:
        return None

    # 从detail中解析成交量
    volume = _parse_volume_from_detail(anomaly.detail)
    if volume <= 0:
        return None

    vol_ratio = volume / avg_volume if avg_volume > 0 else 0
    if vol_ratio < 3:  # 不够异常
        return None

    otm_pct = (anomaly.strike - spot) / spot * 100 if anomaly.cp == 'call' else (spot - anomaly.strike) / spot * 100

    interp = AnomalyInterpretation(
        symbol=analysis.symbol,
        strike=anomaly.strike,
        cp=anomaly.cp,
        volume=volume,
        avg_volume=avg_volume,
        volume_ratio=vol_ratio,
        spot_price=spot,
        otm_pct=otm_pct,
        iv=analysis.atm_iv,
    )

    # 分类解读
    if anomaly.cp == 'call':
        interp = _interpret_call_anomaly(interp, analysis)
    else:
        interp = _interpret_put_anomaly(interp, analysis)

    return interp


def _interpret_call_anomaly(interp: AnomalyInterpretation, analysis: StockAnalysis) -> AnomalyInterpretation:
    """解读Call异常"""

    # 1. 平值/轻度虚值 Call 爆量 + 正股上涨 → 追涨建仓
    if abs(interp.otm_pct) < 5 and interp.spot_change_pct > 0.5:
        interp.intent = "追涨建仓"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Call 爆量{interp.volume_ratio:.0f}倍，"
            f"配合股价上行（+{interp.spot_change_pct:.1f}%），为主动追涨盘。"
            f"多头目标明确指向 ${interp.strike:.0f} 以上。"
        )
        interp.risk_alert = "追涨盘若失败将快速止损，注意回调风险"
        interp.follow_up = f"关注${interp.strike:.0f}能否有效突破"
        interp.severity = "高" if interp.volume_ratio > 10 else "中"

    # 2. 深度虚值 Call 爆量 + 正股未动 → 投机彩票
    elif interp.otm_pct > 20 and abs(interp.spot_change_pct) < 1:
        interp.intent = "投机彩票"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Call（虚值{interp.otm_pct:.0f}%）"
            f"虽爆量{interp.volume_ratio:.0f}张，但股价未动。"
            f"此类深度虚值期权爆量不代表方向预判，需警惕投机情绪过热带来的反向风险。"
        )
        interp.risk_alert = "此类合约买方大概率全部归零，但平仓过程可能引发标的剧烈波动"
        interp.follow_up = "关注投机情绪是否扩散到其他行权价"
        interp.severity = "高" if interp.volume_ratio > 20 else "中"

    # 3. 中度虚值 Call 爆量 → 可能是事件押注
    elif interp.otm_pct > 10 and interp.iv > 0.5:
        interp.intent = "事件押注"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Call（虚值{interp.otm_pct:.0f}%）"
            f"爆量{interp.volume_ratio:.0f}倍，且IV={interp.iv:.0%}偏高，"
            f"市场正在为即将到来的事件进行大幅波动押注。"
        )
        interp.risk_alert = "事件结果不确定，押注失败将面临巨大亏损"
        interp.follow_up = "关注事件日期和结果"
        interp.severity = "高"

    # 4. 其他Call异常
    else:
        interp.intent = "Call异动"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Call 爆量{interp.volume_ratio:.0f}倍，"
            f"虚值{interp.otm_pct:.0f}%，需结合市场环境判断意图。"
        )
        interp.risk_alert = "关注后续价格走势验证信号"
        interp.follow_up = "观察股价是否向行权价方向运动"
        interp.severity = "中"

    return interp


def _interpret_put_anomaly(interp: AnomalyInterpretation, analysis: StockAnalysis) -> AnomalyInterpretation:
    """解读Put异常"""

    # 1. 平值 Put 爆量 + 正股未跌 → 对冲性买保护
    if abs(interp.otm_pct) < 5 and interp.spot_change_pct > -0.5:
        interp.intent = "对冲买保"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Put 成交量{interp.volume:,}张，"
            f"而股价未跌。大资金正在为下行风险大量购买保险，暗示近期可能出现利空事件。"
        )
        interp.risk_alert = "大资金买保护通常有前瞻性，需警惕潜在利空"
        interp.follow_up = "关注是否有未公开的利空消息"
        interp.severity = "高" if interp.volume_ratio > 10 else "中"

    # 2. 深度虚值 Put 爆量 → 尾部风险对冲
    elif interp.otm_pct > 20:
        interp.intent = "尾部风险对冲"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Put（虚值{interp.otm_pct:.0f}%）"
            f"爆量{interp.volume_ratio:.0f}倍，为极端下行风险的保险购买。"
            f"虽然概率低，但买方在防范黑天鹅事件。"
        )
        interp.risk_alert = "尾部风险对冲通常来自机构，可能预示系统性风险担忧"
        interp.follow_up = "关注宏观风险事件"
        interp.severity = "中"

    # 3. Put爆量 + 正股下跌 → 恐慌性抛售
    elif interp.spot_change_pct < -1:
        interp.intent = "恐慌抛售"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Put 爆量{interp.volume_ratio:.0f}倍，"
            f"配合股价下跌（{interp.spot_change_pct:.1f}%），为恐慌性抛售。"
            f"空头正在积极做空或止损。"
        )
        interp.risk_alert = "恐慌可能蔓延，注意连锁反应"
        interp.follow_up = "关注是否有止跌信号"
        interp.severity = "高"

    # 4. 其他Put异常
    else:
        interp.intent = "Put异动"
        interp.interpretation = (
            f"{interp.symbol} ${interp.strike:.0f} Put 爆量{interp.volume_ratio:.0f}倍，"
            f"需结合市场环境判断意图。"
        )
        interp.risk_alert = "关注后续价格走势验证信号"
        interp.follow_up = "观察股价是否继续下跌"
        interp.severity = "中"

    return interp


def _parse_volume_from_detail(detail: str) -> int:
    """从detail字符串中解析成交量
    
    格式示例: "CALL $225 Vol=15,000 (avg=500)"
    """
    import re
    # 匹配 Vol= 后面的数字
    match = re.search(r'Vol[=:]([\d,]+)', detail)
    if match:
        vol_str = match.group(1).replace(',', '')
        try:
            return int(vol_str)
        except ValueError:
            pass
    return 0


def _get_avg_volume(analysis: StockAnalysis) -> float:
    """获取平均成交量"""
    # 从volume_profile中估算
    total_vol = analysis.volume_profile.total_call_volume + analysis.volume_profile.total_put_volume
    if total_vol > 0:
        # 假设有约50个活跃合约
        return total_vol / 50
    return 0


def detect_multi_battle(analyses: Dict[str, StockAnalysis]) -> List[AnomalyInterpretation]:
    """检测多空对峙（Call和Put同时爆量）"""
    battles = []

    for sym, analysis in analyses.items():
        # 获取异常合约
        call_anomalies = [a for a in analysis.anomalies if a.cp == 'call' and a.type == 'volume_spike']
        put_anomalies = [a for a in analysis.anomalies if a.cp == 'put' and a.type == 'volume_spike']

        # 检测同一行权价附近的Call和Put都爆量
        for ca in call_anomalies:
            ca_vol = _parse_volume_from_detail(ca.detail)
            for pa in put_anomalies:
                pa_vol = _parse_volume_from_detail(pa.detail)
                if abs(ca.strike - pa.strike) / analysis.spot_price < 0.02:
                    avg_vol = (analysis.volume_profile.total_call_volume + analysis.volume_profile.total_put_volume) / 50
                    if avg_vol > 0:
                        call_ratio = ca_vol / avg_vol
                        put_ratio = pa_vol / avg_vol

                        if call_ratio > 3 and put_ratio > 3:
                            intensity = "激烈" if min(call_ratio, put_ratio) > 10 else "温和"
                            battle = AnomalyInterpretation(
                                symbol=sym,
                                strike=(ca.strike + pa.strike) / 2,
                                cp="multi",
                                volume=ca_vol + pa_vol,
                                volume_ratio=max(call_ratio, put_ratio),
                                spot_price=analysis.spot_price,
                                intent="多空对峙",
                                interpretation=(
                                    f"{sym} ${(ca.strike + pa.strike) / 2:.0f} 价位 "
                                    f"Call({ca_vol:,}张)和Put({pa_vol:,}张)同时爆量，"
                                    f"多空{intensity}对峙。一旦分出胜负，将出现剧烈单边行情。"
                                ),
                                risk_alert=f"争夺{intensity}，方向确定后将加速",
                                follow_up="关注开盘后30分钟内的方向选择",
                                severity="高",
                            )
                            battles.append(battle)

    return battles


def generate_anomaly_analysis(
    analyses: Dict[str, StockAnalysis],
    date_str: str
) -> AnomalyAnalysis:
    """生成完整异常行为分析"""
    result = AnomalyAnalysis(date=date_str)

    # 计算每只股票的平均成交量
    for sym, analysis in analyses.items():
        avg_vol = (analysis.volume_profile.total_call_volume + analysis.volume_profile.total_put_volume) / 50

        # 解读每个异常
        for anomaly in analysis.anomalies:
            if anomaly.type == "volume_spike":
                interp = interpret_anomaly(anomaly, analysis, avg_vol)
                if interp:
                    result.interpretations.append(interp)

    # 检测多空对峙
    battles = detect_multi_battle(analyses)
    result.interpretations.extend(battles)

    # 按严重程度排序
    result.interpretations.sort(key=lambda x: ((0 if x.severity == "高" else 1), -x.volume_ratio))

    # 统计
    result.high_severity_count = sum(1 for i in result.interpretations if i.severity == "高")

    # 生成摘要
    result.summary = _build_summary(result)

    return result


def _build_summary(result: AnomalyAnalysis) -> str:
    """构建异常分析摘要"""
    if not result.interpretations:
        return "无显著异常活动"

    parts = []

    # 高严重度异常
    high_severity = [i for i in result.interpretations if i.severity == "高"]
    if high_severity:
        top = high_severity[0]
        parts.append(f"最显著异动：{top.interpretation}")

    # 多空对峙
    battles = [i for i in result.interpretations if i.intent == "多空对峙"]
    if battles:
        parts.append(battles[0].interpretation)

    # 投机信号
    speculation = [i for i in result.interpretations if i.intent == "投机彩票"]
    if speculation:
        parts.append(f"投机情绪活跃：{speculation[0].interpretation}")

    if not parts:
        parts.append("异常活动均为常规波动")

    return "；".join(parts) + "。"
