import json

with open('data/intraday/top10_options_20260608_1153.json', 'r') as f:
    data = json.load(f)

stocks = data['stocks']
qqq_spot = 705.06

# Weighted calculations
weighted_pcr = sum(s['pcr_volume'] * s['weight'] for s in stocks)
weighted_move = sum(s['expected_move_pct'] * s['weight'] for s in stocks) * 0.9

# Max Pain mapping
weighted_mp_change = sum(
    (s['max_pain'] - s['price']) / s['price'] * s['weight'] 
    for s in stocks
)
qqq_max_pain = qqq_spot * (1 + weighted_mp_change)

# Call/Put wall mapping
weighted_call_change = sum(
    (s['max_call_strike'] - s['price']) / s['price'] * s['weight'] 
    for s in stocks if s['max_call_strike'] > 0
)
weighted_put_change = sum(
    (s['max_put_strike'] - s['price']) / s['price'] * s['weight'] 
    for s in stocks if s['max_put_strike'] > 0
)
qqq_resistance = qqq_spot * (1 + weighted_call_change)
qqq_support = qqq_spot * (1 + weighted_put_change)

# Volatility range
qqq_core_low = qqq_spot * (1 - weighted_move / 100 * 0.5)
qqq_core_high = qqq_spot * (1 + weighted_move / 100 * 0.5)
qqq_extreme_low = qqq_spot * (1 - weighted_move / 100 * 1.5)
qqq_extreme_high = qqq_spot * (1 + weighted_move / 100 * 1.5)

# Sentiment score
sentiment_score = 50
for s in stocks:
    if s['pcr_volume'] < 0.7:
        sentiment_score += s['weight'] * 30
    elif s['pcr_volume'] > 1.0:
        sentiment_score -= s['weight'] * 30

print("=" * 60)
print("QQQ Corrected Analysis")
print("=" * 60)
print(f"QQQ Spot: ${qqq_spot:.2f}")
print(f"Weighted PCR: {weighted_pcr:.3f}")
print(f"Weighted Move: {weighted_move:.2f}%")
print(f"Sentiment Score: {sentiment_score:.0f}/100")
print()
print(f"Max Pain: ${qqq_max_pain:.2f} ({(qqq_max_pain/qqq_spot-1)*100:+.2f}%)")
print(f"Call Wall (Resistance): ${qqq_resistance:.2f} ({(qqq_resistance/qqq_spot-1)*100:+.2f}%)")
print(f"Put Wall (Support): ${qqq_support:.2f} ({(qqq_support/qqq_spot-1)*100:+.2f}%)")
print()
print(f"Core Range: ${qqq_core_low:.2f} ~ ${qqq_core_high:.2f}")
print(f"Extreme Range: ${qqq_extreme_low:.2f} ~ ${qqq_extreme_high:.2f}")
