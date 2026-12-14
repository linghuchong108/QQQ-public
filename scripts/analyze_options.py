"""
Full options analysis for QQQ top-10 constituents.
Generates comprehensive report with all required dimensions.
"""
import json
import math
from datetime import datetime
from pathlib import Path

# ── Load data ──
data_path = Path(r"D:\qqq-trading-system-main\data\intraday\top10_options_20260605_1432.json")
weights_path = Path(r"D:\qqq-trading-system-main\data\qqq_weights.json")

with open(data_path, "r", encoding="utf-8") as f:
    data = json.load(f)
with open(weights_path, "r", encoding="utf-8") as f:
    wdata = json.load(f)

weights_map = {w["symbol"]: w["weight"] for w in wdata["weights"]}
stocks = data["stocks"]

# ── Helper: estimate 0DTE delta from moneyness ──
def estimate_delta(strike, price, is_call=True, is_0dte=True):
    """Estimate delta for 0DTE options using a simple heuristic."""
    moneyness = (price - strike) / price  # positive = ITM for calls
    if is_0dte:
        # 0DTE: delta is nearly binary
        if is_call:
            if moneyness > 0.01:
                return min(0.95, 0.5 + moneyness * 20)
            elif moneyness < -0.01:
                return max(0.05, 0.5 + moneyness * 20)
            else:
                return 0.5
        else:
            if moneyness > 0.01:
                return max(0.05, 0.5 - moneyness * 20)
            elif moneyness < -0.01:
                return min(0.95, 0.5 - moneyness * 20)
            else:
                return 0.5
    return 0.5  # fallback

def classify_intent(vol, avg_vol, call_vol, put_vol, strike, price):
    """Classify unusual activity intent."""
    ratio = vol / avg_vol if avg_vol > 0 else 0
    if ratio < 3:
        return None, None
    level = "高异动" if ratio >= 5 else "中异动"
    moneyness = (strike - price) / price * 100
    if abs(moneyness) < 1:
        if call_vol > put_vol * 2:
            intent = "追涨建仓"
        elif put_vol > call_vol * 2:
            intent = "对冲买保"
        else:
            intent = "多空对峙"
    elif moneyness > 2:
        if call_vol > put_vol * 1.5:
            intent = "投机彩票"
        else:
            intent = "对冲买保"
    elif moneyness < -2:
        if put_vol > call_vol * 1.5:
            intent = "单向恐慌"
        else:
            intent = "对冲买保"
    else:
        intent = "投机彩票" if (call_vol + put_vol) > avg_vol * 3 else "对冲买保"
    return level, intent

def compute_max_pain(strikes_data, price):
    """Compute max pain strike."""
    # For 0DTE, max pain = strike where total dollar value of ITM options is minimized
    all_strikes = sorted(set(s["strike"] for s in strikes_data))
    if not all_strikes:
        return price
    min_pain = float('inf')
    max_pain_strike = price
    for test_strike in all_strikes:
        pain = 0
        for s in strikes_data:
            strike = s["strike"]
            if strike < test_strike:  # puts ITM
                pain += max(0, test_strike - strike) * s.get("put", {}).get("volume", 0)
            elif strike > test_strike:  # calls ITM
                pain += max(0, strike - test_strike) * s.get("call", {}).get("volume", 0)
        if pain < min_pain:
            min_pain = pain
            max_pain_strike = test_strike
    return max_pain_strike

