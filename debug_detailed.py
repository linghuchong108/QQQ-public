# Detailed debug of signal detection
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

# Load settings
with open(r'D:\qqq-trading-system-main\settings.json', 'r', encoding='utf-8-sig') as f:
    settings = json.load(f)

bt = Backtester(settings)
bt.engine.reset_day()
bt.rsi_calc.reset()

breakouts_found = 0
filters_failed = {'mom': 0, 'vol': 0, 'body': 0, 'preloaded': 0, 'rsi': 0, 'vwap': 0, 'price_pos': 0, 'pullback': 0}
signals_passed = 0

for i, bar in enumerate(bars):
    bt.engine.update(bar)
    bt.total_bars_processed += 1
    
    et_min = bar['et_minutes']
    if et_min < 9*60+35:
        continue
    if et_min > 15*60+50:
        continue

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
    
    sig_dir = None
    if entry_price > upper and gap_up < max_gap_val:
        sig_dir = 'call'
    elif entry_price < lower and gap_dn < max_gap_val:
        sig_dir = 'put'
    
    if not sig_dir:
        continue
    
    breakouts_found += 1
    
    # Check filters
    mom_ok = (bar['close'] >= bar['open']) if sig_dir == 'call' else (bar['close'] <= bar['open'])
    if not mom_ok:
        filters_failed['mom'] += 1
        continue
    
    vh = bt.engine.volumes
    vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
    vol_ok = bar['volume'] >= vol_avg * regime_params['vol_mult'] if vol_avg > 0 else True
    if not vol_ok:
        filters_failed['vol'] += 1
        continue
    
    cur_body = abs(bar['close'] - bar['open']) / bar['open'] if bar['open'] else 0
    body_ok = cur_body >= regime_params['min_body']
    if not body_ok:
        filters_failed['body'] += 1
        continue
    
    # VWAP deviation
    if bt.engine.vwap > 0:
        vwap_dev = abs(entry_price - bt.engine.vwap) / bt.engine.vwap
        if vwap_dev > bt.max_vwap_dev:
            if (sig_dir == 'call' and entry_price > bt.engine.vwap) or \
               (sig_dir == 'put' and entry_price < bt.engine.vwap):
                filters_failed['vwap'] += 1
                continue
    
    # Price position
    if bt.engine.session_high > bt.engine.session_low:
        price_pos = (entry_price - bt.engine.session_low) / (bt.engine.session_high - bt.engine.session_low)
        pp_cfg = bt.price_position_cfg
        if sig_dir == 'call':
            max_long = pp_cfg.get(regime, {}).get('max_long', 0.85)
            if price_pos > max_long:
                filters_failed['price_pos'] += 1
                continue
        if sig_dir == 'put':
            min_short = pp_cfg.get(regime, {}).get('min_short', 0.15)
            if price_pos < min_short:
                filters_failed['price_pos'] += 1
                continue
    
    # Pullback (trending)
    if regime_params['pullback']:
        recent_3 = cs[-3:] if len(cs) >= 3 else cs
        if sig_dir == 'call':
            consec_bull = sum(1 for b2 in recent_3 if b2['close'] >= b2['open'])
            if consec_bull < 3:
                prev = cs[-2] if len(cs) >= 2 else None
                if prev and prev['close'] > prev['open']:
                    filters_failed['pullback'] += 1
                    continue
        elif sig_dir == 'put':
            consec_bear = sum(1 for b2 in recent_3 if b2['close'] <= b2['open'])
            if consec_bear < 3:
                prev = cs[-2] if len(cs) >= 2 else None
                if prev and prev['close'] < prev['open']:
                    filters_failed['pullback'] += 1
                    continue
    
    # Preloaded
    pre_ok, pre_filters, bonus_count = bt.engine.check_preloaded(sig_dir, regime=regime)
    preloaded_pass = regime_params['preloaded_pass']
    if bonus_count < preloaded_pass:
        filters_failed['preloaded'] += 1
        continue
    
    # RSI
    rsi = bt.rsi_calc.update(bt.engine.closes)
    if rsi > bt.rsi_ob or rsi < bt.rsi_os:
        filters_failed['rsi'] += 1
        continue
    
    signals_passed += 1
    print(f'  SIGNAL PASSED! ET {et_min//60:02d}:{et_min%60:02d} {sig_dir} @{entry_price:.2f} regime={regime} bonus={bonus_count}/{preloaded_pass} rsi={rsi:.1f}')

print(f'\nBreakouts found: {breakouts_found}')
print(f'Signals passed all filters: {signals_passed}')
print(f'Filters failed breakdown:')
for k, v in filters_failed.items():
    print(f'  {k}: {v}')
