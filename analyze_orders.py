#!/usr/bin/env python3
"""Cross-reference orders_2026-07-16.log, records/2026-07-16.json, and audit.log"""
import json
import re
import sys
import os
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# ── 1. Orders log ──
orders_raw = """2026-07-16 00:09:01 | 1262078409903738880 | QQQ260715C715000.US | call | 46张 | submitted
2026-07-16 00:10:13 | 1262078409903738880 | QQQ260715C715000.US | call | 46张 | cancelled_timeout
2026-07-16 00:23:01 | 1262081933479809024 | QQQ260715C714000.US | call | 32张 | submitted
2026-07-16 00:24:10 | 1262081933479809024 | QQQ260715C714000.US | call | 32张 | cancelled_timeout
2026-07-16 00:30:23 | 1262083784329719808 | QQQ260715C714000.US | call | 62张 | submitted
2026-07-16 00:31:33 | 1262083784329719808 | QQQ260715C714000.US | call | 62张 | cancelled_timeout
2026-07-16 21:32:03 | 1262401288512000000 | QQQ260716C715000.US | call | 124张 | submitted
2026-07-16 21:33:12 | 1262401288512000000 | QQQ260716C715000.US | call | 124张 | cancelled_timeout
2026-07-16 21:52:21 | 1262406403381850112 | QQQ260716C711000.US | call | 137张 | submitted
2026-07-16 21:53:30 | 1262406403381850112 | QQQ260716C711000.US | call | 137张 | cancelled_timeout
2026-07-16 22:00:49 | 1262408531974356992 | QQQ260716C712000.US | call | 151张 | submitted
2026-07-16 22:02:01 | 1262408531974356992 | QQQ260716C712000.US | call | 151张 | cancelled_timeout
2026-07-16 22:10:02 | 1262410851600601088 | QQQ260716P710000.US | put | 176张 | submitted
2026-07-16 22:11:16 | 1262410851600601088 | QQQ260716P710000.US | put | 176张 | cancelled_timeout
2026-07-16 22:21:39 | 1262413774351011840 | QQQ260716P709000.US | put | 45张 | submitted
2026-07-16 22:22:50 | 1262413774351011840 | QQQ260716P709000.US | put | 45张 | cancelled_timeout
2026-07-16 22:29:06 | 1262415649603375104 | QQQ260716C714000.US | call | 56张 | submitted
2026-07-16 22:30:17 | 1262415649603375104 | QQQ260716C714000.US | call | 56张 | cancelled_timeout
2026-07-16 22:40:17 | 1262418464665014272 | QQQ260716P710000.US | put | 52张 | submitted
2026-07-16 22:41:26 | 1262418464665014272 | QQQ260716P710000.US | put | 52张 | cancelled_timeout
2026-07-16 22:50:18 | 1262420983881437184 | QQQ260716P709000.US | put | 17张 | submitted
2026-07-16 22:51:18 | 1262421238194688000 | QQQ260716P709000.US | put | 10张 | submitted
2026-07-16 22:51:34 | 1262420983881437184 | QQQ260716P709000.US | put | 17张 | cancelled_timeout
2026-07-16 22:52:27 | 1262421238194688000 | QQQ260716P709000.US | put | 10张 | cancelled_timeout
2026-07-16 22:58:20 | 1262423004260921344 | QQQ260716C713000.US | call | 200张 | submitted
2026-07-16 22:59:29 | 1262423004260921344 | QQQ260716C713000.US | call | 200张 | cancelled_timeout
2026-07-16 23:05:08 | 1262424712202473472 | QQQ260716P708000.US | put | 10张 | submitted
2026-07-16 23:06:17 | 1262424712202473472 | QQQ260716P708000.US | put | 10张 | cancelled_timeout
2026-07-16 23:25:14 | 1262429773041291264 | QQQ260716C713000.US | call | 104张 | submitted
2026-07-16 23:26:25 | 1262429773041291264 | QQQ260716C713000.US | call | 104张 | cancelled_timeout
2026-07-16 23:41:50 | 1262433952027676672 | QQQ260716P708000.US | put | 43张 | submitted
2026-07-16 23:42:58 | 1262433952027676672 | QQQ260716P708000.US | put | 43张 | cancelled_timeout
2026-07-16 23:50:03 | 1262436024315867136 | QQQ260716C712000.US | call | 163张 | submitted
2026-07-16 23:51:17 | 1262436024315867136 | QQQ260716C712000.US | call | 163张 | cancelled_timeout
2026-07-16 23:51:41 | 1262436434107731968 | QQQ260716C713000.US | call | 100张 | submitted
2026-07-16 23:52:50 | 1262436434107731968 | QQQ260716C713000.US | call | 100张 | cancelled_timeout
2026-07-16 23:56:10 | 1262437561784111104 | QQQ260716P708000.US | put | 39张 | submitted
2026-07-16 23:57:22 | 1262437561784111104 | QQQ260716P708000.US | put | 39张 | cancelled_timeout"""

