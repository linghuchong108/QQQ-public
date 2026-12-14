#!/usr/bin/env python3
"""
K线数据导入工具 - 将已有K线数据转换为复盘分析格式
用法:
  python import_klines.py                    # 导入所有已有数据
  python import_klines.py --from-api 2026-06-11  # 从长桥API获取指定日期
"""
import json
import os
import sys
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KLINE_DIR = os.path.join(BASE_DIR, 'data', 'klines')


def ensure_dir():
    os.makedirs(KLINE_DIR, exist_ok=True)


def convert_jun10_candles():
    """转换 data/jun10_candles.json"""
    src = os.path.join(BASE_DIR, 'data', 'jun10_candles.json')
    if not os.path.exists(src):
        print("[SKIP] jun10_candles.json 不存在")
        return 0

    with open(src, 'r', encoding='utf-8') as f:
        data = json.load(f)

    date = data.get('date', '2026-06-10')
    candles = data.get('candles', [])

    if not candles:
        print(f"[SKIP] {src} 无K线数据")
        return 0

    # 转换格式
    klines = []
    for c in candles:
        ts = c.get('timestamp', '')
        klines.append({
            'time': ts,
            'open': round(float(c.get('open', 0)), 4),
            'high': round(float(c.get('high', 0)), 4),
            'low': round(float(c.get('low', 0)), 4),
            'close': round(float(c.get('close', 0)), 4),
            'volume': int(c.get('volume', 0)),
            'turnover': 0,
        })

    # 保存
    dst = os.path.join(KLINE_DIR, f'QQQ_{date}.json')
    with open(dst, 'w', encoding='utf-8') as f:
        json.dump(klines, f, ensure_ascii=False, indent=1)

    print(f"[OK] {date}: {len(klines)}根K线 -> {dst}")
    return len(klines)


def convert_backtest_candles():
    """从回测结果中提取K线数据（如果有）"""
    src = os.path.join(BASE_DIR, 'data', 'backtest_jun10_results.json')
    if not os.path.exists(src):
        return 0

    try:
        with open(src, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception:
        try:
            with open(src, 'r', encoding='gbk') as f:
                data = json.load(f)
        except Exception:
            return 0

    # 回测结果只有交易数据，没有K线
    # 但可以从中提取交易时间段信息
    trades = data.get('trades', [])
    if trades:
        print(f"[INFO] backtest_jun10_results.json 包含 {len(trades)} 笔交易数据（无K线）")
    return 0


def try_load_from_records():
    """从交易记录中推断K线信息（精度有限）"""
    records_dir = os.path.join(BASE_DIR, 'records')
    if not os.path.isdir(records_dir):
        return 0

    count = 0
    for fname in sorted(os.listdir(records_dir)):
        if not fname.endswith('.json'):
            continue
        date = fname.replace('.json', '')
        dst = os.path.join(KLINE_DIR, f'QQQ_{date}.json')
        if os.path.exists(dst):
            continue  # 已有数据跳过

        path = os.path.join(records_dir, fname)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                records = json.load(f)
        except Exception:
            continue

        trades = records.get('trades', [])
        if not trades:
            continue

        # 从交易记录中提取价格范围（非常粗糙的估算）
        prices = []
        for t in trades:
            ep = t.get('entry_price', 0)
            if ep > 0:
                prices.append(ep)

        if not prices:
            continue

        print(f"[INFO] {date}: 从交易记录中发现 {len(trades)} 笔交易，价格范围 ${min(prices):.2f}-${max(prices):.2f}")
        print(f"       (无法生成K线，需要API数据)")

    return count


def import_from_api(target_date: str):
    """从长桥API获取指定日期的K线数据"""
    try:
        from longbridge.openapi import QuoteContext, Config, Period, AdjustType, TradeSessions
    except ImportError:
        print("[ERROR] longbridge SDK 未安装")
        return 0

    print(f"[API] 正在从长桥获取 {target_date} 的K线数据...")

    # 加载环境变量
    env_path = 'D:/.env'
    if os.path.exists(env_path):
        with open(env_path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and '=' in line and not line.startswith('#'):
                    k, v = line.split('=', 1)
                    v = v.strip('"').strip("'")
                    if 'LONGPORT' in k:
                        os.environ[k] = v

    try:
        config = Config.from_apikey_env()
        ctx = QuoteContext(config)

        # 获取最近500根K线
        candles = ctx.candlesticks('QQQ.US', Period.Min_1, 500, AdjustType.NoAdjust, TradeSessions.All)
        if not candles:
            print("[API] 无数据返回")
            return 0

        # 过滤出目标日期的K线
        target_candles = []
        for c in candles:
            if hasattr(c.timestamp, 'strftime'):
                c_date = c.timestamp.strftime('%Y-%m-%d')
            else:
                c_date = str(c.timestamp)[:10]

            if c_date == target_date:
                target_candles.append(c)

        if not target_candles:
            # 尝试用所有数据
            print(f"[API] 未找到 {target_date} 的数据，使用最近 {len(candles)} 根")
            target_candles = list(candles)

        klines = []
        for c in target_candles:
            ts = c.timestamp.strftime('%Y-%m-%d %H:%M:%S') if hasattr(c.timestamp, 'strftime') else str(c.timestamp)
            klines.append({
                'time': ts,
                'open': round(float(c.open), 4),
                'high': round(float(c.high), 4),
                'low': round(float(c.low), 4),
                'close': round(float(c.close), 4),
                'volume': int(c.volume),
                'turnover': 0,
            })

        dst = os.path.join(KLINE_DIR, f'QQQ_{target_date}.json')
        with open(dst, 'w', encoding='utf-8') as f:
            json.dump(klines, f, ensure_ascii=False, indent=1)

        print(f"[OK] {target_date}: {len(klines)}根K线 -> {dst}")
        return len(klines)

    except Exception as e:
        print(f"[ERROR] API获取失败: {e}")
        return 0


def main():
    ensure_dir()

    total = 0

    if len(sys.argv) > 1 and sys.argv[1] == '--from-api':
        target = sys.argv[2] if len(sys.argv) > 2 else datetime.now().strftime('%Y-%m-%d')
        total += import_from_api(target)
    else:
        print("=" * 50)
        print("K线数据导入工具")
        print("=" * 50)

        # 1. 转换 jun10_candles.json
        total += convert_jun10_candles()

        # 2. 检查回测数据
        convert_backtest_candles()

        # 3. 检查交易记录
        try_load_from_records()

    print(f"\n总计导入: {total}根K线")

    # 列出当前klines目录
    if os.path.isdir(KLINE_DIR):
        files = os.listdir(KLINE_DIR)
        if files:
            print(f"\ndata/klines/ 目录:")
            for f in sorted(files):
                path = os.path.join(KLINE_DIR, f)
                size = os.path.getsize(path)
                print(f"  {f} ({size:,} bytes)")
        else:
            print(f"\ndata/klines/ 目录为空")


if __name__ == '__main__':
    main()
