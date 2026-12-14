import os, sys
from datetime import date

env_path = "D:/.env"
with open(env_path, encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if line and '=' in line and not line.startswith('#'):
            k, v = line.split('=', 1)
            v = v.strip('"').strip("'")
            if 'LONGPORT' in k:
                os.environ[k] = v

from longbridge.openapi import QuoteContext, Config
config = Config.from_apikey_env()
ctx = QuoteContext(config)

# 1. Check chain_info attributes
expiry_dates = ctx.option_chain_expiry_date_list("NVDA.US")
today = date.today()
future = [d for d in expiry_dates if isinstance(d, date) and d >= today]
target = future[0]
chain = ctx.option_chain_info_by_date("NVDA.US", target)

if chain:
    entry = chain[0]
    print("=== Chain Info attributes ===", flush=True)
    attrs = [a for a in dir(entry) if not a.startswith('_')]
    for a in attrs:
        val = getattr(entry, a, 'N/A')
        print(f"  {a} = {val}", flush=True)

    # 2. Check quote attributes
    csym = getattr(entry, 'call_symbol', None)
    if csym:
        oq = ctx.option_quote([csym])
        if oq:
            q = oq[0]
            print("\n=== OptionQuote attributes ===", flush=True)
            attrs = [a for a in dir(q) if not a.startswith('_')]
            for a in attrs:
                val = getattr(q, a, 'N/A')
                if isinstance(val, str) and len(val) > 50:
                    val = val[:50] + '...'
                print(f"  {a} = {val}", flush=True)

            ext = getattr(q, 'option_extend', None)
            if ext:
                print("\n=== option_extend attributes ===", flush=True)
                attrs = [a for a in dir(ext) if not a.startswith('_')]
                for a in attrs:
                    val = getattr(ext, a, 'N/A')
                    print(f"  {a} = {val}", flush=True)

print("\nDONE", flush=True)
