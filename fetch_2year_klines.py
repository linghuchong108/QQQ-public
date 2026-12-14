#!/usr/bin/env python3
"""
获取QQQ最近两年的1分钟K线数据
长桥API限制每次1000根，按日期范围分批拉取
"""
import os
import sys
import json
import time
from datetime import datetime, date, timedelta

# 加载环境变量
ENV_FILE_PATH = 'D:/.env'
with open(ENV_FILE_PATH, encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if line and '=' in line and not line.startswith('#'):
            k, v = line.split('=', 1)
            v = v.strip('"').strip("'")
            os.environ[k] = v

from longbridge.openapi import (
    Config, QuoteContext, Period, AdjustType, TradeSessions
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
KLINE_DIR = os.path.join(BASE_DIR, 'data', 'klines')
os.makedirs(KLINE_DIR, exist_ok=True)

# 配置
SYMBOL = "QQQ.US"
YEARS = 2
CHUNK_DAYS = 2  # 每次请求2天（约780根1分钟K线，不超1000限制）
SLEEP_SEC = 0.5  # 请求间隔，避免限频


def load_env():
    """加载.env"""
    pass  # 已在顶部处理


def get_existing_dates():
    """检查已下载的日期"""
    existing = set()
    if os.path.isdir(KLINE_DIR):
        for f in os.listdir(KLINE_DIR):
            if f.startswith('QQQ_') and f.endswith('.json'):
                d = f.replace('QQQ_', '').replace('.json', '')
                existing.add(d)
    return existing


def save_day_klines(date_str, klines):
    """保存单日K线"""
    dst = os.path.join(KLINE_DIR, f'QQQ_{date_str}.json')
    with open(dst, 'w', encoding='utf-8') as f:
        json.dump(klines, f, ensure_ascii=False, indent=1)


def fetch_chunk(ctx, start_date, end_date):
    """获取指定日期范围的K线"""
    try:
        candles = ctx.history_candlesticks_by_date(
            SYMBOL, Period.Min_1, AdjustType.NoAdjust,
            start=start_date, end=end_date,
            trade_sessions=TradeSessions.All
        )
        return candles
    except Exception as e:
        print(f"  [ERROR] {start_date}~{end_date}: {e}")
        return None


def main():
    config = Config.from_apikey_env()
    ctx = QuoteContext(config)

    # 计算日期范围
    today = date.today()
    start = today - timedelta(days=YEARS * 365)

    print(f"=" * 60)
    print(f"QQQ 1分钟K线批量拉取")
    print(f"标的: {SYMBOL}")
    print(f"范围: {start} ~ {today}")
    print(f"=" * 60)

    # 检查已有数据
    existing = get_existing_dates()
    print(f"已有数据: {len(existing)} 天")

    # 生成日期chunks
    chunks = []
    d = start
    while d <= today:
        chunk_end = min(d + timedelta(days=CHUNK_DAYS - 1), today)
        chunks.append((d, chunk_end))
        d = chunk_end + timedelta(days=1)

    print(f"总批次数: {len(chunks)}")
    print(f"预估时间: {len(chunks) * (SLEEP_SEC + 1):.0f} 秒")
    print()

    total_bars = 0
    total_days = 0
    errors = 0

    for i, (chunk_start, chunk_end) in enumerate(chunks):
        # 检查是否所有日期都已存在
        check_dates = []
        d = chunk_start
        while d <= chunk_end:
            check_dates.append(d.strftime('%Y-%m-%d'))
            d += timedelta(days=1)

        if all(cd in existing for cd in check_dates):
            continue  # 全部已下载，跳过

        progress = f"[{i+1}/{len(chunks)}]"
        print(f"{progress} 拉取 {chunk_start} ~ {chunk_end} ...", end="", flush=True)

        candles = fetch_chunk(ctx, chunk_start, chunk_end)

        if candles is None:
            errors += 1
            print(f" 失败")
            time.sleep(SLEEP_SEC * 3)  # 失败后多等一会
            continue

        if not candles:
            print(f" 无数据(非交易日)")
            time.sleep(SLEEP_SEC)
            continue

        # 按日期分组
        by_date = {}
        for c in candles:
            if hasattr(c.timestamp, 'strftime'):
                d_str = c.timestamp.strftime('%Y-%m-%d')
            else:
                d_str = str(c.timestamp)[:10]

            if d_str not in by_date:
                by_date[d_str] = []

            by_date[d_str].append({
                'timestamp': c.timestamp.strftime('%Y-%m-%d %H:%M:%S') if hasattr(c.timestamp, 'strftime') else str(c.timestamp),
                'open': round(float(c.open), 4),
                'high': round(float(c.high), 4),
                'low': round(float(c.low), 4),
                'close': round(float(c.close), 4),
                'volume': int(c.volume),
                'turnover': 0,
            })

        # 保存每日数据
        day_count = 0
        for d_str, klines in sorted(by_date.items()):
            save_day_klines(d_str, klines)
            total_bars += len(klines)
            day_count += 1
            existing.add(d_str)

        total_days += day_count
        print(f" {len(candles)}根 ({day_count}天)")

        time.sleep(SLEEP_SEC)

        # 每50批次打印进度
        if (i + 1) % 50 == 0:
            print(f"  --- 进度: {i+1}/{len(chunks)} 批次, {total_days}天, {total_bars}根K线 ---")

    print()
    print(f"=" * 60)
    print(f"完成!")
    print(f"  总天数: {total_days}")
    print(f"  总K线: {total_bars}")
    print(f"  错误: {errors}")
    print(f"  保存目录: {KLINE_DIR}")
    print(f"=" * 60)


if __name__ == '__main__':
    main()
