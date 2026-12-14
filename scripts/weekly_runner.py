#!/usr/bin/env python3
import sys, json
sys.path.insert(0, 'D:\\qqq-trading-system-main')
from weekly_summary import load_week_trades, calculate_weekly_summary, format_weekly_message

friday = '2026-07-17'
week_data = load_week_trades(friday)
print(f'Loaded {len(week_data)} days')

for d in sorted(week_data.keys()):
    trades = week_data[d]
    pnl = sum(t.get('pnl_usd', 0) for t in trades)
    wins = sum(1 for t in trades if t.get('result') == 'win')
    print(f'  {d}: {len(trades)} trades, {wins} wins, PnL=${pnl}')

summary = calculate_weekly_summary(week_data, friday)
print('\n' + '='*60)
print(json.dumps({k: v for k, v in summary.items() if k not in ('daily_stats', 'call_stats', 'put_stats', 'best_day', 'worst_day', 'best_single_symbol', 'worst_single_symbol')}, indent=2, default=str))

msg = format_weekly_message(summary)
print('\n' + msg)
