#!/usr/bin/env python3
"""
盘后自动复盘脚本 - 供 cron 定时任务调用
在每日收盘后自动执行复盘分析并推送飞书
"""
import os
import sys
import json
from datetime import datetime

# 确保项目根目录在 path 中
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from src.replay_analyzer import ReplayEngine, DataLoader


def main():
    """盘后自动复盘"""
    # 加载配置
    settings_path = os.path.join(BASE_DIR, 'settings.json')
    settings = {}
    if os.path.exists(settings_path):
        with open(settings_path, 'r', encoding='utf-8-sig') as f:
            settings = json.load(f)

    # 确定目标日期（最近交易日）
    dates = DataLoader.list_available_dates(BASE_DIR)
    if not dates:
        print("[CRON_REPLAY] 无可用交易数据")
        return

    target_date = dates[-1]
    print(f"[CRON_REPLAY] 开始复盘: {target_date}")

    # 运行复盘分析
    engine = ReplayEngine(BASE_DIR, settings)
    result = engine.run(
        target_date=target_date,
        save_report=True,
        send_feishu=True,
    )

    if 'error' in result:
        print(f"[CRON_REPLAY] 错误: {result['error']}")
        return

    perf = result.get('performance', {}).get('core_metrics', {})
    print(f"[CRON_REPLAY] 完成: PnL ${perf.get('total_pnl_usd', 0):+,.2f}, "
          f"胜率 {perf.get('win_rate', 0):.1f}%, "
          f"交易 {perf.get('total_trades', 0)} 笔")

    # 保存分析元数据（用于累计统计）
    meta_path = os.path.join(BASE_DIR, 'reports', f'meta_{target_date}.json')
    try:
        meta = {
            'date': target_date,
            'analyzed_at': datetime.now().isoformat(),
            'pnl': perf.get('total_pnl_usd', 0),
            'trades': perf.get('total_trades', 0),
            'win_rate': perf.get('win_rate', 0),
            'report_path': result.get('report_path'),
        }
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[CRON_REPLAY] 保存meta失败: {e}")


if __name__ == '__main__':
    main()
