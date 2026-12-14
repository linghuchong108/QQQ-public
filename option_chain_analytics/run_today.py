#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import sys, json, os
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data_fetcher import DataFetcher
from individual_analyzer import analyze_stock
from market_aggregator import aggregate

date = '20260625'
fetcher = DataFetcher()

chains = {}
for sym in ['QQQ', 'NVDA', 'AAPL', 'MSFT', 'AMZN', 'MU', 'AMD', 'GOOGL', 'TSLA', 'GOOG', 'AVGO']:
    c = fetcher.load_cache(sym, date)
    if c:
        chains[sym] = c

qqq_chain = chains.pop('QQQ', None)

analyses = {}
for sym, chain in chains.items():
    try:
        analyses[sym] = analyze_stock(chain)
    except Exception as e:
        print(f'{sym} error: {e}')

sentiment = aggregate(analyses, '2026-06-25')

print('=== MARKET ===')
print(f'avg_put_skew={sentiment.avg_put_skew:+.1f}')
print(f'skew_bullish={sentiment.skew_bullish_count}/10')
print(f'avg_atm_iv={sentiment.avg_atm_iv:.1%}')
print(f'iv_dispersion={sentiment.iv_dispersion:.1%}')
print(f'gamma={sentiment.gamma_tendency}')
print(f'net_delta={sentiment.weighted_net_delta_pct:+.1f}')
print(f'pcr={sentiment.weighted_volume_pcr:.2f}')
print(f'summary={sentiment.summary}')

print('\n=== STOCKS ===')
for sym, a in sorted(analyses.items()):
    kl = a.key_levels
    sk = a.skew
    gp = a.gamma_profile
    em = a.expected_move
    print(f'STOCK|{sym}|{a.spot_price:.1f}|{sk.put_skew:+.1f}|{a.atm_iv:.0%}|{gp.gamma_tendency}|{kl.put_wall:.0f}|{kl.put_wall_strength}|{kl.call_wall:.0f}|{kl.call_wall_strength}|{em.daily_move:.1f}|{em.daily_pct:.1f}')
    if a.anomalies:
        for an in a.anomalies[:3]:
            print(f'ANOM|{sym}|{an.severity}|{an.detail}')

if qqq_chain:
    calls = [c for c in qqq_chain.contracts if c.cp == 'call']
    puts = [c for c in qqq_chain.contracts if c.cp == 'put']
    total_call_vol = sum(c.volume for c in calls)
    total_put_vol = sum(c.volume for c in puts)
    total_call_oi = sum(c.open_interest for c in calls)
    total_put_oi = sum(c.open_interest for c in puts)
    pcr_vol = total_put_vol / total_call_vol if total_call_vol > 0 else 0
    pcr_oi = total_put_oi / total_call_oi if total_call_oi > 0 else 0
    spot = qqq_chain.spot_price
    atm_calls = [c for c in calls if abs(c.strike - spot) <= 3]
    atm_puts = [c for c in puts if abs(c.strike - spot) <= 3]
    atm_iv = sum(c.iv for c in atm_calls) / len(atm_calls) if atm_calls else 0

    strikes = sorted(set(c.strike for c in qqq_chain.contracts))
    nearby = [s for s in strikes if abs(s - spot) / spot < 0.10]
    min_pain = float('inf'); pain_strike = 0
    for ts in nearby:
        pain = 0
        for c in qqq_chain.contracts:
            if c.cp == 'call' and c.strike < ts: pain += (ts - c.strike) * c.open_interest
            elif c.cp == 'put' and c.strike > ts: pain += (c.strike - ts) * c.open_interest
        if pain < min_pain: min_pain = pain; pain_strike = ts

    oi_by_strike = {}
    for c in qqq_chain.contracts:
        k = c.strike
        if k not in oi_by_strike: oi_by_strike[k] = {'call_oi': 0, 'put_oi': 0, 'call_vol': 0, 'put_vol': 0}
        if c.cp == 'call': oi_by_strike[k]['call_oi'] += c.open_interest; oi_by_strike[k]['call_vol'] += c.volume
        else: oi_by_strike[k]['put_oi'] += c.open_interest; oi_by_strike[k]['put_vol'] += c.volume

    call_wall = max(oi_by_strike.items(), key=lambda x: x[1]['call_oi'])
    put_wall = max(oi_by_strike.items(), key=lambda x: x[1]['put_oi'])

    print('\n=== QQQ ===')
    print(f'spot={spot:.2f}')
    print(f'pcr_vol={pcr_vol:.2f}')
    print(f'pcr_oi={pcr_oi:.2f}')
    print(f'atm_iv={atm_iv:.0%}')
    print(f'max_pain={pain_strike:.0f}')
    print(f'call_wall={call_wall[0]:.0f}|{call_wall[1]["call_oi"]:,}')
    print(f'put_wall={put_wall[0]:.0f}|{put_wall[1]["put_oi"]:,}')
    print(f'call_vol={total_call_vol:,}')
    print(f'put_vol={total_put_vol:,}')
    print(f'call_oi={total_call_oi:,}')
    print(f'put_oi={total_put_oi:,}')

    nearby_s = sorted(oi_by_strike.items(), key=lambda x: abs(x[0] - spot))[:8]
    for strike, data in sorted(nearby_s, key=lambda x: x[0]):
        dist = strike - spot
        tag = 'ATM' if abs(dist) < 1.5 else f'{dist:+.0f}'
        print(f'STRIKE|{strike:.0f}|{tag}|{data["call_oi"]:,}|{data["put_oi"]:,}|{data["call_vol"]:,}|{data["put_vol"]:,}')
