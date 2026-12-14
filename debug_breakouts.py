# Debug: check if ANY breakouts happen at all
import json, os, sys
sys.path.insert(0, r'D:\qqq-trading-system-main')
from backtest_2year import *
import numpy as np

data_dir = r'D:\qqq-trading-system-main\data\klines'
fp = os.path.join(data_dir, 'QQQ_2025-06-12.json')
with open(fp, 'r', encoding='utf-8-sig') as f:
    raw = json.load(f)

bars = []
for b in raw:
    if b.get('volume', 0) <= 0:
        continue
    ts = b.get('timestamp') or b.get('time')
    if not ts:
        continue
    et_h, et_m = beijing_to_et_hour_min(ts)
    et_min = et_h * 60 + et_m
    if 9*60+28 <= et_min <= 16*60+2:
        bars.append({
            'open': float(b['open']),
            'high': float(b['high']),
            'low': float(b['low']),
            'close': float(b['close']),
            'volume': int(b['volume']),
            'et_minutes': et_min,
        })

bars.sort(key=lambda x: x['et_minutes'])
print(f'Loaded {len(bars)} bars')

# Build close/high/low arrays
closes = []
highs_arr = []
lows_arr = []

breakouts = 0
for i, bar in enumerate(bars):
    closes.append(bar['close'])
    highs_arr.append(bar['high'])
    lows_arr.append(bar['low'])
    
    if i < 3:
        continue
    
    et_min = bar['et_minutes']
    if et_min < 9*60+35:
        continue
    
    # Use lookback 3
    lb = 3
    recent_bars = bars[i-lb:i]  # Previous 3 bars (not including current)
    upper = max(c['high'] for c in recent_bars)
    lower = min(c['low'] for c in recent_bars)
    
    price = bar['close']
    gap_up = (price - upper) / upper if upper > 0 else 999
    gap_dn = (lower - price) / lower if lower > 0 else 999
    
    if price > upper:
        breakouts += 1
        print(f'  ET {et_min//60:02d}:{et_min%60:02d} BREAKOUT UP! price={price:.2f} > upper={upper:.2f} gap={gap_up*100:.3f}%')
    elif price < lower:
        breakouts += 1
        print(f'  ET {et_min//60:02d}:{et_min%60:02d} BREAKOUT DOWN! price={price:.2f} < lower={lower:.2f} gap={gap_dn*100:.3f}%')

print(f'\nTotal breakouts found: {breakouts}')
print(f'Max gap setting: {0.005 * 1.0}')
