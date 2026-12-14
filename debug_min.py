# Minimal test - directly call process_day with debug
import json, os, sys
sys.path.insert(0, r'D:\qqq-trading-system-main')
from backtest_2year import *
import numpy as np

with open(r'D:\qqq-trading-system-main\settings.json', 'r', encoding='utf-8-sig') as f:
    settings = json.load(f)

bt = Backtester(settings)

# Print key params
print(f'rsi_ob={bt.rsi_ob}, rsi_os={bt.rsi_os}')
print(f'max_gap={bt.max_gap}')
print(f'start_et={bt.start_et}, end_et={bt.end_et}')
print(f'dynamic_threshold={bt.dynamic_threshold_cfg}')
print(f'min_signal_score_call={bt.min_signal_score_call}')
print(f'min_signal_score_put={bt.min_signal_score_put}')
print(f'no_open_after={bt.no_open_after}')
print(f'consecutive_losses={bt.consecutive_losses}')

# Load 2025-06-12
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
            'date': '2025-06-12',
        })

bars.sort(key=lambda x: x['et_minutes'])
print(f'\nLoaded {len(bars)} bars')

# Directly process and count what happens
bt.engine.reset_day()
bt.rsi_calc.reset()
bt.reversal_fired['2025-06-12'] = False

bars_in_window = 0
bars_with_enough_data = 0
breakouts_detected = 0

for bar in bars:
    bt.total_bars_processed += 1
    bt.engine.update(bar)
    et_min = bar['et_minutes']
    
    if et_min < bt.start_et:
        continue
    if et_min > bt.end_et:
        continue
    
    bars_in_window += 1
    
    cs = bt.engine.bars
    regime_params = bt.engine.get_regime_params()
    lb = regime_params['lookback']
    
    if len(cs) < lb + 1:
        continue
    
    bars_with_enough_data += 1
    
    # Check breakout
    entry_price = bar['close']
    upper = max(c['high'] for c in cs[-lb-1:-1])
    lower = min(c['low'] for c in cs[-lb-1:-1])
    
    gap_up = (entry_price - upper) / upper if upper > 0 else 999
    gap_dn = (lower - entry_price) / lower if lower > 0 else 999
    max_gap_val = bt.max_gap * regime_params['gap_mult']
    
    sig_dir = None
    if entry_price > upper and gap_up < max_gap_val:
        sig_dir = 'call'
    elif entry_price < lower and gap_dn < max_gap_val:
        sig_dir = 'put'
    
    if sig_dir:
        breakouts_detected += 1
        if breakouts_detected <= 5:
            print(f'  Breakout #{breakouts_detected}: ET {et_min//60:02d}:{et_min%60:02d} {sig_dir} @{entry_price:.2f}')

print(f'\nbars_in_window={bars_in_window}')
print(f'bars_with_enough_data={bars_with_enough_data}')
print(f'breakouts_detected={breakouts_detected}')
print(f'bt.position={bt.position}')
print(f'bt.trades={len(bt.trades)}')
