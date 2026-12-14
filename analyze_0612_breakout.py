"""
最终分析：检查6月12日的突破信号条件
"""
import json
import numpy as np

# 加载K线数据
with open('D:/qqq-trading-system-main/data/klines/QQQ_2026-06-12_full.json', 'r') as f:
    all_candles = json.load(f)

# 筛选美股交易时段
us_session = []
for c in all_candles:
    ts = c['timestamp']
    hour = int(ts.split(' ')[1].split(':')[0])
    minute = int(ts.split(' ')[1].split(':')[1])
    time_val = hour * 60 + minute
    if (time_val >= 21*60+30) or (time_val <= 4*60):
        us_session.append(c)

print("="*80)
print("突破信号条件分析 - 2026-06-12")
print("="*80)

# 策略参数
CFG = {
    'max_gap': 0.002,  # 0.2% 最大突破距离
    'vol_mult': 0.5,
    'min_body': 0.0002,
    'rsi_period': 14,
    'rsi_overbought': 80,
    'rsi_oversold': 25,
    'min_signal_score_call': 85,
    'min_signal_score_put': 55,
}

def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains = []
    losses = []
    for i in range(len(closes)-period, len(closes)):
        change = closes[i] - closes[i-1]
        if change > 0:
            gains.append(change)
            losses.append(0)
        else:
            gains.append(0)
            losses.append(abs(change))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

# 分析突破信号
breakout_signals = []
breakout_stats = {
    'total_bars': 0,
    'call_breakout': 0,
    'put_breakout': 0,
    'no_breakout': 0,
    'breakout_but_rejected': 0,
    'reasons': {},
}

for i in range(4, len(us_session)):
    bar = us_session[i]
    close = bar['close']
    open_ = bar['open']
    high = bar['high']
    low = bar['low']
    volume = bar['volume']
    
    breakout_stats['total_bars'] += 1
    
    # 动态lookback (默认3根)
    lb = 3
    if i < lb + 1:
        continue
    
    # 计算突破上下轨
    prev_candles = us_session[i-lb-1:i-1]
    upper = max(c['high'] for c in prev_candles)
    lower = min(c['low'] for c in prev_candles)
    
    # 突破检测
    gap_up = (close - upper) / upper if upper > 0 else 999
    gap_dn = (lower - close) / lower if lower > 0 else 999
    max_gap = CFG['max_gap']  # 0.2%
    
    sig_dir = None
    if close > upper and gap_up < max_gap:
        sig_dir = 'call'
        breakout_stats['call_breakout'] += 1
    elif close < lower and gap_dn < max_gap:
        sig_dir = 'put'
        breakout_stats['put_breakout'] += 1
    else:
        breakout_stats['no_breakout'] += 1
        continue
    
    # 如果有突破，检查其他条件
    recent_closes = [c['close'] for c in us_session[max(0,i-50):i+1]]
    rsi = calc_rsi(recent_closes)
    
    # 成交量检查
    recent_volumes = [c['volume'] for c in us_session[max(0,i-20):i]]
    avg_vol = sum(recent_volumes) / len(recent_volumes) if recent_volumes else 1
    vol_ratio = volume / avg_vol if avg_vol > 0 else 1
    
    # 实体检查
    body = abs(close - open_)
    body_pct = body / open_ if open_ > 0 else 0
    
    # 动量检查
    is_bull = close >= open_
    is_bear = close <= open_
    
    # SMA检查
    sma20 = np.mean(recent_closes[-20:]) if len(recent_closes) >= 20 else None
    sma20_prev = np.mean(recent_closes[-21:-1]) if len(recent_closes) >= 21 else None
    sma20_rising = sma20 > sma20_prev if sma20 and sma20_prev else None
    
    # VWAP近似
    vwap = sum(c['close'] * c['volume'] for c in us_session[max(0,i-100):i+1]) / sum(c['volume'] for c in us_session[max(0,i-100):i+1]) if i > 0 else close
    
    # 检查所有条件
    reasons = []
    
    # RSI检查
    if sig_dir == 'call' and rsi and rsi >= CFG['rsi_overbought']:
        reasons.append(f'RSI超买({rsi:.1f}>=80)')
    if sig_dir == 'put' and rsi and rsi <= CFG['rsi_oversold']:
        reasons.append(f'RSI超卖({rsi:.1f}<=25)')
    
    # 成交量检查
    if vol_ratio < CFG['vol_mult']:
        reasons.append(f'成交量不足({vol_ratio:.2f}x<{CFG["vol_mult"]}x)')
    
    # 实体检查
    if body_pct < CFG['min_body']:
        reasons.append(f'实体太小({body_pct*100:.3f}%<{CFG["min_body"]*100:.2f}%)')
    
    # 动量检查
    if sig_dir == 'call' and not is_bull:
        reasons.append('做多但阴线')
    if sig_dir == 'put' and not is_bear:
        reasons.append('做空但阳线')
    
    # SMA20检查
    if sma20:
        if sig_dir == 'call' and close < sma20:
            reasons.append(f'价格<SMA20({close:.2f}<{sma20:.2f})')
        if sig_dir == 'put' and close > sma20:
            reasons.append(f'价格>SMA20({close:.2f}>{sma20:.2f})')
    
    # VWAP检查
    if sig_dir == 'call' and close < vwap:
        reasons.append(f'价格<VWAP({close:.2f}<{vwap:.2f})')
    if sig_dir == 'put' and close > vwap:
        reasons.append(f'价格>VWAP({close:.2f}>{vwap:.2f})')
    
    if reasons:
        breakout_stats['breakout_but_rejected'] += 1
        for r in reasons:
            breakout_stats['reasons'][r] = breakout_stats['reasons'].get(r, 0) + 1
    
    breakout_signals.append({
        'index': i,
        'timestamp': bar['timestamp'],
        'direction': sig_dir.upper(),
        'price': close,
        'upper': upper,
        'lower': lower,
        'gap': gap_up if sig_dir == 'call' else gap_dn,
        'rsi': rsi,
        'vol_ratio': vol_ratio,
        'body_pct': body_pct * 100,
        'rejected': len(reasons) > 0,
        'reasons': reasons,
    })

