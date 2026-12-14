# Debug data time coverage
import json, os

data_dir = r'D:\qqq-trading-system-main\data\klines'
fp = os.path.join(data_dir, 'QQQ_2024-06-21.json')
with open(fp, 'r', encoding='utf-8-sig') as f:
    data = json.load(f)

nonzero = [d for d in data if d['volume'] > 0]
print(f'Total bars: {len(data)}, Non-zero: {len(nonzero)}')

# All nonzero timestamps
times = [d['timestamp'] for d in nonzero]
print(f'First: {times[0]}')
print(f'Last: {times[-1]}')

# Check if data extends past midnight Beijing (after 00:00 next day = after 12:00 ET)
for d in nonzero:
    ts = d['timestamp']
    h = int(ts[11:13])
    if h < 12:  # Next day Beijing time
        print(f'Past midnight Beijing: {ts} close={d["close"]}')
        break

# Count bars by ET hour
from backtest_2year import beijing_to_et_hour_min
et_hours = {}
for d in nonzero:
    et_h, et_m = beijing_to_et_hour_min(d['timestamp'])
    et_hours[et_h] = et_hours.get(et_h, 0) + 1
for h in sorted(et_hours.keys()):
    print(f'  ET {h:02d}:xx - {et_hours[h]} bars')

# Check another day
fp2 = os.path.join(data_dir, 'QQQ_2025-01-02.json')
if os.path.exists(fp2):
    with open(fp2, 'r', encoding='utf-8-sig') as f:
        data2 = json.load(f)
    nonzero2 = [d for d in data2 if d['volume'] > 0]
    times2 = [d['timestamp'] for d in nonzero2]
    print(f'\n2025-01-02: {len(nonzero2)} bars, {times2[0]} ~ {times2[-1]}')
    et_hours2 = {}
    for d in nonzero2:
        et_h, et_m = beijing_to_et_hour_min(d['timestamp'])
        et_hours2[et_h] = et_hours2.get(et_h, 0) + 1
    for h in sorted(et_hours2.keys()):
        print(f'  ET {h:02d}:xx - {et_hours2[h]} bars')
