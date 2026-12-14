#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 deep strategist 所需的 JSON 数据"""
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
        pass

sentiment = aggregate(analyses, '2026-06-25')

# 构建输出
output = {
    "date": "2026-06-25",
    "market_sentiment": {
        "avg_put_skew": sentiment.avg_put_skew,
        "skew_consistency": sentiment.skew_bullish_count / 10,
        "avg_atm_iv": sentiment.avg_atm_iv,
        "iv_dispersion": sentiment.iv_dispersion,
        "gamma_tendency": sentiment.gamma_tendency,
        "weighted_net_delta": sentiment.weighted_net_delta_pct,
        "weighted_pcr_volume": sentiment.weighted_volume_pcr,
        "summary": sentiment.summary,
    },
    "stocks": [],
    "qqq": None,
}

for sym, a in sorted(analyses.items()):
    kl = a.key_levels
    sk = a.skew
    gp = a.gamma_profile
    em = a.expected_move
    stock = {
        "symbol": sym,
        "price": a.spot_price,
        "support": {"put_wall": kl.put_wall, "put_wall_strength": kl.put_wall_strength},
        "resistance": {"call_wall": kl.call_wall, "call_wall_strength": kl.call_wall_strength},
        "expected_day_move": em.daily_move,
        "expected_day_move_pct": em.daily_pct,
        "put_skew": sk.put_skew,
        "atm_iv": a.atm_iv,
        "gamma": gp.gamma_tendency,
        "unusual_contracts": [],
    }
    if a.anomalies:
        for an in a.anomalies[:5]:
            stock["unusual_contracts"].append({"severity": an.severity, "detail": an.detail})
    output["stocks"].append(stock)

# QQQ 数据
if qqq_chain:
    calls = [c for c in qqq_chain.contracts if c.cp == 'call']
    puts = [c for c in qqq_chain.contracts if c.cp == 'put']
    total_call_vol = sum(c.volume for c in calls)
    total_put_vol = sum(c.volume for c in puts)
    total_call_oi = sum(c.open_interest for c in calls)
    total_put_oi = sum(c.open_interest for c in puts)
    spot = qqq_chain.spot_price

    oi_by_strike = {}
    for c in qqq_chain.contracts:
        k = c.strike
        if k not in oi_by_strike:
            oi_by_strike[k] = {'call_oi': 0, 'put_oi': 0, 'call_vol': 0, 'put_vol': 0}
        if c.cp == 'call':
            oi_by_strike[k]['call_oi'] += c.open_interest
            oi_by_strike[k]['call_vol'] += c.volume
        else:
            oi_by_strike[k]['put_oi'] += c.open_interest
            oi_by_strike[k]['put_vol'] += c.volume

    call_wall = max(oi_by_strike.items(), key=lambda x: x[1]['call_oi'])
    put_wall = max(oi_by_strike.items(), key=lambda x: x[1]['put_oi'])

    strikes = sorted(set(c.strike for c in qqq_chain.contracts))
    nearby = [s for s in strikes if abs(s - spot) / spot < 0.10]
    min_pain = float('inf'); pain_strike = 0
    for ts in nearby:
        pain = 0
        for c in qqq_chain.contracts:
            if c.cp == 'call' and c.strike < ts: pain += (ts - c.strike) * c.open_interest
            elif c.cp == 'put' and c.strike > ts: pain += (c.strike - ts) * c.open_interest
        if pain < min_pain:
            min_pain = pain; pain_strike = ts

    nearby_strikes = sorted(oi_by_strike.items(), key=lambda x: abs(x[0] - spot))[:8]
    strike_data = []
    for strike, data in sorted(nearby_strikes, key=lambda x: x[0]):
        strike_data.append({
            "strike": strike,
            "call_oi": data['call_oi'],
            "put_oi": data['put_oi'],
            "call_vol": data['call_vol'],
            "put_vol": data['put_vol'],
        })

    output["qqq"] = {
        "spot": spot,
        "pcr_vol": total_put_vol / total_call_vol if total_call_vol > 0 else 0,
        "pcr_oi": total_put_oi / total_call_oi if total_call_oi > 0 else 0,
        "max_pain": pain_strike,
        "call_wall": call_wall[0],
        "call_wall_oi": call_wall[1]['call_oi'],
        "put_wall": put_wall[0],
        "put_wall_oi": put_wall[1]['put_oi'],
        "call_vol": total_call_vol,
        "put_vol": total_put_vol,
        "call_oi": total_call_oi,
        "put_oi": total_put_oi,
        "strikes": strike_data,
    }

print(json.dumps(output, indent=2, ensure_ascii=False, default=str))
