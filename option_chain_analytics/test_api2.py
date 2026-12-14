#!/usr/bin/env python3
import os, sys, time
os.environ["PYTHONIOENCODING"] = "utf-8"

env_path = "D:/.env"
if os.path.exists(env_path):
    with open(env_path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and '=' in line and not line.startswith('#'):
                k, v = line.split('=', 1)
                v = v.strip('"').strip("'")
                if 'LONGPORT' in k:
                    os.environ[k] = v

from longbridge.openapi import QuoteContext, Config
from datetime import date

print("Connecting...")
config = Config.from_apikey_env()
ctx = QuoteContext(config)
print("Connected!")

SYMBOLS = ["NVDA.US", "AAPL.US", "MSFT.US", "AMZN.US", "MU.US",
           "AMD.US", "GOOGL.US", "TSLA.US", "GOOG.US", "AVGO.US"]

today = date.today()
max_expiry_days = 14

for sym in SYMBOLS:
    print(f"\n--- {sym} ---")
    try:
        quotes = ctx.quote([sym])
        spot = float(quotes[0].last_done) if quotes else 0
        print(f"  Spot: ${spot}")
    except Exception as e:
        print(f"  Quote failed: {e}")
        continue

    try:
        expiry_dates = ctx.option_chain_expiry_date_list(sym)
        target_expiries = []
        for exp in expiry_dates:
            if isinstance(exp, str):
                from datetime import datetime as dt
                exp_date = dt.strptime(exp, '%Y-%m-%d').date()
            else:
                exp_date = exp
            days = (exp_date - today).days
            if 0 <= days <= max_expiry_days:
                target_expiries.append(exp_date)
        print(f"  Expiries in range: {target_expiries}")
    except Exception as e:
        print(f"  Expiry list failed: {e}")
        continue

    if target_expiries:
        try:
            chain = ctx.option_chain_info_by_date(sym, target_expiries[0])
            call_count = sum(1 for sp in chain if getattr(sp, 'call_symbol', None))
            put_count = sum(1 for sp in chain if getattr(sp, 'put_symbol', None))
            print(f"  Chain: {call_count} calls, {put_count} puts")

            # Test fetching first batch of option quotes
            test_syms = []
            for sp in chain[:3]:
                csym = getattr(sp, 'call_symbol', None)
                if csym:
                    test_syms.append(csym)
            if test_syms:
                print(f"  Testing option_quote for {test_syms}...")
                oq = ctx.option_quote(test_syms)
                print(f"  Got {len(oq)} option quotes")
                if oq:
                    q = oq[0]
                    print(f"  First: {q.symbol} bid={q.bid[0].price if q.bid else 'N/A'} ask={q.ask[0].price if q.ask else 'N/A'}")
        except Exception as e:
            print(f"  Chain fetch failed: {type(e).__name__}: {e}")

    time.sleep(0.5)

print("\nDONE - All symbols tested")
