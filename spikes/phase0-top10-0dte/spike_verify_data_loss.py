#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Phase 0 补充验证: 量化 301607 静默数据丢失

问题: 首轮 spike 显示所有 symbol OK, 但日志尾部有大量 301607 批次失败。
      _batch_get_greeks 内部 catch 异常后继续, 方法不抛错 → 静默丢 Greeks。

方法:
  1. 等 65s 让限流窗口清空
  2. 对 Top10 逐只拉 0DTE/最近链, 统计每只合约中
     delta!=0 / gamma!=0 / iv>0 的占比 → 真实数据完整性
  3. 观察从第几只开始出现批量失败

用法: python spike_verify_data_loss.py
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
from multi_factor_analysis.longbridge_provider import LongBridgeDataProvider

TOP10 = ['NVDA', 'AAPL', 'MU', 'MSFT', 'AMZN', 'AMD', 'GOOGL', 'TSLA', 'META', 'GOOG']


def main():
    print("=== Phase 0 Verify: 301607 静默数据丢失量化 ===", flush=True)
    print(f"时间(ET): {datetime.now(TZ_ET).strftime('%Y-%m-%d %H:%M:%S')}", flush=True)

    provider = LongBridgeDataProvider()
    if not provider.connect():
        print("FAIL: 连接失败", flush=True)
        return 1

    print("\n等待 65s 清空限流窗口...", flush=True)
    time.sleep(65)

    rows = []
    for i, sym in enumerate(TOP10):
        t0 = time.time()
        try:
            chain = provider.get_option_chain(f"{sym}.US")
            elapsed = time.time() - t0
            n_strikes = len(chain)
            n_contracts = n_strikes * 2

            # 统计 Greeks 完整性
            n_delta = n_gamma = n_iv = 0
            for st, data in chain.items():
                for side in ('call', 'put'):
                    d = data.get(side, {})
                    if abs(d.get('delta', 0) or 0) > 0:
                        n_delta += 1
                    if abs(d.get('gamma', 0) or 0) > 0:
                        n_gamma += 1
                    if (d.get('iv', 0) or 0) > 0:
                        n_iv += 1

            ok_delta = n_delta / n_contracts * 100 if n_contracts else 0
            ok_gamma = n_gamma / n_contracts * 100 if n_contracts else 0
            ok_iv = n_iv / n_contracts * 100 if n_contracts else 0
            rows.append({
                'symbol': sym, 'elapsed_s': round(elapsed, 2),
                'strikes': n_strikes, 'contracts': n_contracts,
                'delta_ok_pct': round(ok_delta, 1),
                'gamma_ok_pct': round(ok_gamma, 1),
                'iv_ok_pct': round(ok_iv, 1),
            })
            print(f"  {sym:6s} {elapsed:5.2f}s strikes={n_strikes:3d} "
                  f"delta={ok_delta:5.1f}% gamma={ok_gamma:5.1f}% iv={ok_iv:5.1f}%",
                  flush=True)
        except Exception as e:
            elapsed = time.time() - t0
            rows.append({'symbol': sym, 'elapsed_s': round(elapsed, 2),
                         'strikes': 0, 'contracts': 0, 'error': str(e)[:120]})
            print(f"  {sym:6s} {elapsed:5.2f}s FAIL: {str(e)[:120]}", flush=True)

        # 限流观察: 若 delta 完整性开始掉, 提示
        if rows and rows[-1].get('delta_ok_pct', 100) < 80:
            print(f"    ^^ 数据完整性下降 (第{i+1}只开始) ^^", flush=True)

    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'verify_result.json'),
              'w', encoding='utf-8') as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    print("\n已保存 verify_result.json", flush=True)
    provider.disconnect()
    return 0


if __name__ == '__main__':
    sys.exit(main())
