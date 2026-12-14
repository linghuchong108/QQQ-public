#!/usr/bin/env python3
import json, os, glob

cache_dir = 'cache'
files = sorted(glob.glob(os.path.join(cache_dir, '*_20260608.json')))

for f in files:
    with open(f, 'r', encoding='utf-8') as fh:
        data = json.load(fh)
    sym = data.get('symbol', '').replace('.US', '')
    spot = data.get('spot_price', 0)
    contracts = data.get('contracts', [])
    calls = [c for c in contracts if c.get('cp') == 'call']
    puts = [c for c in contracts if c.get('cp') == 'put']
    
    calls_by_oi = sorted(calls, key=lambda c: c.get('open_interest', 0), reverse=True)
    puts_by_oi = sorted(puts, key=lambda c: c.get('open_interest', 0), reverse=True)
    calls_by_vol = sorted(calls, key=lambda c: c.get('volume', 0), reverse=True)
    puts_by_vol = sorted(puts, key=lambda c: c.get('volume', 0), reverse=True)
    
    otm_puts = [c for c in puts if c.get('strike', 0) < spot and c.get('volume', 0) > 0]
    otm_calls = [c for c in calls if c.get('strike', 0) > spot and c.get('volume', 0) > 0]
    put_avg = sum((c.get('bid',0)+c.get('ask',0))/2 if c.get('bid',0)>0 else c.get('last',0) for c in otm_puts)/len(otm_puts) if otm_puts else 0
    call_avg = sum((c.get('bid',0)+c.get('ask',0))/2 if c.get('bid',0)>0 else c.get('last',0) for c in otm_calls)/len(otm_calls) if otm_calls else 0
    skew = ((put_avg - call_avg) / call_avg * 100) if call_avg > 0 else 0
    
    atm_calls = [c for c in calls if abs(c.get('strike', 0) - spot) < spot * 0.03]
    atm_puts = [c for c in puts if abs(c.get('strike', 0) - spot) < spot * 0.03]
    atm_iv = 0
    if atm_calls:
        atm_iv = sum(c.get('iv', 0) for c in atm_calls) / len(atm_calls)
    
    total_call_oi = sum(c.get('open_interest', 0) for c in calls)
    total_put_oi = sum(c.get('open_interest', 0) for c in puts)
    
    print(f'\n=== {sym} | spot={spot:.2f} | Skew={skew:+.1f}% | ATM_IV={atm_iv*100:.1f}% ===')
    print(f'  Call OI={total_call_oi:,} | Put OI={total_put_oi:,} | OI_PCR={total_put_oi/total_call_oi if total_call_oi>0 else 0:.3f}')
    if calls_by_oi:
        c = calls_by_oi[0]
        print(f'  Top Call OI: {c.get("strike",0):.0f} ({c.get("open_interest",0):,} OI, {c.get("volume",0):,} vol)')
    if puts_by_oi:
        p = puts_by_oi[0]
        print(f'  Top Put OI: {p.get("strike",0):.0f} ({p.get("open_interest",0):,} OI, {p.get("volume",0):,} vol)')
    if calls_by_vol:
        c = calls_by_vol[0]
        print(f'  Top Call Vol: {c.get("strike",0):.0f} ({c.get("volume",0):,} vol, {c.get("open_interest",0):,} OI)')
    if puts_by_vol:
        p = puts_by_vol[0]
        print(f'  Top Put Vol: {p.get("strike",0):.0f} ({p.get("volume",0):,} vol, {p.get("open_interest",0):,} OI)')
