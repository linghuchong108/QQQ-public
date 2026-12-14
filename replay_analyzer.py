#!/usr/bin/env python3
"""
QQQ 交易复盘分析 - 独立运行脚本
用法:
  python replay_analyzer.py              # 分析最新交易日
  python replay_analyzer.py 2026-06-11   # 分析指定日期
  python replay_analyzer.py --list       # 列出可用交易日
"""
import sys
import os
import json
import io

# 修复Windows控制台编码
if sys.stdout.encoding and sys.stdout.encoding.lower() != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# 确保项目根目录在 path 中
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

from src.replay_analyzer import ReplayEngine, DataLoader


def main():
    # 解析参数
    target_date = None
    send_feishu = True
    save_report = True

    if len(sys.argv) > 1:
        arg = sys.argv[1]
        if arg == '--list':
            dates = DataLoader.list_available_dates(BASE_DIR)
            if dates:
                print("可用交易日:")
                for d in dates:
                    records = DataLoader(BASE_DIR)._load_records(d)
                    trades = records.get('trades', []) if records else []
                    pnl = records.get('pnl', 0) if records else 0
                    print(f"  {d}: {len(trades)}笔交易, PnL ${pnl:+,.0f}")
            else:
                print("无可用交易数据")
            return
        elif arg == '--no-feishu':
            send_feishu = False
        elif arg == '--no-save':
            save_report = False
        else:
            target_date = arg

    # 加载配置
    settings_path = os.path.join(BASE_DIR, 'settings.json')
    settings = {}
    if os.path.exists(settings_path):
        with open(settings_path, 'r', encoding='utf-8-sig') as f:
            settings = json.load(f)

    # 运行复盘
    engine = ReplayEngine(BASE_DIR, settings)
    result = engine.run(
        target_date=target_date,
        save_report=save_report,
        send_feishu=send_feishu,
    )

    # 输出摘要
    if 'error' in result:
        print(f"\n❌ 错误: {result['error']}")
        return

    perf = result.get('performance', {}).get('core_metrics', {})
    print(f"\n{'='*50}")
    print(f"📊 复盘完成 | {result.get('date', 'N/A')}")
    print(f"{'='*50}")
    print(f"总盈亏: ${perf.get('total_pnl_usd', 0):+,.2f}")
    print(f"胜率:   {perf.get('win_rate', 0):.1f}%")
    print(f"交易数: {perf.get('total_trades', 0)}")
    print(f"盈亏比: {perf.get('profit_factor', 'N/A')}")

    if result.get('report_path'):
        print(f"\n📄 报告: {result['report_path']}")

    # 输出飞书消息预览
    if result.get('feishu_message'):
        msg = result['feishu_message']
        print(f"\n📨 飞书消息:")
        print(f"  标题: {msg.get('title', '')}")
        print(f"  内容预览:")
        for line in msg.get('content', '').split('\n')[:10]:
            if line.strip():
                print(f"    {line}")


if __name__ == '__main__':
    main()
