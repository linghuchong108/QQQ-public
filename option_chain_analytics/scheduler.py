#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
纳指前十期权日报 - 主入口（增强版）
执行完整流水线：
1. options-analyst（主分析）→ 生成原始指标和价位
2. data-cross-validator → 检查数据可靠性，修正明显错误
3. anomaly-interpreter → 对异动列表添加意图解读
4. sentiment-diagnostician → 对市场情绪给出深度诊断
5. level-attack-defense → 对关键价位进行攻防推演
6. 汇总生成飞书卡片
"""
from __future__ import annotations

import os
import sys
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Windows GBK fix
import io
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from data_fetcher import DataFetcher
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from report_builder import (
    build_card, build_text_report,
    build_qqq_card, build_qqq_text_report,
    build_enhanced_card, build_enhanced_text_report
)
from qqq_predictor import QQQPredictor
from feishu_sender import send_card, send_text
import json

# 新增模块
from data_validator import validate_all, get_valid_analyses
from anomaly_interpreter import generate_anomaly_analysis
from sentiment_diagnostician import generate_diagnosis
from level_analyzer import generate_level_battle_analysis

TZ_ET = ZoneInfo("America/New_York")
FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"


def run_daily_report():
    """执行每日期权日报（增强版）"""
    now_et = datetime.now(TZ_ET)
    date_str = now_et.strftime('%Y-%m-%d')
    print(f"\n{'='*60}", flush=True)
    print(f"  纳指前十期权日报（增强版） | {date_str}", flush=True)
    print(f"  {now_et.strftime('%H:%M ET')}", flush=True)
    print(f"{'='*60}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 1: 数据获取
    # ═══════════════════════════════════════════════════════════
    print("\n[1/8] 获取期权链数据...", flush=True)
    fetcher = DataFetcher()
    if not fetcher.connect():
        msg = f"FAIL {date_str} 纳指前十期权日报：LongBridge连接失败"
        send_text(FEISHU_OPEN_ID, msg)
        return False

    chains, qqq_chain = fetcher.fetch_all(max_expiry_days=5)
    if not chains:
        msg = f"FAIL {date_str} 纳指前十期权日报：数据获取失败"
        send_text(FEISHU_OPEN_ID, msg)
        return False

    print(f"  获取到 {len(chains)}/10 只股票数据", flush=True)
    if qqq_chain:
        print(f"  QQQ期权链: {len(qqq_chain.contracts)} 张合约, spot=${qqq_chain.spot_price:.2f}", flush=True)
    else:
        print(f"  ⚠️ QQQ期权链获取失败", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 2: 个股分析（options-analyst 主分析）
    # ═══════════════════════════════════════════════════════════
    print("\n[2/8] 个股深度分析...", flush=True)
    analyses = {}
    for sym, chain in chains.items():
        try:
            analysis = analyze_stock(chain)
            analyses[sym] = analysis
            kl = analysis.key_levels
            print(f"  {sym}: ${analysis.spot_price:.1f} | "
                  f"支撑=${kl.put_wall:.0f} 阻力=${kl.call_wall:.0f} | "
                  f"Skew={analysis.skew.put_skew:+.1f}% IV={analysis.atm_iv:.0%}", flush=True)
        except Exception as e:
            print(f"  FAIL {sym} 分析失败: {e}", flush=True)
            traceback.print_exc()

    if not analyses:
        send_text(FEISHU_OPEN_ID, f"FAIL {date_str} 纳指前十期权日报：分析失败")
        return False

    # ═══════════════════════════════════════════════════════════
    # Step 3: 数据验证（data-cross-validator）
    # ═══════════════════════════════════════════════════════════
    print("\n[3/8] 数据质量验证...", flush=True)
    validation = validate_all(analyses, date_str)
    print(validation.validation_summary, flush=True)

    # 过滤掉需要跳过的股票
    valid_analyses = get_valid_analyses(analyses, validation)
    if not valid_analyses:
        send_text(FEISHU_OPEN_ID, f"FAIL {date_str} 数据验证失败，所有股票数据异常")
        return False

    print(f"  有效分析: {len(valid_analyses)}/{len(analyses)} 只股票", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 4: 市场情绪聚合
    # ═══════════════════════════════════════════════════════════
    print("\n[4/8] 市场情绪聚合...", flush=True)
    sentiment = aggregate(valid_analyses, date_str)
    print(f"  {sentiment.summary}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 5: 异常行为解读（anomaly-interpreter）
    # ═══════════════════════════════════════════════════════════
    print("\n[5/8] 异常行为深度解读...", flush=True)
    anomaly_analysis = generate_anomaly_analysis(valid_analyses, date_str)
    print(f"  发现 {len(anomaly_analysis.interpretations)} 个异常信号", flush=True)
    if anomaly_analysis.high_severity_count > 0:
        print(f"  ⚠️ {anomaly_analysis.high_severity_count} 个高严重度异常", flush=True)
    print(f"  {anomaly_analysis.summary}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 6: 情绪深度诊断（sentiment-diagnostician）
    # ═══════════════════════════════════════════════════════════
    print("\n[6/8] 市场情绪深度诊断...", flush=True)
    sentiment_diagnosis = generate_diagnosis(valid_analyses, date_str)
    print(f"  一致性风险: {sentiment_diagnosis.consistency.risk_level}", flush=True)
    print(f"  IV-Skew背离: {sentiment_diagnosis.iv_skew_divergence.divergence_type}", flush=True)
    print(f"  投机信号: {len(sentiment_diagnosis.speculative_signals)} 个", flush=True)
    print(f"  矛盾情绪: {len(sentiment_diagnosis.contradictions)} 个", flush=True)
    print(f"  综合诊断: {sentiment_diagnosis.diagnosis_summary}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 7: 攻防推演（level-attack-defense）
    # ═══════════════════════════════════════════════════════════
    print("\n[7/8] 关键价位攻防推演...", flush=True)

    # QQQ预测（使用已获取的QQQ数据，避免重复API调用）
    prediction = None
    qqq_analysis = None
    try:
        predictor = QQQPredictor()
        prediction = predictor.predict_from_chain(qqq_chain, chains, max_expiry_days=5)
        qqq_analysis = prediction.qqq_analysis if hasattr(prediction, 'qqq_analysis') else None
        print(f"  QQQ现价: ${prediction.qqq_spot:.2f}", flush=True)
        print(f"  多空: {prediction.sentiment.label} ({prediction.sentiment.score}/100)", flush=True)
    except Exception as e:
        print(f"  FAIL QQQ预测失败: {e}", flush=True)
        traceback.print_exc()

    # 攻防推演
    battle_analysis = generate_level_battle_analysis(valid_analyses, qqq_analysis, date_str)
    print(f"  生成 {len(battle_analysis.stock_battles)} 只股票攻防推演", flush=True)
    if battle_analysis.qqq_path.base_scenario:
        print(f"  QQQ路径推演完成", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 7.5: 导出情绪数据（供V5.3 P1-A期权情绪过滤器读取）
    # ═══════════════════════════════════════════════════════════
    try:
        sentiment_data = _build_sentiment_export(sentiment, prediction, sentiment_diagnosis)
        sentiment_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sentiment.json')
        with open(sentiment_path, 'w', encoding='utf-8') as f:
            json.dump(sentiment_data, f, indent=2, ensure_ascii=False)
        print(f"  [OK] 情绪数据已导出: {sentiment_path} ({sentiment_data['sentiment']})", flush=True)
    except Exception as e:
        print(f"  [WARN] 情绪数据导出失败: {e}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 7.6: 导出结构化摘要JSON（供skill模板使用）
    # ═══════════════════════════════════════════════════════════
    try:
        summary_json = {
            'date': date_str,
            'source': 'open',
            'market_sentiment': {
                'avg_put_skew': sentiment.avg_put_skew,
                'skew_consistency': sentiment.skew_bullish_count / 10 if sentiment else 0,
                'avg_atm_iv': sentiment.avg_atm_iv,
                'iv_dispersion': sentiment.iv_dispersion,
                'gamma_tendency': sentiment.gamma_tendency,
                'weighted_net_delta': sentiment.weighted_net_delta_pct,
                'weighted_pcr_volume': sentiment.weighted_volume_pcr,
                'summary': sentiment.summary,
            },
            'stocks': [],
            'anomalies': [],
            'qqq': None,
        }
        for sym, a in valid_analyses.items():
            kl = a.key_levels
            stock_data = {
                'symbol': sym.replace('.US', ''),
                'price': a.spot_price,
                'support': {'put_wall': kl.put_wall, 'put_wall_strength': kl.put_wall_strength},
                'resistance': {'call_wall': kl.call_wall, 'call_wall_strength': kl.call_wall_strength},
                'expected_day_move': a.expected_move.daily_move,
                'expected_day_move_pct': a.expected_move.daily_pct,
                'expected_week_move': a.expected_move.weekly_move,
                'put_skew': a.skew.put_skew,
                'atm_iv': a.atm_iv,
                'gamma': a.gamma_profile.gamma_tendency,
                'unusual_contracts': [
                    {'type': c.type, 'strike': c.strike, 'detail': c.detail, 'severity': c.severity}
                    for c in (a.anomalies[:5] if a.anomalies else [])
                ],
            }
            summary_json['stocks'].append(stock_data)
        for a in sentiment.all_anomalies:
            summary_json['anomalies'].append({'symbol': a['symbol'], 'severity': a['severity'], 'detail': a['detail']})
        if prediction and prediction.qqq_spot > 0:
            summary_json['qqq'] = {
                'spot': prediction.qqq_spot,
                'sentiment_label': prediction.sentiment.label,
                'sentiment_score': prediction.sentiment.score,
            }
        if qqq_chain:
            qqq_contracts = qqq_chain.contracts
            calls = [c for c in qqq_contracts if c.cp == 'call']
            puts = [c for c in qqq_contracts if c.cp == 'put']
            total_call_vol = sum(c.volume for c in calls)
            total_put_vol = sum(c.volume for c in puts)
            total_call_oi = sum(c.open_interest for c in calls)
            total_put_oi = sum(c.open_interest for c in puts)
            pcr_vol = total_put_vol / total_call_vol if total_call_vol > 0 else 0
            pcr_oi = total_put_oi / total_call_oi if total_call_oi > 0 else 0
            atm_calls = [c for c in calls if abs(c.strike - qqq_chain.spot_price) <= 3]
            atm_puts = [c for c in puts if abs(c.strike - qqq_chain.spot_price) <= 3]
            atm_iv = 0.0
            if atm_calls:
                atm_iv = sum(c.iv for c in atm_calls) / len(atm_calls)
            elif atm_puts:
                atm_iv = sum(c.iv for c in atm_puts) / len(atm_puts)
            summary_json['qqq_chain'] = {
                'spot': qqq_chain.spot_price,
                'pcr_vol': pcr_vol,
                'pcr_oi': pcr_oi,
                'atm_iv': atm_iv,
                'total_call_vol': total_call_vol,
                'total_put_vol': total_put_vol,
                'total_call_oi': total_call_oi,
                'total_put_oi': total_put_oi,
                'contracts_count': len(qqq_contracts),
            }
        date_compact = datetime.now(TZ_ET).strftime('%Y%m%d')
        summary_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', f'summary_{date_compact}.json')
        with open(summary_path, 'w', encoding='utf-8') as f:
            json.dump(summary_json, f, indent=2, ensure_ascii=False)
        print(f"  [OK] 结构化摘要已导出: {summary_path}", flush=True)
    except Exception as e:
        print(f"  [WARN] 摘要导出失败: {e}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 8: 生成报告并推送飞书
    # ═══════════════════════════════════════════════════════════
    print("\n[8/8] 生成报告并推送飞书...", flush=True)

    # 推送增强版个股日报卡片
    try:
        card = build_enhanced_card(
            sentiment=sentiment,
            anomaly_analysis=anomaly_analysis,
            sentiment_diagnosis=sentiment_diagnosis,
            battle_analysis=battle_analysis,
            validation=validation,
            qqq_chain=qqq_chain,
        )
        success = send_card(FEISHU_OPEN_ID, card)
        if not success:
            text = build_enhanced_text_report(
                sentiment=sentiment,
                anomaly_analysis=anomaly_analysis,
                sentiment_diagnosis=sentiment_diagnosis,
                battle_analysis=battle_analysis,
                validation=validation,
                qqq_chain=qqq_chain,
            )
            send_text(FEISHU_OPEN_ID, text)
            print("  WARN 增强卡片发送失败，已用纯文本推送", flush=True)
        else:
            print("  OK 增强版日报卡片已推送", flush=True)
    except Exception as e:
        print(f"  FAIL 增强版推送失败: {e}", flush=True)
        traceback.print_exc()
        text = build_enhanced_text_report(
            sentiment=sentiment,
            anomaly_analysis=anomaly_analysis,
            sentiment_diagnosis=sentiment_diagnosis,
            battle_analysis=battle_analysis,
            validation=validation,
            qqq_chain=qqq_chain,
        )
        send_text(FEISHU_OPEN_ID, text)

    # 推送QQQ预测卡片
    if prediction and prediction.qqq_spot > 0:
        try:
            qqq_card = build_qqq_card(prediction, qqq_chain=qqq_chain)
            success = send_card(FEISHU_OPEN_ID, qqq_card)
            if not success:
                text = build_qqq_text_report(prediction, qqq_chain=qqq_chain)
                send_text(FEISHU_OPEN_ID, text)
                print("  WARN QQQ卡片发送失败，已用纯文本推送", flush=True)
            else:
                print("  OK QQQ预测卡片已推送", flush=True)
        except Exception as e:
            print(f"  FAIL QQQ推送失败: {e}", flush=True)
            traceback.print_exc()
            text = build_qqq_text_report(prediction, qqq_chain=qqq_chain)
            send_text(FEISHU_OPEN_ID, text)

    print(f"\n{'='*60}", flush=True)
    print(f"  增强版日报完成 | {datetime.now(TZ_ET).strftime('%H:%M ET')}", flush=True)
    print(f"{'='*60}", flush=True)
    return True


def _build_sentiment_export(sentiment, prediction, sentiment_diagnosis):
    """
    构建情绪导出数据（供V5.3 P1-A期权情绪过滤器读取）。
    根据期权链分析结果判断市场情绪标签：
    - bullish: 多数指标看涨
    - bearish: 多数指标看空
    - neutral: 无明确方向
    - divergent: 指标矛盾
    """
    # 从QQQ预测获取情绪标签
    pred_label = 'neutral'
    pred_score = 50
    if prediction and hasattr(prediction, 'sentiment'):
        pred_label = prediction.sentiment.label  # 'bullish'/'bearish'/'neutral'
        pred_score = prediction.sentiment.score   # 0-100

    # 从市场情绪聚合获取指标
    skew_bullish = sentiment.skew_bullish_count if sentiment else 0
    skew_total = 10
    delta_bullish = sentiment.delta_bullish_count if sentiment else 0
    delta_bearish = sentiment.delta_bearish_count if sentiment else 0
    avg_put_skew = sentiment.avg_put_skew if sentiment else 0
    pcr = sentiment.weighted_volume_pcr if sentiment else 1.0
    summary = sentiment.summary if sentiment else ''

    # 综合判断情绪标签
    bullish_signals = 0
    bearish_signals = 0

    # 1. QQQ预测
    if pred_label == 'bullish':
        bullish_signals += 2
    elif pred_label == 'bearish':
        bearish_signals += 2

    # 2. Put Skew方向
    if skew_bullish >= 6:
        bullish_signals += 1
    elif skew_bullish <= 4:
        bearish_signals += 1

    # 3. Delta方向
    if delta_bullish > delta_bearish + 2:
        bullish_signals += 1
    elif delta_bearish > delta_bullish + 2:
        bearish_signals += 1

    # 4. PCR
    if pcr < 0.8:
        bullish_signals += 1
    elif pcr > 1.2:
        bearish_signals += 1

    # 最终判断
    total = bullish_signals + bearish_signals
    if total == 0:
        final_sentiment = 'neutral'
    elif bullish_signals >= 3 and bullish_signals > bearish_signals * 1.5:
        final_sentiment = 'bullish'
    elif bearish_signals >= 3 and bearish_signals > bullish_signals * 1.5:
        final_sentiment = 'bearish'
    elif abs(bullish_signals - bearish_signals) <= 1:
        final_sentiment = 'divergent'
    elif bullish_signals > bearish_signals:
        final_sentiment = 'bullish'
    else:
        final_sentiment = 'bearish'

    return {
        'sentiment': final_sentiment,
        'indicators': {
            'pred_label': pred_label,
            'pred_score': pred_score,
            'skew_bullish_count': skew_bullish,
            'skew_total': skew_total,
            'delta_bullish': delta_bullish,
            'delta_bearish': delta_bearish,
            'avg_put_skew': avg_put_skew,
            'weighted_volume_pcr': pcr,
            'bullish_signals': bullish_signals,
            'bearish_signals': bearish_signals,
            'summary': summary,
            'sentiment_diagnosis': sentiment_diagnosis.diagnosis_summary if sentiment_diagnosis else '',
        },
    }


if __name__ == '__main__':
    run_daily_report()
