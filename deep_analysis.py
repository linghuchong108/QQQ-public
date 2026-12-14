"""
纳指前十权重股期权深度分析 - 按 options_analyst.md 模板
"""
import json
import math
from datetime import datetime

# 加载数据
with open('data/intraday/top10_options_20260608_1153.json', 'r') as f:
    data = json.load(f)

stocks = data['stocks']
fetch_time = data['fetch_time']

# ============ 2. 个股深度分析 ============

def analyze_stock(s):
    """单只股票深度分析"""
    name = s['name']
    spot = s['price']
    weight = s['weight']
    
    # 提取所有行权价数据
    strikes_data = s.get('strikes', [])
    
    # 分离Call和Put
    calls = [(d['strike'], d['volume']) for d in strikes_data if d['type'] == 'CALL']
    puts = [(d['strike'], d['volume']) for d in strikes_data if d['type'] == 'PUT']
    
    # 2.1 关键价位识别
    # Call墙（最大Call OI行权价）- 作为阻力
    call_wall_strike = s['max_call_strike']
    call_wall_vol = s['max_call_vol']
    
    # Put墙（最大Put OI行权价）- 作为支撑
    put_wall_strike = s['max_put_strike']
    put_wall_vol = s['max_put_vol']
    
    # Max Pain
    max_pain = s['max_pain']
    
    # 2.2 预期波动范围
    atm_straddle = s['atm_straddle']
    expected_move_pct = s['expected_move_pct']
    atm_strike = s['atm_strike']
    
    # 核心区间：±0.5 × straddle
    core_low = spot - 0.5 * atm_straddle
    core_high = spot + 0.5 * atm_straddle
    
    # 极端区间：±1.5 × straddle
    extreme_low = spot - 1.5 * atm_straddle
    extreme_high = spot + 1.5 * atm_straddle
    
    # 2.3 情绪与偏斜
    pcr = s['pcr_volume']
    skew = s['skew']
    
    # PCR解读
    if pcr > 1.2:
        pcr_label = "偏防御"
    elif pcr >= 0.8:
        pcr_label = "中性"
    else:
        pcr_label = "偏进攻"
    
    # Skew解读
    if skew > 5:
        skew_label = "高度防御"
    elif skew >= 2:
        skew_label = "轻度防御"
    elif skew >= 0:
        skew_label = "中性偏防"
    elif skew >= -3:
        skew_label = "中性偏贪"
    else:
        skew_label = "极度追涨"
    
    # 2.4 成交量分布分析
    total_call_vol = s['total_call_vol']
    total_put_vol = s['total_put_vol']
    total_vol = total_call_vol + total_put_vol
    
    # 成交量加权平均行权价
    if calls:
        call_vwap = sum(strike * vol for strike, vol in calls) / sum(vol for _, vol in calls)
    else:
        call_vwap = spot
    
    if puts:
        put_vwap = sum(strike * vol for strike, vol in puts) / sum(vol for _, vol in puts)
    else:
        put_vwap = spot
    
    # 成交量Top5行权价
    all_strikes = [(strike, vol, 'CALL') for strike, vol in calls] + \
                  [(strike, vol, 'PUT') for strike, vol in puts]
    top_volume = sorted(all_strikes, key=lambda x: x[1], reverse=True)[:5]
    
    # 2.5 异常活动检测
    if all_strikes:
        avg_vol = sum(v for _, v, _ in all_strikes) / len(all_strikes)
        anomalies = [(s, v, t) for s, v, t in all_strikes if v > avg_vol * 3]
        high_anomalies = [(s, v, t) for s, v, t in all_strikes if v > avg_vol * 5]
    else:
        avg_vol = 0
        anomalies = []
        high_anomalies = []
    
    return {
        'name': name,
        'spot': spot,
        'weight': weight,
        'expiry': s['expiry'],
        # 关键价位
        'call_wall': (call_wall_strike, call_wall_vol),
        'put_wall': (put_wall_strike, put_wall_vol),
        'max_pain': max_pain,
        'atm_strike': atm_strike,
        # 波动
        'atm_straddle': atm_straddle,
        'expected_move_pct': expected_move_pct,
        'core_range': (core_low, core_high),
        'extreme_range': (extreme_low, extreme_high),
        # 情绪
        'pcr': pcr,
        'pcr_label': pcr_label,
        'skew': skew,
        'skew_label': skew_label,
        # 成交量
        'total_call_vol': total_call_vol,
        'total_put_vol': total_put_vol,
        'total_vol': total_vol,
        'call_vwap': call_vwap,
        'put_vwap': put_vwap,
        'top_volume': top_volume,
        # 异常
        'anomalies': anomalies,
        'high_anomalies': high_anomalies,
    }

