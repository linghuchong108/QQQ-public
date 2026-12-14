#!/usr/bin/env python3
"""Strategy win rate analysis from all records"""
import json, glob, os, sys
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')
os.chdir(os.path.dirname(os.path.abspath(__file__)))

files = sorted(glob.glob('records/2026-*.json'))

# Recent daily summary
daily_summary = []
for f in files:
    date = os.path.basename(f).replace('.json','')
    if date in ['pending_positions','summary_2026-07-06']:
        continue
    with open(f, encoding='utf-8') as fh:
        data = json.load(fh)
    trades = data.get('trades',[])
    if not trades:
        continue
    total = data.get('total',len(trades))
    wins = data.get('wins',0)
    pnl = data.get('pnl',0)
    has_sig = any(t.get('entry_signal_type','') for t in trades)
    daily_summary.append((date, total, wins, pnl, has_sig))

print("===== 策略胜率统计 =====")
print()
print("-- 近期每日汇总 --")
for d, t, w, p, has_sig in daily_summary[-15:]:
    wr = w/t*100 if t else 0
    sig = "Y" if has_sig else "N"
    print(f"  {d}  交易{t:>3}单  胜{w}  胜率{wr:>5.1f}%  P&L={p:>+9,.0f}  信号={sig}")

print()
print("-- 全量交易列表(按日期) --")
for d, t, w, p, has_sig in daily_summary:
    wr = w/t*100 if t else 0
    print(f"  {d}  交易{t:>3}单  胜{w}  胜率{wr:>5.1f}%  P&L={p:>+9,.0f}")

# Direction win rate
print()
print("-- 方向胜率 --")
dir_stats = defaultdict(lambda: {'trades':0,'wins':0,'pnl':0.0,'contracts':0})
for f in files:
    date = os.path.basename(f).replace('.json','')
    if date in ['pending_positions','summary_2026-07-06']:
        continue
    with open(f, encoding='utf-8') as fh:
        data = json.load(fh)
    for t in data.get('trades',[]):
        d = t['dir']
        dir_stats[d]['trades'] += 1
        dir_stats[d]['wins'] += 1 if t.get('result')=='win' else 0
        dir_stats[d]['pnl'] += t.get('pnl_usd',0)
        dir_stats[d]['contracts'] += t.get('contracts',0)

for d, st in sorted(dir_stats.items()):
    wr = st['wins']/st['trades']*100 if st['trades'] else 0
    print(f"  {d:6}  共{st['trades']:>3}单  胜{st['wins']:>3}  胜率{wr:>5.1f}%  P&L={st['pnl']:>+9,.0f}  占合约{st['contracts']:>6,}张")

# Month to date
print()
print("-- 月累计 --")
monthly = defaultdict(lambda: {'trades':0,'wins':0,'pnl':0.0})
for f in files:
    date = os.path.basename(f).replace('.json','')
    if date in ['pending_positions','summary_2026-07-06']:
        continue
    with open(f, encoding='utf-8') as fh:
        data = json.load(fh)
    month = date[:7]
    monthly[month]['trades'] += data.get('total',0)
    monthly[month]['wins'] += data.get('wins',0)
    monthly[month]['pnl'] += data.get('pnl',0)

for m, st in sorted(monthly.items()):
    wr = st['wins']/st['trades']*100 if st['trades'] else 0
    print(f"  {m:10}  交易{st['trades']:>3}单  胜{st['wins']:>3}  胜率{wr:>5.1f}%  P&L={st['pnl']:>+9,.0f}")

# Exit reason distribution (from audit.log and broker_reconcile)
print()
print("-- 退出原因分布 (07月起, broker对账) --")
exit_reasons = defaultdict(lambda: {'count':0,'pnl':0.0,'contracts':0})
for f in files:
    date = os.path.basename(f).replace('.json','')
    if date in ['pending_positions','summary_2026-07-06'] or date[:7] < '2026-07':
        continue
    with open(f, encoding='utf-8') as fh:
        data = json.load(fh)
    for t in data.get('trades',[]):
        er = t.get('exit_reason','未知')
        exit_reasons[er]['count'] += 1
        exit_reasons[er]['pnl'] += t.get('pnl_usd',0)
        exit_reasons[er]['contracts'] += t.get('contracts',0)

for er, st in sorted(exit_reasons.items(), key=lambda x: -abs(x[1]['pnl'])):
    print(f"  {er:30}  {st['count']:>3}次  P&L={st['pnl']:>+9,.0f}  合约{st['contracts']:>6,}张")

# Strategy type distribution from all records
print()
print("-- 策略/信号类型分布 (全历史) --")
strategy_stats = defaultdict(lambda: {'trades':0,'wins':0,'pnl':0.0,'contracts':0})
for f in files:
    date = os.path.basename(f).replace('.json','')
    if date in ['pending_positions','summary_2026-07-06']:
        continue
    with open(f, encoding='utf-8') as fh:
        data = json.load(fh)
    for t in data.get('trades',[]):
        strat = t.get('entry_signal_type','') or 'UNKNOWN(brkr_reconcile)'
        strategy_stats[strat]['trades'] += 1
        strategy_stats[strat]['wins'] += 1 if t.get('result')=='win' else 0
        strategy_stats[strat]['pnl'] += t.get('pnl_usd',0)
        strategy_stats[strat]['contracts'] += t.get('contracts',0)

for strat, st in sorted(strategy_stats.items(), key=lambda x: -abs(x[1]['pnl'])):
    wr = st['wins']/st['trades']*100 if st['trades'] else 0
    print(f"  {strat:30}  交易{st['trades']:>3}单  胜{st['wins']:>3}  胜率{wr:>6.1f}%  P&L={st['pnl']:>+9,.0f}  合约{st['contracts']:>6,}张")

# Analyze: multi-leg stats
print()
print("-- 分批入场统计 (07月起, 按标的合并) --")
from collections import Counter
for f in files:
    date = os.path.basename(f).replace('.json','')
    if date in ['pending_positions','summary_2026-07-06'] or date[:7] < '2026-07':
        continue
    with open(f, encoding='utf-8') as fh:
        data = json.load(fh)
    print(f"\n  {date}:")
    # Count legs per symbol
    leg_counts = []
    for t in data.get('trades',[]):
        import re
        m = re.search(r'(\d+)买/(\d+)卖', t.get('reason',''))
        if m:
            buys = int(m.group(1))
            sells = int(m.group(2))
            leg_counts.append((t['opt_symbol'], buys+sells, buys, sells))
    for sym, legs, buys, sells in leg_counts:
        print(f"    {sym:25}  {buys}买{sells}卖 = {legs}腿  合约{t.get('contracts','?'):>4}张  P&L={t.get('pnl_usd',0):>+8,.0f}")

print()
print("===== 分析完毕 =====")