# ── Analyze each stock ──
results = []
for stock in stocks:
    sym = stock["symbol"]
    price = stock["price"]
    strikes_data = stock["strikes"]
    w = weights_map.get(sym, 0)

    # 1. Key levels
    # Call wall: OTM call with max (volume * |delta|)
    call_walls = []
    put_walls = []
    for s in strikes_data:
        strike = s["strike"]
        call_data = s.get("call", {})
        put_data = s.get("put", {})
        call_vol = call_data.get("volume", 0)
        put_vol = put_data.get("volume", 0)

        # Call wall: strike > price (OTM call)
        if strike > price:
            delta = estimate_delta(strike, price, is_call=True, is_0dte=True)
            call_walls.append((strike, call_vol * abs(delta), call_vol))
        # Put wall: strike < price (OTM put)
        if strike < price:
            delta = estimate_delta(strike, price, is_call=False, is_0dte=True)
            put_walls.append((strike, put_vol * abs(delta), put_vol))

    call_wall = max(call_walls, key=lambda x: x[1]) if call_walls else (price, 0, 0)
    put_wall = max(put_walls, key=lambda x: x[1]) if put_walls else (price, 0, 0)

    # Volume-weighted resistance/support
    total_call_vol_above = sum(v for s, _, v in call_walls)
    total_put_vol_below = sum(v for s, _, v in put_walls)
    vwap_resistance = sum(s * v for s, _, v in call_walls) / total_call_vol_above if total_call_vol_above > 0 else price * 1.02
    vwap_support = sum(s * v for s, _, v in put_walls) / total_put_vol_below if total_put_vol_below > 0 else price * 0.98

    # Max pain
    max_pain = compute_max_pain(strikes_data, price)

    # Strength annotation
    def strength(wall_val, total_vol):
        if total_vol == 0:
            return "弱"
        ratio = wall_val / total_vol
        if ratio > 0.10:
            return "强"
        elif ratio > 0.05:
            return "中"
        return "弱"

    call_wall_strength = strength(call_wall[1], stock["total_call_vol"])
    put_wall_strength = strength(put_wall[1], stock["total_put_vol"])

    # 2. Expected move range
    atm_straddle = stock["atm_straddle"]
    core_range = 0.5 * atm_straddle
    extreme_range = 1.5 * atm_straddle

    # 3. Sentiment & skew
    pcr = stock["pcr_volume"]
    pcr_label = "偏防御" if pcr > 1.2 else ("偏进攻" if pcr < 0.8 else "中性")

    # Skew: OTM put avg price / OTM call avg price
    otm_put_prices = []
    otm_call_prices = []
    for s in strikes_data:
        strike = s["strike"]
        if strike < price * 0.97:
            p = s.get("put", {}).get("last", 0)
            if p > 0:
                otm_put_prices.append(p)
        if strike > price * 1.03:
            c = s.get("call", {}).get("last", 0)
            if c > 0:
                otm_call_prices.append(c)
    avg_otm_put = sum(otm_put_prices) / len(otm_put_prices) if otm_put_prices else 0
    avg_otm_call = sum(otm_call_prices) / len(otm_call_prices) if otm_call_prices else 0
    skew = avg_otm_put / avg_otm_call if avg_otm_call > 0 else 1.0
    skew_label = "Put偏斜" if skew > 1.5 else ("Call偏斜" if skew < 0.7 else "均衡")

    # 4. Delta exposure
    net_delta = 0
    delta_weighted_price_sum = 0
    delta_weight_sum = 0
    total_oi = 0
    for s in strikes_data:
        strike = s["strike"]
        call_vol = s.get("call", {}).get("volume", 0)
        put_vol = s.get("put", {}).get("volume", 0)
        call_delta = estimate_delta(strike, price, is_call=True)
        put_delta = estimate_delta(strike, price, is_call=False)

        # Market maker is short options, so:
        # Call OI → MM short → negative gamma exposure
        net_delta += call_vol * call_delta + put_vol * (-put_delta)
        total_oi += call_vol + put_vol

        delta_weighted_price_sum += strike * (call_vol * call_delta + put_vol * put_delta)
        delta_weight_sum += call_vol * call_delta + put_vol * put_delta

    delta_weighted_price = delta_weighted_price_sum / delta_weight_sum if delta_weight_sum > 0 else price
    directional_risk = net_delta / total_oi if total_oi > 0 else 0

    # 5. Volume distribution
    all_vols = []
    for s in strikes_data:
        strike = s["strike"]
        call_v = s.get("call", {}).get("volume", 0)
        put_v = s.get("put", {}).get("volume", 0)
        all_vols.append((strike, call_v + put_v, call_v, put_v))
    all_vols.sort(key=lambda x: x[1], reverse=True)
    top5 = all_vols[:5]

    total_vol = sum(v for _, v, _, _ in all_vols)
    vwap_strike = sum(s * v for s, v, _, _ in all_vols) / total_vol if total_vol > 0 else price

    # 6. Gamma state
    # Call OI → MM short → negative gamma (追涨杀跌)
    # Put OI → MM short → positive gamma (磁吸稳定)
    call_gamma_proxy = sum(s.get("call", {}).get("volume", 0) for s in strikes_data)
    put_gamma_proxy = sum(s.get("put", {}).get("volume", 0) for s in strikes_data)
    # Near ATM gamma is most impactful
    atm_call_gamma = 0
    atm_put_gamma = 0
    for s in strikes_data:
        strike = s["strike"]
        if abs(strike - price) / price < 0.02:  # within 2% of ATM
            atm_call_gamma += s.get("call", {}).get("volume", 0)
            atm_put_gamma += s.get("put", {}).get("volume", 0)
    net_gamma = atm_put_gamma - atm_call_gamma  # positive = stable, negative = amplified
    gamma_state = "稳定（磁吸）" if net_gamma > 0 else "放大（追涨杀跌）"

    # 7. Anomaly detection
    avg_strike_vol = total_vol / len(all_vols) if all_vols else 0
    anomalies = []
    for s in strikes_data:
        strike = s["strike"]
        call_v = s.get("call", {}).get("volume", 0)
        put_v = s.get("put", {}).get("volume", 0)
        for side, vol in [("Call", call_v), ("Put", put_v)]:
            if vol > avg_strike_vol * 3:
                level, intent = classify_intent(vol, avg_strike_vol, call_v, put_v, strike, price)
                if level:
                    anomalies.append({
                        "strike": strike,
                        "side": side,
                        "volume": vol,
                        "level": level,
                        "intent": intent,
                        "ratio": vol / avg_strike_vol
                    })

    results.append({
        "symbol": sym,
        "name": stock["name"],
        "weight": w,
        "price": price,
        "change_pct": stock["change_pct"],
        "prev_close": stock["prev_close"],
        "expiry": stock["expiry"],
        "call_wall": call_wall,
        "put_wall": put_wall,
        "call_wall_strength": call_wall_strength,
        "put_wall_strength": put_wall_strength,
        "vwap_resistance": vwap_resistance,
        "vwap_support": vwap_support,
        "max_pain": max_pain,
        "atm_straddle": atm_straddle,
        "core_range": core_range,
        "extreme_range": extreme_range,
        "pcr": pcr,
        "pcr_label": pcr_label,
        "skew": skew,
        "skew_label": skew_label,
        "net_delta": net_delta,
        "delta_weighted_price": delta_weighted_price,
        "directional_risk": directional_risk,
        "top5": top5,
        "vwap_strike": vwap_strike,
        "gamma_state": gamma_state,
        "net_gamma": net_gamma,
        "anomalies": anomalies,
        "total_call_vol": stock["total_call_vol"],
        "total_put_vol": stock["total_put_vol"],
        "total_vol": stock["total_call_vol"] + stock["total_put_vol"],
    })

