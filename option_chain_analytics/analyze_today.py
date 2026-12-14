"""
纳指前十期权日报 - 数据聚合分析脚本
从原始期权链数据中提取关键指标
"""
import json
import os
from pathlib import Path
from collections import defaultdict
import math

CACHE_DIR = Path("D:/qqq-trading-system-main/option_chain_analytics/cache")
DATE = "20260609"

TICKERS = ["QQQ", "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "AMD", "MU"]

def load_data(ticker):
    fpath = CACHE_DIR / f"{ticker}_{DATE}.json"
    if not fpath.exists():
        return None
    with open(fpath, 'r', encoding='utf-8') as f:
        return json.load(f)

def analyze_ticker(ticker):
    data = load_data(ticker)
    if not data:
        return None
    
    spot = data.get('spot_price', 0)
    contracts = data.get('contracts', [])
    expiry = data.get('expiry', DATE)
    
    # Separate calls and puts
    calls = [c for c in contracts if c['cp'] == 'call' and c['volume'] > 0]
    puts = [c for c in contracts if c['cp'] == 'put' and c['volume'] > 0]
    
    # All contracts with volume or OI
    active_calls = [c for c in contracts if c['cp'] == 'call' and (c['volume'] > 0 or c['open_interest'] > 0)]
    active_puts = [c for c in contracts if c['cp'] == 'put' and (c['volume'] > 0 or c['open_interest'] > 0)]
    
    # Total volumes
    call_volume = sum(c['volume'] for c in calls)
    put_volume = sum(c['volume'] for c in puts)
    total_volume = call_volume + put_volume
    
    # PCR by volume
    pcr_volume = put_volume / call_volume if call_volume > 0 else float('inf')
    
    # Total OI
    call_oi = sum(c['open_interest'] for c in active_calls)
    put_oi = sum(c['open_interest'] for c in active_puts)
    pcr_oi = put_oi / call_oi if call_oi > 0 else float('inf')
    
    # Find ATM IV (closest to spot)
    atm_call = min(active_calls, key=lambda c: abs(c['strike'] - spot), default=None) if active_calls else None
    atm_put = min(active_puts, key=lambda c: abs(c['strike'] - spot), default=None) if active_puts else None
    atm_iv = 0
    if atm_call and atm_put:
        atm_iv = (atm_call.get('iv', 0) + atm_put.get('iv', 0)) / 2
    elif atm_call:
        atm_iv = atm_call.get('iv', 0)
    elif atm_put:
        atm_iv = atm_put.get('iv', 0)
    
    # Find highest volume strikes (unusual activity)
    top_calls = sorted(calls, key=lambda c: c['volume'], reverse=True)[:5]
    top_puts = sorted(puts, key=lambda c: c['volume'], reverse=True)[:5]
    
    # Put wall = strike with highest put OI
    put_wall_strike = 0
    put_wall_oi = 0
    for c in active_puts:
        if c['open_interest'] > put_wall_oi:
            put_wall_oi = c['open_interest']
            put_wall_strike = c['strike']
    
    # Call wall = strike with highest call OI
    call_wall_strike = 0
    call_wall_oi = 0
    for c in active_calls:
        if c['open_interest'] > call_wall_oi:
            call_wall_oi = c['open_interest']
            call_wall_strike = c['strike']
    
    # Volume-weighted average strike (center of activity)
    if total_volume > 0:
        vol_weighted_strike = sum(c['strike'] * c['volume'] for c in contracts if c['volume'] > 0) / total_volume
    else:
        vol_weighted_strike = spot
    
    # Put skew: compare OTM put IV vs ATM IV
    otm_puts = [c for c in active_puts if c['strike'] < spot * 0.97 and c['iv'] > 0]
    otm_calls = [c for c in active_calls if c['strike'] > spot * 1.03 and c['iv'] > 0]
    
    avg_otm_put_iv = sum(c['iv'] for c in otm_puts) / len(otm_puts) if otm_puts else 0
    avg_otm_call_iv = sum(c['iv'] for c in otm_calls) / len(otm_calls) if otm_calls else 0
    
    put_skew = (avg_otm_put_iv - atm_iv) / atm_iv * 100 if atm_iv > 0 else 0
    call_skew = (avg_otm_call_iv - atm_iv) / atm_iv * 100 if atm_iv > 0 else 0
    
    # Gamma exposure: sum of gamma * OI for ATM options
    atm_range = spot * 0.03  # 3% range
    gamma_exposure = 0
    for c in contracts:
        if abs(c['strike'] - spot) < atm_range and c.get('gamma', 0) > 0:
            sign = 1 if c['cp'] == 'call' else -1
            gamma_exposure += sign * c['gamma'] * c['open_interest']
    
    # Expected move from ATM straddle
    if atm_call and atm_put:
        atm_straddle = atm_call.get('ask', 0) + atm_put.get('ask', 0) if atm_call.get('ask', 0) > 0 and atm_put.get('ask', 0) > 0 else 0
        if atm_straddle == 0:
            atm_straddle = atm_call.get('last', 0) + atm_put.get('last', 0)
        expected_move = atm_straddle
        expected_move_pct = expected_move / spot * 100 if spot > 0 else 0
    else:
        expected_move = 0
        expected_move_pct = 0
    
    # Find volume support/resistance
    # Support: highest put volume strike below spot
    put_strikes_below = [(c['strike'], c['volume']) for c in puts if c['strike'] < spot]
    volume_support = max(put_strikes_below, key=lambda x: x[1], default=(0, 0))
    
    # Resistance: highest call volume strike above spot
    call_strikes_above = [(c['strike'], c['volume']) for c in calls if c['strike'] > spot]
    volume_resistance = max(call_strikes_above, key=lambda x: x[1], default=(0, 0))
    
    return {
        'symbol': ticker,
        'spot_price': spot,
        'expiry': expiry,
        'call_volume': call_volume,
        'put_volume': put_volume,
        'total_volume': total_volume,
        'pcr_volume': round(pcr_volume, 3),
        'call_oi': call_oi,
        'put_oi': put_oi,
        'pcr_oi': round(pcr_oi, 3),
        'atm_iv': round(atm_iv, 4),
        'put_skew_pct': round(put_skew, 2),
        'call_skew_pct': round(call_skew, 2),
        'put_wall': {'strike': put_wall_strike, 'oi': put_wall_oi},
        'call_wall': {'strike': call_wall_strike, 'oi': call_wall_oi},
        'vol_weighted_strike': round(vol_weighted_strike, 2),
        'expected_move': round(expected_move, 2),
        'expected_move_pct': round(expected_move_pct, 2),
        'gamma_exposure': round(gamma_exposure, 4),
        'volume_support': {'strike': volume_support[0], 'volume': volume_support[1]},
        'volume_resistance': {'strike': volume_resistance[0], 'volume': volume_resistance[1]},
        'top_call_volume': [{'strike': c['strike'], 'vol': c['volume'], 'oi': c['open_interest']} for c in top_calls],
        'top_put_volume': [{'strike': c['strike'], 'vol': c['volume'], 'oi': c['open_interest']} for c in top_puts],
        'unusual_contracts': []
    }

def find_unusual(ticker_data):
    """Find contracts with volume > 5x average"""
    data = load_data(ticker_data['symbol'].replace('.US', ''))
    if not data:
        return []
    
    contracts = data['contracts']
    active = [c for c in contracts if c['volume'] > 0]
    if not active:
        return []
    
    avg_vol = sum(c['volume'] for c in active) / len(active)
    threshold = max(avg_vol * 5, 100)  # At least 100 volume
    
    unusual = []
    for c in active:
        if c['volume'] >= threshold:
            unusual.append({
                'type': c['cp'].upper(),
                'strike': c['strike'],
                'vol': c['volume'],
                'oi': c['open_interest'],
                'avg_vol': round(avg_vol, 0)
            })
    
    # Sort by volume desc
    unusual.sort(key=lambda x: x['vol'], reverse=True)
    return unusual[:10]

# Run analysis
results = {}
for ticker in TICKERS:
    r = analyze_ticker(ticker)
    if r:
        r['unusual_contracts'] = find_unusual(r)
        results[ticker] = r

# Print summary
print("=" * 80)
print(f"纳指前十期权日报数据汇总 | 2026-06-09")
print("=" * 80)

for ticker, d in results.items():
    print(f"\n{'='*60}")
    print(f"  {ticker} | 现价: ${d['spot_price']}")
    print(f"  到期: {d['expiry']}")
    print(f"{'='*60}")
    print(f"  Call成交量: {d['call_volume']:,}  Put成交量: {d['put_volume']:,}  PCR(vol): {d['pcr_volume']}")
    print(f"  Call OI: {d['call_oi']:,}  Put OI: {d['put_oi']:,}  PCR(OI): {d['pcr_oi']}")
    print(f"  ATM IV: {d['atm_iv']*100:.1f}%")
    print(f"  Put Skew: {d['put_skew_pct']:+.1f}%  Call Skew: {d['call_skew_pct']:+.1f}%")
    print(f"  Put Wall: ${d['put_wall']['strike']} (OI: {d['put_wall']['oi']:,})")
    print(f"  Call Wall: ${d['call_wall']['strike']} (OI: {d['call_wall']['oi']:,})")
    print(f"  成交量支撑: ${d['volume_support']['strike']} (vol: {d['volume_support']['volume']:,})")
    print(f"  成交量阻力: ${d['volume_resistance']['strike']} (vol: {d['volume_resistance']['volume']:,})")
    print(f"  预期日波动: ${d['expected_move']} ({d['expected_move_pct']:.1f}%)")
    print(f"  Gamma暴露: {d['gamma_exposure']}")
    print(f"  成交量加权行权价: ${d['vol_weighted_strike']}")
    if d['unusual_contracts']:
        print(f"  异动合约:")
        for u in d['unusual_contracts'][:5]:
            print(f"    {u['type']} ${u['strike']} vol={u['vol']:,} oi={u['oi']:,}")

# Market sentiment overview
print(f"\n{'='*80}")
print("  市场情绪总览")
print(f"{'='*80}")

# Weighted PCR
total_call_vol = sum(r['call_volume'] for r in results.values())
total_put_vol = sum(r['put_volume'] for r in results.values())
weighted_pcr = total_put_vol / total_call_vol if total_call_vol > 0 else 0
print(f"  加权PCR(成交量): {weighted_pcr:.3f}")

# Skew consistency
skew_data = [(t, d['put_skew_pct']) for t, d in results.items()]
negative_skew_count = sum(1 for _, s in skew_data if s < 0)
print(f"  Put Skew负值比例: {negative_skew_count}/{len(skew_data)}")
for t, s in skew_data:
    print(f"    {t}: {s:+.1f}%")

# IV dispersion
ivs = [d['atm_iv'] for d in results.values() if d['atm_iv'] > 0]
if ivs:
    avg_iv = sum(ivs) / len(ivs)
    iv_dispersion = max(ivs) - min(ivs)
    print(f"  平均ATM IV: {avg_iv*100:.1f}%")
    print(f"  IV离散度: {iv_dispersion*100:.1f}%")
    for t, d in results.items():
        if d['atm_iv'] > 0:
            print(f"    {t}: {d['atm_iv']*100:.1f}%")

# Save results to JSON
output = {
    'date': '2026-06-09',
    'market_sentiment': {
        'weighted_pcr_volume': round(weighted_pcr, 3),
        'skew_consistency': round(negative_skew_count / len(skew_data), 2) if skew_data else 0,
        'avg_atm_iv': round(avg_iv * 100, 1) if ivs else 0,
        'iv_dispersion': round(iv_dispersion * 100, 1) if ivs else 0,
    },
    'stocks': results
}

output_path = CACHE_DIR / f"analysis_{DATE}.json"
with open(output_path, 'w', encoding='utf-8') as f:
    json.dump(output, f, indent=2, ensure_ascii=False)
print(f"\n分析结果已保存至: {output_path}")
