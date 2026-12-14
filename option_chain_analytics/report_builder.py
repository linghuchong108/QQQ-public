#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞书卡片报告构建器
将分析结果组装为飞书卡片JSON
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Dict, List
from market_aggregator import MarketSentiment
from individual_analyzer import StockAnalysis


def build_card(sentiment: MarketSentiment, qqq_chain=None) -> dict:
    """构建飞书卡片消息JSON"""
    elements = []

    # ─── 标题 ───
    header = {
        "tag": "column_set",
        "columns": [{
            "tag": "column",
            "width": "weighted",
            "weight": 1,
            "elements": [{
                "tag": "markdown",
                "content": f"** 纳指前十期权日报 | {sentiment.date}**"
            }]
        }]
    }
    elements.append(header)
    elements.append({"tag": "hr"})

    # ─── 市场情绪总览 ───
    sentiment_md = f"""**【市场情绪】**
• 平均 Put Skew: {sentiment.avg_put_skew:+.1f}% ({_skew_label(sentiment.avg_put_skew)})
• Skew一致性: {sentiment.skew_bullish_count}/10 看涨偏斜
• 平均 ATM IV: {sentiment.avg_atm_iv:.1%}
• IV离散度: {sentiment.iv_dispersion:.1%}
• Gamma倾向: {sentiment.gamma_tendency}
• 加权净Delta: {sentiment.weighted_net_delta_pct:+.1f}% (偏多{sentiment.delta_bullish_count}/偏空{sentiment.delta_bearish_count})
• 加权成交量PCR: {sentiment.weighted_volume_pcr:.2f}
• **一句话: {sentiment.summary}**"""

    elements.append({"tag": "markdown", "content": sentiment_md})
    elements.append({"tag": "hr"})

    # ─── 个股速览 ───
    elements.append({"tag": "markdown", "content": "**【个股速览】**"})

    # 按Put Skew排序（防御性最强的在前）
    sorted_stocks = sorted(
        sentiment.stock_analyses.items(),
        key=lambda x: x[1].skew.put_skew, reverse=True
    )

    for sym, a in sorted_stocks:
        stock_md = _build_stock_card(a, sentiment.all_anomalies)
        elements.append({"tag": "markdown", "content": stock_md})
        elements.append({"tag": "hr"})

    # ─── 异动汇总 ───
    high_anomalies = [a for a in sentiment.all_anomalies if a['severity'] == '高']
    if high_anomalies:
        anomaly_md = "**【 异动汇总】**\n"
        for a in high_anomalies[:5]:
            anomaly_md += f"• {a['symbol']} {a['detail']}\n"
        elements.append({"tag": "markdown", "content": anomaly_md})

    # ─── QQQ期权链详情 ───
    if qqq_chain:
        qqq_section = build_qqq_chain_section(qqq_chain)
        if qqq_section:
            elements.append({"tag": "hr"})
            elements.append({"tag": "markdown", "content": qqq_section})

    # 组装卡片
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f" 纳指前十期权日报 | {sentiment.date}"},
            "template": "blue" if sentiment.avg_put_skew < 0 else "orange",
        },
        "elements": elements,
    }
    return card