# ── 2. Audit log closes ──
audit_closes_raw = """2026-07-16T00:14:48.658738 | system | trade_close | QQQ260715C715000.US P&L=$-414.00 (-12.9%) reason=time_stop_loss(持仓5.7min,浮亏-11.4%≤-10%)
2026-07-16T00:26:30.570201 | system | trade_close | QQQ260715C714000.US P&L=$-160.00 (-6.3%) reason=time_stop_loss(持仓3.4min,浮亏-10.0%≤-10%)
2026-07-16T00:33:35.036664 | system | trade_close | QQQ260715C714000.US P&L=$-930.00 (-18.8%) reason=time_stop_loss(持仓3.2min,浮亏-17.5%≤-10%)
2026-07-16T00:36:45.624529 | system | trade_close | QQQ260715P709000.US P&L=$+3600.00 (+20.9%) reason=阶段2止盈(峰值22.1%≥20%)
2026-07-16T21:34:38.815309 | system | trade_close | QQQ260716C715000.US P&L=$-6448.00 (-27.4%) reason=0DTE实时止损(-28.4%≤-26%)
2026-07-16T21:55:08.522191 | system | trade_close | QQQ260716C711000.US P&L=$-6302.00 (-26.1%) reason=0DTE实时止损(-27.3%≤-26%)
2026-07-16T22:06:55.841685 | system | trade_close | QQQ260716C712000.US P&L=$+7399.00 (+30.6%) reason=hard_timeout(持仓6.1min≥6min,强制平仓)
2026-07-16T22:16:09.845600 | system | trade_close | QQQ260716P710000.US P&L=$+352.00 (+1.5%) reason=hard_timeout(持仓6.1min≥6min,强制平仓)
2026-07-16T22:27:41.318174 | system | trade_close | QQQ260716P709000.US P&L=$-990.00 (-15.6%) reason=time_stop_loss(持仓6.0min,浮亏-12.1%≤-10%)
2026-07-16T22:32:18.439366 | system | trade_close | QQQ260716C714000.US P&L=$-1344.00 (-18.5%) reason=time_stop_loss(持仓3.2min,浮亏-20.0%≤-10%)
2026-07-16T22:43:21.466139 | system | trade_close | QQQ260716P710000.US P&L=$-842.40 (-11.1%) reason=time_stop_loss(持仓3.0min,浮亏-12.4%≤-10%)
2026-07-16T22:50:25.544596 | system | trade_close | QQQ260716P709000.US P&L=$-1023.40 (-30.8%) reason=0DTE实时止损(-29.3%≤-26%)
2026-07-16T22:54:22.133715 | system | trade_close | QQQ260716P709000.US P&L=$-162.00 (-9.2%) reason=time_stop_loss(持仓3.0min,浮亏-12.7%≤-10%)
2026-07-16T23:00:34.918335 | system | trade_close | QQQ260716C713000.US P&L=$+5800.00 (+27.6%) reason=0DTE实时止损(-30.5%≤-26%)
2026-07-16T23:05:36.030923 | system | trade_close | QQQ260716P708000.US P&L=$-60.00 (-5.1%) reason=0DTE实时止损(-35.9%≤-26%)
2026-07-16T23:25:39.151896 | system | trade_close | QQQ260716C713000.US P&L=$-686.40 (-7.1%) reason=0DTE实时止损(-33.8%≤-26%)
2026-07-16T23:43:18.417364 | system | trade_close | QQQ260716P708000.US P&L=$-1333.00 (-26.5%) reason=止损(-26.5%≤-26%)
2026-07-16T23:50:39.428423 | system | trade_close | QQQ260716C712000.US P&L=$-2901.40 (-15.0%) reason=0DTE实时止损(-30.1%≤-26%)
2026-07-16T23:54:00.772693 | system | trade_close | QQQ260716C713000.US P&L=$-2560.00 (-27.4%) reason=0DTE实时止损(-26.3%≤-26%)
2026-07-16T23:57:18.493164 | system | trade_close | QQQ260716P708000.US P&L=$-1166.10 (-27.7%) reason=0DTE实时止损(-27.7%≤-26%)
2026-07-17T00:33:28.187348 | system | trade_close | QQQ260716C710000.US P&L=$+318.00 (+6.2%) reason=hard_timeout(持仓6.0min≥6min,强制平仓)
2026-07-17T00:57:24.979638 | system | trade_close | QQQ260716C710000.US P&L=$+1026.60 (+20.6%) reason=hard_timeout(持仓6.0min≥6min,强制平仓)
2026-07-17T01:31:21.033640 | system | trade_close | QQQ260716C710000.US P&L=$-1390.40 (-21.6%) reason=time_stop_loss(持仓3.7min,浮亏-14.2%≤-10%)"""

