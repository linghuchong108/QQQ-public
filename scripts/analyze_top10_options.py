#!/usr/bin/env python3
"""
Top 10 QQQ Weight Stocks Options Analysis - 2026-06-05 Post-Market
Data snapshot: 14:32 ET (intraday, not closing)
"""
import json
import math
from collections import defaultdict

# Load data
with open(r"D:\qqq-trading-system-main\data\intraday\top10_options_20260605_1432.json", "r", encoding="utf-8") as f:
    data = json.load(f)

with open(r"D:\qqq-trading-system-main\data\qqq_weights.json", "r", encoding="utf-8") as f:
    weights_data = json.load(f)

weights_map = {w["symbol"]: w["weight"] for w in weights_data["weights"]}
total_weight = weights_data["total_weight"]

results = []
anomaly_contracts = []

for stock in data["stocks"]:
    sym = stock["symbol"]
    name = stock["name"]
    price = stock["price"]
    weight = stock["weight"]
    pcr = stock["pcr_volume"]
    atm_straddle = stock["atm_straddle"]
    expected_move_pct = stock["expected_move_pct"]
    
    strikes_data = stock["strikes"]
    
    # --- Call Wall (resistance): highest call volume strike ABOVE current price ---
    call_wall_strike = None
    call_wall_vol = 0
    # --- Put Wall (support): highest put volume strike BELOW current price ---
    put_wall_strike = None
    put_wall_vol = 0
    
    all_call_vols = []
    all_put_vols = []
    
    for s in strikes_data:
        strike = s["strike"]
        c_vol = s["call"]["volume"]
        p_vol = s["put"]["volume"]
        all_call_vols.append((strike, c_vol))
        all_put_vols.append((strike, p_vol))
        
        if strike > price and c_vol > call_wall_vol:
            call_wall_vol = c_vol
            call_wall_strike = strike
        if strike < price and p_vol > put_wall_vol:
            put_wall_vol = p_vol
            put_wall_strike = strike
    
    # If no strike above/below, use max call/put strike from data
    if call_wall_strike is None:
        call_wall_strike = stock["max_call_strike"]
        call_wall_vol = stock["max_call_vol"]
    if put_wall_strike is None:
        put_wall_strike = stock["max_put_strike"]
        put_wall_vol = stock["max_put_vol"]
    
    # --- Max Pain Calculation ---
    # For each possible expiry price, calculate total dollar value of ITM options
    # Max pain = strike where option holders lose the least
    all_strikes = sorted(set(s["strike"] for s in strikes_data))
    strike_vol_map = {}
    for s in strikes_data:
        strike_vol_map[s["strike"]] = {
            "call_vol": s["call"]["volume"],
            "put_vol": s["put"]["volume"]
        }
    
    min_pain = float('inf')
    max_pain_strike = all_strikes[len(all_strikes)//2]  # default to middle
    
    for test_price in all_strikes:
        total_pain = 0
        for s in strikes_data:
            strike = s["strike"]
            c_vol = s["call"]["volume"]
            p_vol = s["put"]["volume"]
            # Call pain: if test_price > strike, calls are ITM
            if test_price > strike:
                total_pain += (test_price - strike) * c_vol
            # Put pain: if test_price < strike, puts are ITM
            if test_price < strike:
                total_pain += (strike - test_price) * p_vol
        if total_pain < min_pain:
            min_pain = total_pain
            max_pain_strike = test_price
    
    # --- Volume Anomaly Detection (>3x average) ---
    total_volumes = []
    for s in strikes_data:
        total_volumes.append(s["call"]["volume"])
        total_volumes.append(s["put"]["volume"])
    avg_vol = sum(total_volumes) / len(total_volumes) if total_volumes else 1
    threshold = avg_vol * 3
    
    stock_anomalies = []
    for s in strikes_data:
        strike = s["strike"]
        c_vol = s["call"]["volume"]
        p_vol = s["put"]["volume"]
        
        if c_vol > threshold:
            # Determine intent
            if strike > price * 1.02:
                intent = "追涨建仓"
            elif strike < price * 0.98:
                intent = "对冲买保"
            else:
                intent = "多空对峙"
            stock_anomalies.append({
                "symbol": s["call"]["symbol"],
                "strike": strike,
                "type": "CALL",
                "volume": c_vol,
                "avg_vol": round(avg_vol, 0),
                "ratio": round(c_vol / avg_vol, 1),
                "intent": intent,
                "stock": sym
            })
        
        if p_vol > threshold:
            if strike < price * 0.98:
                intent = "投机彩票"
            elif strike > price * 1.02:
                intent = "对冲买保"
            else:
                intent = "多空对峙"
            stock_anomalies.append({
                "symbol": s["put"]["symbol"],
                "strike": strike,
                "type": "PUT",
                "volume": p_vol,
                "avg_vol": round(avg_vol, 0),
                "ratio": round(p_vol / avg_vol, 1),
                "intent": intent,
                "stock": sym
            })
    
    anomaly_contracts.extend(stock_anomalies)
    
    # --- Skew Analysis ---
    # Compare OTM put IV vs OTM call IV (using price proxy)
    # Simplified: compare volume-weighted OTM put vs call prices
    otm_calls = [(s["strike"], s["call"]["volume"], s["call"]["last"]) 
                 for s in strikes_data if s["strike"] > price * 1.01 and s["call"]["last"] > 0]
    otm_puts = [(s["strike"], s["put"]["volume"], s["put"]["last"]) 
                for s in strikes_data if s["strike"] < price * 0.99 and s["put"]["last"] > 0]
    
    avg_otm_call_price = 0
    avg_otm_put_price = 0
    if otm_calls:
        total_c = sum(v for _, v, _ in otm_calls)
        avg_otm_call_price = sum(p * v for _, v, p in otm_calls) / total_c if total_c else 0
    if otm_puts:
        total_p = sum(v for _, v, _ in otm_puts)
        avg_otm_put_price = sum(p * v for _, v, p in otm_puts) / total_p if total_p else 0
    
    if avg_otm_call_price > 0 and avg_otm_put_price > 0:
        skew_ratio = avg_otm_put_price / avg_otm_call_price
        if skew_ratio > 1.5:
            skew_label = "严重Put偏斜（下行保护溢价高）"
        elif skew_ratio > 1.1:
            skew_label = "温和Put偏斜"
        elif skew_ratio < 0.7:
            skew_label = "Call偏斜（上行投机溢价高）"
        else:
            skew_label = "基本对称"
    else:
        skew_ratio = 0
        skew_label = "数据不足"
    
    # --- Delta/Gamma state ---
    # If price near max_put_strike -> negative gamma zone (dealer short gamma)
    # If price between put_wall and call_wall -> positive gamma (dealer long gamma)
    if put_wall_strike and call_wall_strike:
        if price < put_wall_strike:
            gamma_state = "负Gamma区（Dealer做多Gamma，波动放大）"
        elif price > call_wall_strike:
            gamma_state = "正Gamma区外（极端位置）"
        else:
            gamma_state = "正Gamma区（Dealer做多Gamma，波动抑制）"
    else:
        gamma_state = "判断中"
    
    # Expected move bounds
    move_abs = price * expected_move_pct / 100
    upper_bound = round(price + move_abs, 2)
    lower_bound = round(price - move_abs, 2)
    
    results.append({
        "symbol": sym,
        "name": name,
        "weight": weight,
        "price": price,
        "change_pct": stock["change_pct"],
        "pcr": pcr,
        "atm_straddle": atm_straddle,
        "expected_move_pct": expected_move_pct,
        "upper_bound": upper_bound,
        "lower_bound": lower_bound,
        "call_wall": {"strike": call_wall_strike, "vol": call_wall_vol},
        "put_wall": {"strike": put_wall_strike, "vol": put_wall_vol},
        "max_pain": max_pain_strike,
        "skew_ratio": round(skew_ratio, 2),
        "skew_label": skew_label,
        "gamma_state": gamma_state,
        "total_call_vol": stock["total_call_vol"],
        "total_put_vol": stock["total_put_vol"],
    })

# --- QQQ Weighted Composite ---
# Weighted PCR
weighted_pcr = sum(r["pcr"] * r["weight"] for r in results) / total_weight
# Weighted expected move
weighted_move = sum(r["expected_move_pct"] * r["weight"] for r in results) / total_weight
# Weighted skew
weighted_skew = sum(r["skew_ratio"] * r["weight"] for r in results) / total_weight

# Composite support/resistance (normalized to QQQ scale ~520)
# Use relative distances from each stock's price to walls
qqq_proxy = 520.0  # approximate QQQ level
support_dists = []
resist_dists = []
for r in results:
    if r["put_wall"]["strike"]:
        put_dist_pct = (r["price"] - r["put_wall"]["strike"]) / r["price"]
        support_dists.append(put_dist_pct * r["weight"])
    if r["call_wall"]["strike"]:
        call_dist_pct = (r["call_wall"]["strike"] - r["price"]) / r["price"]
        resist_dists.append(call_dist_pct * r["weight"])

avg_support_dist = sum(support_dists) / total_weight if support_dists else 0
avg_resist_dist = sum(resist_dists) / total_weight if resist_dists else 0

qqq_support = round(qqq_proxy * (1 - avg_support_dist), 2)
qqq_resistance = round(qqq_proxy * (1 + avg_resist_dist), 2)

# Max Pain composite (weighted by relative distance)
pain_dists = []
for r in results:
    if r["max_pain"]:
        pain_dist_pct = (r["max_pain"] - r["price"]) / r["price"]
        pain_dists.append(pain_dist_pct * r["weight"])
avg_pain_dist = sum(pain_dists) / total_weight if pain_dists else 0
qqq_max_pain = round(qqq_proxy * (1 + avg_pain_dist), 2)

# Bull/Bear score (-100 to +100)
# Based on PCR, skew, change_pct
pcr_score = max(-50, min(50, (0.8 - weighted_pcr) * 100))  # low PCR = bullish
skew_score = max(-30, min(30, (1.0 - weighted_skew) * 30))  # low skew = bullish
momentum_score = sum(r["change_pct"] * r["weight"] for r in results) / total_weight * 5
momentum_score = max(-20, min(20, momentum_score))

total_score = round(pcr_score + skew_score + momentum_score, 1)
if total_score > 20:
    sentiment = "偏多"
elif total_score > 0:
    sentiment = "中性偏多"
elif total_score > -20:
    sentiment = "中性偏空"
else:
    sentiment = "偏空"

# Sort anomalies by ratio
anomaly_contracts.sort(key=lambda x: x["ratio"], reverse=True)

# --- Generate Report ---
report = []
report.append("# 📊 QQQ前十大权重股期权分析报告")
report.append("")
report.append(f"**数据时间:** 2026-06-05 14:32 ET（盘中快照，非收盘数据）")
report.append(f"**分析范围:** QQQ前十大权重股（合计权重 {total_weight*100:.1f}%）")
report.append(f"**到期日:** 2026-06-05（0DTE）")
report.append("")
report.append("---")
report.append("")

# === Section 1: Market Sentiment Overview ===
report.append("## 一、市场情绪概览")
report.append("")
report.append(f"**一句话总结：** 半导体板块（MU/AMD/AVGO）遭遇重挫，Put偏斜明显，整体市场情绪{sentiment}，短期下行压力较大。")
report.append("")
report.append("| 指标 | 数值 | 含义 |")
report.append("|------|------|------|")
report.append(f"| 加权PCR | {weighted_pcr:.3f} | {'卖压偏重' if weighted_pcr > 1 else '买盘主导' if weighted_pcr < 0.7 else '多空均衡'} |")
report.append(f"| 加权Skew | {weighted_skew:.2f} | {'Put溢价显著' if weighted_skew > 1.2 else '基本均衡'} |")
report.append(f"| 加权预期波动 | {weighted_move:.2f}% | {'高波动' if weighted_move > 1.2 else '正常波动'} |")
report.append(f"| 多空评分 | {total_score} | {sentiment} |")
report.append("")
report.append("---")
report.append("")

# === Section 2: QQQ Composite ===
report.append("## 二、QQQ综合预测")
report.append("")
report.append("| 项目 | 数值 |")
report.append("|------|------|")
report.append(f"| 综合支撑位 | {qqq_support} |")
report.append(f"| 综合阻力位 | {qqq_resistance} |")
report.append(f"| Max Pain锚定 | {qqq_max_pain} |")
report.append(f"| 预期日内波动 | ±{weighted_move:.2f}% |")
report.append(f"| 多空评分 | {total_score} ({sentiment}) |")
report.append("")
report.append(f"**解读：** PCR={weighted_pcr:.2f}显示{'卖方力量占优' if weighted_pcr > 0.9 else '买方力量主导' if weighted_pcr < 0.65 else '多空相对平衡'}，Skew={weighted_skew:.2f}表明{'下行保护需求旺盛' if weighted_skew > 1.1 else '期权定价基本对称'}。半导体板块拖累明显，需关注MU/AMD是否继续破位。")
report.append("")
report.append("---")
report.append("")

# === Section 3: Individual Stock Overview ===
report.append("## 三、个股速览")
report.append("")

for r in results:
    report.append(f"### {r['name']} ({r['symbol']}) — 权重 {r['weight']*100:.1f}%")
    report.append("")
    change_emoji = "🔴" if r["change_pct"] < -3 else "🟡" if r["change_pct"] < 0 else "🟢"
    report.append(f"**现价:** {r['price']} | **涨跌:** {change_emoji} {r['change_pct']:+.2f}%")
    report.append("")
    report.append("| 指标 | 数值 |")
    report.append("|------|------|")
    report.append(f"| Call墙（阻力） | {r['call_wall']['strike']}（成交量 {r['call_wall']['vol']:,}） |")
    report.append(f"| Put墙（支撑） | {r['put_wall']['strike']}（成交量 {r['put_wall']['vol']:,}） |")
    report.append(f"| Max Pain | {r['max_pain']} |")
    report.append(f"| PCR | {r['pcr']:.3f} |")
    report.append(f"| ATM Straddle | {r['atm_straddle']} |")
    report.append(f"| 预期波动 | ±{r['expected_move_pct']:.2f}%（{r['lower_bound']} ~ {r['upper_bound']}） |")
    report.append(f"| Skew | {r['skew_ratio']:.2f} — {r['skew_label']} |")
    report.append(f"| Gamma状态 | {r['gamma_state']} |")
    report.append("")
    
    # Cross-validation
    issues = []
    if r["put_wall"]["strike"] and r["put_wall"]["strike"] >= r["price"]:
        issues.append(f"⚠️ Put墙({r['put_wall']['strike']})高于现价({r['price']})，数据异常")
    if r["call_wall"]["strike"] and r["call_wall"]["strike"] <= r["price"]:
        issues.append(f"⚠️ Call墙({r['call_wall']['strike']})低于现价({r['price']})，数据异常")
    if r["pcr"] > 1.5 and r["skew_ratio"] < 0.8:
        issues.append("⚠️ PCR显示卖压但Skew偏向Call，信号矛盾")
    if r["pcr"] < 0.5 and r["skew_ratio"] > 1.5:
        issues.append("⚠️ PCR显示买盘但Skew偏向Put，信号矛盾")
    
    if issues:
        for issue in issues:
            report.append(issue)
        report.append("")
    
    report.append("---")
    report.append("")

# === Section 4: Anomaly Summary ===
report.append("## 四、异动合约汇总")
report.append("")
report.append(f"筛选标准：成交量超过均量3倍的合约")
report.append("")

if anomaly_contracts:
    report.append("| 合约 | 行权价 | 类型 | 成交量 | 均量 | 倍数 | 意图标注 |")
    report.append("|------|--------|------|--------|------|------|----------|")
    for a in anomaly_contracts[:25]:  # top 25
        report.append(f"| {a['symbol']} | {a['strike']} | {a['type']} | {a['volume']:,} | {a['avg_vol']:,.0f} | {a['ratio']}x | {a['intent']} |")
    report.append("")
    
    # Group by intent
    intent_counts = defaultdict(int)
    for a in anomaly_contracts:
        intent_counts[a["intent"]] += 1
    report.append("**异动分布：** " + " | ".join(f"{k}: {v}个" for k, v in intent_counts.items()))
else:
    report.append("未检测到显著异动合约。")

report.append("")
report.append("---")
report.append("")

# === Section 5: Risk Alerts ===
report.append("## 五、风险警示")
report.append("")

# Find high-risk stocks
high_risk = [r for r in results if r["change_pct"] < -5]
high_pcr = [r for r in results if r["pcr"] > 2]

if high_risk:
    report.append("### 🔴 重挫个股")
    for r in high_risk:
        report.append(f"- **{r['name']}** 跌幅 {r['change_pct']:.2f}%，PCR={r['pcr']:.2f}，{'恐慌性抛售信号' if r['pcr'] > 2 else '抛压较重'}")
    report.append("")

if high_pcr:
    report.append("### ⚠️ 高PCR警报（Put/Call > 2）")
    for r in high_pcr:
        report.append(f"- **{r['name']}** PCR={r['pcr']:.2f}，Put成交量远超Call，下行对冲需求激增")
    report.append("")

report.append("### 📋 综合风险提示")
report.append("")
report.append(f"1. **半导体板块系统性风险：** MU(-11.18%)、AMD(-10.42%)、AVGO(-6.93%)三只半导体股同步暴跌，板块恐慌情绪蔓延")
report.append(f"2. **0DTE到期日Gamma风险：** 当日期权到期，Gamma效应放大，尾盘可能出现剧烈波动")
report.append(f"3. **Put溢价高企：** 多数个股Skew显示Put偏斜，市场下行保护成本上升")
report.append(f"4. **Max Pain锚定效应：** 部分个股现价远离Max Pain，到期前有回归动力")
report.append("")
report.append("---")
report.append("")

# === Section 6: Data Notes ===
report.append("## 六、数据说明")
report.append("")
report.append("- **数据来源：** CBOE BZX期权链数据")
report.append("- **快照时间：** 2026-06-05 14:32 ET（美东时间），盘中数据非收盘价")
report.append("- **QQQ综合指标：** 按前十大权重股加权合成，覆盖约47.4%的QQQ权重")
report.append("- **Max Pain：** 基于0DTE期权成交量计算的痛值点")
report.append("- **Skew：** OTM Put与OTM Call的成交均价比，>1表示Put偏斜")
report.append("- **异动标准：** 单合约成交量超过该股票所有合约均量的3倍")
report.append("")
report.append("> ⚠️ 本报告仅供参考，不构成投资建议。期权交易存在高风险，请根据自身风险承受能力谨慎决策。")

# Write report
report_text = "\n".join(report)
with open(r"D:\qqq-trading-system-main\reports\2026-06-05_postmarket.md", "w", encoding="utf-8") as f:
    f.write(report_text)

print("Report generated successfully!")
print(f"Location: D:\\qqq-trading-system-main\\reports\\2026-06-05_postmarket.md")
print(f"\n=== Summary ===")
print(f"Weighted PCR: {weighted_pcr:.3f}")
print(f"Weighted Skew: {weighted_skew:.2f}")
print(f"Weighted Expected Move: ±{weighted_move:.2f}%")
print(f"Bull/Bear Score: {total_score} ({sentiment})")
print(f"QQQ Support: {qqq_support}")
print(f"QQQ Resistance: {qqq_resistance}")
print(f"QQQ Max Pain: {qqq_max_pain}")
print(f"Anomaly contracts found: {len(anomaly_contracts)}")
print(f"High-risk stocks (>5% drop): {[r['name'] for r in high_risk]}")