# 执行个股分析
results = [analyze_stock(s) for s in stocks]

# ============ 3. 加权映射至QQQ ============

# 3.1 价位映射 - Max Pain加权
weighted_max_pain_change = sum(
    (r['max_pain'] - r['spot']) / r['spot'] * r['weight'] 
    for r in results
)

# 3.2 波动率合成
weighted_expected_move = sum(
    r['expected_move_pct'] * r['weight'] 
    for r in results
) * 0.9  # 衰减系数

# 3.3 情绪合成
weighted_pcr = sum(
    r['pcr'] * r['weight'] 
    for r in results
)
weighted_skew = sum(
    r['skew'] * r['weight'] 
    for r in results
)

# 看涨股票数量
bullish_count = sum(1 for r in results if r['skew'] < 0)
bearish_count = sum(1 for r in results if r['skew'] > 5)

# ============ 4. 综合预测 ============

# 假设QQQ现价约530（基于权重股加权）
qqq_approx = 530

# QQQ关键价位映射
qqq_call_wall_change = sum(
    (r['call_wall'][0] - r['spot']) / r['spot'] * r['weight'] 
    for r in results if r['call_wall'][0] > 0
)
qqq_put_wall_change = sum(
    (r['put_wall'][0] - r['spot']) / r['spot'] * r['weight'] 
    for r in results if r['put_wall'][0] > 0
)

qqq_resistance = qqq_approx * (1 + qqq_call_wall_change)
qqq_support = qqq_approx * (1 + qqq_put_wall_change)
qqq_max_pain = qqq_approx * (1 + weighted_max_pain_change)

# QQQ波动区间
qqq_core_low = qqq_approx * (1 - weighted_expected_move / 100 * 0.5)
qqq_core_high = qqq_approx * (1 + weighted_expected_move / 100 * 0.5)
qqq_extreme_low = qqq_approx * (1 - weighted_expected_move / 100 * 1.5)
qqq_extreme_high = qqq_approx * (1 + weighted_expected_move / 100 * 1.5)

# 多空评分 (0-100, 50中性)
sentiment_score = 50
for r in results:
    if r['pcr'] < 0.7:
        sentiment_score += r['weight'] * 30
    elif r['pcr'] > 1.0:
        sentiment_score -= r['weight'] * 30

# ============ 输出报告 ============

print("=" * 60)
print("📊 纳指前十期权日报 | 2026-06-08 盘后")
print("=" * 60)
print(f"数据时间: {fetch_time}")
print()

# 市场情绪概览
print("━" * 60)
print("🎯 市场情绪概览")
print("━" * 60)
if sentiment_score > 60:
    mood = "🟢 偏多"
elif sentiment_score < 40:
    mood = "🔴 偏空"
else:
    mood = "🟡 中性"
print(f"综合情绪: {mood} (评分: {sentiment_score:.0f}/100)")
print(f"加权PCR: {weighted_pcr:.3f}")
print(f"加权Skew: {weighted_skew:+.2f}%")
print(f"看涨偏斜股票: {bullish_count}/10 | 高度防御: {bearish_count}/10")
print(f"加权预期波动: {weighted_expected_move:.2f}%")
print()

# QQQ综合预测
print("━" * 60)
print("📈 QQQ 综合预测")
print("━" * 60)
print(f"QQQ 约: ${qqq_approx:.2f}")
print(f"Max Pain: ${qqq_max_pain:.2f} ({(qqq_max_pain/qqq_approx-1)*100:+.2f}%)")
print(f"Call墙(阻力): ${qqq_resistance:.2f}")
print(f"Put墙(支撑): ${qqq_support:.2f}")
print()
print(f"核心区间: ${qqq_core_low:.2f} ~ ${qqq_core_high:.2f}")
print(f"极端区间: ${qqq_extreme_low:.2f} ~ ${qqq_extreme_high:.2f}")
print()