def _build_stock_card(a: StockAnalysis, all_anomalies: list) -> str:
    """构建单只股票卡片内容"""
    kl = a.key_levels
    em = a.expected_move
    gp = a.gamma_profile
    sk = a.skew

    # 异常标记
    stock_anomalies = [an for an in all_anomalies if an['symbol'] == a.symbol and an['severity'] == '高']
    warning = " " if stock_anomalies else ""

    lines = [f"** {a.symbol}** ${a.spot_price:.1f}{warning}"]

    # 关键价位
    support_parts = []
    if kl.put_wall > 0:
        support_parts.append(f"${kl.put_wall:.0f}(Put墙,{kl.put_wall_strength})")
    if kl.vol_weighted_support > 0 and kl.vol_weighted_support != kl.put_wall:
        support_parts.append(f"${kl.vol_weighted_support:.0f}(成交密集)")

    resistance_parts = []
    if kl.call_wall > 0:
        resistance_parts.append(f"${kl.call_wall:.0f}(Call墙,{kl.call_wall_strength})")
    if kl.vol_weighted_resistance > 0 and kl.vol_weighted_resistance != kl.call_wall:
        resistance_parts.append(f"${kl.vol_weighted_resistance:.0f}(成交密集)")

    if support_parts:
        lines.append(f"  支撑: {' | '.join(support_parts)}")
    if resistance_parts:
        lines.append(f"  阻力: {' | '.join(resistance_parts)}")

    # 预期波动
    if em.daily_move > 0:
        lines.append(f"  预期日波动: ±${em.daily_move:.1f}({em.daily_pct:.1f}%) | 周波动: ±${em.weekly_move:.1f}({em.weekly_pct:.1f}%)")

    # Skew + IV
    skew_label = sk.put_skew_label or ""
    lines.append(f"  Put Skew: {sk.put_skew:+.1f}%({skew_label}) | IV: {a.atm_iv:.0%}")

    # Gamma
    lines.append(f"  Gamma: {gp.gamma_tendency}")

    # 异常
    if stock_anomalies:
        for anom in stock_anomalies:
            lines.append(f"   {anom['detail']}")

    return "\n".join(lines)


def _skew_label(skew: float) -> str:
    if skew > 5:
        return "高度防御"
    elif skew > 2:
        return "轻度防御"
    elif skew > -2:
        return "中性"
    elif skew > -5:
        return "偏贪婪"
    else:
        return "极度贪婪"


# ═══════════════════════════════════════════════════════════
# QQQ 期权链详情
# ═══════════════════════════════════════════════════════════

def build_qqq_chain_section(qqq_chain) -> str:
    """构建QQQ期权链详情markdown（供飞书卡片使用）"""
    if not qqq_chain or not qqq_chain.contracts:
        return ""

    spot = qqq_chain.spot_price
    contracts = qqq_chain.contracts

    # 分离call/put
    calls = [c for c in contracts if c.cp == 'call']
    puts = [c for c in contracts if c.cp == 'put']

    # ── 统计指标 ──
    total_call_vol = sum(c.volume for c in calls)
    total_put_vol = sum(c.volume for c in puts)
    total_call_oi = sum(c.open_interest for c in calls)
    total_put_oi = sum(c.open_interest for c in puts)
    pcr_vol = total_put_vol / total_call_vol if total_call_vol > 0 else 0
    pcr_oi = total_put_oi / total_call_oi if total_call_oi > 0 else 0

    # ── ATM IV ──
    atm_calls = [c for c in calls if abs(c.strike - spot) <= 3]
    atm_puts = [c for c in puts if abs(c.strike - spot) <= 3]
    atm_iv = 0.0
    if atm_calls:
        atm_iv = sum(c.iv for c in atm_calls) / len(atm_calls)
    elif atm_puts:
        atm_iv = sum(c.iv for c in atm_puts) / len(atm_puts)

    # ── Max Pain ──
    max_pain_strike = _calc_max_pain(contracts, spot)

    # ── Top OI strikes ──
    oi_by_strike = {}
    for c in contracts:
        k = c.strike
        if k not in oi_by_strike:
            oi_by_strike[k] = {'call_oi': 0, 'put_oi': 0, 'call_vol': 0, 'put_vol': 0}
        if c.cp == 'call':
            oi_by_strike[k]['call_oi'] += c.open_interest
            oi_by_strike[k]['call_vol'] += c.volume
        else:
            oi_by_strike[k]['put_oi'] += c.open_interest
            oi_by_strike[k]['put_vol'] += c.volume

    # Call Wall: 最高call OI行权价
    call_wall = max(oi_by_strike.items(), key=lambda x: x[1]['call_oi']) if oi_by_strike else None
    # Put Wall: 最高put OI行权价
    put_wall = max(oi_by_strike.items(), key=lambda x: x[1]['put_oi']) if oi_by_strike else None

    # ── ATM附近Top5行权价 ──
    nearby = sorted(oi_by_strike.items(), key=lambda x: abs(x[0] - spot))[:8]
    nearby_sorted = sorted(nearby, key=lambda x: x[0])  # 按行权价排序

    # ── 构建markdown ──
    lines = [f"**【QQQ期权链详情 | spot=${spot:.2f}】**"]
    lines.append(f"• PCR(量): {pcr_vol:.2f} | PCR(OI): {pcr_oi:.2f} | ATM IV: {atm_iv:.0%}")
    lines.append(f"• 总Call量: {total_call_vol:,} | 总Put量: {total_put_vol:,}")
    if max_pain_strike > 0:
        lines.append(f"• Max Pain: ${max_pain_strike:.0f} (距现价{abs(max_pain_strike - spot):.1f}点)")
    if call_wall:
        lines.append(f"• Call墙: ${call_wall[0]:.0f} (OI={call_wall[1]['call_oi']:,})")
    if put_wall:
        lines.append(f"• Put墙: ${put_wall[0]:.0f} (OI={put_wall[1]['put_oi']:,})")

    # 行权价明细表
    lines.append("")
    lines.append("| 行权价 | Call OI | Call量 | Put OI | Put量 | 距现价 |")
    lines.append("|---:|---:|---:|---:|---:|---:|")
    for strike, data in nearby_sorted:
        dist = strike - spot
        dist_tag = "ATM" if abs(dist) < 1.5 else f"{'+' if dist > 0 else ''}{dist:.0f}"
        highlight = "**" if abs(dist) < 1.5 else ""
        lines.append(
            f"| {highlight}${strike:.0f}{highlight}"
            f"| {data['call_oi']:,}"
            f"| {data['call_vol']:,}"
            f"| {data['put_oi']:,}"
            f"| {data['put_vol']:,}"
            f"| {dist_tag} |"
        )

    return "\n".join(lines)