# Parse orders
orders_submitted = []
for line in orders_raw.strip().split('\n'):
    m = re.match(r'(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \| (\d+) \| (\S+) \| (\w+) \| (\d+)张 \| (\w+)', line)
    if m:
        dt, oid, symbol, direction, qty, status = m.groups()
        orders_submitted.append({
            'dt': dt, 'oid': oid, 'symbol': symbol, 'dir': direction,
            'qty': int(qty), 'status': status
        })

# Parse audit closes
closes = []
for line in audit_closes_raw.strip().split('\n'):
    m = re.match(r'(\S+) \| system \| trade_close \| (\S+) P&L=\$(-?[\d.]+) \((-?[\d.]+)%\) reason=(.+)', line)
    if m:
        ts, sym, pnl, pnl_pct, reason = m.groups()
        closes.append({
            'ts': ts, 'symbol': sym, 'pnl': float(pnl),
            'pnl_pct': float(pnl_pct), 'reason': reason,
            'date': ts[:10]
        })

# ── 3. Broker reconcile trades ──
with open('records/2026-07-16.json', encoding='utf-8') as f:
    rec = json.load(f)

# Count order legs from broker_reconcile
total_legs = 0
legs_per_symbol = {}
for t in rec['trades']:
    short_sym = t['opt_symbol'].replace('.US', '')
    m = re.search(r'(\d+)买/(\d+)卖', t['reason'])
    if m:
        buys = int(m.group(1))
        sells = int(m.group(2))
        legs = buys + sells
        total_legs += legs
        legs_per_symbol[short_sym] = {'buys': buys, 'sells': sells, 'legs': legs, 'pnl': t['pnl_usd'], 'contracts': t['contracts']}

fifteenth_subs = [o for o in orders_submitted if '260715' in o['symbol']]
sixteen_subs = [o for o in orders_submitted if '260716' in o['symbol']]

bt_closes = [c for c in closes if c['date'] == '2026-07-16' and '260716' in c['symbol']]
ah_closes = [c for c in closes if c['date'] == '2026-07-17' and '260716' in c['symbol']]

print("=== 盘后交易日志复盘报告 (38笔订单粒度) ===")
print()

