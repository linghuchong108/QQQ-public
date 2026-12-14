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

# Get one option quote to inspect attributes
expiry_dates = ctx.option_chain_expiry_date_list("NVDA.US")
from datetime import date, datetime as dt
today = date.today()
for exp in expiry_dates:
    exp_date = exp if isinstance(exp, date) else dt.strptime(exp, '%Y-%m-%d').date()
    days = (exp_date - today).days
    if 0 <= days <= 14:
        chain = ctx.option_chain_info_by_date("NVDA.US", exp_date)
        test_syms = []
        for sp in chain[:2]:
            csym = getattr(sp, 'call_symbol', None)
            if csym:
                test_syms.append(csym)
        if test_syms:
            oq = ctx.option_quote(test_syms)
            if oq:
                q = oq[0]
                print(f"Symbol: {q.symbol}")
                print(f"All attributes: {[a for a in dir(q) if not a.startswith('_')]}")
                print(f"Type: {type(q)}")
                # Try common attributes
                for attr in ['bid', 'ask', 'last_done', 'last', 'volume', 'open_interest',
                             'option_extend', 'implied_volatility', 'delta', 'strike_price',
                             'prev_close', 'open', 'high', 'low', 'turnover', 'contract_size',
                             'open_interest', 'expiry_date', 'strike_price']:
                    try:
                        val = getattr(q, attr, 'NOT_FOUND')
                        if val != 'NOT_FOUND':
                            print(f"  {attr} = {val} (type={type(val).__name__})")
                    except Exception as e:
                        print(f"  {attr} = ERROR: {e}")
                break
