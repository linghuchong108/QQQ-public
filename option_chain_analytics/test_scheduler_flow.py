#!/usr/bin/env python3
import os, sys, time, traceback
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data_fetcher import DataFetcher

print("Step 1: Creating DataFetcher...")
fetcher = DataFetcher()

print("Step 2: Connecting...")
result = fetcher.connect()
print(f"  connect() returned: {result}")

if result:
    print("Step 3: Testing fetch_single for NVDA.US...")
    try:
        chain = fetcher.fetch_single("NVDA.US", max_expiry_days=14)
        if chain:
            print(f"  Got {len(chain.contracts)} contracts")
            if chain.contracts:
                c = chain.contracts[0]
                print(f"  First: {c.symbol} strike={c.strike} cp={c.cp} last={c.last} iv={c.iv} oi={c.open_interest}")
        else:
            print("  No chain returned")
    except Exception as e:
        print(f"  Error: {e}")
        traceback.print_exc()

    print("Step 4: Testing fetch_all...")
    try:
        chains, qqq_chain = fetcher.fetch_all(max_expiry_days=14)
        print(f"  Got {len(chains)} stocks: {list(chains.keys())}")
        if qqq_chain:
            print(f"  QQQ: {len(qqq_chain.contracts)} contracts, spot=${qqq_chain.spot_price:.2f}")
        else:
            print("  QQQ: not available")
    except Exception as e:
        print(f"  Error: {e}")
        traceback.print_exc()

print("DONE")
