#!/usr/bin/env python3
"""Fetch only the missing stock options data for today."""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from data_fetcher import DataFetcher
from datetime import datetime
from zoneinfo import ZoneInfo

TZ_ET = ZoneInfo("America/New_York")
today = datetime.now(TZ_ET).strftime('%Y%m%d')
cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')

missing = []
for sym in ['AVGO.US', 'TSLA.US', 'GOOG.US']:
    fname = f"{sym.replace('.US','')}_{today}.json"
    if not os.path.exists(os.path.join(cache_dir, fname)):
        missing.append(sym)

if not missing:
    print("All stocks already cached for today!")
    sys.exit(0)

print(f"Fetching {len(missing)} missing stocks: {missing}")
fetcher = DataFetcher()
if not fetcher.connect():
    print("FAIL: Cannot connect")
    sys.exit(1)

for sym in missing:
    print(f"\n--- {sym} ---")
    try:
        chain = fetcher.fetch_single(sym, max_expiry_days=5)
        if chain:
            print(f"OK {len(chain.contracts)} contracts, spot=${chain.spot_price:.2f}")
        else:
            print("FAIL: No data returned")
    except Exception as e:
        print(f"FAIL: {e}")
