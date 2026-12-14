#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""获取权重股快照报告"""
import sys, json
sys.path.insert(0, '.')

from longbridge.openapi import Config, QuoteContext
from src.premarket_snapshot import load_weight_symbols, load_market_open_snapshot, calculate_wss, format_snapshot_report

def main():
    # 加载权重
    weights = load_weight_symbols('data/qqq_weights.json')
    print(f'权重股: {len(weights)}只')

    # 初始化API
    config = Config.from_apikey_env()
    qc = QuoteContext(config)
    print('API连接成功')

    # 获取快照
    snapshot = load_market_open_snapshot(qc, weights)
    print(f'快照状态: {snapshot.get("status")}')

    # 计算WSS
    from src.premarket_snapshot import DEFAULT_MACRO_CONFIG
    wss = calculate_wss(snapshot.get('stock_snapshots', []), snapshot.get('qqq_pcr'))
    print(f'WSS: {wss}')

    # 格式化报告
    report = format_snapshot_report(snapshot)
    print()
    print(report)

    # 保存到文件
    with open('data/weight_snapshot.json', 'w', encoding='utf-8') as f:
        # Convert datetime to string for JSON serialization
        snap_copy = dict(snapshot)
        if 'timestamp' in snap_copy and snap_copy['timestamp']:
            snap_copy['timestamp'] = snap_copy['timestamp'].isoformat()
        json.dump(snap_copy, f, ensure_ascii=False, indent=2)
    print(f'\n已保存到 data/weight_snapshot.json')

if __name__ == '__main__':
    main()