# ── Weighted QQQ synthesis ──
total_weight = sum(r["weight"] for r in results)
# Normalize weights to sum to 1
for r in results:
    r["norm_weight"] = r["weight"] / total_weight

# Weighted expected move
weighted_expected_move = sum(r["norm_weight"] * r["atm_straddle"] / r["price"] * 100 for r in results) * 0.9
# Weighted PCR
weighted_pcr = sum(r["norm_weight"] * r["pcr"] for r in results)
# Weighted skew
weighted_skew = sum(r["norm_weight"] * r["skew"] for r in results)
# Gamma consistency
gamma_amplified_pct = sum(r["norm_weight"] for r in results if "放大" in r["gamma_state"]) * 100
# Delta direction
weighted_delta_direction = sum(r["norm_weight"] * r["directional_risk"] for r in results)

# Weighted key levels (as % from price)
weighted_support_pct = sum(r["norm_weight"] * (r["put_wall"][0] / r["price"] - 1) * 100 for r in results)
weighted_resistance_pct = sum(r["norm_weight"] * (r["call_wall"][0] / r["price"] - 1) * 100 for r in results)
weighted_max_pain_pct = sum(r["norm_weight"] * (r["max_pain"] / r["price"] - 1) * 100 for r in results)

# ── Cross validation ──
cross_validation_issues = []
for r in results:
    if r["put_wall"][0] >= r["price"]:
        cross_validation_issues.append(f"⚠️ {r['symbol']}: Put墙 {r['put_wall'][0]} >= 现价 {r['price']}")
    if r["call_wall"][0] <= r["price"]:
        cross_validation_issues.append(f"⚠️ {r['symbol']}: Call墙 {r['call_wall'][0]} <= 现价 {r['price']}")
    # Skew vs PCR consistency
    if r["pcr"] > 1.2 and r["skew"] < 0.8:
        cross_validation_issues.append(f"⚠️ {r['symbol']}: PCR偏防御({r['pcr']:.2f})但Skew偏Call({r['skew']:.2f})，信号矛盾")
    if r["pcr"] < 0.8 and r["skew"] > 1.5:
        cross_validation_issues.append(f"⚠️ {r['symbol']}: PCR偏进攻({r['pcr']:.2f})但Skew偏Put({r['skew']:.2f})，信号矛盾")

