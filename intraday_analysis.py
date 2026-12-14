import json

with open('data/intraday/top10_options_20260609_0048.json', 'r') as f:
    data = json.load(f)

stocks = data['stocks']
qqq_spot = 705.06

# Print key data for analysis
print("=== Intraday Options Data (2026-06-09 00:48 ET) ===")
print(f"QQQ Ref: ${qqq_spot}")
print()

for s in stocks:
    name = s['name']
    spot = s['price']
    pcr = s['pcr_volume']
    skew = s.get('skew', 0)
    call_vol = s['total_call_vol']
    put_vol = s['total_put_vol']
    atm_straddle = s['atm_straddle']
    expected_move = s['expected_move_pct']
    max_pain = s['max_pain']
    call_wall = s['max_call_strike']
    call_wall_vol = s['max_call_vol']
    put_wall = s['max_put_strike']
    put_wall_vol = s['max_put_vol']
    
    # Price change from previous
    prev_prices = {'NVDA': 205.10, 'AAPL': 307.34, 'MSFT': 416.67, 'AMZN': 246.03, 
                   'MU': 864.01, 'AMD': 466.38, 'GOOGL': 368.53, 'TSLA': 391.00, 
                   'GOOG': 365.76, 'AVGO': 385.73}
    prev = prev_prices.get(name, spot)
    chg = (spot - prev) / prev * 100
    
    print(f"=== {name} ${spot:.2f} ({chg:+.2f}%) ===")
    print(f"  PCR: {pcr} | Skew: {skew:+.2f}%")
    print(f"  Call Vol: {call_vol:,} | Put Vol: {put_vol:,}")
    print(f"  ATM Straddle: ${atm_straddle} ({expected_move}%)")
    print(f"  Max Pain: ${max_pain} ({(max_pain/spot-1)*100:+.2f}%)")
    print(f"  Call Wall: ${call_wall} ({call_wall_vol:,}vol)")
    print(f"  Put Wall: ${put_wall} ({put_wall_vol:,}vol)")
    
    # Top volume strikes
    strikes = s.get('strikes', [])
    calls = [(d['strike'], d['volume']) for d in strikes if d['type'] == 'CALL']
    puts = [(d['strike'], d['volume']) for d in strikes if d['type'] == 'PUT']
    if calls:
        top_call = max(calls, key=lambda x: x[1])
        print(f"  Top Call: ${top_call[0]:.1f} ({top_call[1]:,}vol)")
    if puts:
        top_put = max(puts, key=lambda x: x[1])
        print(f"  Top Put: ${top_put[0]:.1f} ({top_put[1]:,}vol)")
    print()

# Weighted calculations
weighted_pcr = sum(s['pcr_volume'] * s['weight'] for s in stocks)
weighted_move = sum(s['expected_move_pct'] * s['weight'] for s in stocks) * 0.9
weighted_mp_change = sum((s['max_pain'] - s['price']) / s['price'] * s['weight'] for s in stocks)
weighted_call_change = sum((s['max_call_strike'] - s['price']) / s['price'] * s['weight'] for s in stocks if s['max_call_strike'] > 0)
weighted_put_change = sum((s['max_put_strike'] - s['price']) / s['price'] * s['weight'] for s in stocks if s['max_put_strike'] > 0)

qqq_max_pain = qqq_spot * (1 + weighted_mp_change)
qqq_resistance = qqq_spot * (1 + weighted_call_change)
qqq_support = qqq_spot * (1 + weighted_put_change)
qqq_core_low = qqq_spot * (1 - weighted_move / 100 * 0.5)
qqq_core_high = qqq_spot * (1 + weighted_move / 100 * 0.5)
qqq_extreme_low = qqq_spot * (1 - weighted_move / 100 * 1.5)
qqq_extreme_high = qqq_spot * (1 + weighted_move / 100 * 1.5)

print("=== QQQ Mapped Levels ===")
print(f"Weighted PCR: {weighted_pcr:.3f}")
print(f"Weighted Move: {weighted_move:.2f}%")
print(f"Max Pain: ${qqq_max_pain:.2f} ({(qqq_max_pain/qqq_spot-1)*100:+.2f}%)")
print(f"Resistance: ${qqq_resistance:.2f}")
print(f"Support: ${qqq_support:.2f}")
print(f"Core: ${qqq_core_low:.2f} ~ ${qqq_core_high:.2f}")
print(f"Extreme: ${qqq_extreme_low:.2f} ~ ${qqq_extreme_high:.2f}")
