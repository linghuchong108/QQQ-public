import json

with open('cache/QQQ_20260625.json', 'r', encoding='utf-8') as f:
    data = json.load(f)

contracts = data.get('contracts', [])
spot = data.get('spot_price', 712.55)

calls = [c for c in contracts if c.get('cp') in ('call', 'C')]
puts = [c for c in contracts if c.get('cp') in ('put', 'P')]

# Top 10 call OI strikes
sorted_call_oi = sorted(calls, key=lambda c: c.get('open_interest', 0) or 0, reverse=True)[:10]
print('=== QQQ Top 10 Call OI ===')
for c in sorted_call_oi:
    print(f"  Strike {c['strike']}: OI={c.get('open_interest',0):,}, Vol={c.get('volume',0):,}")

# Top 10 put OI strikes
sorted_put_oi = sorted(puts, key=lambda p: p.get('open_interest', 0) or 0, reverse=True)[:10]
print('\n=== QQQ Top 10 Put OI ===')
for p in sorted_put_oi:
    print(f"  Strike {p['strike']}: OI={p.get('open_interest',0):,}, Vol={p.get('volume',0):,}")

# Top 10 call volume strikes
sorted_call_vol = sorted(calls, key=lambda c: c.get('volume', 0) or 0, reverse=True)[:10]
print('\n=== QQQ Top 10 Call Volume ===')
for c in sorted_call_vol:
    print(f"  Strike {c['strike']}: Vol={c.get('volume',0):,}, OI={c.get('open_interest',0):,}")

# Top 10 put volume strikes
sorted_put_vol = sorted(puts, key=lambda p: p.get('volume', 0) or 0, reverse=True)[:10]
print('\n=== QQQ Top 10 Put Volume ===')
for p in sorted_put_vol:
    print(f"  Strike {p['strike']}: Vol={p.get('volume',0):,}, OI={p.get('open_interest',0):,}")

# ATM options detail
print(f'\n=== QQQ ATM Options (Spot={spot}) ===')
for c in calls:
    if abs(c['strike'] - spot) <= 3:
        print(f"  Call {c['strike']}: IV={c.get('iv',0):.2%}, Delta={c.get('delta',0):.4f}, Vol={c.get('volume',0):,}, OI={c.get('open_interest',0):,}")
for p in puts:
    if abs(p['strike'] - spot) <= 3:
        print(f"  Put  {p['strike']}: IV={p.get('iv',0):.2%}, Delta={p.get('delta',0):.4f}, Vol={p.get('volume',0):,}, OI={p.get('open_interest',0):,}")

# Max Pain calculation
strikes = sorted(set(c.get('strike', 0) for c in contracts))
print('\n=== Max Pain Calculation ===')
pains = []
for s in strikes:
    pain = 0
    for c in calls:
        if c.get('strike', 0) < s:
            pain += (s - c['strike']) * (c.get('open_interest', 0) or 0)
    for p in puts:
        if p.get('strike', 0) > s:
            pain += (p['strike'] - s) * (p.get('open_interest', 0) or 0)
    pains.append((s, pain))
pains.sort(key=lambda x: x[1])
print(f"  Max Pain: {pains[0][0]} (pain={pains[0][1]:,})")
print(f"  Top 5 min pain strikes:")
for s, p in pains[:5]:
    print(f"    {s}: {p:,}")

# IV term structure (if multiple expiries)
print('\n=== QQQ IV by Strike ===')
for c in sorted(calls, key=lambda x: x['strike']):
    if c.get('iv'):
        print(f"  Call {c['strike']}: IV={c['iv']:.2%}, Delta={c.get('delta',0):.4f}")
for p in sorted(puts, key=lambda x: x['strike']):
    if p.get('iv'):
        print(f"  Put  {p['strike']}: IV={p['iv']:.2%}, Delta={p.get('delta',0):.4f}")
