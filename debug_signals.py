# Debug: trace signal detection for one day
import json, os, sys
sys.path.insert(0, r'D:\qqq-trading-system-main')

from backtest_2year import *

def et_hm(m):
    return f'{m//60:02d}:{m%60:02d}'

# Load settings
with open(r'D:\qqq-trading-system-main\settings.json', 'r', encoding='utf-8-sig') as f:
    settings = json.load(f)

# Load one day of data
data_dir = r'D:\qqq-trading-system-main\data\klines'
fp = os.path.join(data_dir, 'QQQ_2025-06-12.json')
with open(fp, 'r', encoding='utf-8-sig') as f:
    raw = json.load(f)

# Parse bars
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
print(f'Loaded {len(bars)} bars for 2025-06-12')

# Create backtester
bt = Backtester(settings)
bt.engine.reset_day()
bt.rsi_calc.reset()

# Process bars, tracing signal detection
for i, bar in enumerate(bars):
    bt.engine.update(bar)
    bt.total_bars_processed += 1
    
    et_min = bar['et_minutes']
    if et_min < bt.start_et:
        continue
    
    # Check breakout conditions
    regime_params = bt.engine.get_regime_params()
    regime = regime_params['regime']
    lb = regime_params['lookback']
    
    cs = bt.engine.bars
    if len(cs) < lb + 1:
        continue
    
    entry_price = bar['close']
    upper = max(c['high'] for c in cs[-lb-1:-1])
    lower = min(c['low'] for c in cs[-lb-1:-1])
    
    gap_up = (entry_price - upper) / upper if upper > 0 else 999
    gap_dn = (lower - entry_price) / lower if lower > 0 else 999
    max_gap_val = bt.max_gap * regime_params['gap_mult']
    
    # Check each filter
    if entry_price > upper and gap_up < max_gap_val:
        sig_dir = 'call'
    elif entry_price < lower and gap_dn < max_gap_val:
        sig_dir = 'put'
    else:
        continue
    
    # We have a potential breakout! Let's trace why it's rejected
    mom_ok = (bar['close'] >= bar['open']) if sig_dir == 'call' else (bar['close'] <= bar['open'])
    vh = bt.engine.volumes
    vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
    vol_ok = bar['volume'] >= vol_avg * regime_params['vol_mult'] if vol_avg > 0 else True
    cur_body = abs(bar['close'] - bar['open']) / bar['open'] if bar['open'] else 0
    body_ok = cur_body >= regime_params['min_body']
    
    # Preloaded
    pre_ok, pre_filters, bonus_count = bt.engine.check_preloaded(sig_dir, regime=regime)
    preloaded_pass = regime_params['preloaded_pass']
    
    # RSI
    rsi = bt.rsi_calc.update(bt.engine.closes)
    
    status = 'PASS' if (mom_ok and vol_ok and body_ok and bonus_count >= preloaded_pass and rsi <= bt.rsi_ob and rsi >= bt.rsi_os) else 'FAIL'
    
    if et_min <= 15*60+50:
        fail_reasons = []
        if not mom_ok: fail_reasons.append('mom')
        if not vol_ok: fail_reasons.append(f'vol({bar["volume"]}/{vol_avg*regime_params["vol_mult"]:.0f})')
        if not body_ok: fail_reasons.append(f'body({cur_body*100:.4f}%)')
        if bonus_count < preloaded_pass: fail_reasons.append(f'pre({bonus_count}/{preloaded_pass})')
        if rsi > bt.rsi_ob: fail_reasons.append(f'rsi_ob({rsi:.1f})')
        if rsi < bt.rsi_os: fail_reasons.append(f'rsi_os({rsi:.1f})')
        
        if status == 'FAIL':
            print(f'  ET {et_hm(et_min)} {sig_dir:4s} @{entry_price:.2f} | '
                  f'upper={upper:.2f} lower={lower:.2f} | '
                  f'gap={gap_up*100:.3f}/{gap_dn*100:.3f}% | '
                  f'regime={regime} lb={lb} | '
                  f'FAIL: {", ".join(fail_reasons)}')
        else:
            print(f'  ET {et_hm(et_min)} {sig_dir:4s} @{entry_price:.2f} | '
                  f'PASS! regime={regime} score would be calculated')