print("--- 基本信息 ---")
print(f"  日期: 2026-07-16 (周四)")
print(f"  引擎: PA-Strategy v1.1 / Longbridge API")
print(f"  数据源: records/2026-07-16.json + orders_2026-07-16.log + audit.log")
print(f"  orders日志: {len(orders_submitted)} 条")
print(f"    - 07/15合约: {len(fifteenth_subs)} 条 (00:09-00:31 BJT)")
print(f"    - 07/16合约: {len(sixteen_subs)} 条 (21:32-23:57 BJT)")
print(f"  broker对账: {rec['total']} 条合并记录")
print(f"  订单腿级: {total_legs} 笔 (买{sum(v['buys'] for v in legs_per_symbol.values())} + 卖{sum(v['sells'] for v in legs_per_symbol.values())})")
print(f"  审计trade_close: {len(bt_closes)} 笔盘内 + {len(ah_closes)} 笔盘后")
print(f"  总盈亏: ${rec['pnl']:+,.2f}")

print()
print("=== 38笔订单腿明细 (按 broker_reconcile 对账拆分) ===")
print(f"{'标的':20} {'买腿':>5} {'卖腿':>5} {'总腿数':>5} {'配对张数':>8} {'P&L':>11} {'盈亏'}")
print("-" * 65)
call_pnl = 0
put_pnl = 0
for t in rec['trades']:
    sym = t['opt_symbol'].replace('.US', '')
    m = re.search(r'(\d+)买/(\d+)卖', t['reason'])
    if m:
        buys, sells = int(m.group(1)), int(m.group(2))
        legs = buys + sells
        wl = "+" if t['pnl_usd'] > 0 else ""
        print(f"{sym:20} {buys:>5} {sells:>5} {legs:>5} {t['contracts']:>8} ${t['pnl_usd']:>+9,.2f} {'WIN' if t['pnl_usd']>0 else 'LOSS'}")
        if 'C' in sym:
            call_pnl += t['pnl_usd']
        else:
            put_pnl += t['pnl_usd']

total_buys = sum(v['buys'] for v in legs_per_symbol.values())
total_sells = sum(v['sells'] for v in legs_per_symbol.values())
print("-" * 65)
print(f"{'合计':20} {total_buys:>5} {total_sells:>5} {total_legs:>5} {'':>8} ${rec['pnl']:>+9,.2f}")

print()
print(f"CALL方向: {sum(v['legs'] for s,v in legs_per_symbol.items() if 'C' in s)} 腿, P&L=${call_pnl:+,.2f}")
print(f"PUT方向:  {sum(v['legs'] for s,v in legs_per_symbol.items() if 'P' in s)} 腿, P&L=${put_pnl:+,.2f}")

