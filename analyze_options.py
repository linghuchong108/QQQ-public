import json

with open('data/intraday/top10_options_20260608_1153.json', 'r') as f:
    data = json.load(f)

stocks = data['stocks']

# Weighted PCR
total_call = sum(s['total_call_vol'] * s['weight'] for s in stocks)
total_put = sum(s['total_put_vol'] * s['weight'] for s in stocks)
weighted_pcr = total_put / total_call if total_call > 0 else 0
weighted_move = sum(s['expected_move_pct'] * s['weight'] for s in stocks)

print(f'Weighted PCR: {weighted_pcr:.3f}')
print(f'Weighted Expected Move: {weighted_move:.2f}%')
print()

# PCR ranking
sorted_pcr = sorted(stocks, key=lambda x: x['pcr_volume'], reverse=True)
print('=== PCR Ranking ===')
for s in sorted_pcr:
    name = s['name']
    pcr = s['pcr_volume']
    cv = s['total_call_vol']
    pv = s['total_put_vol']
    print(f'  {name}: PCR={pcr}  Call={cv:,}  Put={pv:,}')
print()

# Volatility ranking
sorted_vol = sorted(stocks, key=lambda x: x['expected_move_pct'], reverse=True)
print('=== Volatility Ranking ===')
for s in sorted_vol:
    name = s['name']
    mv = s['expected_move_pct']
    st = s['atm_straddle']
    print(f'  {name}: {mv}%  (${st})')
print()

# Skew analysis
sorted_skew = sorted(stocks, key=lambda x: x['skew'], reverse=True)
print('=== Put Skew (fear premium) ===')
for s in sorted_skew:
    name = s['name']
    sk = s['skew']
    print(f'  {name}: {sk:+.2f}%')
print()

# Max Pain vs Spot
print('=== Max Pain vs Spot ===')
for s in stocks:
    name = s['name']
    spot = s['price']
    mp = s['max_pain']
    diff_pct = (mp - spot) / spot * 100
    print(f'  {name}: Spot=${spot}  MaxPain=${mp}  Diff={diff_pct:+.2f}%')
print()

# Top call/put walls
print('=== Key Strike Walls ===')
for s in stocks:
    name = s['name']
    mc_s = s['max_call_strike']
    mc_v = s['max_call_vol']
    mp_s = s['max_put_strike']
    mp_v = s['max_put_vol']
    print(f'  {name}: Call Wall={mc_s} ({mc_v:,}vol)  Put Wall={mp_s} ({mp_v:,}vol)')

# Sentiment
print()
print('=== Sentiment ===')
bullish = [s['name'] for s in stocks if s['pcr_volume'] < 0.7]
neutral = [s['name'] for s in stocks if 0.7 <= s['pcr_volume'] <= 1.0]
bearish = [s['name'] for s in stocks if s['pcr_volume'] > 1.0]
print(f'  Bullish (PCR<0.7): {", ".join(bullish)}')
print(f'  Neutral (0.7-1.0): {", ".join(neutral) if neutral else "None"}')
print(f'  Bearish (PCR>1.0): {", ".join(bearish)}')
