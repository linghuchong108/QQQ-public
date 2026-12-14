# -*- coding: utf-8 -*-
"""PA策略回测分析 - 基于历史真实交易记录"""
import json, sys, os
from datetime import datetime, timedelta
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')

# 加载交易记录
with open(os.path.join(os.path.dirname(__file__), 'data', 'records.json'), 'r', encoding='utf-8') as f:
    records = json.load(f)

trades = records.get('trades', [])
daily_data = records.get('daily', [])

# 过滤内部信号交易（排除broker_reconcile和startup_reconcile）
internal_trades = [t for t in trades if t.get('_source') == 'internal']
all_trades = [t for t in trades if t.get('pnl_pct', 0) != 0 or t.get('result', '') != '']

print(f"=== 回测概况 ===")
print(f"总交易记录数: {len(trades)}")
print(f"内部信号交易: {len(internal_trades)}")
print(f"有效交易(排除未平仓): {len(all_trades)}")

# 按日统计
daily_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'losses': 0, 'pnl': 0, 'internal_trades': 0, 'internal_pnl': 0})

for t in all_trades:
    date = t.get('date', '')
    pnl = t.get('pnl_usd', 0)
    result = t.get('result', '')
    source = t.get('_source', '')
    
    daily_stats[date]['trades'] += 1
    daily_stats[date]['pnl'] += pnl
    if result == 'win':
        daily_stats[date]['wins'] += 1
    elif result == 'lose':
        daily_stats[date]['losses'] += 1
    
    if source == 'internal':
        daily_stats[date]['internal_trades'] += 1
        daily_stats[date]['internal_pnl'] += pnl

# 计算累计P&L
cumulative_pnl = 0
max_pnl = float('-inf')
max_drawdown = 0
peak_pnl = 0
daily_pnl_series = []

print(f"\n=== 逐日表现 ===")
for day in daily_data:
    date = day['date']
    d = daily_stats.get(date, {})
    pnl = day.get('pnl', 0)
    cumulative_pnl += pnl
    peak_pnl = max(peak_pnl, cumulative_pnl)
    drawdown = peak_pnl - cumulative_pnl
    max_drawdown = max(max_drawdown, drawdown)
    
    daily_pnl_series.append({
        'date': date,
        'pnl': pnl,
        'cumulative': cumulative_pnl,
        'trades': day.get('total', 0),
        'wins': day.get('wins', 0),
        'losses': day.get('losses', 0),
        'win_rate': day.get('win_rate', 0),
        'drawdown': drawdown,
    })

# 内部信号分析
internal_wins = [t for t in internal_trades if t.get('result') == 'win']
internal_losses = [t for t in internal_trades if t.get('result') == 'lose']
internal_pnl = sum(t.get('pnl_usd', 0) for t in internal_trades)
internal_win_pnl = sum(t.get('pnl_usd', 0) for t in internal_wins)
internal_loss_pnl = sum(t.get('pnl_usd', 0) for t in internal_losses)

# Broker对账交易分析
broker_trades = [t for t in all_trades if t.get('_source') in ('broker_reconcile', 'startup_reconcile')]
broker_wins = [t for t in broker_trades if t.get('result') == 'win']
broker_losses = [t for t in broker_trades if t.get('result') == 'lose']
broker_pnl = sum(t.get('pnl_usd', 0) for t in broker_trades)

# 方向分析
call_trades = [t for t in all_trades if t.get('dir') == 'call']
put_trades = [t for t in all_trades if t.get('dir') == 'put']
call_wins = [t for t in call_trades if t.get('result') == 'win']
put_wins = [t for t in put_trades if t.get('result') == 'win']
call_pnl = sum(t.get('pnl_usd', 0) for t in call_trades)
put_pnl = sum(t.get('pnl_usd', 0) for t in put_trades)

# 盈亏分析
all_pnl_pct = [t.get('pnl_pct', 0) for t in all_trades if t.get('pnl_pct', 0) != 0]
win_pnl_pct = [t.get('pnl_pct', 0) for t in all_trades if t.get('result') == 'win' and t.get('pnl_pct', 0) != 0]
loss_pnl_pct = [t.get('pnl_pct', 0) for t in all_trades if t.get('result') == 'lose' and t.get('pnl_pct', 0) != 0]

# 最大单笔
best_trade = max(all_trades, key=lambda t: t.get('pnl_usd', 0))
worst_trade = min(all_trades, key=lambda t: t.get('pnl_usd', 0))

# 连续亏损分析
max_consecutive_loss = 0
current_loss_streak = 0
for t in all_trades:
    if t.get('result') == 'lose':
        current_loss_streak += 1
        max_consecutive_loss = max(max_consecutive_loss, current_loss_streak)
    else:
        current_loss_streak = 0

# 最大回撤日
worst_day = min(daily_pnl_series, key=lambda x: x['pnl'])
best_day = max(daily_pnl_series, key=lambda x: x['pnl'])

# 盈亏比
avg_win = sum(win_pnl_pct) / len(win_pnl_pct) if win_pnl_pct else 0
avg_loss = abs(sum(loss_pnl_pct) / len(loss_pnl_pct)) if loss_pnl_pct else 0
profit_factor = abs(internal_win_pnl / internal_loss_pnl) if internal_loss_pnl != 0 else float('inf')