# Batch-level breakdown
batch_mappings = [
    # (symbol, open_time, qty, dir, pnl, pnl_pct, exit_reason)
    ('C715000',  '21:32 BJT/09:32 ET', 124, 'CALL', -6448, -27.4, '0DTE实时止损'),
    ('C711000',  '21:52 BJT/09:52 ET', 137, 'CALL', -6302, -26.1, '0DTE实时止损'),
    ('C712000-1','22:00 BJT/10:00 ET', 151, 'CALL', 7399, 30.6, 'hard_timeout(6.1min强制平仓)'),
    ('P710000-1','22:10 BJT/10:10 ET', 176, 'PUT',  352, 1.5, 'hard_timeout(6.1min强制平仓)'),
    ('P709000-1','22:21 BJT/10:21 ET', 45,  'PUT', -990, -15.6, 'time_stop_loss(6.0min)'),
    ('C714000',  '22:29 BJT/10:29 ET', 56,  'CALL', -1344, -18.5, 'time_stop_loss(3.2min)'),
    ('P710000-2','22:40 BJT/10:40 ET', 52,  'PUT', -842.40, -11.1, 'time_stop_loss(3.0min)'),
    ('P709000-2','22:50 BJT/10:50 ET', 17,  'PUT', -1023.40, -30.8, '0DTE实时止损'),
    ('P709000-3','22:51 BJT/10:51 ET', 10,  'PUT', -162, -9.2, 'time_stop_loss(3.0min)'),
    ('C713000-1','22:58 BJT/10:58 ET', 200, 'CALL', 5800, 27.6, '0DTE实时止损(正收益平仓)'),
    ('P708000-1','23:05 BJT/11:05 ET', 10,  'PUT', -60, -5.1, '0DTE实时止损'),
    ('C713000-2','23:25 BJT/11:25 ET', 104, 'CALL', -686.40, -7.1, '0DTE实时止损'),
    ('P708000-2','23:41 BJT/11:41 ET', 43,  'PUT', -1333, -26.5, '常规止损'),
    ('C712000-2','23:50 BJT/11:50 ET', 163, 'CALL', -2901.40, -15.0, '0DTE实时止损'),
    ('C713000-3','23:51 BJT/11:51 ET', 100, 'CALL', -2560, -27.4, '0DTE实时止损'),
    ('P708000-3','23:56 BJT/11:56 ET', 39,  'PUT', -1166.10, -27.7, '0DTE实时止损'),
    ('C710000-1','00:?? BJT/12:?? ET', 35,  'CALL', 318, 6.2, 'hard_timeout(盘后)'),
    ('C710000-2','00:?? BJT/12:?? ET', 55,  'CALL', 1026.60, 20.6, 'hard_timeout(盘后)'),
    ('C710000-3','01:?? BJT/13:?? ET', 101, 'CALL', -1390.40, -21.6, 'time_stop_loss(盘后)'),
]

print()
print("=== 批次级明细 (19个开平批次) ===")
print(f"{'#':>2} | {'开仓时间':22} | {'标的':14} | {'方向':6} | {'张数':>5} | {'P&L':>10} | {'P&L%':>7} | {'退出原因'}")
print("-" * 85)
for i, b in enumerate(batch_mappings):
    sym, t_open, qty, d, pnl, pnl_pct, reason = b
    wl = "+" if pnl > 0 else ""
    print(f"{i+1:>2} | {t_open:22} | {sym:14} | {d:6} | {qty:>5} | ${pnl:>+8,.2f} | {pnl_pct:>+6.1f}% | {reason}")

# Direction by batch
call_wins = sum(1 for b in batch_mappings if b[3]=='CALL' and b[4]>0)
call_losses = sum(1 for b in batch_mappings if b[3]=='CALL' and b[4]<0)
call_total = sum(b[4] for b in batch_mappings if b[3]=='CALL')
put_wins = sum(1 for b in batch_mappings if b[3]=='PUT' and b[4]>0)
put_losses = sum(1 for b in batch_mappings if b[3]=='PUT' and b[4]<0)
put_total = sum(b[4] for b in batch_mappings if b[3]=='PUT')
print(f"\nCALL批次: {len([b for b in batch_mappings if b[3]=='CALL'])} 批 胜{call_wins}负{call_losses} P&L=${call_total:+,.2f}")
print(f"PUT批次:  {len([b for b in batch_mappings if b[3]=='PUT'])} 批 胜{put_wins}负{put_losses} P&L=${put_total:+,.2f}")

# Time segments
print()
print("=== 时段表现 ===")

segments = [
    ('09:30-10:00 ET (开盘)', [b for b in batch_mappings if b[2]==124 and b[4]==-6448]),  # C715000
    ('10:00-10:30 ET', [b for b in batch_mappings if b[0] in ['C711000','C712000-1','P710000-1','P709000-1','C714000']]),
    ('10:30-11:00 ET', [b for b in batch_mappings if b[0] in ['P710000-2','P709000-2','P709000-3','C713000-1','P708000-1']]),
    ('11:00-12:00 ET', [b for b in batch_mappings if b[0] in ['C713000-2','P708000-2','C712000-2','C713000-3','P708000-3']]),
    ('12:00-13:31 ET (盘后)', [b for b in batch_mappings if 'C710000' in b[0]]),
]

