#!/usr/bin/env python3
"""Full daily replay report for July 16, 2026"""
import json, os

# Read all records for weekly context
records_dir = 'D:/qqq-trading-system-main/records'
weekly_data = {}
for d in ['2026-07-13','2026-07-14','2026-07-15','2026-07-16']:
    fp = os.path.join(records_dir, f'{d}.json')
    if os.path.exists(fp):
        with open(fp, 'r', encoding='utf-8') as f:
            weekly_data[d] = json.load(f)

# Detail Thursday (July 16)
thu = weekly_data['2026-07-16']
trades = thu['trades']

print("=== Detailed July 16 Trades ===")
for t in trades:
    print(f"{t['dir']:4s} {t['opt_symbol']:25s} entry=${t['entry_opt_price']:.2f} exit=${t['exit_price']:.2f} "
          f"qty={t['contracts']:3d} PnL=${t['pnl_usd']:>+6.0f} ({t['pnl_pct']:+.2f}%) {t['result']}")

print(f"\nTotal: {thu['total']} trades, {thu['wins']} wins, PnL=${thu['pnl']}")

# Direction breakdown
calls = [t for t in trades if t['dir']=='call']
puts = [t for t in trades if t['dir']=='put']
call_pnl = sum(t['pnl_usd'] for t in calls)
put_pnl = sum(t['pnl_usd'] for t in puts)
call_wins = sum(1 for t in calls if t['result']=='win')
put_wins = sum(1 for t in puts if t['result']=='win')
print(f"\nCALL: {len(calls)} trades, {call_wins} wins, PnL=${call_pnl}")
print(f"PUT:  {len(puts)} trades, {put_wins} wins, PnL=${put_pnl}")

# WIN/LOSE analysis
print("\n=== Winning CALLs ===")
for t in [t for t in calls if t['result']=='win']:
    print(f"  {t['opt_symbol']}: bought ${t['entry_opt_price']:.2f} -> sold ${t['exit_price']:.2f} (+${t['pnl_usd']})")

print("\n=== Losing CALLs ===")
for t in [t for t in calls if t['result']=='lose']:
    print(f"  {t['opt_symbol']}: bought ${t['entry_opt_price']:.2f} -> sold ${t['exit_price']:.2f} (-${-t['pnl_usd']})")

print("\n=== PUTs (ALL LOST) ===")
for t in puts:
    print(f"  {t['opt_symbol']}: bought ${t['entry_opt_price']:.2f} -> sold ${t['exit_price']:.2f} (-${-t['pnl_usd']})")
