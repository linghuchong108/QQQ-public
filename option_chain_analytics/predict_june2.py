#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""基于6.1数据推测6.2行情"""
import os, sys, io
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data_fetcher import DataFetcher
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from data_validator import validate_all, get_valid_analyses
from anomaly_interpreter import generate_anomaly_analysis
from sentiment_diagnostician import generate_diagnosis
from level_analyzer import generate_level_battle_analysis

fetcher = DataFetcher()
chains = {}
for sym in ['NVDA', 'AAPL', 'MSFT', 'AMZN', 'MU', 'AMD', 'GOOGL', 'TSLA', 'GOOG', 'AVGO']:
    chain = fetcher.load_cache(sym, '20260601')
    if chain:
        chains[sym] = chain

analyses = {}
for sym, chain in chains.items():
    analyses[sym] = analyze_stock(chain)

validation = validate_all(analyses, '2026-06-01')
valid = get_valid_analyses(analyses, validation)
sentiment = aggregate(valid, '2026-06-01')
anomaly = generate_anomaly_analysis(valid, '2026-06-01')
diagnosis = generate_diagnosis(valid, '2026-06-01')

qqq_chain = fetcher.load_cache('QQQ', '20260601')
qqq_analysis = analyze_stock(qqq_chain) if qqq_chain else None
battle = generate_level_battle_analysis(valid, qqq_analysis, '2026-06-01')

# Output
print('=== 6.2 行情推测基础数据 ===')
print('QQQ现价: ${:.2f}'.format(qqq_analysis.spot_price if qqq_analysis else 0))
print('平均IV: {:.1%}'.format(sentiment.avg_atm_iv))
print('平均Skew: {:+.1f}%'.format(sentiment.avg_put_skew))
print('Skew一致性: {}/10'.format(sentiment.skew_bullish_count))
print('Gamma倾向: {}'.format(sentiment.gamma_tendency))
print('加权Delta: {:+.1f}%'.format(sentiment.weighted_net_delta_pct))
print('成交量PCR: {:.2f}'.format(sentiment.weighted_volume_pcr))
print()
print('=== 情绪诊断 ===')
print('一致性: {} - {}'.format(diagnosis.consistency.risk_level, diagnosis.consistency.diagnosis))
print('IV-Skew: {} - {}'.format(diagnosis.iv_skew_divergence.divergence_type, diagnosis.iv_skew_divergence.diagnosis))
print('建议: {}'.format(diagnosis.trading_advice))
print()
print('=== 关键价位 ===')
if qqq_analysis:
    kl = qqq_analysis.key_levels
    em = qqq_analysis.expected_move
    print('QQQ Call墙(阻力): ${:.0f}'.format(kl.call_wall))
    print('QQQ Put墙(支撑): ${:.0f}'.format(kl.put_wall))
    print('成交量加权阻力: ${:.0f}'.format(kl.vol_weighted_resistance))
    print('成交量加权支撑: ${:.0f}'.format(kl.vol_weighted_support))
    print('Max Pain: ${:.0f}'.format(kl.max_pain))
    print('预期日波动: ${:.2f} ({:.1f}%)'.format(em.daily_move, em.daily_pct))
    print('核心区间: ${:.0f}-${:.0f}'.format(em.support_band[0], em.support_band[1]))
print()
print('=== 攻防推演 ===')
if battle.qqq_path.base_scenario:
    print('基准: {}'.format(battle.qqq_path.base_scenario))
    print('多头: {}'.format(battle.qqq_path.bull_scenario))
    print('空头: {}'.format(battle.qqq_path.bear_scenario))
print()
print('=== 异动信号 ===')
for i in anomaly.interpretations[:5]:
    print('{} ${:.0f} {} | {} | {}'.format(i.symbol, i.strike, i.cp, i.intent, i.interpretation[:80]))
