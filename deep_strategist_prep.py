"""
纳指期权日报深度策略分析 - 按 nasdaq_daily_deep_strategist.md 模板
"""
import json

with open('data/intraday/top10_options_20260608_1153.json', 'r') as f:
    data = json.load(f)

stocks = data['stocks']
qqq_spot = 705.06

# ============ 准备分析数据 ============

# 按角色分类
for s in stocks:
    s['skew'] = s.get('skew', 0)
    s['pcr'] = s['pcr_volume']
    s['vol'] = s['total_call_vol'] + s['total_put_vol']

# 过热龙头: Skew极度负值(<-4%) 或 PCR<0.7 且Call量巨大
hot_engines = [s for s in stocks if s['pcr'] < 0.7 and s['skew'] < -4]
# 空头压力: PCR>1.0 或 Skew>50%
bearish_drag = [s for s in stocks if s['pcr'] > 1.0 or s['skew'] > 50]
# 防御稳定器: 中性
defenders = [s for s in stocks if s not in hot_engines and s not in bearish_drag]

# 加权指标
weighted_pcr = sum(s['pcr'] * s['weight'] for s in stocks)
weighted_skew = sum(s['skew'] * s['weight'] for s in stocks)
skew_bullish = sum(1 for s in stocks if s['skew'] < 0)
skew_bearish = sum(1 for s in stocks if s['skew'] > 50)

# QQQ映射
weighted_mp_change = sum((s['max_pain'] - s['price']) / s['price'] * s['weight'] for s in stocks)
weighted_call_change = sum((s['max_call_strike'] - s['price']) / s['price'] * s['weight'] for s in stocks if s['max_call_strike'] > 0)
weighted_put_change = sum((s['max_put_strike'] - s['price']) / s['price'] * s['weight'] for s in stocks if s['max_put_strike'] > 0)
weighted_move = sum(s['expected_move_pct'] * s['weight'] for s in stocks) * 0.9

qqq_max_pain = qqq_spot * (1 + weighted_mp_change)
qqq_resistance = qqq_spot * (1 + weighted_call_change)
qqq_support = qqq_spot * (1 + weighted_put_change)
qqq_core_low = qqq_spot * (1 - weighted_move / 100 * 0.5)
qqq_core_high = qqq_spot * (1 + weighted_move / 100 * 0.5)
qqq_extreme_low = qqq_spot * (1 - weighted_move / 100 * 1.5)
qqq_extreme_high = qqq_spot * (1 + weighted_move / 100 * 1.5)

# 输出
print("=" * 60)
print("QQQ Deep Strategist Analysis Data")
print("=" * 60)
print(f"QQQ Spot: ${qqq_spot:.2f}")
print(f"Weighted PCR: {weighted_pcr:.3f}")
print(f"Weighted Skew: {weighted_skew:+.2f}%")
print(f"Skew Bullish: {skew_bullish}/10 | Bearish: {skew_bearish}/10")
print(f"Weighted Move: {weighted_move:.2f}%")
print()

print("QQQ Key Levels:")
print(f"  Max Pain: ${qqq_max_pain:.2f} ({(qqq_max_pain/qqq_spot-1)*100:+.2f}%)")
print(f"  Resistance: ${qqq_resistance:.2f}")
print(f"  Support: ${qqq_support:.2f}")
print(f"  Core: ${qqq_core_low:.2f} ~ ${qqq_core_high:.2f}")
print(f"  Extreme: ${qqq_extreme_low:.2f} ~ ${qqq_extreme_high:.2f}")
print()

print("Stock Classification:")
print(f"  Hot Engines (bullish): {[s['name'] for s in hot_engines]}")
print(f"  Bearish Drag: {[s['name'] for s in bearish_drag]}")
print(f"  Defenders: {[s['name'] for s in defenders]}")
print()

# Top anomalies
all_anomalies = []
for s in stocks:
    for a in s.get('high_anomalies', []):
        all_anomalies.append((s['name'], a[0], a[1], a[2]))
all_anomalies.sort(key=lambda x: x[2], reverse=True)
print("Top Anomalies:")
for name, strike, vol, cp in all_anomalies[:10]:
    print(f"  {name} {cp} ${strike:.1f}: {vol:,}")
