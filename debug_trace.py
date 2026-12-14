# Minimal backtest trace for one day
import json, os, sys
sys.path.insert(0, r'D:\qqq-trading-system-main')
from backtest_2year import *
import numpy as np

# Load settings
with open(r'D:\qqq-trading-system-main\settings.json', 'r', encoding='utf-8-sig') as f:
    settings = json.load(f)

bt = Backtester(settings)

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

# Monkey-patch to add debug
orig_check = bt._check_breakout
def debug_check(bar, et_min):
    if bt.position:
        print(f'  [DBG] skip: has position')
        return
    if not bt._in_0dte_window(et_min):
        print(f'  [DBG] skip: not in window ({et_min})')
        return
    if not bt._can_open(et_min):
        print(f'  [DBG] skip: cannot open (consec_losses={bt.consecutive_losses})')
        return
    
    rsi = bt.rsi_calc.update(bt.engine.closes)
    if rsi > bt.rsi_ob or rsi < bt.rsi_os:
        print(f'  [DBG] skip: RSI={rsi:.1f} (ob={bt.rsi_ob} os={bt.rsi_os})')
        return
    
    regime_params = bt.engine.get_regime_params()
    regime = regime_params['regime']
    lb = regime_params['lookback']
    cs = bt.engine.bars
    
    if len(cs) < lb + 1:
        print(f'  [DBG] skip: not enough bars ({len(cs)} < {lb+1})')
        return
    
    entry_price = bar['close']
    upper = max(c['high'] for c in cs[-lb-1:-1])
    lower = min(c['low'] for c in cs[-lb-1:-1])
    
    gap_up = (entry_price - upper) / upper if upper > 0 else 999
    gap_dn = (lower - entry_price) / lower if lower > 0 else 999
    max_gap = bt.max_gap * regime_params['gap_mult']
    
    sig_dir = None
    if entry_price > upper and gap_up < max_gap:
        sig_dir = 'call'
    elif entry_price < lower and gap_dn < max_gap:
        sig_dir = 'put'
    
    if not sig_dir:
        return
    
    # Check core filters
    mom_ok = (bar['close'] >= bar['open']) if sig_dir == 'call' else (bar['close'] <= bar['open'])
    vh = bt.engine.volumes
    vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
    vol_ok = bar['volume'] >= vol_avg * regime_params['vol_mult'] if vol_avg > 0 else True
    cur_body = abs(bar['close'] - bar['open']) / bar['open'] if bar['open'] else 0
    body_ok = cur_body >= regime_params['min_body']
    
    if not (mom_ok and vol_ok and body_ok):
        fails = []
        if not mom_ok: fails.append('mom')
        if not vol_ok: fails.append(f'vol({bar["volume"]}/{vol_avg*regime_params["vol_mult"]:.0f})')
        if not body_ok: fails.append(f'body({cur_body*100:.4f}%)')
        print(f'  [DBG] {sig_dir} @{entry_price:.2f} core FAIL: {", ".join(fails)}')
        return
    
    # Check preloaded
    pre_ok, pre_filters, bonus_count = bt.engine.check_preloaded(sig_dir, regime=regime)
    preloaded_pass = regime_params['preloaded_pass']
    if bonus_count < preloaded_pass:
        print(f'  [DBG] {sig_dir} @{entry_price:.2f} preloaded FAIL: {bonus_count}/{preloaded_pass}')
        return
    
    # Signal score
    sig_score = bt._calculate_signal_score(sig_dir, bar, vol_avg, regime, bonus_count, True,
                                           pre_filters.get('vwap',{}).get('ok',False),
                                           pre_filters.get('macd',{}).get('ok',False))
    min_score = bt.min_signal_score_put if sig_dir == 'put' else bt.min_signal_score_call
    dyn_cfg = bt.dynamic_threshold_cfg
    if dyn_cfg.get('enabled', False):
        dyn_score = dyn_cfg.get(regime)
        if dyn_score is not None:
            min_score = min(min_score, dyn_score)
    
    if sig_score < min_score:
        print(f'  [DBG] {sig_dir} @{entry_price:.2f} score FAIL: {sig_score} < {min_score}')
        return
    
    print(f'  [DBG] {sig_dir} @{entry_price:.2f} ALL PASS! regime={regime} score={sig_score} >= {min_score}')
    # Call original to actually open position
    orig_check(bar, et_min)
    if bt.position:
        print(f'  [DBG] POSITION OPENED!')

bt._check_breakout = debug_check

bt._process_day('2025-06-12', bars)
print(f'\nTotal trades: {len(bt.trades)}')
for t in bt.trades:
    print(f'  {t.direction} {t.signal_type} entry={t.entry_stock:.2f} exit={t.exit_stock:.2f} pnl=${t.pnl_usd:.0f} reason={t.exit_reason}')