# 个股速览
print("━" * 60)
print("📋 个股速览")
print("━" * 60)

for r in results:
    print(f"\n【{r['name']}】${r['spot']:.2f} | 权重{r['weight']*100:.1f}%")
    print(f"  情绪: PCR={r['pcr']:.3f}({r['pcr_label']}) | Skew={r['skew']:+.2f}%({r['skew_label']})")
    print(f"  波动: {r['expected_move_pct']}% | Straddle=${r['atm_straddle']:.2f}")
    print(f"  核心区间: ${r['core_range'][0]:.2f} ~ ${r['core_range'][1]:.2f}")
    print(f"  Call墙(阻力): ${r['call_wall'][0]:.2f} ({r['call_wall'][1]:,}vol)")
    print(f"  Put墙(支撑): ${r['put_wall'][0]:.2f} ({r['put_wall'][1]:,}vol)")
    print(f"  Max Pain: ${r['max_pain']:.2f} ({(r['max_pain']/r['spot']-1)*100:+.2f}%)")
    print(f"  Call VWAP: ${r['call_vwap']:.2f} | Put VWAP: ${r['put_vwap']:.2f}")
    print(f"  总量: {r['total_vol']:,} (Call {r['total_call_vol']:,} / Put {r['total_put_vol']:,})")
    
    # Top成交量行权价
    if r['top_volume']:
        top_str = " | ".join([f"${s:.1f}({t[0]}:{v:,})" for s, v, t in r['top_volume'][:3]])
        print(f"  成交量Top3: {top_str}")
    
    # 异常活动
    if r['high_anomalies']:
        print(f"  ⚠️ 高异动: {len(r['high_anomalies'])}个合约")
        for s, v, t in r['high_anomalies'][:3]:
            print(f"    - {t} ${s:.1f}: {v:,}vol")

# 异常活动汇总
print()
print("━" * 60)
print("⚠️ 异常活动汇总")
print("━" * 60)
all_anomalies = []
for r in results:
    for s, v, t in r['high_anomalies']:
        all_anomalies.append((r['name'], s, v, t))
all_anomalies.sort(key=lambda x: x[2], reverse=True)

if all_anomalies:
    for name, strike, vol, cp in all_anomalies[:10]:
        print(f"  {name} {cp} ${strike:.1f}: {vol:,}vol")
else:
    print("  无高异常活动")

# 风险警示
print()
print("━" * 60)
print("🚨 风险警示")
print("━" * 60)

# 高波动股票
high_vol_stocks = [r for r in results if r['expected_move_pct'] > 5]
if high_vol_stocks:
    print("⚠️ 高波动标的:")
    for r in high_vol_stocks:
        print(f"  - {r['name']}: {r['expected_move_pct']}% (可能有事件驱动)")

# 高防御股票
high_fear = [r for r in results if r['pcr'] > 1.2]
if high_fear:
    print("🔴 高度防御标的:")
    for r in high_fear:
        print(f"  - {r['name']}: PCR={r['pcr']:.3f}")

# 极端Skew
extreme_skew = [r for r in results if abs(r['skew']) > 50]
if extreme_skew:
    print("🔥 极端偏斜标的:")
    for r in extreme_skew:
        print(f"  - {r['name']}: Skew={r['skew']:+.2f}%")

# 路径推演
print()
print("━" * 60)
print("🎯 日内路径推演")
print("━" * 60)

print("情景A (基准):")
print(f"  QQQ在 ${qqq_core_low:.2f}~${qqq_core_high:.2f} 核心区间震荡")
print(f"  Max Pain磁吸效应向上 (${qqq_max_pain:.2f})")
print()

print("情景B (多头加速):")
print(f"  突破 Call墙 ${qqq_resistance:.2f} 后加速上行")
print(f"  目标: ${qqq_extreme_high:.2f}")
print()

print("情景C (空头加速):")
print(f"  跌破 Put墙 ${qqq_support:.2f} 后加速下行")
print(f"  目标: ${qqq_extreme_low:.2f}")

print()
print("=" * 60)
print("报告完成")
print("=" * 60)