def _calc_max_pain(contracts, spot: float) -> float:
    """计算Max Pain行权价"""
    strikes = sorted(set(c.strike for c in contracts))
    if not strikes:
        return 0.0

    # 只计算spot附近±10%的行权价
    nearby_strikes = [s for s in strikes if abs(s - spot) / spot < 0.10]
    if not nearby_strikes:
        nearby_strikes = strikes[:20]

    min_pain = float('inf')
    pain_strike = 0.0

    for test_strike in nearby_strikes:
        total_pain = 0.0
        for c in contracts:
            if c.cp == 'call' and c.strike < test_strike:
                total_pain += (test_strike - c.strike) * c.open_interest
            elif c.cp == 'put' and c.strike > test_strike:
                total_pain += (c.strike - test_strike) * c.open_interest
        if total_pain < min_pain:
            min_pain = total_pain
            pain_strike = test_strike

    return pain_strike


def build_qqq_chain_text(qqq_chain) -> str:
    """构建QQQ期权链纯文本报告（备用）"""
    if not qqq_chain or not qqq_chain.contracts:
        return ""

    spot = qqq_chain.spot_price
    contracts = qqq_chain.contracts
    calls = [c for c in contracts if c.cp == 'call']
    puts = [c for c in contracts if c.cp == 'put']

    total_call_vol = sum(c.volume for c in calls)
    total_put_vol = sum(c.volume for c in puts)
    total_call_oi = sum(c.open_interest for c in calls)
    total_put_oi = sum(c.open_interest for c in puts)
    pcr_vol = total_put_vol / total_call_vol if total_call_vol > 0 else 0
    pcr_oi = total_put_oi / total_call_oi if total_call_oi > 0 else 0

    atm_calls = [c for c in calls if abs(c.strike - spot) <= 3]
    atm_puts = [c for c in puts if abs(c.strike - spot) <= 3]
    atm_iv = 0.0
    if atm_calls:
        atm_iv = sum(c.iv for c in atm_calls) / len(atm_calls)
    elif atm_puts:
        atm_iv = sum(c.iv for c in atm_puts) / len(atm_puts)

    max_pain = _calc_max_pain(contracts, spot)

    lines = [
        f"QQQ期权链详情 | spot=${spot:.2f}",
        "=" * 40,
        f"PCR(量): {pcr_vol:.2f} | PCR(OI): {pcr_oi:.2f}",
        f"ATM IV: {atm_iv:.0%}",
        f"Call量: {total_call_vol:,} | Put量: {total_put_vol:,}",
        f"Call OI: {total_call_oi:,} | Put OI: {total_put_oi:,}",
    ]
    if max_pain > 0:
        lines.append(f"Max Pain: ${max_pain:.0f}")

    # Top OI
    oi_by_strike = {}
    for c in contracts:
        k = c.strike
        if k not in oi_by_strike:
            oi_by_strike[k] = {'call_oi': 0, 'put_oi': 0}
        if c.cp == 'call':
            oi_by_strike[k]['call_oi'] += c.open_interest
        else:
            oi_by_strike[k]['put_oi'] += c.open_interest

    if oi_by_strike:
        call_wall = max(oi_by_strike.items(), key=lambda x: x[1]['call_oi'])
        put_wall = max(oi_by_strike.items(), key=lambda x: x[1]['put_oi'])
        lines.append(f"Call墙: ${call_wall[0]:.0f} (OI={call_wall[1]['call_oi']:,})")
        lines.append(f"Put墙: ${put_wall[0]:.0f} (OI={put_wall[1]['put_oi']:,})")

    # ATM附近明细
    nearby = sorted(oi_by_strike.items(), key=lambda x: abs(x[0] - spot))[:8]
    nearby_sorted = sorted(nearby, key=lambda x: x[0])
    lines.append(f"\nATM附近行权价:")
    for strike, data in nearby_sorted:
        dist = strike - spot
        tag = "ATM" if abs(dist) < 1.5 else f"{dist:+.0f}"
        lines.append(f"  ${strike:.0f} [{tag}] CallOI={data['call_oi']:,} PutOI={data['put_oi']:,}")

    return "\n".join(lines)


