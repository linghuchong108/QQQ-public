# Debug script to check data format
import json, os

data_dir = r'D:\qqq-trading-system-main\data\klines'
# Check first file
fp = os.path.join(data_dir, 'QQQ_2024-06-21.json')
with open(fp, 'r', encoding='utf-8-sig') as f:
    data = json.load(f)

print(f'Total bars: {len(data)}')
nonzero = [d for d in data if d['volume'] > 0]
print(f'Non-zero volume bars: {len(nonzero)}')

if nonzero:
    print(f'First nonzero: {nonzero[0]}')
    print(f'Last nonzero: {nonzero[-1]}')

# Check time distribution for first 50 nonzero bars
from datetime import datetime
for d in nonzero[:10]:
    ts = d['timestamp']
    dt = datetime.strptime(ts, '%Y-%m-%d %H:%M:%S')
    # Beijing time -> approximate ET: subtract 12 or 13 hours
    et_approx = dt.hour - 12
    if et_approx < 0:
        et_approx += 24
    print(f'  {ts} (approx ET {et_approx}:{dt.minute:02d}) close={d["close"]} vol={d["volume"]}')

# Test the backtester with debug
from backtest_2year import beijing_to_et_hour_min
for d in nonzero[:10]:
    ts = d['timestamp']
    et_h, et_m = beijing_to_et_hour_min(ts)
    print(f'  {ts} -> ET {et_h:02d}:{et_m:02d}')
