#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0 Spike: Top10 权重股 0DTE 期权链采集限流实测

问题:
    生产方案(复用 LongBridgeDataProvider.get_option_chain:
    现货±50带, calc_indexes 批量 Greeks, 单到期日) 采集 Top10 权重股
    0DTE 期权链, 一轮耗时多少? 是否触发 301607/301606 限流?
    盘中一天 4 轮 (09:30/10:30/12:00/16:05 ET) 是否可行?

方法:
    Part A: 10只股票各拉一次 0DTE 链, 记录每只耗时/合约数/到期日
    Part B (stress): 立即再跑一轮, 模拟相邻时段背靠背, 观察限流
    Part C: 报告 4轮/天的总耗时估算

用法:
    python spike_top10_0dte.py
"""
import io
import os
import sys
import time
import json
from datetime import datetime, date
from zoneinfo import ZoneInfo

if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

TZ_ET = ZoneInfo("America/New_York")

# 复用生产代码
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))
from multi_factor_analysis.longbridge_provider import LongBridgeDataProvider

TOP10 = ['NVDA', 'AAPL', 'MU', 'MSFT', 'AMZN', 'AMD', 'GOOGL', 'TSLA', 'META', 'GOOG']


def to_us(sym: str) -> str:
    return f"{sym}.US"


def main():
    print(f"=== Phase 0 Spike: Top10 0DTE 采集限流实测 ===", flush=True)
    print(f"时间(ET): {datetime.now(TZ_ET).strftime('%Y-%m-%d %H:%M:%S')}", flush=True)
    print(f"标的是否今日到期(0DTE): {date.today().isoformat()}", flush=True)

    provider = LongBridgeDataProvider()
    if not provider.connect():
        print("FAIL: LongBridge 连接失败", flush=True)
        return 1

    # ── Part 0: 检查各标的 0DTE 可用性 ──
    print("\n[0/3] 检查今日到期日(0DTE)可用性...", flush=True)
    today_et = datetime.now(TZ_ET).date()
    exp_availability = {}
    try:
        for sym in TOP10:
            try:
                expiries = provider.quote_ctx.option_chain_expiry_date_list(to_us(sym))
                has_today = any(str(e).startswith(today_et.isoformat()) for e in expiries)
                nearest = sorted(expiries)[0] if expiries else None
                exp_availability[sym] = {
                    'has_0dte': has_today,
                    'expiry_count': len(expiries),
                    'nearest': str(nearest),
                }
                print(f"  {sym:6s} 0DTE={'YES' if has_today else 'NO '}  "
                      f"到期日数={len(expiries)} 最近={nearest}", flush=True)
            except Exception as e:
                exp_availability[sym] = {'error': str(e)}
                print(f"  {sym:6s} ERROR: {e}", flush=True)
    except Exception as e:
        print(f"  到期日列表查询失败: {e}", flush=True)

    # ── Part A + B: 两轮采集 ──
    rounds = {}
    for rnd in ['A', 'B']:
        print(f"\n[{1 if rnd=='A' else 2}/3] 第{rnd}轮采集 (背靠背stress)...", flush=True)
        round_start = time.time()
        round_data = {}
        rate_errors = []

        for sym in TOP10:
            t0 = time.time()
            try:
                chain = provider.get_option_chain(to_us(sym))
                elapsed = time.time() - t0
                n_strikes = len(chain)
                n_contracts = n_strikes * 2  # call+put
                round_data[sym] = {
                    'elapsed_s': round(elapsed, 2),
                    'strikes': n_strikes,
                    'contracts': n_contracts,
                    'status': 'OK',
                }
                print(f"  {sym:6s}  {elapsed:6.2f}s  strikes={n_strikes:4d}  "
                      f"contracts={n_contracts:4d}", flush=True)
            except Exception as e:
                elapsed = time.time() - t0
                err = str(e)
                if '301607' in err or '301606' in err:
                    rate_errors.append((sym, err))
                round_data[sym] = {
                    'elapsed_s': round(elapsed, 2),
                    'strikes': 0,
                    'contracts': 0,
                    'status': 'FAIL',
                    'error': err[:120],
                }
                print(f"  {sym:6s}  {elapsed:6.2f}s  FAIL: {err[:120]}", flush=True)

        total_s = time.time() - round_start
        rounds[rnd] = {
            'total_elapsed_s': round(total_s, 2),
            'per_symbol': round_data,
            'rate_errors': rate_errors,
        }
        n_ok = sum(1 for v in round_data.values() if v['status'] == 'OK')
        total_contracts = sum(v['contracts'] for v in round_data.values())
        print(f"  第{rnd}轮: {n_ok}/10 OK, 总合约≈{total_contracts}, "
              f"总耗时 {total_s:.2f}s, 限流错误 {len(rate_errors)}", flush=True)

        # 两轮之间小间隔(模拟时段间隔实际远大于此)
        if rnd == 'A':
            print("  (B轮立即启动, 模拟背靠背最坏情况)", flush=True)

    # ── Part C: 估算 ──
    print("\n[3/3] 4轮/天可行性估算...", flush=True)
    a_total = rounds['A']['total_elapsed_s']
    b_total = rounds['B']['total_elapsed_s']
    worst = max(a_total, b_total)
    print(f"  单轮最坏耗时: {worst:.2f}s", flush=True)
    print(f"  4轮/天 估算: {worst*4/60:.1f} 分钟 (不含重试/等待)", flush=True)

    result = {
        'timestamp_et': datetime.now(TZ_ET).isoformat(),
        'today': today_et.isoformat(),
        'top10': TOP10,
        'exp_availability': exp_availability,
        'rounds': rounds,
        'estimate_4x': {'per_round_worst_s': worst, 'total_min': round(worst * 4 / 60, 1)},
    }
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'result.json')
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n结果已保存: {out_path}", flush=True)

    provider.disconnect()
    return 0


if __name__ == '__main__':
    sys.exit(main())