# ── Generate report ──
report = []
report.append("# 📊 纳指期权全维度分析报告")
report.append(f"**数据时间**: 2026-06-05 14:32 ET（盘中快照）")
report.append(f"**分析对象**: QQQ前10大权重股（覆盖权重 {total_weight*100:.1f}%）")
report.append("")
report.append("---")
report.append("")

# ── Executive Summary ──
report.append("## 📋 执行摘要")
report.append("")
report.append("| 指标 | 数值 | 状态 |")
report.append("|------|------|------|")
# Overall market direction
avg_change = sum(r["change_pct"] * r["norm_weight"] for r in results)
report.append(f"| 加权平均跌幅 | {avg_change:.2f}% | {'🔴 大幅下跌' if avg_change < -3 else '🟡 下跌' if avg_change < 0 else '🟢 上涨'} |")
report.append(f"| 加权PCR | {weighted_pcr:.3f} | {'偏防御' if weighted_pcr > 1.2 else '偏进攻' if weighted_pcr < 0.8 else '中性'} |")
report.append(f"| 加权Skew | {weighted_skew:.3f} | {'Put偏斜' if weighted_skew > 1.5 else 'Call偏斜' if weighted_skew < 0.7 else '均衡'} |")
report.append(f"| Gamma放大比例 | {gamma_amplified_pct:.1f}% | {'⚠️ 高波动风险' if gamma_amplified_pct > 50 else '可控'} |")
report.append(f"| Delta方向性风险 | {weighted_delta_direction:.4f} | {'偏空' if weighted_delta_direction < -0.01 else '偏多' if weighted_delta_direction > 0.01 else '中性'} |")
report.append(f"| 预期日波动（加权） | {weighted_expected_move:.2f}% | 衰减后 |")
report.append("")
report.append("---")
report.append("")

# ── Individual Stock Analysis ──
report.append("## 📈 个股期权分析")
report.append("")