def build_text_report(sentiment: MarketSentiment, qqq_chain=None) -> str:
    """构建纯文本报告（备用）"""
    lines = [
        f" 纳指前十期权日报 | {sentiment.date}",
        "=" * 40,
        f"市场情绪: {sentiment.summary}",
        f"平均 Put Skew: {sentiment.avg_put_skew:+.1f}%",
        f"平均 ATM IV: {sentiment.avg_atm_iv:.1%}",
        f"Gamma倾向: {sentiment.gamma_tendency}",
        "=" * 40,
    ]

    for sym, a in sorted(sentiment.stock_analyses.items()):
        kl = a.key_levels
        lines.append(f"\n {sym} ${a.spot_price:.1f}")
        if kl.put_wall > 0:
            lines.append(f"  支撑: ${kl.put_wall:.0f} ({kl.put_wall_strength})")
        if kl.call_wall > 0:
            lines.append(f"  阻力: ${kl.call_wall:.0f} ({kl.call_wall_strength})")
        if a.expected_move.daily_move > 0:
            lines.append(f"  日波动: ±${a.expected_move.daily_move:.1f}")
        lines.append(f"  Put Skew: {a.skew.put_skew:+.1f}% | IV: {a.atm_iv:.0%} | Gamma: {a.gamma_profile.gamma_tendency}")
        for anom in a.anomalies:
            if anom.severity == "高":
                lines.append(f"   {anom.detail}")

    if sentiment.all_anomalies:
        high = [a for a in sentiment.all_anomalies if a['severity'] == '高']
        if high:
            lines.append("\n" + "=" * 40)
            lines.append(" 异动汇总:")
            for a in high[:5]:
                lines.append(f"  • {a['symbol']} {a['detail']}")

    # QQQ期权链详情
    if qqq_chain:
        qqq_text = build_qqq_chain_text(qqq_chain)
        if qqq_text:
            lines.append("\n" + qqq_text)

    return "\n".join(lines)


# ─── QQQ预测卡片 ───

