#!/usr/bin/env python3
import sys, io
from datetime import date
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from longbridge.openapi import QuoteContext, Config, Language
import os

env = {}
with open("D:/.env", "r", encoding="utf-8", errors="replace") as f:
    for line in f:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()

config = Config.from_apikey(
    env["LONGPORT_APP_KEY"],
    env["LONGPORT_APP_SECRET"],
    env["LONGPORT_ACCESS_TOKEN"],
    language=Language.ZH_CN,
)
ctx = QuoteContext(config)

chain = ctx.option_chain_info_by_date("QQQ.US", date(2026, 7, 20))
print(f"type: {type(chain)}, len: {len(chain)}")
if chain:
    s = chain[0]
    print(f"Strike: {getattr(s, 'strike_price', '?')}")
    print(f"Call: {getattr(s, 'call_symbol', '?')}")
    print(f"Put: {getattr(s, 'put_symbol', '?')}")
    print(f"dir: {[x for x in dir(s) if not x.startswith('_')]}")

    for i, s in enumerate(chain[:5]):
        strike = getattr(s, "strike_price", "?")
        call_sym = getattr(s, "call_symbol", "?")
        put_sym = getattr(s, "put_symbol", "?")
        print(f"  [{i}] strike={strike} call={call_sym} put={put_sym}")

    for i in range(80, 85):
        s = chain[i]
        strike = getattr(s, "strike_price", "?")
        call_sym = getattr(s, "call_symbol", "?")
        put_sym = getattr(s, "put_symbol", "?")
        print(f"  [{i}] strike={strike} call={call_sym} put={put_sym}")

ctx.close()
