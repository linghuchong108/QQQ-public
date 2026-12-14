#!/usr/bin/env python3
"""Alpha v2 backtest - uses backtest_2year's proven data loading"""
import sys, os, json, time as _time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Use backtest_2year's proven data loading
from backtest_2year import beijing_to_et_hour_min, beijing_to_et_date
from collections import defaultdict
import numpy as np

from src.alpha import CompressionEngine, TriggerDetector
from config_manager import ConfigManager

cm = ConfigManager()
ac = cm._config.get('alpha_v2', {})
COMP_TH = ac.get('compression_threshold', 75.0)
LEAD_MIN = ac.get('lead_score_min', 70.0)
POS_MULT = ac.get('alpha_position_mult', 0.5)
ACCEL_W = ac.get('trigger_acceleration_window', 3)
VOL_BURST = ac.get('trigger_volume_burst_mult', 3.0)

START_MIN = 9*60+35; END_MIN = 15*60+50
TRAIL_ACT = 0.001; TRAIL_DROP = 0.0005
TIME_STOP = 15; HARD_STOP = -0.003

# K-line backtest requires relaxed params (K-lines != real ticks)
BT_COMP_TH = 70.0   # 65→70: tighter compression quality
BT_LEAD_MIN = 58.0  # 60→58: slightly more permissive
BT_ACCEL_W = 2
BT_VOL_BURST = 1.5
BT_CONF = 0.35
BT_MAX_EP = 85.0     # 80→85: less aggressive anti-chasing

def load_all_days(data_dir):
    """Exact same logic as backtest_2year.run()"""
    files = sorted([f for f in os.listdir(data_dir) if f.startswith('QQQ_') and f.endswith('.json')])
    et_days = defaultdict(list)
    for f in files:
        try:
            raw = json.load(open(os.path.join(data_dir, f), 'r', encoding='utf-8-sig'))
        except: continue
        if not raw: continue
        for b in raw:
            if b.get('volume', 0) <= 0: continue
            ts = b.get('timestamp') or b.get('time')
            if not ts: continue
            et_h, et_m = beijing_to_et_hour_min(ts)
            et_min = et_h * 60 + et_m
            if not (9*60+28 <= et_min <= 16*60+2): continue
            et_date = beijing_to_et_date(ts)
            bar = {'open': float(b['open']), 'high': float(b['high']),
                   'low': float(b['low']), 'close': float(b['close']),
                   'volume': int(b['volume']), 'et_minutes': et_min}
            et_days[et_date].append(bar)
    for d in et_days:
        et_days[d].sort(key=lambda x: x['et_minutes'])
    return et_days

def calc_lead(comp_score, vwap, price, closes, s_h, s_l):
    cs = comp_score
    if vwap > 0:
        d = abs(price-vwap)/vwap
        vs = 100 if d<=0.001 else 80 if d<=0.002 else 50 if d<=0.003 else 20 if d<=0.005 else 0
    else: vs = 50
    if len(closes) >= 3:
        r3 = closes[-3:]
        sl = [(r3[i]-r3[i-1])/r3[i-1] for i in range(1,len(r3)) if r3[i-1]>0]
        inc = len(sl)>=2 and all(sl[i]>sl[i-1] for i in range(1,len(sl)))
        dec = len(sl)>=2 and all(sl[i]<sl[i-1] for i in range(1,len(sl)))
        as_ = 80 if inc or dec else 30
    else: as_ = 30
    if s_h > s_l:
        p = (price-s_l)/(s_h-s_l)
        ls = 100 if 0.15<=p<=0.85 else 70 if 0.1<=p<=0.9 else 40 if 0.05<=p<=0.95 else 10
    else: ls = 50
    return cs*0.4 + vs*0.2 + as_*0.2 + ls*0.2

def sim_day(bars):
    ce = CompressionEngine(contraction_threshold=BT_COMP_TH)
    td = TriggerDetector(acceleration_window=BT_ACCEL_W, volume_burst_mult=BT_VOL_BURST,
                         cooldown_seconds=30, min_confidence=BT_CONF)
    closes = []; s_h = 0; s_l = float('inf')
    vw_tp = 0.0; vw_vol = 0
    pos = None; trades = []

    for i, c in enumerate(bars):
        price = c['close']; closes.append(price)
        s_h = max(s_h, c['high']); s_l = min(s_l, c['low']); em = c['et_minutes']
        tp = (c['high']+c['low']+c['close'])/3
        vw_tp += tp*c['volume']; vw_vol += c['volume']
        vwap = vw_tp/vw_vol if vw_vol>0 else price
        sma = np.mean(closes[-20:]) if len(closes)>=20 else price

        # Position mgmt
        if pos:
            g = (price-pos['ep'])/pos['ep'] if pos['d']=='call' else (pos['ep']-price)/pos['ep']
            pos['mf'] = max(pos['mf'], g)
            if pos['mf'] > TRAIL_ACT:
                trail = pos['ep']*(1+pos['mf']-TRAIL_DROP) if pos['d']=='call' else pos['ep']*(1-pos['mf']+TRAIL_DROP)
                if (pos['d']=='call' and price<trail) or (pos['d']=='put' and price>trail):
                    trades.append(mk(pos,price,g,'trail',i))
                    pos=None; continue
            if g < HARD_STOP:
                trades.append(mk(pos,price,g,'hard',i)); pos=None; continue
            if i-pos['ei'] >= TIME_STOP:
                trades.append(mk(pos,price,g,'time',i)); pos=None; continue
            continue

        if em < START_MIN or em > END_MIN: continue

        # Use bar-level trigger for K-line backtest
        # (Tick-level TriggerDetector requires sub-second data)
        direction = None
        if c['close'] > c['open'] and c['volume'] > np.mean([b['volume'] for b in bars[max(0,i-10):i+1]]) * 1.2:
            direction = 'call'
        elif c['close'] < c['open'] and c['volume'] > np.mean([b['volume'] for b in bars[max(0,i-10):i+1]]) * 1.2:
            direction = 'put'
        if not direction: continue

        # Comp check
        if i < 14: continue
        comp = ce.evaluate(bars=bars[max(0,i-19):i+1], closes=closes[max(0,i-19):i+1], sma20=sma)
        if not comp.armed: continue

        lead = calc_lead(comp.score, vwap, price, closes, s_h, s_l)
        if lead < BT_LEAD_MIN: continue

        if i >= 10:
            lb = bars[max(0,i-10):i]
            ph = max(k['high'] for k in lb); pl = min(k['low'] for k in lb)
            ep = (price-pl)/(ph-pl)*100 if ph>pl else 50
        else: ep = 50

        if ep > BT_MAX_EP: continue  # Anti-chasing filter

        pos = {'d': direction, 'ep': price, 'ei': i, 'mf': 0.0,
               'epct': round(ep,1), 'lead': round(lead,1), 'comp': round(comp.score,1)}

    if pos:
        lp = bars[-1]['close']
        g = (lp-pos['ep'])/pos['ep'] if pos['d']=='call' else (pos['ep']-lp)/pos['ep']
        trades.append(mk(pos,lp,g,'eod',len(bars)-1))
    return trades

