#!/usr/bin/env python3
import sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from longbridge.openapi import QuoteContext, Config, Language, AdjustType, Period, TradeSessions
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

# Test candlesticks
kl = ctx.candlesticks("QQQ.US", Period.Min_1, count=5, adjust_type=AdjustType.NoAdjust)
print(f"Got {len(kl)} klines")
for k in kl[:3]:
    ts = getattr(k, "timestamp", "?")
    o = getattr(k, "open", 0)
    h = getattr(k, "high", 0)
    l = getattr(k, "low", 0)
    c = getattr(k, "close", 0)
    v = getattr(k, "volume", 0)
    print(f"  {ts} O:{o} H:{h} L:{l} C:{c} V:{v}")

# Test quote  
q = ctx.quote(["QQQ.US"])
for item in q:
    sym = getattr(item, "symbol", "?")
    ld = getattr(item, "last_done", 0)
    pc = getattr(item, "prev_close", 0)
    vol = getattr(item, "volume", 0)
    ask = getattr(item, "ask_price", 0)
    bid = getattr(item, "bid_price", 0)
    print(f"\n{sym}: last={ld} prev_close={pc} vol={vol} ask={ask} bid={bid}")

ctx.close()
