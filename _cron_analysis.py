import json, math

with open(r'D:\qqq-trading-system-main\option_chain_analytics\cache\summary_20260722.json', encoding='utf-8') as f:
    d = json.load(f)

qqq = d['qqq_chain']
ms = d['market_sentiment']

spot = qqq['spot']
atm_iv = qqq['atm_iv']
daily_sigma = spot * atm_iv / math.sqrt(365)

print(f"QQQ Spot: ${spot:.2f}")
print(f"PCR_vol: {qqq['pcr_vol']:.3f}")
print(f"PCR_oi: {qqq['pcr_oi']:.3f}")
print(f"Put OI / Call OI: {qqq['total_put_oi']:,} / {qqq['total_call_oi']:,}")
print(f"Net Put OI excess: {qqq['total_put_oi'] - qqq['total_call_oi']:,}")
print(f"ATM IV: {atm_iv*100:.2f}%")
print(f"1-sigma daily upper: ${spot + daily_sigma:.2f}")
print(f"1-sigma daily lower: ${spot - daily_sigma:.2f}")
print(f"Expected daily move: ${daily_sigma:.2f}")
print()

# Skew distribution
print("Stock Skew Distribution:")
stocks_sorted = sorted(d['stocks'], key=lambda x: x['put_skew'])
for s in stocks_sorted:
    print(f"  {s['symbol']}: skew={s['put_skew']:+.2f}, IV={s['atm_iv']*100:.1f}%")
print()

# Stocks above/below their walls
print("Stock vs Wall Analysis:")
for s in d['stocks']:
    price = s['price']
    pw = s['support']['put_wall']
    cw = s['resistance']['call_wall']
    pw_status = "ABOVE" if price > pw else "BELOW" if price < pw else "AT"
    cw_status = "ABOVE" if price > cw else "BELOW" if price < cw else "AT"
    print(f"  {s['symbol']} ${price:.2f}: Price {pw_status} PutWall ${pw}({s['support']['put_wall_strength']}), Price {cw_status} CallWall ${cw}({s['resistance']['call_wall_strength']})")

print()
# Call/put volume imbalance at key strikes
print("Top anomalies by severity:")
anomalies_high = [a for a in d['anomalies'] if a['severity'] == '高']
print(f"  High severity anomalies: {len(anomalies_high)}")
# Group by symbol
from collections import Counter
symbol_counts = Counter(a['symbol'] for a in d['anomalies'])
for sym, cnt in symbol_counts.most_common():
    print(f"  {sym}: {cnt} anomalies total")
