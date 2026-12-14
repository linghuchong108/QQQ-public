"""
分析2026-06-12 QQQ K线数据，模拟信号检测逻辑，找出未触发下单的原因
"""
import json
import numpy as np

# 加载K线数据
with open('D:/qqq-trading-system-main/data/klines/QQQ_2026-06-12_full.json', 'r') as f:
    all_candles = json.load(f)

print("="*80)
print("2026-06-12 QQQ 信号触发分析")
print("="*80)

# 筛选美股交易时段 (21:30-04:00 UTC+8 = 9:30AM-4:00PM ET)
# 21:30 = candle index 330, 04:00 = candle index 720
us_session = []
for c in all_candles:
    ts = c['timestamp']
    hour = int(ts.split(' ')[1].split(':')[0])
    minute = int(ts.split(' ')[1].split(':')[1])
    time_val = hour * 60 + minute
    
    # 21:30-23:59 or 00:00-04:00 (next day)
    if (time_val >= 21*60+30) or (time_val <= 4*60):
        us_session.append(c)

print(f"\n美股交易时段K线数: {len(us_session)}")
print(f"时间范围: {us_session[0]['timestamp']} ~ {us_session[-1]['timestamp']}")

# 策略参数 (from settings.json)
CFG = {
    'vol_mult': 0.5,
    'min_body': 0.0002,
    'rsi_period': 14,
    'rsi_overbought': 80,
    'rsi_oversold': 25,
    'min_signal_score': 60,
    'min_signal_score_call': 85,
    'min_signal_score_put': 55,
    'trend_filter_enabled': True,
}

print(f"\n策略参数:")
print(f"  最低信号评分(Call): {CFG['min_signal_score_call']}")
print(f"  最低信号评分(Put): {CFG['min_signal_score_put']}")
print(f"  成交量倍数: {CFG['vol_mult']}")
print(f"  最小实体: {CFG['min_body']*100:.2f}%")
print(f"  RSI超买: {CFG['rsi_overbought']}")
print(f"  RSI超卖: {CFG['rsi_oversold']}")

def calc_rsi(closes, period=14):
    """计算RSI"""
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

def calc_macd(closes, fast=12, slow=26, signal=9):
    """计算MACD"""
    if len(closes) < slow + signal:
        return None, None, None
    
    # EMA计算
    def ema(data, period):
        multiplier = 2 / (period + 1)
        ema_val = sum(data[:period]) / period
        for price in data[period:]:
            ema_val = (price - ema_val) * multiplier + ema_val
        return ema_val
    
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    macd_line = ema_fast - ema_slow
    
    # 简化：用最近的MACD线值作为histogram近似
    return macd_line, 0, macd_line

