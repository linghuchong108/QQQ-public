#!/usr/bin/env python3
import os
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

config = Config.from_apikey_env()
ctx = QuoteContext(config)

# Try regular stock quote to see if bid/ask is there
quotes = ctx.quote(["NVDA.US"])
q = quotes[0]
print(f"=== Stock Quote: {q.symbol} ===")
for attr in dir(q):
    if not attr.startswith('_'):
        try:
            val = getattr(q, attr)
            print(f"  {attr} = {val}")
        except:
            pass

# Try option quote
expiry_dates = ctx.option_chain_expiry_date_list("NVDA.US")
from datetime import date, datetime as dt
today = date.today()
for exp in expiry_dates:
    exp_date = exp if isinstance(exp, date) else dt.strptime(exp, '%Y-%m-%d').date()
    days = (exp_date - today).days
    if 0 <= days <= 14:
        chain = ctx.option_chain_info_by_date("NVDA.US", exp_date)
        test_syms = []
        for sp in chain[:1]:
            csym = getattr(sp, 'call_symbol', None)
            if csym:
                test_syms.append(csym)
        if test_syms:
            oq = ctx.option_quote(test_syms)
            if oq:
                q = oq[0]
                print(f"\n=== Option Quote: {q.symbol} ===")
                for attr in dir(q):
                    if not attr.startswith('_'):
                        try:
                            val = getattr(q, attr)
                            print(f"  {attr} = {val}")
                        except:
                            pass
        break