def build_qqq_card(prediction, qqq_chain=None) -> dict:
    """构建QQQ日内预测飞书卡片"""
    from qqq_predictor import QQQPrediction

    elements = []
    p = prediction

    # ─── 标题 ───
    score_color = "green" if p.sentiment.score >= 60 else "red" if p.sentiment.score <= 40 else "grey"
    template_color = "green" if p.sentiment.score >= 60 else "red" if p.sentiment.score <= 40 else "blue"

    # ─── 综合预测概览 ───
    overview_md = f"""**【QQQ日内走势预测 | {p.date}】**
• 现价: **${p.qqq_spot:.2f}**
• 多空状态: **{p.sentiment.label}** (评分 {p.sentiment.score}/100, 置信度{p.sentiment.confidence})
• 预期波动: ±${p.volatility.daily_move_abs:.2f} ({p.volatility.daily_move_pct:.1f}%)
• 波动偏度: {p.volatility.skew_direction}"""
    elements.append({"tag": "markdown", "content": overview_md})
    elements.append({"tag": "hr"})

    # ─── 关键价位 ───
    kl = p.key_levels
    levels_md = "**【关键价位】**\n"

    # 阻力
    res_src = "确认" if kl.strong_resistance_src == "confirmed" else "QQQ直接" if kl.strong_resistance_src == "qqq" else "权重映射"
    levels_md += f"•  强阻力: **${kl.strong_resistance:.2f}** ({res_src}"
    if kl.strong_resistance_oi > 0:
        levels_md += f", OI={kl.strong_resistance_oi:,}"
    levels_md += ")\n"
    if kl.secondary_resistance > 0 and kl.secondary_resistance != kl.strong_resistance:
        levels_md += f"•  次级阻力: ${kl.secondary_resistance:.2f}\n"

    # 支撑
    sup_src = "确认" if kl.strong_support_src == "confirmed" else "QQQ直接" if kl.strong_support_src == "qqq" else "权重映射"
    levels_md += f"""•  强支撑: **${kl.strong_support:.2f}** ({sup_src}"""
    if kl.strong_support_oi > 0:
        levels_md += f", OI={kl.strong_support_oi:,}"
    levels_md += ")\n"
    if kl.secondary_support > 0 and kl.secondary_support != kl.strong_support:
        levels_md += f"•  次级支撑: ${kl.secondary_support:.2f}\n"

    elements.append({"tag": "markdown", "content": levels_md})

    # ─── 波动区间 ───
    vol_md = f"""**【波动区间】**
• 核心区间: ${p.volatility.core_lower:.2f} ~ ${p.volatility.core_upper:.2f}
• 极端区间: ${p.volatility.extreme_lower:.2f} ~ ${p.volatility.extreme_upper:.2f}"""
    if p.volatility.qqq_straddle > 0:
        vol_md += f"\n• QQQ跨式价格: ${p.volatility.qqq_straddle:.2f}"
    if p.volatility.synthesized_move > 0:
        vol_md += f"\n• 权重股合成波动: ${p.volatility.synthesized_move:.2f}"
    elements.append({"tag": "markdown", "content": vol_md})
    elements.append({"tag": "hr"})

    # ─── 多空情绪 ───
    sent = p.sentiment
    score_bar = _score_bar(sent.score)
    sent_md = f"""**【多空情绪】**
• 综合评分: {score_bar} **{sent.score}** → {sent.label}
• 净Delta方向: {sent.delta_score:.0f}分 (加权{sent.weighted_delta_pct:+.1f}%)
• 成交量PCR: {sent.pcr_score:.0f}分 (加权{sent.weighted_pcr:.2f})
• 25D Skew: {sent.skew_score:.0f}分 (加权{sent.weighted_skew:+.1f}%)
• QQQ自身: {sent.qqq_score:.0f}分 (PCR={sent.qqq_pcr:.2f}, Skew={sent.qqq_skew:+.1f}%)
• Gamma一致性: {sent.gamma_alignment} (正Gamma权重{sent.gamma_positive_weight:.0f}%)"""
    elements.append({"tag": "markdown", "content": sent_md})

    # ─── 风险警示 ───
    if p.risk_alerts:
        alert_md = "**【 风险警示】**\n"
        for a in p.risk_alerts:
            icon = "" if a.severity == "高" else "" if a.severity == "中" else ""
            alert_md += f"{icon} [{a.severity}] {a.detail}\n"
        elements.append({"tag": "markdown", "content": alert_md})

    # ─── 数据警告 ───
    if p.warnings:
        warn_md = "**【数据说明】**\n"
        for w in p.warnings:
            warn_md += f"• {w}\n"
        elements.append({"tag": "markdown", "content": warn_md})

    # ─── QQQ期权链详情 ───
    if qqq_chain:
        qqq_section = build_qqq_chain_section(qqq_chain)
        if qqq_section:
            elements.append({"tag": "hr"})
            elements.append({"tag": "markdown", "content": qqq_section})

    # 组装卡片
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f" QQQ日内走势预测 | {p.date}"},
            "template": template_color,
        },
        "elements": elements,
    }
    return card