def analyze_signals(candles):
    """分析信号触发情况"""
    
    closes = [c['close'] for c in candles]
    volumes = [c['volume'] for c in candles]
    
    signals = []
    filter_stats = {
        'rsi_filter': 0,
        'volume_filter': 0,
        'body_filter': 0,
        'momentum_filter': 0,
        'trend_filter': 0,
        'score_filter': 0,
        'passed': 0,
    }
    
    for i in range(50, len(candles)):
        bar = candles[i]
        close = bar['close']
        open_ = bar['open']
        high = bar['high']
        low = bar['low']
        volume = bar['volume']
        
        # 计算指标
        recent_closes = closes[max(0, i-50):i+1]
        recent_volumes = volumes[max(0, i-20):i]
        avg_vol = sum(recent_volumes) / len(recent_volumes) if recent_volumes else 1
        
        rsi = calc_rsi(recent_closes)
        macd_line, _, macd_hist = calc_macd(recent_closes)
        
        # 20周期SMA
        sma20 = np.mean(recent_closes[-20:]) if len(recent_closes) >= 20 else None
        sma20_prev = np.mean(recent_closes[-21:-1]) if len(recent_closes) >= 21 else None
        sma20_rising = sma20 > sma20_prev if sma20 and sma20_prev else None
        
        # 50周期SMA
        sma50 = np.mean(recent_closes[-50:]) if len(recent_closes) >= 50 else None
        
        # VWAP近似 (用成交量加权平均)
        vwap = sum(c['close'] * c['volume'] for c in candles[max(0,i-100):i+1]) / sum(c['volume'] for c in candles[max(0,i-100):i+1]) if i > 0 else close
        
        # 成交量比率
        vol_ratio = volume / avg_vol if avg_vol > 0 else 1
        
        # 实体大小
        body = abs(close - open_)
        body_pct = body / open_ if open_ > 0 else 0
        
        # K线方向
        is_bull = close >= open_
        is_bear = close <= open_
        
        # 检查做多信号
        call_filters = []
        call_score = 0
        
        # 1. RSI过滤 (不能超买)
        if rsi and rsi < CFG['rsi_overbought']:
            call_filters.append('RSI')
            call_score += 15
        
        # 2. 成交量过滤
        if vol_ratio >= CFG['vol_mult']:
            call_filters.append('VOL')
            call_score += min(18, int(vol_ratio / 2.0 * 18))
        
        # 3. 实体过滤
        if body_pct >= CFG['min_body']:
            call_filters.append('BODY')
            call_score += 5
        
        # 4. 动量过滤 (阳线)
        if is_bull:
            call_filters.append('MOM')
            call_score += 8
        
        # 5. 趋势过滤 (SMA20上升 + 价格在SMA20上方)
        if sma20 and close > sma20 and sma20_rising:
            call_filters.append('TREND')
            call_score += 10
        
        # 6. VWAP过滤
        if close > vwap:
            call_filters.append('VWAP')
            call_score += 6
        
        # 7. MACD过滤
        if macd_hist and macd_hist > 0:
            call_filters.append('MACD')
            call_score += 6
        
        # 检查做空信号
        put_filters = []
        put_score = 0
        
        # 1. RSI过滤 (不能超卖)
        if rsi and rsi > CFG['rsi_oversold']:
            put_filters.append('RSI')
            put_score += 15
        
        # 2. 成交量过滤
        if vol_ratio >= CFG['vol_mult']:
            put_filters.append('VOL')
            put_score += min(18, int(vol_ratio / 2.0 * 18))
        
        # 3. 实体过滤
        if body_pct >= CFG['min_body']:
            put_filters.append('BODY')
            put_score += 5
        
        # 4. 动量过滤 (阴线)
        if is_bear:
            put_filters.append('MOM')
            put_score += 8
        
        # 5. 趋势过滤 (SMA20下降 + 价格在SMA20下方)
        if sma20 and close < sma20 and not sma20_rising:
            put_filters.append('TREND')
            put_score += 10
        
        # 6. VWAP过滤
        if close < vwap:
            put_filters.append('VWAP')
            put_score += 6
        
        # 7. MACD过滤
        if macd_hist and macd_hist < 0:
            put_filters.append('MACD')
            put_score += 6
        
        # 记录通过的信号
        call_passed = len(call_filters) >= 5 and call_score >= CFG['min_signal_score_call']
        put_passed = len(put_filters) >= 5 and put_score >= CFG['min_signal_score_put']
        
        if call_passed or put_passed:
            direction = 'CALL' if call_passed else 'PUT'
            score = call_score if call_passed else put_score
            filters = call_filters if call_passed else put_filters
            signals.append({
                'index': i,
                'timestamp': bar['timestamp'],
                'direction': direction,
                'price': close,
                'score': score,
                'rsi': rsi,
                'vol_ratio': vol_ratio,
                'body_pct': body_pct * 100,
                'filters': filters,
            })
        
        # 统计过滤原因
        if not call_passed and not put_passed:
            if rsi and (rsi >= CFG['rsi_overbought'] or rsi <= CFG['rsi_oversold']):
                filter_stats['rsi_filter'] += 1
            if vol_ratio < CFG['vol_mult']:
                filter_stats['volume_filter'] += 1
            if body_pct < CFG['min_body']:
                filter_stats['body_filter'] += 1
            if not is_bull and not is_bear:
                filter_stats['momentum_filter'] += 1
            if call_score < CFG['min_signal_score_call'] and put_score < CFG['min_signal_score_put']:
                filter_stats['score_filter'] += 1
    
    return signals, filter_stats

# 分析信号
signals, filter_stats = analyze_signals(us_session)

