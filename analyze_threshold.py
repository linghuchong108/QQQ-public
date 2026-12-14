"""
分析Call信号阈值调整对慢涨行情的影响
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
print("Call信号阈值调整分析 - 慢涨行情优化")
print("="*80)

def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(len(closes)-period, len(closes)):
        change = closes[i] - closes[i-1]
        gains.append(max(0, change))
        losses.append(max(0, -change))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0: return 100
    return 100 - (100 / (1 + avg_gain / avg_loss))

def calc_sma(data, period):
    if len(data) < period: return None
    return np.mean(data[-period:])

def calc_macd_hist(closes):
    if len(closes) < 35: return None
    def ema(data, period):
        m = 2 / (period + 1)
        e = sum(data[:period]) / period
        for p in data[period:]:
            e = (p - e) * m + e
        return e
    fast = ema(closes, 12)
    slow = ema(closes, 26)
    macd_line = fast - slow
    # 简化：用最近值近似histogram
    return macd_line

# 模拟信号评分系统
def score_signal(sig_dir, bar, closes, volumes, vwap, session_high, session_low):
    """模拟六维评分系统"""
    score = 0
    breakdown = {}
    
    # 维度1: 趋势综合 (30分)
    trend_score = 0
    sma20 = calc_sma(closes, 20)
    sma20_prev = calc_sma(closes[:-1], 20) if len(closes) > 20 else sma20
    sma50 = calc_sma(closes, 50)
    price = closes[-1]
    
    # SMA20关系 (8分)
    if sma20:
        if sig_dir == 'call':
            if price > sma20: trend_score += 4
            if sma20 > sma20_prev: trend_score += 4
        else:
            if price < sma20: trend_score += 4
            if sma20 < sma20_prev: trend_score += 4
    
    # VWAP (6分)
    if vwap > 0:
        if sig_dir == 'call' and price > vwap: trend_score += 6
        elif sig_dir == 'put' and price < vwap: trend_score += 6
        else: trend_score += 2
    
    # MACD (6分)
    macd_hist = calc_macd_hist(closes)
    if macd_hist is not None:
        if sig_dir == 'call' and macd_hist > 0: trend_score += 6
        elif sig_dir == 'put' and macd_hist < 0: trend_score += 6
        else: trend_score += 2
    
    # SMA50 (4分)
    if sma50:
        if sig_dir == 'call' and price > sma50: trend_score += 4
        elif sig_dir == 'put' and price < sma50: trend_score += 4
    
    trend_score = min(30, trend_score)
    score += trend_score
    breakdown['trend'] = trend_score
    
    # 维度2: 量能强度 (18分)
    avg_vol = np.mean(volumes[-20:]) if len(volumes) >= 20 else np.mean(volumes)
    vol_ratio = bar['volume'] / avg_vol if avg_vol > 0 else 1
    vol_score = min(18, int(vol_ratio / 2.0 * 18))
    score += vol_score
    breakdown['volume'] = vol_score
    
    # 维度3: 动量确认 (14分)
    mom_score = 0
    is_bull = bar['close'] >= bar['open']
    if (sig_dir == 'call' and is_bull) or (sig_dir == 'put' and not is_bull):
        mom_score += 8
    body_pct = abs(bar['close'] - bar['open']) / bar['open'] * 100 if bar['open'] else 0
    if body_pct >= 0.1: mom_score += 3
    elif body_pct >= 0.05: mom_score += 1
    if body_pct >= 0.2: mom_score += 3
    mom_score = min(14, mom_score)
    score += mom_score
    breakdown['momentum'] = mom_score
    
    # 维度4: 波动率环境 (15分) - 简化
    atr_pct = (bar['high'] - bar['low']) / bar['open'] * 100 if bar['open'] else 0
    vol_score2 = min(15, int(atr_pct / 0.5 * 15))
    score += vol_score2
    breakdown['volatility'] = vol_score2
    
    # 维度5: 时间因子 (13分) - 简化
    hour = int(bar['timestamp'].split(' ')[1].split(':')[0])
    minute = int(bar['timestamp'].split(' ')[1].split(':')[1])
    time_score = 8  # 默认中等
    if 21 <= hour <= 23: time_score = 10  # 美股开盘时段
    elif 0 <= hour <= 2: time_score = 8   # 午盘
    elif 3 <= hour <= 4: time_score = 6   # 尾盘
    score += time_score
    breakdown['time'] = time_score
    
    # 维度6: 宏观情绪 (10分) - 默认中性
    macro_score = 5
    score += macro_score
    breakdown['macro'] = macro_score
    
    return score, breakdown

# 分析不同阈值下的信号触发情况
print(f"\n分析不同Call阈值下的信号触发情况:")
print(f"{'='*80}")

thresholds = [85, 80, 75, 70, 65]
results = {}

for threshold in thresholds:
    triggered = []
    for i in range(50, len(us_session)):
        bar = us_session[i]
        close = bar['close']
        
        # 突破检测
        lb = 3
        if i < lb + 1: continue
        prev_candles = us_session[i-lb-1:i-1]
        upper = max(c['high'] for c in prev_candles)
        
        if close <= upper: continue  # 无突破
        
        gap_up = (close - upper) / upper
        if gap_up > 0.002: continue  # 突破距离过大
        
        # 计算信号评分
        recent_closes = [c['close'] for c in us_session[max(0,i-50):i+1]]
        recent_volumes = [c['volume'] for c in us_session[max(0,i-20):i+1]]
        vwap = sum(c['close'] * c['volume'] for c in us_session[max(0,i-100):i+1]) / sum(c['volume'] for c in us_session[max(0,i-100):i+1])
        session_high = max(c['high'] for c in us_session[:i+1])
        session_low = min(c['low'] for c in us_session[:i+1])
        
        score, breakdown = score_signal('call', bar, recent_closes, recent_volumes, vwap, session_high, session_low)
        
        if score >= threshold:
            triggered.append({
                'timestamp': bar['timestamp'],
                'price': close,
                'score': score,
                'breakdown': breakdown,
            })
    
    results[threshold] = triggered
    print(f"阈值 {threshold}: {len(triggered)} 个信号触发")

# 详细分析各阈值
print(f"\n{'='*80}")
print(f"各阈值详细分析")
print(f"{'='*80}")

for threshold in thresholds:
    signals = results[threshold]
    print(f"\n--- 阈值 {threshold} ---")
    print(f"触发信号数: {len(signals)}")
    
    if signals:
        # 统计评分分布
        scores = [s['score'] for s in signals]
        print(f"评分范围: {min(scores)} ~ {max(scores)}")
        print(f"平均评分: {np.mean(scores):.1f}")
        
        # 时间分布
        hours = {}
        for s in signals:
            h = int(s['timestamp'].split(' ')[1].split(':')[0])
            hours[h] = hours.get(h, 0) + 1
        print(f"时间分布: {dict(sorted(hours.items()))}")
        
        # 显示前5个信号
        print(f"前5个信号:")
        for s in signals[:5]:
            print(f"  {s['timestamp']} | ${s['price']:.2f} | 分数:{s['score']} | 维度:{s['breakdown']}")

# 分析慢涨行情特征
print(f"\n{'='*80}")
print(f"慢涨行情特征分析")
print(f"{'='*80}")

# 找出上涨时段
uptrend_periods = []
start_idx = None
for i in range(1, len(us_session)):
    if us_session[i]['close'] > us_session[i-1]['close']:
        if start_idx is None:
            start_idx = i-1
    else:
        if start_idx is not None:
            uptrend_periods.append((start_idx, i-1))
            start_idx = None

if start_idx is not None:
    uptrend_periods.append((start_idx, len(us_session)-1))

print(f"\n上涨时段数: {len(uptrend_periods)}")

# 分析慢涨时段(连续3-10根K线上涨)
slow_uptrends = []
for start, end in uptrend_periods:
    length = end - start + 1
    if 3 <= length <= 10:
        price_change = (us_session[end]['close'] - us_session[start]['close']) / us_session[start]['close'] * 100
        if 0.1 < price_change < 0.5:  # 慢涨: 0.1%~0.5%
            slow_uptrends.append({
                'start': us_session[start]['timestamp'],
                'end': us_session[end]['timestamp'],
                'bars': length,
                'change': price_change,
                'start_price': us_session[start]['close'],
                'end_price': us_session[end]['close'],
            })

print(f"慢涨时段数(连续3-10根K线,涨幅0.1%~0.5%): {len(slow_uptrends)}")
for t in slow_uptrends[:10]:
    print(f"  {t['start']} ~ {t['end']} | {t['bars']}根 | +{t['change']:.2f}% | ${t['start_price']:.2f}→${t['end_price']:.2f}")

# 分析慢涨时段的信号评分
print(f"\n慢涨时段信号评分分析:")
for t in slow_uptrends[:5]:
    start_idx = next(i for i, c in enumerate(us_session) if c['timestamp'] == t['start'])
    end_idx = next(i for i, c in enumerate(us_session) if c['timestamp'] == t['end'])
    
    print(f"\n时段: {t['start']} ~ {t['end']} (+{t['change']:.2f}%)")
    for i in range(start_idx, min(end_idx+1, start_idx+5)):
        bar = us_session[i]
        recent_closes = [c['close'] for c in us_session[max(0,i-50):i+1]]
        recent_volumes = [c['volume'] for c in us_session[max(0,i-20):i+1]]
        vwap = sum(c['close'] * c['volume'] for c in us_session[max(0,i-100):i+1]) / sum(c['volume'] for c in us_session[max(0,i-100):i+1])
        session_high = max(c['high'] for c in us_session[:i+1])
        session_low = min(c['low'] for c in us_session[:i+1])
        
        score, breakdown = score_signal('call', bar, recent_closes, recent_volumes, vwap, session_high, session_low)
        
        # 检查是否突破
        lb = 3
        if i >= lb + 1:
            prev_candles = us_session[i-lb-1:i-1]
            upper = max(c['high'] for c in prev_candles)
            is_breakout = bar['close'] > upper
        else:
            is_breakout = False
            upper = 0
        
        status = "突破" if is_breakout else "无突破"
        print(f"  {bar['timestamp']} | ${bar['close']:.2f} | 分数:{score:3d} | {status} | 趋势:{breakdown['trend']:2d} 量能:{breakdown['volume']:2d} 动量:{breakdown['momentum']:2d}")

# 建议
print(f"\n{'='*80}")
print(f"优化建议")
print(f"{'='*80}")
print("""
问题诊断:
  慢涨行情通常有以下特征:
  1. 成交量偏低 - 小幅上涨往往伴随缩量
  2. K线实体较小 - 涨幅小,实体也小
  3. 动量不连续 - 可能有小阴线夹杂
  4. MACD滞后 - 慢涨初期MACD可能还未翻正