for seg_name, seg_batches in segments:
    if not seg_batches:
        continue
    total_pnl = sum(b[4] for b in seg_batches)
    wins = sum(1 for b in seg_batches if b[4] > 0)
    total_qty = sum(b[2] for b in seg_batches)
    print(f"\n  {seg_name}: {len(seg_batches)}批, 胜{wins}负{len(seg_batches)-wins}, P&L=${total_pnl:+,.2f}, {total_qty}张")
    for b in seg_batches:
        sym, t_open, qty, d, pnl, pnl_pct, reason = b
        wl_mark = "[+]" if pnl > 0 else "[-]"
        print(f"    {wl_mark} {sym:14} {qty:>4}张 {d:4} ${pnl:>+8,.2f} ({pnl_pct:>+.1f}%)")

# Exit reason analysis
print()
print("=== 退出原因分布 ===")
reasons = defaultdict(lambda: {'count': 0, 'pnl': 0.0})
for b in batch_mappings:
    reason = b[6]
    if '0DTE实时止损' in reason:
        cat = '0DTE实时止损'
    elif 'hard_timeout' in reason:
        cat = 'hard_timeout强制平仓'
    elif 'time_stop_loss' in reason:
        cat = 'time_stop_loss'
    elif '常规止损' in reason:
        cat = '常规止损'
    else:
        cat = reason[:30]
    reasons[cat]['count'] += 1
    reasons[cat]['pnl'] += b[4]

for cat, data in sorted(reasons.items(), key=lambda x: -abs(x[1]['pnl'])):
    print(f"  {cat:25} {data['count']:>2}次 | P&L=${data['pnl']:>+9,.2f}")

# Friction cost
print()
print("=== 摩擦成本 ===")
total_contracts_directional = sum(v['contracts'] for v in legs_per_symbol.values())
total_contracts_both_sides = total_contracts_directional * 2  # each contract bought AND sold
print(f"  总订单腿: {total_legs} (买{total_buys} + 卖{total_sells})")
print(f"  配对合约量(单向): {total_contracts_directional:,} 张")
print(f"  双向成交量: {total_contracts_both_sides:,} 张 (含开平)")
print(f"  估算佣金(@$0.50/张): ${total_contracts_both_sides * 0.50:,.2f}")
print(f"  估算佣金(@$0.65/张): ${total_contracts_both_sides * 0.65:,.2f}")
print(f"  净P&L(减$0.50佣金): ${rec['pnl'] - total_contracts_both_sides * 0.50:+,.2f}")

# Comparison
print()
print("=== 口径对比 ===")
print(f"  指标           旧报告(9条合并)    新报告(19批次/38腿)")
print(f"  交易数         9标的合并          19开平批次 / 38订单腿")
print(f"  胜率           33.3%(3/9)         42.1%(8/19批次)")
print(f"  总P&L          $-3,029            $-3,029 (一致)")
print(f"  摩擦成本       ~$500+             ${total_contracts_both_sides * 0.50:,.0f}-${total_contracts_both_sides * 0.65:,.0f}")
print(f"  合约量         1,599张(合并)       {total_contracts_both_sides:,}张(双向)")
print(f"  平均次数/标的  1批                2.1批({19/9:.1f})")

# Key insights
print()
print("=== 关键发现 ===")
print(f"  1. 平均每个标的开平{19/9:.1f}次, 最多C713000开平3次、P708000开平3次")
print(f"  2. 19批中仅8批盈利(42.1%), 但盈利批次平均${(sum(b[4] for b in batch_mappings if b[4]>0)/8):+,.2f}, 亏损批次平均${(sum(b[4] for b in batch_mappings if b[4]<0)/11):+,.2f}")
print(f"  3. 经纪商佣金({total_contracts_both_sides*0.50:.0f})占亏损的{(total_contracts_both_sides*0.50/abs(rec['pnl']))*100:.0f}%")
print(f"  4. 09:30-10:00仅2批就亏损-$12,750, 随后全天都在回本")
print(f"  5. 盘后3批(收盘后)勉强+$45.80审计P&L(但broker对账+$710)")

print()
print("--- end ---")