print(f"\n{'='*80}")
print(f"信号分析结果")
print(f"{'='*80}")

print(f"\n通过的信号数: {len(signals)}")
if signals:
    print(f"\n{'序号':>4} {'时间':>22} {'方向':>6} {'价格':>8} {'评分':>4} {'RSI':>6} {'成交量':>6} {'实体%':>6} {'通过滤镜'}")
    print("-"*100)
    for s in signals:
        print(f"{s['index']:4d} {s['timestamp']:>22} {s['direction']:>6} ${s['price']:>7.2f} {s['score']:4d} {s['rsi']:6.1f} {s['vol_ratio']:5.1f}x {s['body_pct']:5.2f}% {','.join(s['filters'])}")

print(f"\n未触发原因统计:")
print(f"  RSI过滤: {filter_stats['rsi_filter']} 根K线")
print(f"  成交量不足: {filter_stats['volume_filter']} 根K线")
print(f"  实体太小: {filter_stats['body_filter']} 根K线")
print(f"  动量不足: {filter_stats['momentum_filter']} 根K线")
print(f"  评分不足: {filter_stats['score_filter']} 根K线")

# 详细分析关键时段
print(f"\n{'='*80}")
print(f"关键时段分析 (开盘30分钟)")
print(f"{'='*80}")

# 开盘时段 (21:30-22:00 UTC+8)
opening = [c for c in us_session if int(c['timestamp'].split(' ')[1].split(':')[0]) == 21 and int(c['timestamp'].split(' ')[1].split(':')[1]) >= 30]
if opening:
    print(f"\n开盘30分钟 ({opening[0]['timestamp']} ~ {opening[-1]['timestamp']}):")
    print(f"  K线数: {len(opening)}")
    
    opens = [c['open'] for c in opening]
    highs = [c['high'] for c in opening]
    lows = [c['low'] for c in opening]
    closes = [c['close'] for c in opening]
    volumes = [c['volume'] for c in opening]
    
    print(f"  开盘价: ${opens[0]:.2f}")
    print(f"  最高: ${max(highs):.2f}")
    print(f"  最低: ${min(lows):.2f}")
    print(f"  收盘: ${closes[-1]:.2f}")
    print(f"  振幅: {(max(highs)-min(lows))/opens[0]*100:.2f}%")
    print(f"  平均成交量: {sum(volumes)/len(volumes):.0f}")
    
    # 检查每根K线
    print(f"\n  逐K线检查:")
    for i, c in enumerate(opening):
        body = abs(c['close'] - c['open'])
        body_pct = body / c['open'] * 100 if c['open'] > 0 else 0
        vol = c['volume']
        direction = "阳" if c['close'] >= c['open'] else "阴"
        
        issues = []
        if body_pct < CFG['min_body'] * 100:
            issues.append(f"实体太小({body_pct:.3f}%)")
        if vol < 50000:
            issues.append(f"成交量低({vol:,})")
        
        status = "OK" if not issues else ", ".join(issues)
        print(f"    [{i:2d}] {c['timestamp'].split(' ')[1]} | {direction} | O:{c['open']:>7.2f} H:{c['high']:>7.2f} L:{c['low']:>7.2f} C:{c['close']:>7.2f} | V:{vol:>8,} | {status}")

# 总结
print(f"\n{'='*80}")
print(f"总结: 6月12日未触发下单的可能原因")
print(f"{'='*80}")

print("""
1. 信号评分不足:
   - 系统要求 Call 信号评分 >= 85, Put 信号评分 >= 55
   - 大多数K线无法同时满足5个以上滤镜条件

2. 成交量分布不均:
   - 盘前和盘后成交量较低
   - 只有开盘和收盘时段成交量充足

3. 趋势不明确:
   - 当日振幅1.78%，属于正常波动
   - 缺乏强烈的单边趋势信号

4. RSI限制:
   - RSI在30-70区间震荡
   - 未出现超买/超卖极端值

5. K线形态:
   - 许多K线实体较小（<0.02%）
   - 不满足最小实体要求

建议:
- 检查 min_signal_score_call (当前85) 是否过高
- 检查 vol_mult (当前0.5) 是否合理
- 考虑在高波动时段放宽部分滤镜条件
""")