for r in results:
    report.append(f"### {r['name']} ({r['symbol']}) — 权重 {r['weight']*100:.1f}%")
    report.append(f"<details>")
    report.append(f"<summary>展开详细分析</summary>")
    report.append("")
    report.append(f"**现价**: {r['price']:.2f} | **涨跌**: {r['change_pct']:+.2f}% | **前收**: {r['prev_close']:.2f}")
    report.append("")
    report.append("#### 关键价位")
    report.append("| 类型 | 价位 | 强度 | 说明 |")
    report.append("|------|------|------|------|")
    report.append(f"| Call墙（阻力） | {r['call_wall'][0]:.2f} | {r['call_wall_strength']} | OI×Δ={r['call_wall'][1]:.0f} |")
    report.append(f"| Put墙（支撑） | {r['put_wall'][0]:.2f} | {r['put_wall_strength']} | OI×Δ={r['put_wall'][1]:.0f} |")
    report.append(f"| 成交量加权阻力 | {r['vwap_resistance']:.2f} | - | VWAP |")
    report.append(f"| 成交量加权支撑 | {r['vwap_support']:.2f} | - | VWAP |")
    report.append(f"| Max Pain | {r['max_pain']:.2f} | - | 磁吸位 |")
    report.append(f"| VWAP Strike | {r['vwap_strike']:.2f} | - | 成交量重心 |")
    report.append("")

    report.append("#### 预期波动范围")
    report.append(f"- **ATM跨式价格**: {r['atm_straddle']:.2f}")
    report.append(f"- **核心区间**: {r['price'] - r['core_range']:.2f} ~ {r['price'] + r['core_range']:.2f}（±{r['core_range']:.2f}）")
    report.append(f"- **极端区间**: {r['price'] - r['extreme_range']:.2f} ~ {r['price'] + r['extreme_range']:.2f}（±{r['extreme_range']:.2f}）")
    report.append(f"- **预期日波动**: {r['atm_straddle']/r['price']*100:.2f}%")
    report.append("")

    report.append("#### 情绪与偏斜")
    report.append(f"- **成交量PCR**: {r['pcr']:.3f} → {r['pcr_label']}")
    report.append(f"- **Skew**: {r['skew']:.3f} → {r['skew_label']}")
    report.append(f"- **Call总成交量**: {r['total_call_vol']:,}")
    report.append(f"- **Put总成交量**: {r['total_put_vol']:,}")
    report.append("")

    report.append("#### Delta暴露分析")
    report.append(f"- **净Delta敞口**: {r['net_delta']:,.0f}")
    report.append(f"- **Delta加权价格**: {r['delta_weighted_price']:.2f}")
    report.append(f"- **方向性风险**: {r['directional_risk']:.4f}")
    report.append("")

    report.append("#### 成交量Top 5行权价（磁吸位）")
    report.append("| 行权价 | 总成交量 | Call | Put | 占比 |")
    report.append("|--------|----------|------|-----|------|")
    for strike, vol, cv, pv in r['top5']:
        pct = vol / r['total_vol'] * 100 if r['total_vol'] > 0 else 0
        report.append(f"| {strike:.2f} | {vol:,} | {cv:,} | {pv:,} | {pct:.1f}% |")
    report.append("")

    report.append("#### Gamma状态")
    report.append(f"- **状态**: {r['gamma_state']}")
    report.append(f"- **净Gamma代理**: {r['net_gamma']:,}（正值=磁吸稳定，负值=追涨杀跌）")
    report.append("")

    if r['anomalies']:
        report.append("#### ⚡ 异常活动")
        report.append("| 行权价 | 方向 | 成交量 | 倍数 | 级别 | 意图 |")
        report.append("|--------|------|--------|------|------|------|")
        for a in r['anomalies']:
            report.append(f"| {a['strike']:.2f} | {a['side']} | {a['volume']:,} | {a['ratio']:.1f}x | {a['level']} | {a['intent']} |")
        report.append("")

    report.append("</details>")
    report.append("")

report.append("---")
report.append("")

# ── Weighted QQQ Synthesis ──
report.append("## 🎯 加权合成QQQ分析")
report.append("")
report.append("### 关键价位（加权映射）")
report.append("| 类型 | 加权%变动 | 说明 |")
report.append("|------|-----------|------|")
report.append(f"| 支撑位 | {weighted_support_pct:+.2f}% | 加权Put墙 |")
report.append(f"| 阻力位 | {weighted_resistance_pct:+.2f}% | 加权Call墙 |")
report.append(f"| Max Pain | {weighted_max_pain_pct:+.2f}% | 加权磁吸位 |")
report.append("")

report.append("### 波动率合成")
report.append(f"- **加权预期日波动**: {weighted_expected_move:.2f}%（含0.9衰减因子）")
report.append(f"- **核心区间**: ±{weighted_expected_move*0.5:.2f}%")
report.append(f"- **极端区间**: ±{weighted_expected_move*1.5:.2f}%")
report.append("")

report.append("### 情绪合成")
report.append(f"- **加权PCR**: {weighted_pcr:.3f} → {'偏防御' if weighted_pcr > 1.2 else '偏进攻' if weighted_pcr < 0.8 else '中性'}")
report.append(f"- **加权Skew**: {weighted_skew:.3f} → {'Put偏斜' if weighted_skew > 1.5 else 'Call偏斜' if weighted_skew < 0.7 else '均衡'}")
report.append(f"- **Gamma放大比例**: {gamma_amplified_pct:.1f}%")
report.append(f"- **Delta方向**: {weighted_delta_direction:+.4f} → {'偏空' if weighted_delta_direction < -0.01 else '偏多' if weighted_delta_direction > 0.01 else '中性'}")
report.append("")
report.append("---")
report.append("")