def mk(pos, exit_price, pnl, reason, exit_idx):
    return {'dir': pos['d'], 'entry': pos['ep'], 'exit': exit_price,
            'pnl_pct': round(pnl*100,3), 'epct': pos.get('epct'),
            'lead': pos.get('lead'), 'comp': pos.get('comp'),
            'mfe': round(pos.get('mf',0)*100,3),
            'bars': exit_idx-pos.get('ei',0), 'reason': reason}

if __name__ == '__main__':
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'klines')
    print("=" * 60); print("  ALPHA v2 BACKTEST v2"); print("=" * 60)
    print(f"Loading {data_dir}...")
    t0 = _time.time()
    et_days = load_all_days(data_dir)
    sd = sorted(et_days.keys())
    print(f"{len(sd)} ET trading days, {sum(len(v) for v in et_days.values()):,} bars")
    print(f"Range: {sd[0]} ~ {sd[-1]}")

    all_t = []
    for di, ds in enumerate(sd):
        bars = et_days[ds]
        if len(bars) < 30: continue
        trades = sim_day(bars)
        for t in trades: t['date'] = ds
        all_t.extend(trades)
        if (di+1) % 100 == 0:
            print(f"  [{di+1}/{len(sd)}] {ds} trades={len(all_t)}")

    print(f"\nElapsed: {_time.time()-t0:.1f}s | Total trades: {len(all_t)}")

    if not all_t:
        print("NO TRADES. Diagnosing...")
        # Quick diagnose on sample days
        for ds in sd[:3] + sd[len(sd)//2:len(sd)//2+3]:
            bars = et_days[ds]
            if len(bars) < 30: continue
            ce = CompressionEngine(contraction_threshold=BT_COMP_TH)
            td = TriggerDetector(acceleration_window=BT_ACCEL_W, volume_burst_mult=BT_VOL_BURST,
                                 cooldown_seconds=30, min_confidence=BT_CONF)
            closes=[c['close'] for c in bars]
            trig_count = comp_armed = lead_ok = 0
            for i, c in enumerate(bars):
                td.on_tick(c['close'], c['volume'])
                trig = td.evaluate(c['close'], 0)
                if trig.active: trig_count += 1
                if i >= 14:
                    sma = np.mean(closes[max(0,i-19):i+1])
                    comp = ce.evaluate(bars=bars[max(0,i-19):i+1], closes=closes[max(0,i-19):i+1], sma20=sma)
                    if comp.armed: comp_armed += 1
            print(f"  {ds}: bars={len(bars)} trig={trig_count} comp_armed={comp_armed}")
        sys.exit(0)

    pnls = [t['pnl_pct'] for t in all_t]
    wins = [p for p in pnls if p>0]
    eps = [t['epct'] for t in all_t if t.get('epct') is not None]
    avg_ep = np.mean(eps) if eps else 50

    print(); print("=" * 60); print("  RESULTS"); print("=" * 60)
    print(f"  Trades: {len(all_t)}")
    print(f"  Win: {len(wins)/len(all_t)*100:.1f}%")
    print(f"  Avg PnL: {np.mean(pnls):.3f}%")
    print(f"  Total PnL: {sum(pnls)*POS_MULT:.2f}%")
    print(f"  Avg Entry Percentile: {avg_ep:.1f}%")
    print(f"    >75%: {sum(1 for e in eps if e>75)/max(len(eps),1)*100:.1f}%")
    print(f"    40-60%: {sum(1 for e in eps if 40<=e<=60)/max(len(eps),1)*100:.1f}%")

    json.dump({'trades': len(all_t), 'win_rate': round(len(wins)/len(all_t)*100,1),
               'avg_pnl': round(np.mean(pnls),3), 'avg_ep': round(avg_ep,1),
               'ep_above_75': round(sum(1 for e in eps if e>75)/max(len(eps),1)*100,1)},
              open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backtest_alpha_v2.json'), 'w'), indent=2)