当前阈值(85)的问题:
  - 对慢涨行情过于严格
  - 需要多个维度同时高分才能触发
  - 慢涨时成交量和动量往往得分较低

建议方案:

方案1: 降低Call阈值 (85 → 75)
  优点: 简单直接,能捕捉更多慢涨机会
  风险: 可能增加假信号,需要更强的止损

方案2: 动态阈值 (根据市场状态调整)
  - 趋势市: 75 (慢涨时降低)
  - 震荡市: 85 (保持严格)
  - 中性市: 80

方案3: 调整评分权重
  - 降低成交量权重 (18分 → 12分)
  - 增加趋势权重 (30分 → 36分)
  - 这样慢涨时趋势分能弥补量能不足

方案4: 增加慢涨专用滤镜
  - 连续3根阳线+涨幅>0.3% → 直接触发
  - 绕过部分严格滤镜

推荐: 方案2(动态阈值) + 方案4(慢涨专用滤镜)
  这样既能捕捉慢涨机会,又不会在震荡市增加假信号
""")

# 模拟动态阈值效果
print(f"\n模拟动态阈值效果:")
print(f"{'='*80}")

def get_dynamic_threshold(regime, sig_dir):
    """根据市场状态返回动态阈值"""
    thresholds = {
        'trending': {'call': 75, 'put': 55},
        'choppy': {'call': 85, 'put': 60},
        'neutral': {'call': 80, 'put': 55},
    }
    return thresholds.get(regime, thresholds['neutral']).get(sig_dir, 80)

# 简单判断市场状态
def detect_regime(closes, lookback=20):
    if len(closes) < lookback:
        return 'neutral'
    recent = closes[-lookback:]
    sma = np.mean(recent)
    std = np.std(recent)
    price = closes[-1]
    
    # 趋势判断
    sma_short = np.mean(closes[-10:]) if len(closes) >= 10 else sma
    sma_long = np.mean(closes[-20:]) if len(closes) >= 20 else sma
    
    if sma_short > sma_long * 1.002:  # 短期均线高于长期0.2%
        return 'trending'
    elif sma_short < sma_long * 0.998:
        return 'trending'
    else:
        return 'choppy'

dynamic_triggered = []
for i in range(50, len(us_session)):
    bar = us_session[i]
    close = bar['close']
    
    # 突破检测
    lb = 3
    if i < lb + 1: continue
    prev_candles = us_session[i-lb-1:i-1]
    upper = max(c['high'] for c in prev_candles)
    
    if close <= upper: continue
    gap_up = (close - upper) / upper
    if gap_up > 0.002: continue
    
    # 计算评分
    recent_closes = [c['close'] for c in us_session[max(0,i-50):i+1]]
    recent_volumes = [c['volume'] for c in us_session[max(0,i-20):i+1]]
    vwap = sum(c['close'] * c['volume'] for c in us_session[max(0,i-100):i+1]) / sum(c['volume'] for c in us_session[max(0,i-100):i+1])
    session_high = max(c['high'] for c in us_session[:i+1])
    session_low = min(c['low'] for c in us_session[:i+1])
    
    score, breakdown = score_signal('call', bar, recent_closes, recent_volumes, vwap, session_high, session_low)
    
    # 动态阈值
    regime = detect_regime(recent_closes)
    threshold = get_dynamic_threshold(regime, 'call')
    
    if score >= threshold:
        dynamic_triggered.append({
            'timestamp': bar['timestamp'],
            'price': close,
            'score': score,
            'regime': regime,
            'threshold': threshold,
        })

print(f"动态阈值触发信号数: {len(dynamic_triggered)}")
print(f"(相比固定阈值85的{len(results[85])}个)")
print(f"\n前10个信号:")
for s in dynamic_triggered[:10]:
    print(f"  {s['timestamp']} | ${s['price']:.2f} | 分数:{s['score']} | 市场:{s['regime']} | 阈值:{s['threshold']}")