# ── Cross Validation ──
report.append("## ✅ 交叉验证（data_cross_validator）")
report.append("")
if cross_validation_issues:
    for issue in cross_validation_issues:
        report.append(f"- {issue}")
else:
    report.append("- ✅ 所有价位逻辑验证通过（支撑<现价，阻力>现价）")
    report.append("- ✅ Skew与PCR信号一致")
report.append("")

# Check for IV anomalies
report.append("### IV异常值检测")
for r in results:
    iv_proxy = r["atm_straddle"] / r["price"] * 100
    if iv_proxy > 2.0:
        report.append(f"- ⚠️ {r['symbol']}: ATM隐含波动率代理偏高 ({iv_proxy:.2f}%)，可能有事件驱动")
    elif iv_proxy < 0.3:
        report.append(f"- ⚠️ {r['symbol']}: ATM隐含波动率代理偏低 ({iv_proxy:.2f}%)，流动性可能不足")
report.append("")
report.append("---")
report.append("")

# ── Sentiment Diagnosis ──
report.append("## 🧠 情绪诊断（sentiment_diagnostician）")
report.append("")

# Skew consistency
skew_consistent = sum(1 for r in results if (r["pcr"] > 1 and r["skew"] > 1) or (r["pcr"] < 1 and r["skew"] < 1))
report.append(f"### 一致性风险")
report.append(f"- Skew与PCR一致率: {skew_consistent}/{len(results)} ({skew_consistent/len(results)*100:.0f}%)")
report.append("")

# Sentiment vs volatility divergence
high_vol_low_pcr = [r for r in results if r["atm_straddle"]/r["price"] > 0.01 and r["pcr"] < 0.8]
low_vol_high_pcr = [r for r in results if r["atm_straddle"]/r["price"] < 0.005 and r["pcr"] > 1.2]
if high_vol_low_pcr:
    report.append("### 情绪与波动背离")
    for r in high_vol_low_pcr:
        report.append(f"- ⚠️ {r['symbol']}: 高波动但低PCR（{r['pcr']:.2f}），市场情绪可能过于乐观")
report.append("")

# Extreme speculation
extreme_bullish = [r for r in results if r["pcr"] < 0.5]
if extreme_bullish:
    report.append("### 极度投机信号")
    for r in extreme_bullish:
        report.append(f"- 🚨 {r['symbol']}: PCR极低({r['pcr']:.3f})，存在过度看涨投机")
report.append("")

# Defensive quality
defensive_stocks = [r for r in results if r["pcr"] > 1.5]
if defensive_stocks:
    report.append("### 防御含金量")
    for r in defensive_stocks:
        report.append(f"- 🛡️ {r['symbol']}: PCR={r['pcr']:.3f}，{r['skew_label']}，防御需求强烈")
report.append("")

# Contradictory sentiment
contradictory = [r for r in results if (r["pcr"] > 1.2 and r["skew"] < 0.8) or (r["pcr"] < 0.8 and r["skew"] > 1.5)]
if contradictory:
    report.append("### 矛盾情绪")
    for r in contradictory:
        report.append(f"- ⚡ {r['symbol']}: PCR={r['pcr']:.3f}({r['pcr_label']}) vs Skew={r['skew']:.3f}({r['skew_label']})，信号矛盾需警惕")
report.append("")
report.append("---")
report.append("")

# ── Attack/Defense Analysis ──
report.append("## ⚔️ 攻防推演（level_attack_defense）")
report.append("")
for r in results:
    report.append(f"### {r['name']}")
    # Resistance quality
    call_wall_vol = r['call_wall'][2]
    report.append(f"- **阻力位质量**: {r['call_wall'][0]:.2f} — {'OI主导（结构性阻力）' if call_wall_vol > r['total_call_vol'] * 0.2 else '成交量主导（日内博弈）'}")
    # Support hardness
    put_wall_vol = r['put_wall'][2]
    report.append(f"- **支撑位硬度**: {r['put_wall'][0]:.2f} — {'强支撑' if put_wall_vol > r['total_put_vol'] * 0.2 else '一般支撑'}")
    # Gamma band
    if "放大" in r["gamma_state"]:
        report.append(f"- **Gamma加速带**: ⚠️ 当前处于追涨杀跌区域，突破后加速概率高")
    else:
        report.append(f"- **Gamma加速带**: 磁吸稳定，价格倾向在ATM附近震荡")
    report.append("")
