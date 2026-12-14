"""获取6月12日完整K线数据"""
import os
import json
from datetime import datetime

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

config = Config.from_apikey_env()
quote_ctx = QuoteContext(config)

print("="*80)
print("获取6月12日完整K线 (使用 history_candlesticks_by_date)")
print("="*80)

try:
    from datetime import date
    start = date(2026, 6, 12)
    end = date(2026, 6, 12)
    
    print(f"\n目标日期: 2026-06-12")
    print(f"调用 history_candlesticks_by_date...")
    
    candles = quote_ctx.history_candlesticks_by_date(
        "QQQ.US", Period.Min_1, AdjustType.NoAdjust,
        start=start, end=end, trade_sessions=TradeSessions.All
    )
    
    print(f"返回: {len(candles)} 根K线")
    
    if candles:
        print(f"时间范围: {candles[0].timestamp} ~ {candles[-1].timestamp}")
        
        # 输出全部K线
        print(f"\n{'序号':>4} {'时间':>22} {'开盘':>8} {'最高':>8} {'最低':>8} {'收盘':>8} {'成交量':>10}")
        print("-"*85)
        for i, c in enumerate(candles):
            print(f"{i:4d} {str(c.timestamp):>22} {float(c.open):>8.2f} {float(c.high):>8.2f} {float(c.low):>8.2f} {float(c.close):>8.2f} {int(c.volume):>10}")
        
        # 统计
        opens = [float(c.open) for c in candles]
        highs = [float(c.high) for c in candles]
        lows = [float(c.low) for c in candles]
        closes = [float(c.close) for c in candles]
        volumes = [int(c.volume) for c in candles]
        
        print(f"\n统计:")
        print(f"  K线数: {len(candles)}")
        print(f"  开盘: ${opens[0]:.2f}")
        print(f"  收盘: ${closes[-1]:.2f}")
        print(f"  最高: ${max(highs):.2f}")
        print(f"  最低: ${min(lows):.2f}")
        print(f"  振幅: {(max(highs)-min(lows))/opens[0]*100:.2f}%")
        print(f"  涨跌: {(closes[-1]-opens[0])/opens[0]*100:.2f}%")
        print(f"  平均成交量: {sum(volumes)/len(volumes):.0f}")
        
        # 保存
        data = [{
            'timestamp': str(c.timestamp),
            'open': float(c.open), 'high': float(c.high),
            'low': float(c.low), 'close': float(c.close),
            'volume': int(c.volume)
        } for c in candles]
        with open('D:/qqq-trading-system-main/data/klines/QQQ_2026-06-12_full.json', 'w') as f:
            json.dump(data, f, indent=2)
        print(f"\n已保存到 data/klines/QQQ_2026-06-12_full.json")
    else:
        print("\n[WARN] API返回空数据")
        
except Exception as e:
    print(f"错误: {e}")
    import traceback
    traceback.print_exc()