def _score_bar(score: int) -> str:
    """生成评分进度条emoji"""
    filled = score // 10
    empty = 10 - filled
    if score >= 60:
        return "" * filled + "" * empty
    elif score <= 40:
        return "" * filled + "" * empty
    else:
        return "" * filled + "" * empty


def build_qqq_text_report(prediction, qqq_chain=None) -> str:
    """构建QQQ预测纯文本报告（备用）"""
    p = prediction
    lines = [
        f" QQQ日内走势预测 | {p.date}",
        "=" * 40,
        f"现价: ${p.qqq_spot:.2f}",
        f"多空: {p.sentiment.label} ({p.sentiment.score}/100)",
        f"预期波动: ±${p.volatility.daily_move_abs:.2f} ({p.volatility.daily_move_pct:.1f}%)",
        "=" * 40,
        "关键价位:",
        f"  强阻力: ${p.key_levels.strong_resistance:.2f} ({p.key_levels.strong_resistance_src})",
        f"  强支撑: ${p.key_levels.strong_support:.2f} ({p.key_levels.strong_support_src})",
        f"  核心区间: ${p.volatility.core_lower:.2f} ~ ${p.volatility.core_upper:.2f}",
        f"  极端区间: ${p.volatility.extreme_lower:.2f} ~ ${p.volatility.extreme_upper:.2f}",
        "=" * 40,
        "多空指标:",
        f"  加权Delta: {p.sentiment.weighted_delta_pct:+.1f}%",
        f"  加权PCR: {p.sentiment.weighted_pcr:.2f}",
        f"  加权Skew: {p.sentiment.weighted_skew:+.1f}%",
        f"  Gamma: {p.sentiment.gamma_alignment}",
    ]

    if p.risk_alerts:
        lines.append("\n" + "=" * 40)
        lines.append(" 风险警示:")
        for a in p.risk_alerts:
            lines.append(f"  [{a.severity}] {a.detail}")

    if p.warnings:
        lines.append("\n数据说明:")
        for w in p.warnings:
            lines.append(f"  • {w}")

    # QQQ期权链详情
    if qqq_chain:
        qqq_text = build_qqq_chain_text(qqq_chain)
        if qqq_text:
            lines.append("\n" + qqq_text)

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════
# 增强版报告（集成所有诊断模块）
# ═══════════════════════════════════════════════════════════


