import json
from collections import defaultdict
import bisect

with open(r'D:\qqq-trading-system-main\option_chain_analytics\cache\QQQ_20260617.json') as f:
    data = json.load(f)

contracts = data['contracts']
spot = data['spot_price']
print(f"Spot: {spot}")
print(f"Total contracts: {len(contracts)}")

calls = [c for c in contracts if c.get('cp') == 'call']
puts = [c for c in contracts if c.get('cp') == 'put']
print(f"Calls: {len(calls)}, Puts: {len(puts)}")

strikes = sorted(set(c.get('strike', 0) for c in contracts if c.get('strike')))
print(f"Strike range: {strikes[0]} - {strikes[-1]}")

# Top Call/Put walls by OI
call_oi_by_strike = defaultdict(int)
put_oi_by_strike = defaultdict(int)
for c in calls:
    call_oi_by_strike[c.get('strike', 0)] += (c.get('open_interest', 0) or 0)
for c in puts:
    put_oi_by_strike[c.get('strike', 0)] += (c.get('open_interest', 0) or 0)
top_calls = sorted(call_oi_by_strike.items(), key=lambda x: x[1], reverse=True)[:10]
top_puts = sorted(put_oi_by_strike.items(), key=lambda x: x[1], reverse=True)[:10]
print(f"\nTop Call walls (OI):")
for s, oi in top_calls:
    print(f"  {s}: {oi:,}")
print(f"\nTop Put walls (OI):")
for s, oi in top_puts:
    print(f"  {s}: {oi:,}")

# PCR
total_call_vol = sum(c.get('volume', 0) or 0 for c in calls)
total_put_vol = sum(c.get('volume', 0) or 0 for c in puts)
total_call_oi = sum(c.get('open_interest', 0) or 0 for c in calls)
total_put_oi = sum(c.get('open_interest', 0) or 0 for c in puts)
print(f"\nCall vol: {total_call_vol:,}, Put vol: {total_put_vol:,}")
print(f"PCR vol: {total_put_vol/total_call_vol if total_call_vol else 0:.4f}")
print(f"Call OI: {total_call_oi:,}, Put OI: {total_put_oi:,}")
print(f"PCR OI: {total_put_oi/total_call_oi if total_call_oi else 0:.4f}")

# ATM IV
atm_idx = bisect.bisect_left(strikes, spot)
near_strikes = []
if atm_idx > 0:
    near_strikes.append(strikes[atm_idx-1])
if atm_idx < len(strikes):
    near_strikes.append(strikes[atm_idx])
print(f"\nNear ATM strikes: {near_strikes}")
for s in near_strikes:
    atm_calls = [c for c in calls if c.get('strike') == s]
    atm_puts = [c for c in puts if c.get('strike') == s]
    if atm_calls:
        c = atm_calls[0]
        print(f"ATM Call {s}: IV={c.get('iv', 'N/A')}, OI={c.get('open_interest', 0):,}, bid={c.get('bid', 0)}, ask={c.get('ask', 0)}")
    if atm_puts:
        p = atm_puts[0]
        print(f"ATM Put {s}: IV={p.get('iv', 'N/A')}, OI={p.get('open_interest', 0):,}, bid={p.get('bid', 0)}, ask={p.get('ask', 0)}")

# Max Pain (optimized)
print("\n--- Max Pain ---")
# Only compute for strikes near spot
max_pain_strikes = [s for s in strikes if abs(s - spot) < 50]
if max_pain_strikes:
    strike_pain = {}
    for mp in max_pain_strikes:
        pain = 0
        for c in contracts:
            s = c.get('strike', 0)
            oi = c.get('open_interest', 0) or 0
            if c.get('cp') == 'call' and mp > s:
                pain += (mp - s) * oi
            elif c.get('cp') == 'put' and mp < s:
                pain += (s - mp) * oi
        strike_pain[mp] = pain
    max_pain = min(strike_pain, key=strike_pain.get)
    print(f"Max Pain: {max_pain}")

# Top Call/Put walls by volume
call_vol_by_strike = defaultdict(int)
put_vol_by_strike = defaultdict(int)
for c in calls:
    call_vol_by_strike[c.get('strike', 0)] += (c.get('volume', 0) or 0)
for c in puts:
    put_vol_by_strike[c.get('strike', 0)] += (c.get('volume', 0) or 0)
top_call_vol = sorted(call_vol_by_strike.items(), key=lambda x: x[1], reverse=True)[:5]
top_put_vol = sorted(put_vol_by_strike.items(), key=lambda x: x[1], reverse=True)[:5]
print(f"\nTop Call volume:")
for s, v in top_call_vol:
    print(f"  {s}: {v:,}")
print(f"Top Put volume:")
for s, v in top_put_vol:
    print(f"  {s}: {v:,}")
