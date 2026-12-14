#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Step 2 验证: Level 1 全链 → 关键位 → Level 2 关键Strike精简采集

验证目标:
  1. Level 1 全链采集 + 关键位计算 (MaxPain/CallWall/PutWall/GammaFlip) 是否正常
  2. Level 2 精简采集 strike 数是否在 10~20 范围, 且都在现货±3% 内
  3. Level 2 合约数 = strikes×2, 3只 ≈ 60~120 合约, 是否分钟级完成
  4. 关键位缓存是否落盘

用法: python verify_step2.py
"""
import io
import os
import sys
import time
import json
from datetime import datetime
from zoneinfo import ZoneInfo

if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

TZ_ET = ZoneInfo("America/New_York")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))

from multi_factor_analysis.constituent_collector import ConstituentCollector

TEST_SYMBOLS = ['NVDA', 'AAPL', 'MSFT']


def main():
    print("=== Step 2 验证: Level1 全链 + Level2 精简采集 ===", flush=True)
    print(f"时间(ET): {datetime.now(TZ_ET).strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    collector = ConstituentCollector(top10=TEST_SYMBOLS)

    # ── Level 1: 全链 ──
    print("\n[1/3] Level 1 全链采集 + 关键位计算...", flush=True)
    t0 = time.time()
    full = collector.collect_full(TEST_SYMBOLS, connect=True)
    print(f"  全链耗时: {time.time()-t0:.1f}s", flush=True)

    for sym in TEST_SYMBOLS:
        d = full.get(sym, {})
        if 'error' in d:
            print(f"  {sym:6s} FAIL: {d['error']}", flush=True)
            continue
        kl = d.get('key_levels', {})
        print(f"  {sym:6s} spot=${d.get('spot', 0):.2f} "
              f"strikes={d.get('strikes_count', 0)} "
              f"max_pain={kl.get('max_pain')} call_wall={kl.get('call_wall')} "
              f"put_wall={kl.get('put_wall')} flip={kl.get('gamma_flip')}", flush=True)

    # 检查缓存
    cache_dir = collector.cache_dir
    cached_files = [f for f in os.listdir(cache_dir) if f.endswith('.json')]
    print(f"  缓存文件: {cached_files}", flush=True)

    # ── Level 2: 精简采集 ──
    print("\n[2/3] Level 2 关键Strike精简采集...", flush=True)
    t0 = time.time()
    intra = collector.collect_intraday(TEST_SYMBOLS)
    elapsed = time.time() - t0
    print(f"  精简采集耗时: {elapsed:.1f}s", flush=True)

    total_contracts = 0
    for sym in TEST_SYMBOLS:
        d = intra.get(sym, {})
        if 'error' in d:
            print(f"  {sym:6s} FAIL: {d['error']}", flush=True)
            continue
        n = d.get('strikes_count', 0)
        contracts = n * 2
        total_contracts += contracts
        spot = d.get('spot', 0)
        strikes = d.get('strikes', [])
        # 检查带内
        in_band = all(abs(s - spot) <= spot * 0.03 for s in strikes) if spot else 'N/A'
        print(f"  {sym:6s} spot=${spot:.2f} strikes={n} contracts={contracts} "
              f"带内={in_band}", flush=True)

    print(f"\n[3/3] 结果", flush=True)
    print(f"  3只合计合约数: {total_contracts} (目标 ~60~120)", flush=True)
    print(f"  精简耗时: {elapsed:.1f}s (目标 <60s)", flush=True)

    # 关键位 vs 实际拉取范围交叉检查
    print("\n  关键位 vs 精简strike范围:", flush=True)
    for sym in TEST_SYMBOLS:
        d = intra.get(sym, {})
        kl = d.get('key_levels', {})
        strikes = d.get('strikes', [])
        if not strikes:
            continue
        for field in ['max_pain', 'call_wall', 'put_wall', 'gamma_flip']:
            lv = kl.get(field)
            if lv:
                dist = min(abs(lv - s) for s in strikes)
                print(f"    {sym:6s} {field:10s}={lv:8.2f} 距最近strike={dist:.2f}", flush=True)

    print("\n验证完成", flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