def build_enhanced_card(
    sentiment: MarketSentiment,
    anomaly_analysis,
    sentiment_diagnosis,
    battle_analysis,
    validation,
    qqq_chain=None,
) -> dict:
    """构建增强版飞书卡片（集成所有诊断结果）"""
    elements = []

    # ─── 标题 ───
    elements.append({
        "tag": "markdown",
        "content": f"** 纳指前十期权日报（增强版） | {sentiment.date}**"
    })
    elements.append({"tag": "hr"})

    # ─── 数据质量检查 ───
    if validation:
        val_md = f"""**【数据质量检查】**
• 检查项: {validation.pass_count + validation.warn_count + validation.fail_count}个
• ✅ 通过: {validation.pass_count} | ⚠️ 警告: {validation.warn_count} | ❌ 失败: {validation.fail_count}"""
        if validation.skipped_stocks:
            val_md += f"\n• 跳过分析: {', '.join(validation.skipped_stocks)}"
        if validation.warned_stocks:
            val_md += f"\n• 已标记警告: {', '.join(validation.warned_stocks)}"
        elements.append({"tag": "markdown", "content": val_md})
        elements.append({"tag": "hr"})

    # ─── 市场情绪诊断 ───
    sent_md = f"""**【市场情绪诊断】**
• 平均 Put Skew: {sentiment.avg_put_skew:+.1f}% ({_skew_label(sentiment.avg_put_skew)})
• Skew一致性: {sentiment.skew_bullish_count}/10 看涨偏斜
• 平均 ATM IV: {sentiment.avg_atm_iv:.1%}
• Gamma倾向: {sentiment.gamma_tendency}
• 加权净Delta: {sentiment.weighted_net_delta_pct:+.1f}%
• 加权成交量PCR: {sentiment.weighted_volume_pcr:.2f}"""
    elements.append({"tag": "markdown", "content": sent_md})

    # ─── 深度诊断结论 ───
    if sentiment_diagnosis:
        diag_md = "**【深度诊断】**\n"

        # 一致性风险
        cr = sentiment_diagnosis.consistency
        if cr.risk_level in ["严重分化", "极度割裂"]:
            diag_md += f"•  **{cr.diagnosis}\n"
            diag_md += f"  → {cr.implication}\n"

        # IV-Skew背离
        div = sentiment_diagnosis.iv_skew_divergence
        if div.divergence_type in ["高压锅", "方向明确恐慌"]:
            diag_md += f"•  {div.diagnosis}\n"
            diag_md += f"  → {div.implication}\n"

        # 投机信号
        if sentiment_diagnosis.speculative_signals:
            top = sentiment_diagnosis.speculative_signals[0]
            diag_md += f"•   {top.diagnosis}\n"

        # 矛盾情绪
        if sentiment_diagnosis.contradictions:
            high_contradictions = [c for c in sentiment_diagnosis.contradictions if c.severity == "高"]
            if high_contradictions:
                diag_md += f"•   {high_contradictions[0].details}\n"

        # 交易建议
        if sentiment_diagnosis.trading_advice:
            diag_md += f"\n** 交易建议：{sentiment_diagnosis.trading_advice}**"

        elements.append({"tag": "markdown", "content": diag_md})
    elements.append({"tag": "hr"})

    # ─── 异动深度解读 ───
    if anomaly_analysis and anomaly_analysis.interpretations:
        anomaly_md = "**【异动深度解读】**\n"
        high_anomalies = [i for i in anomaly_analysis.interpretations if i.severity == "高"]
        for a in high_anomalies[:5]:
            anomaly_md += f"• {a.symbol} ${a.strike:.0f} {a.cp.upper()} ({a.volume_ratio:.0f}倍均量)\n"
            anomaly_md += f"  意图：{a.intent}\n"
            anomaly_md += f"  解读：{a.interpretation}\n"
            anomaly_md += f"  关注：{a.follow_up}\n\n"
        elements.append({"tag": "markdown", "content": anomaly_md})
        elements.append({"tag": "hr"})

    # ─── 关键价位攻防推演 ───
    if battle_analysis:
        battle_md = "**【关键价位攻防推演】**\n"

        # QQQ路径推演
        if battle_analysis.qqq_path.base_scenario:
            path = battle_analysis.qqq_path
            battle_md += f"\n**QQQ日内路径推演：**\n"
            battle_md += f"• 基准情景（{path.base_probability:.0%}）：{path.base_scenario}\n"
            battle_md += f"• 多头加速（{path.bull_probability:.0%}）：{path.bull_scenario}\n"
            battle_md += f"• 空头加速（{path.bear_probability:.0%}）：{path.bear_scenario}\n"

        # 重点股票推演
        key_stocks = ["NVDA", "TSLA", "AAPL", "MSFT"]
        for sym in key_stocks:
            if sym in battle_analysis.stock_battles:
                battle = battle_analysis.stock_battles[sym]
                if battle.battle_summary and "无特殊" not in battle.battle_summary:
                    battle_md += f"\n**{sym}：** {battle.battle_summary}\n"

        elements.append({"tag": "markdown", "content": battle_md})
        elements.append({"tag": "hr"})

    # ─── 个股速览 ───
    elements.append({"tag": "markdown", "content": "**【个股速览】**"})
    sorted_stocks = sorted(
        sentiment.stock_analyses.items(),
        key=lambda x: x[1].skew.put_skew, reverse=True
    )
    for sym, a in sorted_stocks:
        stock_md = _build_stock_card(a, sentiment.all_anomalies)
        elements.append({"tag": "markdown", "content": stock_md})
        elements.append({"tag": "hr"})

    # ─── QQQ期权链详情 ───
    if qqq_chain:
        qqq_section = build_qqq_chain_section(qqq_chain)
        if qqq_section:
            elements.append({"tag": "hr"})
            elements.append({"tag": "markdown", "content": qqq_section})

    # 组装卡片
    template_color = "blue" if sentiment.avg_put_skew < 0 else "orange"
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f" 纳指前十期权日报（增强版） | {sentiment.date}"},
            "template": template_color,
        },
        "elements": elements,
    }
    return card


