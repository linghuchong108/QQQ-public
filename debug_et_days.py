# Debug: Check how ET trading days map to file dates
import json, os
from datetime import datetime, timedelta, timezone

data_dir = r'D:\qqq-trading-system-main\data\klines'
files = sorted([f for f in os.listdir(data_dir) if f.endswith('.json')])

def is_edt(dt):
    year = dt.year
    march_first = datetime(year, 3, 1, tzinfo=timezone.utc)
    dst_start = march_first + timedelta(days=(6 - march_first.weekday()) % 7 + 7)
    nov_first = datetime(year, 11, 1, tzinfo=timezone.utc)
    dst_end = nov_first + timedelta(days=(6 - nov_first.weekday()) % 7)
    return dst_start <= dt.replace(tzinfo=timezone.utc) < dst_end

TZ_BEIJING = timezone(timedelta(hours=8))

def beijing_to_et(ts_str):
    dt = datetime.strptime(ts_str, '%Y-%m-%d %H:%M:%S')
    dt_utc = dt.replace(tzinfo=TZ_BEIJING).astimezone(timezone.utc)
    offset = -4 if is_edt(dt_utc) else -5
    et_dt = dt_utc + timedelta(hours=offset)
    return et_dt

# Process all files, group by ET date
et_day_bars = {}
for f in files:
    fp = os.path.join(data_dir, f)
    with open(fp, 'r', encoding='utf-8-sig') as fh:
        data = json.load(fh)
    for d in data:
        if d['volume'] <= 0:
            continue
        ts = d.get('timestamp') or d.get('time')
        if not ts:
            continue
        et_dt = beijing_to_et(ts)
        et_date = et_dt.strftime('%Y-%m-%d')
        et_min = et_dt.hour * 60 + et_dt.minute
        if et_date not in et_day_bars:
            et_day_bars[et_date] = 0
        if 9*60+28 <= et_min <= 16*60+2:
            et_day_bars[et_date] += 1

# Show first 20 ET dates with bar counts
for i, (date, count) in enumerate(sorted(et_day_bars.items())):
    if i >= 20:
        break
    print(f'{date}: {count} market-hour bars')

print(f'\nTotal ET trading days: {len(et_day_bars)}')
print(f'Avg bars per day: {sum(et_day_bars.values())/len(et_day_bars):.0f}')

# Check a specific day
sample_date = '2024-06-21'
if sample_date in et_day_bars:
    print(f'\n{sample_date}: {et_day_bars[sample_date]} bars')