# 输出结果
print(f"\n突破统计:")
print(f"  总K线数: {breakout_stats['total_bars']}")
print(f"  无突破: {breakout_stats['no_breakout']}")
print(f"  做多突破: {breakout_stats['call_breakout']}")
print(f"  做空突破: {breakout_stats['put_breakout']}")
print(f"  突破但被拒绝: {breakout_stats['breakout_but_rejected']}")

print(f"\n突破信号详情:")
if breakout_signals:
    print(f"{'序号':>4} {'时间':>22} {'方向':>6} {'价格':>8} {'上轨':>8} {'下轨':>8} {'距离%':>6} {'RSI':>6} {'成交量':>6} {'状态':>10}")
    print("-"*100)
    for s in breakout_signals[:50]:
        status = "被拒绝" if s['rejected'] else "通过"
        rsi_str = f"{s['rsi']:6.1f}" if s['rsi'] is not None else "   N/A"
        print(f"{s['index']:4d} {s['timestamp']:>22} {s['direction']:>6} ${s['price']:>7.2f} ${s['upper']:>7.2f} ${s['lower']:>7.2f} {s['gap']*100:5.2f}% {rsi_str} {s['vol_ratio']:5.1f}x {status:>10}")
        if s['rejected']:
            print(f"      原因: {', '.join(s['reasons'])}")

print(f"\n拒绝原因统计:")
for reason, count in sorted(breakout_stats['reasons'].items(), key=lambda x: -x[1]):
    print(f"  {reason}: {count}次")

# 总结
print(f"\n{'='*80}")
print(f"结论: 6月12日未触发下单的根本原因")
print(f"{'='*80}")

passed = [s for s in breakout_signals if not s['rejected']]
print(f"\n通过所有条件的信号数: {len(passed)}")
if passed:
    print("这些信号理论上应该触发下单:")
    for s in passed:
        print(f"  {s['timestamp']} | {s['direction']} | ${s['price']:.2f}")
else:
    print("没有任何信号通过所有条件!")

print(f"""
分析总结:

1. 突破条件本身:
   - 系统要求价格突破最近3根K线的最高/最低价
   - 突破距离必须在0.2%以内（防止追高/追低）
   - 6月12日共有 {breakout_stats['call_breakout']+breakout_stats['put_breakout']} 次突破

2. 附加过滤条件:
   - RSI不能超买/超卖
   - 成交量必须 >= 平均成交量的50%
   - K线实体必须 >= 0.02%
   - 动量方向必须一致（做多需阳线，做空需阴线）
   - 价格必须在SMA20正确一侧
   - 价格必须在VWAP正确一侧

3. 6月12日的问题:
   - 虽然有突破，但大多数被其他条件拒绝
   - 最常见的拒绝原因是: {list(breakout_stats['reasons'].keys())[0] if breakout_stats['reasons'] else 'N/A'}

4. 建议:
   - 考虑放宽 min_signal_score_put (当前55)
   - 考虑放宽 vol_mult (当前0.5)
   - 考虑在高波动时段放宽部分条件
   - 检查是否需要调整 SMA20/VWAP 过滤的严格程度
""")
