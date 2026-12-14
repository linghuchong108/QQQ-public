#!/usr/bin/env python3
"""
快速日报脚本：优先加载缓存，仅拉取缺失数据（max_expiry_days=3）
"""
from __future__ import annotations
import os, sys, json, traceback
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from data_fetcher import DataFetcher, StockOptionChain
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from report_builder import build_enhanced_card, build_enhanced_text_report, build_qqq_card, build_qqq_text_report
from qqq_predictor import QQQPredictor
from feishu_sender import send_card, send_text
from data_validator import validate_all, get_valid_analyses
from anomaly_interpreter import generate_anomaly_analysis
from sentiment_diagnostician import generate_diagnosis
from level_analyzer import generate_level_battle_analysis

TZ_ET = ZoneInfo("America/New_York")
FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"

ALL_SYMBOLS = ["QQQ.US", "NVDA.US", "AAPL.US", "MSFT.US", "AMZN.US",
               "MU.US", "AMD.US", "GOOGL.US", "TSLA.US", "GOOG.US", "AVGO.US"]

now_et = datetime.now(TZ_ET)
date_str = now_et.strftime('%Y-%m-%d')
date_compact = now_et.strftime('%Y%m%d')

print(f"\n{'='*60}")
print(f"  纳指前十期权日报（快速版） | {date_str}")
print(f"  {now_et.strftime('%H:%M ET')}")
print(f"{'='*60}")

fetcher = DataFetcher()

# Step 1: 从缓存加载已有数据
print("\n[1/8] 从缓存加载已有数据...")
chains = {}
qqq_chain = None

cached = 0
fetched = 0
failed = 0

for sym in ALL_SYMBOLS:
    key = sym.replace('.US', '')
    # 先尝试缓存
    chain = fetcher.load_cache(sym, date_compact)
    if chain and len(chain.contracts) > 0:
        chains[key] = chain
        cached += 1
        print(f"  [CACHE] {sym}: {len(chain.contracts)} contracts, spot=${chain.spot_price:.2f}")
        continue

    # 缓存未命中，尝试拉取
    if not fetcher.connected:
        fetcher.connect()
    
    print(f"  [FETCH] {sym}...")
    try:
        chain = fetcher.fetch_single(sym, max_expiry_days=3)
        if chain and len(chain.contracts) > 0:
            chains[key] = chain
            fetched += 1
            print(f"    OK {len(chain.contracts)} contracts, spot=${chain.spot_price:.2f}")
        else:
            failed += 1
            print(f"    FAIL: 无数据")
    except Exception as e:
        failed += 1
        print(f"    FAIL: {e}")

print(f"\n  总计: {cached} 缓存 + {fetched} 新拉取 + {failed} 失败 = {len(chains)} 可用")

# 分离QQQ
qqq_chain = chains.pop('QQQ', None)
if qqq_chain:
    print(f"  QQQ期权链: {len(qqq_chain.contracts)} contracts, spot=${qqq_chain.spot_price:.2f}")

if len(chains) < 5:
    print(f"\nERROR: 可用数据不足 ({len(chains)} stocks)，退出。")
    send_text(FEISHU_OPEN_ID, f"FAIL {date_str} 纳指前十期权日报：数据不足 ({len(chains)} 只股票)")
    sys.exit(1)

# Step 2: 个股分析
print("\n[2/8] 个股深度分析...")
analyses = {}
for sym, chain in chains.items():
    try:
        analysis = analyze_stock(chain)
        analyses[sym] = analysis
        kl = analysis.key_levels
        print(f"  {sym}: ${analysis.spot_price:.1f} | "
              f"支撑=${kl.put_wall:.0f} 阻力=${kl.call_wall:.0f} | "
              f"Skew={analysis.skew.put_skew:+.1f}% IV={analysis.atm_iv:.0%}")
    except Exception as e:
        print(f"  FAIL {sym}: {e}")
        traceback.print_exc()

# Step 3: 数据验证
print("\n[3/8] 数据质量验证...")
validation = validate_all(analyses, date_str)
print(validation.validation_summary)
valid_analyses = get_valid_analyses(analyses, validation)
print(f"  有效分析: {len(valid_analyses)}/{len(analyses)} 只股票")

# Step 4: 市场情绪聚合
print("\n[4/8] 市场情绪聚合...")
sentiment = aggregate(valid_analyses, date_str)
print(f"  {sentiment.summary}")

# Step 5: 异常行为解读
print("\n[5/8] 异常行为深度解读...")
anomaly_analysis = generate_anomaly_analysis(valid_analyses, date_str)
print(f"  发现 {len(anomaly_analysis.interpretations)} 个异常信号")
if anomaly_analysis.high_severity_count > 0:
    print(f"  ⚠️ {anomaly_analysis.high_severity_count} 个高严重度异常")

# Step 6: 情绪深度诊断
print("\n[6/8] 市场情绪深度诊断...")
sentiment_diagnosis = generate_diagnosis(valid_analyses, date_str)
print(f"  一致性风险: {sentiment_diagnosis.consistency.risk_level}")
print(f"  IV-Skew背离: {sentiment_diagnosis.iv_skew_divergence.divergence_type}")
print(f"  综合诊断: {sentiment_diagnosis.diagnosis_summary}")

# Step 7: 攻防推演 + QQQ预测
print("\n[7/8] 关键价位攻防推演...")
prediction = None
qqq_analysis = None
if qqq_chain and len(qqq_chain.contracts) > 0:
    try:
        predictor = QQQPredictor()
        prediction = predictor.predict_from_chain(qqq_chain, chains, max_expiry_days=5)
        qqq_analysis = prediction.qqq_analysis if hasattr(prediction, 'qqq_analysis') else None
        print(f"  QQQ现价: ${prediction.qqq_spot:.2f}")
        print(f"  多空: {prediction.sentiment.label} ({prediction.sentiment.score}/100)")
    except Exception as e:
        print(f"  FAIL QQQ预测: {e}")
        traceback.print_exc()