def build_enhanced_text_report(
    sentiment: MarketSentiment,
    anomaly_analysis,
    sentiment_diagnosis,
    battle_analysis,
    validation,
    qqq_chain=None,
) -> str:
    """构建增强版纯文本报告（备用）"""
    lines = [
        f" 纳指前十期权日报（增强版） | {sentiment.date}",
        "=" * 50,
    ]

    # 数据质量
    if validation:
        lines.append(f"数据质量: 通过{validation.pass_count} 警告{validation.warn_count} 失败{validation.fail_count}")
        if validation.skipped_stocks:
            lines.append(f"跳过: {', '.join(validation.skipped_stocks)}")

    # 市场情绪
    lines.append(f"\n市场情绪: {sentiment.summary}")
    lines.append(f"平均 Put Skew: {sentiment.avg_put_skew:+.1f}%")
    lines.append(f"平均 ATM IV: {sentiment.avg_atm_iv:.1%}")

    # 深度诊断
    if sentiment_diagnosis:
        lines.append(f"\n深度诊断:")
        lines.append(f"  一致性: {sentiment_diagnosis.consistency.risk_level}")
        lines.append(f"  IV-Skew背离: {sentiment_diagnosis.iv_skew_divergence.divergence_type}")
        lines.append(f"  {sentiment_diagnosis.diagnosis_summary}")
        lines.append(f"  建议: {sentiment_diagnosis.trading_advice}")

    # 异动解读
    if anomaly_analysis and anomaly_analysis.interpretations:
        lines.append(f"\n异动解读:")
        for a in anomaly_analysis.interpretations[:5]:
            lines.append(f"  [{a.severity}] {a.symbol} ${a.strike:.0f} {a.intent}")
            lines.append(f"    {a.interpretation}")

    # 攻防推演
    if battle_analysis:
        if battle_analysis.qqq_path.base_scenario:
            lines.append(f"\nQQQ路径推演:")
            lines.append(f"  基准: {battle_analysis.qqq_path.base_scenario}")
            lines.append(f"  多头: {battle_analysis.qqq_path.bull_scenario}")
            lines.append(f"  空头: {battle_analysis.qqq_path.bear_scenario}")

    # 个股速览
    lines.append(f"\n" + "=" * 50)
    lines.append("个股速览:")
    for sym, a in sorted(sentiment.stock_analyses.items()):
        kl = a.key_levels
        lines.append(f"\n {sym} ${a.spot_price:.1f}")
        if kl.put_wall > 0:
            lines.append(f"  支撑: ${kl.put_wall:.0f} ({kl.put_wall_strength})")
        if kl.call_wall > 0:
            lines.append(f"  阻力: ${kl.call_wall:.0f} ({kl.call_wall_strength})")
        lines.append(f"  Put Skew: {a.skew.put_skew:+.1f}% | IV: {a.atm_iv:.0%} | Gamma: {a.gamma_profile.gamma_tendency}")

    # QQQ期权链详情
    if qqq_chain:
        qqq_text = build_qqq_chain_text(qqq_chain)
        if qqq_text:
            lines.append("\n" + qqq_text)

    return "\n".join(lines)