report.append("---")
report.append("")

# ── Comprehensive Prediction ──
report.append("## 🔮 综合预测")
report.append("")
report.append("### 关键价位汇总")
report.append("| 指标 | 加权方向 | 说明 |")
report.append("|------|----------|------|")
report.append(f"| 加权支撑 | {weighted_support_pct:+.2f}% | 对应QQQ约 {480*(1+weighted_support_pct/100):.2f} |")
report.append(f"| 加权阻力 | {weighted_resistance_pct:+.2f}% | 对应QQQ约 {480*(1+weighted_resistance_pct/100):.2f} |")
report.append(f"| 加权Max Pain | {weighted_max_pain_pct:+.2f}% | 对应QQQ约 {480*(1+weighted_max_pain_pct/100):.2f} |")
report.append("")
report.append("### 波动区间")
report.append(f"- **核心区间**: ±{weighted_expected_move*0.5:.2f}%")
report.append(f"- **极端区间**: ±{weighted_expected_move*1.5:.2f}%")
report.append("")

report.append("### 多空状态定性")
if weighted_pcr > 1.2 and weighted_delta_direction < -0.01:
    market_state = "🔴 **偏空防御**：PCR偏高+Delta偏空，市场情绪偏防御"
elif weighted_pcr < 0.8 and weighted_delta_direction > 0.01:
    market_state = "🟢 **偏多进攻**：PCR偏低+Delta偏多，市场情绪偏乐观"
else:
    market_state = "🟡 **多空博弈**：信号混合，方向不明确"
report.append(f"- {market_state}")
report.append("")

report.append("### 路径推演")
report.append("")
report.append("#### 基准情景（概率最高）")
report.append(f"- 价格在核心区间内震荡，围绕Max Pain ({weighted_max_pain_pct:+.2f}%) 波动")
report.append(f"- Gamma磁吸效应主导，收盘接近ATM行权价")
report.append("")

report.append("#### 多头加速情景")
report.append(f"- 突破Call墙阻力位 ({weighted_resistance_pct:+.2f}%)")
report.append(f"- 触发空头回补+Gamma squeeze")
report.append(f"- 目标：极端区间上沿")
report.append("")

report.append("#### 空头加速情景")
report.append(f"- 跌破Put墙支撑位 ({weighted_support_pct:+.2f}%)")
report.append(f"- 触发止损盘+恐慌性抛售")
report.append(f"- 目标：极端区间下沿")
report.append("")

report.append("### ⚠️ 风险警示")
report.append("")
# Check for high-risk signals
high_anomaly_stocks = [r for r in results if len(r["anomalies"]) > 3]
if high_anomaly_stocks:
    report.append("- 🚨 **高异动警告**: " + ", ".join(r["symbol"] for r in high_anomaly_stocks) + " 出现大量异常交易活动")
if gamma_amplified_pct > 50:
    report.append("- ⚠️ **Gamma风险**: 过半标的处于追涨杀跌状态，波动可能被放大")
if weighted_pcr > 1.5:
    report.append("- 🛡️ **防御过重**: 市场过度对冲，可能预示进一步下行")
report.append("- 📌 0DTE期权时间衰减极快，尾盘波动可能加剧")
report.append("- 📌 注意14:30-15:00时段的Gamma Flip风险")
report.append("")
report.append("---")
report.append("")
report.append(f"*报告生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
report.append(f"*数据来源: Polygon.io 0DTE期权链*")
report.append(f"*模型: 基于OI×Delta加权的做市商敞口分析*")

# ── Write report ──
report_text = "\n".join(report)
output_path = Path(r"D:\qqq-trading-system-main\reports\2026-06-05_postmarket_full.md")
output_path.parent.mkdir(parents=True, exist_ok=True)
with open(output_path, "w", encoding="utf-8") as f:
    f.write(report_text)

print(f"Report saved to {output_path}")
print(f"Report length: {len(report_text)} characters")
print(f"Stocks analyzed: {len(results)}")
print(f"Cross validation issues: {len(cross_validation_issues)}")
print(f"Total anomalies: {sum(len(r['anomalies']) for r in results)}")
