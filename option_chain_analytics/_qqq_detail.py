#!/usr/bin/env python3
"""Extract QQQ option chain details for the report."""
import json
from collections import defaultdict

with open(r'cache\QQQ_20260726.json', 'r', encoding='utf-8') as f:
    qqq = json.load(f)

calls = [c for c in qqq['contracts'] if c['cp'] == 'call']
puts = [c for c in qqq['contracts'] if c['cp'] == 'put']
spot = qqq['spot_price']

call_vol = defaultdict(int)
put_vol = defaultdict(int)
call_oi = defaultdict(int)
put_oi = defaultdict(int)

for c in calls:
    call_vol[c['strike']] += c.get('volume', 0)
    call_oi[c['strike']] += c.get('open_interest', 0)
for c in puts:
    put_vol[c['strike']] += c.get('volume', 0)
    put_oi[c['strike']] += c.get('open_interest', 0)

# Max Pain (approximate using OI-weighted)
strikes = sorted(set(c['strike'] for c in qqq['contracts']))
# Round to nearest 5 for OI-based pain calc
min_pain = float('inf')
max_pain_strike = spot
for k in strikes:
    pain = 0
    for c in qqq['contracts']:
        if c['cp'] == 'call' and c.get('open_interest', 0) > 0:
            pain += max(0, round(k - c['strike'], -1)) * c['open_interest'] * 100
        elif c['cp'] == 'put' and c.get('open_interest', 0) > 0:
            pain += max(0, round(c['strike'] - k, -1)) * c['open_interest'] * 100
    if pain < min_pain:
        min_pain = pain
        max_pain_strike = k

top_call_walls = sorted([(s, call_oi[s]) for s in call_oi], key=lambda x: -x[1])[:5]
top_put_walls = sorted([(s, put_oi[s]) for s in put_oi], key=lambda x: -x[1])[:5]
top_call_vol_strikes = sorted([(s, call_vol[s]) for s in call_vol], key=lambda x: -x[1])[:5]
top_put_vol_strikes = sorted([(s, put_vol[s]) for s in put_vol], key=lambda x: -x[1])[:5]

print(f"QQQ Spot: ${spot:.2f}")
print(f"Max Pain: ${max_pain_strike:.0f}")
print()
print("Top 5 Call Walls (by OI):")
for s, oi in top_call_walls:
    print(f"  ${s:.0f}: OI={oi:,}")
print()
print("Top 5 Put Walls (by OI):")
for s, oi in top_put_walls:
    print(f"  ${s:.0f}: OI={oi:,}")
print()
print("Top 5 Call Volume by Strike:")
for s, v in top_call_vol_strikes:
    print(f"  ${s:.0f}: Vol={v:,}")
print()
print("Top 5 Put Volume by Strike:")
for s, v in top_put_vol_strikes:
    print(f"  ${s:.0f}: Vol={v:,}")