# 期望值
win_rate = len(internal_wins) / len(internal_trades) * 100 if internal_trades else 0
expectancy = (win_rate/100 * avg_win) - ((100-win_rate)/100 * avg_loss)

# 输出
print(f"\n{'='*60}")
print(f"  PA策略回测报告 (2026-05-11 ~ 2026-06-09)")
print(f"{'='*60}")

print(f"\n📊 核心指标")
print(f"  总交易天数: {len(daily_data)}")
print(f"  总交易笔数: {len(all_trades)}")
print(f"  内部信号笔数: {len(internal_trades)}")
print(f"  Broker对账笔数: {len(broker_trades)}")
print(f"  累计P&L: ${cumulative_pnl:,.0f}")
print(f"  最大回撤: ${max_drawdown:,.0f}")
print(f"  回撤/净值比: {max_drawdown/cumulative_pnl*100:.1f}%" if cumulative_pnl > 0 else "  回撤/净值比: N/A")

print(f"\n📈 胜率分析")
print(f"  总体胜率: {len([t for t in all_trades if t.get('result')=='win'])/len(all_trades)*100:.1f}%")
print(f"  内部信号胜率: {win_rate:.1f}%")
print(f"  Call胜率: {len(call_wins)/len(call_trades)*100:.1f}% ({len(call_wins)}/{len(call_trades)})")
print(f"  Put胜率: {len(put_wins)/len(put_trades)*100:.1f}% ({len(put_wins)}/{len(put_trades)})")

print(f"\n💰 盈亏比")
print(f"  平均盈利: +{avg_win:.1f}%")
print(f"  平均亏损: -{avg_loss:.1f}%")
print(f"  盈亏比: {avg_win/avg_loss:.2f}" if avg_loss > 0 else "  盈亏比: N/A")
print(f"  利润因子: {profit_factor:.2f}")
print(f"  期望值: {expectancy:.2f}%/笔")

print(f"\n🎯 方向分析")
print(f"  Call总P&L: ${call_pnl:,.0f} ({len(call_trades)}笔)")
print(f"  Put总P&L: ${put_pnl:,.0f} ({len(put_trades)}笔)")
print(f"  Call占比: {len(call_trades)/len(all_trades)*100:.0f}%")
print(f"  Put占比: {len(put_trades)/len(all_trades)*100:.0f}%")

print(f"\n📉 风险指标")
print(f"  最大连续亏损: {max_consecutive_loss}笔")
print(f"  最佳单笔: ${best_trade.get('pnl_usd',0):,.0f} ({best_trade.get('date','')} {best_trade.get('dir','')} {best_trade.get('pnl_pct',0):.1f}%)")
print(f"  最差单笔: ${worst_trade.get('pnl_usd',0):,.0f} ({worst_trade.get('date','')} {worst_trade.get('dir','')} {worst_trade.get('pnl_pct',0):.1f}%)")
print(f"  最佳日: {best_day['date']} ${best_day['pnl']:,.0f}")
print(f"  最差日: {worst_day['date']} ${worst_day['pnl']:,.0f}")

print(f"\n📋 逐日P&L")
for d in daily_pnl_series:
    emoji = "🟢" if d['pnl'] > 0 else "🔴" if d['pnl'] < 0 else "⚪"
    print(f"  {emoji} {d['date']}: ${d['pnl']:>+10,.0f} | {d['trades']:>2}笔 胜率{d['win_rate']:>5.1f}% | 累计${d['cumulative']:>12,.0f} | DD${d['drawdown']:>10,.0f}")

# 写入JSON供报告使用
summary = {
    'period': '2026-05-11 ~ 2026-06-09',
    'total_days': len(daily_data),
    'total_trades': len(all_trades),
    'internal_trades': len(internal_trades),
    'cumulative_pnl': cumulative_pnl,
    'max_drawdown': max_drawdown,
    'win_rate': win_rate,
    'avg_win_pct': avg_win,
    'avg_loss_pct': avg_loss,
    'profit_factor': profit_factor,
    'expectancy': expectancy,
    'call_pnl': call_pnl,
    'put_pnl': put_pnl,
    'max_consecutive_loss': max_consecutive_loss,
    'best_trade': {'date': best_trade.get('date',''), 'pnl': best_trade.get('pnl_usd',0), 'pct': best_trade.get('pnl_pct',0)},
    'worst_trade': {'date': worst_trade.get('date',''), 'pnl': worst_trade.get('pnl_usd',0), 'pct': worst_trade.get('pnl_pct',0)},
    'best_day': {'date': best_day['date'], 'pnl': best_day['pnl']},
    'worst_day': {'date': worst_day['date'], 'pnl': worst_day['pnl']},
    'daily': daily_pnl_series,
}

with open(os.path.join(os.path.dirname(__file__), 'backtest_summary.json'), 'w', encoding='utf-8') as f:
    json.dump(summary, f, indent=2, ensure_ascii=False)
print(f"\n[OK] 回测摘要已保存: backtest_summary.json")