battle_analysis = generate_level_battle_analysis(valid_analyses, qqq_analysis, date_str)
print(f"  生成 {len(battle_analysis.stock_battles)} 只股票攻防推演")

# 导出总结JSON (供deep strategist skill使用)
print("\n[7.5/8] 导出结构化摘要...")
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
            'support': {'put_wall': kl.put_wall, 'put_wall_strength': kl.put_wall_strength,
                        'volume_support': getattr(kl, 'volume_support', 0)},
            'resistance': {'call_wall': kl.call_wall, 'call_wall_strength': kl.call_wall_strength,
                          'volume_resistance': getattr(kl, 'volume_resistance', 0)},
            'expected_day_move': a.expected_move.daily_move,
            'expected_day_move_pct': a.expected_move.daily_pct,
            'expected_week_move': a.expected_move.weekly_move,
            'put_skew': a.skew.put_skew,
            'atm_iv': a.atm_iv,
            'gamma': a.gamma_profile.gamma_tendency if hasattr(a, 'gamma_profile') else '中性',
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
        # Max Pain
        strikes_oi = {}
        for c in qqq_contracts:
            s = c.strike
            if s not in strikes_oi:
                strikes_oi[s] = {'call_oi': 0, 'put_oi': 0}
            strikes_oi[s]['call_oi' if c.cp == 'call' else 'put_oi'] += c.open_interest
        max_pain_strike = 0
        min_pain = float('inf')
        for strike, oi in sorted(strikes_oi.items()):
            pain = 0
            for s2, oi2 in strikes_oi.items():
                if s2 > strike:
                    pain += oi2['call_oi'] * (s2 - strike)
                elif s2 < strike:
                    pain += oi2['put_oi'] * (strike - s2)
            if pain < min_pain:
                min_pain = pain
                max_pain_strike = strike
        # Call/Put Walls
        if calls:
            call_wall = max(calls, key=lambda c: c.open_interest)
            put_wall = max(puts, key=lambda c: c.open_interest)
        else:
            call_wall = put_wall = None

        summary_json['qqq_chain'] = {
            'spot': qqq_chain.spot_price,
            'pcr_vol': round(pcr_vol, 3),
            'pcr_oi': round(pcr_oi, 3),
            'atm_iv': round(atm_iv, 4),
            'total_call_vol': total_call_vol,
            'total_put_vol': total_put_vol,
            'total_call_oi': total_call_oi,
            'total_put_oi': total_put_oi,
            'contracts_count': len(qqq_contracts),
            'max_pain': max_pain_strike,
            'call_wall_strike': call_wall.strike if call_wall else 0,
            'call_wall_oi': call_wall.open_interest if call_wall else 0,
            'put_wall_strike': put_wall.strike if put_wall else 0,
            'put_wall_oi': put_wall.open_interest if put_wall else 0,
        }

    summary_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', f'summary_{date_compact}.json')
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary_json, f, indent=2, ensure_ascii=False)
    print(f"  [OK] 结构化摘要已导出: {summary_path}")
except Exception as e:
    print(f"  [WARN] 摘要导出失败: {e}")
    traceback.print_exc()

# 导出情绪数据
try:
    from scheduler import _build_sentiment_export
    sentiment_data = _build_sentiment_export(sentiment, prediction, sentiment_diagnosis)
    sentiment_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sentiment.json')
    with open(sentiment_path, 'w', encoding='utf-8') as f:
        json.dump(sentiment_data, f, indent=2, ensure_ascii=False)
    print(f"  [OK] 情绪数据已导出: {sentiment_path}")
except Exception as e:
    print(f"  [WARN] 情绪数据导出失败: {e}")

# Step 8: 推送飞书
print("\n[8/8] 生成报告并推送飞书...")
try:
    card = build_enhanced_card(
        sentiment=sentiment, anomaly_analysis=anomaly_analysis,
        sentiment_diagnosis=sentiment_diagnosis, battle_analysis=battle_analysis,
        validation=validation, qqq_chain=qqq_chain,
    )
    success = send_card(FEISHU_OPEN_ID, card)
    if not success:
        text = build_enhanced_text_report(
            sentiment=sentiment, anomaly_analysis=anomaly_analysis,
            sentiment_diagnosis=sentiment_diagnosis, battle_analysis=battle_analysis,
            validation=validation, qqq_chain=qqq_chain,
        )
        send_text(FEISHU_OPEN_ID, text)
        print("  WARN 增强卡片发送失败，已用纯文本推送")
    else:
        print("  OK 增强版日报卡片已推送")
except Exception as e:
    print(f"  FAIL 增强版推送失败: {e}")
    traceback.print_exc()

if prediction and prediction.qqq_spot > 0:
    try:
        qqq_card = build_qqq_card(prediction, qqq_chain=qqq_chain)
        success = send_card(FEISHU_OPEN_ID, qqq_card)
        if not success:
            text = build_qqq_text_report(prediction, qqq_chain=qqq_chain)
            send_text(FEISHU_OPEN_ID, text)
        print("  OK QQQ预测卡片已推送")
    except Exception as e:
        print(f"  FAIL QQQ推送失败: {e}")
        traceback.print_exc()

print(f"\n{'='*60}")
print(f"  快速版日报完成 | {datetime.now(TZ_ET).strftime('%H:%M ET')}")
print(f"{'='*60}")
