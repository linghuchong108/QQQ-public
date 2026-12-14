#!/usr/bin/env python3
import sys, io, json
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

with open("D:\\qqq-trading-system-main\\records\\2026-07-20.json", encoding="utf-8", errors="replace") as f:
    data = json.load(f)

trades = data.get("trades", [])
print(f"Trades today: {len(trades)}, PnL: ${data.get('pnl',0):.0f}")
print()
for t in trades[-5:]:
    et = t.get("entry_time", "?")
    sym = t.get("opt_symbol", "?")
    direc = t.get("direction", "?")
    ct = t.get("contracts", 0)
    pnl = t.get("pnl_usd", 0)
    reason = t.get("exit_reason", "")[:40]
    print(f"  {et} | {sym:>25} | {direc:>4} | {ct:>4}张 | PnL=${pnl:>+7.0f} | {reason}")

# Also read config
with open("D:\\qqq-trading-system-main\\settings.json", encoding="utf-8") as f:
    cfg = json.load(f)
ps = cfg.get("alpha_v7", {}).get("position_sizing", {})
mode = ps.get("mode", "NOT_SET")
print(f"\nposition_sizing.mode = {mode}")
print(f"position_sizing = {json.dumps(ps, indent=2)}")
