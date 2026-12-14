"""获取盘后期权链数据（带限速保护）"""
import os, sys, json, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'option_chain_analytics'))

from data_fetcher import DataFetcher

fetcher = DataFetcher(cache_dir=os.path.join(os.path.dirname(__file__), 'data', 'intraday'))
# SDK内置限速，无需手动设置间隔
fetcher.batch_size = 500  # 使用官方上限

if not fetcher.connect():
    print("Connection failed")
    sys.exit(1)

print("Fetching latest option chain data (with rate limit protection)...")
results, qqq_chain = fetcher.fetch_all(max_expiry_days=5)  # 夜盘分析需覆盖周度到期(AMD/MU/GOOG最近到期在4天后)

if not results:
    print("No data fetched")
    sys.exit(1)

if qqq_chain:
    print(f"  QQQ: {len(qqq_chain.contracts)} contracts, spot=${qqq_chain.spot_price:.2f}")
else:
    print("  ⚠️ QQQ data not available")

# Build structured output for deep strategist
now_str = time.strftime('%Y-%m-%d %H:%M:%S')
stocks_data = []

# Weights
weights = {
    'NVDA': 0.0851, 'AAPL': 0.0727, 'MSFT': 0.0515, 'MU': 0.0520,
    'AMZN': 0.0433, 'AMD': 0.0369, 'AVGO': 0.0359, 'TSLA': 0.0332,
    'GOOGL': 0.0331, 'GOOG': 0.0306
}

for sym, chain in results.items():
    spot = chain.spot_price
    w = weights.get(sym, 0)
    
    calls = [c for c in chain.contracts if c.cp == 'call']
    puts = [c for c in chain.contracts if c.cp == 'put']
    
    total_call_vol = sum(c.volume for c in calls)
    total_put_vol = sum(c.volume for c in puts)
    pcr = total_put_vol / total_call_vol if total_call_vol > 0 else 0
    
    # ATM straddle
    atm_calls = [c for c in calls if abs(c.strike - spot) < 5]
    atm_puts = [c for c in puts if abs(c.strike - spot) < 5]
    atm_straddle = 0
    expected_pct = 0
    atm_strike = spot
    if atm_calls and atm_puts:
        best_call = min(atm_calls, key=lambda c: abs(c.strike - spot))
        best_put = min(atm_puts, key=lambda c: abs(c.strike - spot))
        call_mid = (best_call.bid + best_call.ask) / 2 if best_call.bid > 0 else best_call.last
        put_mid = (best_put.bid + best_put.ask) / 2 if best_put.bid > 0 else best_put.last
        atm_straddle = round(call_mid + put_mid, 2)
        atm_strike = best_call.strike
        expected_pct = round((call_mid + put_mid) / spot * 100, 2)
    
    # Max Pain
    strikes = sorted(set(c.strike for c in chain.contracts))
    min_pain = float('inf')
    max_pain = spot
    for k in strikes:
        pain = 0
        for c in chain.contracts:
            if c.cp == 'call' and c.volume > 0:
                pain += max(0, k - c.strike) * c.volume * 0.01
            elif c.cp == 'put' and c.volume > 0:
                pain += max(0, c.strike - k) * c.volume * 0.01
        if pain < min_pain:
            min_pain = pain
            max_pain = k
    
    # Volume by strike
    vol_strikes = []
    for s in strikes:
        cv = sum(c.volume for c in calls if c.strike == s)
        pv = sum(c.volume for c in puts if c.strike == s)
        if cv > 0:
            vol_strikes.append({'strike': s, 'type': 'CALL', 'volume': cv})
        if pv > 0:
            vol_strikes.append({'strike': s, 'type': 'PUT', 'volume': pv})
    
    max_call = max([v for v in vol_strikes if v['type'] == 'CALL'], key=lambda x: x['volume'], default={'strike': 0, 'volume': 0})
    max_put = max([v for v in vol_strikes if v['type'] == 'PUT'], key=lambda x: x['volume'], default={'strike': 0, 'volume': 0})
    
    # Skew (OTM put avg price vs OTM call avg price)
    otm_calls = [c for c in calls if c.strike > spot and c.volume > 0]
    otm_puts = [c for c in puts if c.strike < spot and c.volume > 0]
    call_avg = sum((c.bid + c.ask) / 2 if c.bid > 0 else c.last for c in otm_calls) / len(otm_calls) if otm_calls else 0
    put_avg = sum((c.bid + c.ask) / 2 if c.bid > 0 else c.last for c in otm_puts) / len(otm_puts) if otm_puts else 0
    skew = ((put_avg - call_avg) / call_avg * 100) if call_avg > 0 else 0
    
    stock = {
        'symbol': f'{sym}.US',
        'name': sym,
        'weight': w,
        'price': spot,
        'expiry': chain.expiry,
        'dte': 0,
        'atm_strike': atm_strike,
        'total_call_vol': total_call_vol,
        'total_put_vol': total_put_vol,
        'pcr_volume': round(pcr, 3),
        'atm_straddle': atm_straddle,
        'expected_move_pct': expected_pct,
        'max_pain': max_pain,
        'skew': round(skew, 2),
        'max_call_strike': max_call.get('strike', 0),
        'max_call_vol': max_call.get('volume', 0),
        'max_put_strike': max_put.get('strike', 0),
        'max_put_vol': max_put.get('volume', 0),
        'strikes': vol_strikes,
    }
    
    # Change %
    # We don't have prev_close, so estimate from ATM straddle
    stock['change_pct'] = 0  # Will be filled if available
    
    stocks_data.append(stock)
    print(f"  {sym}: {len(chain.contracts)} contracts, spot=${spot:.2f}, PCR={pcr:.3f}")

# Add QQQ data if available
if qqq_chain:
    qqq_spot = qqq_chain.spot_price
    qqq_calls = [c for c in qqq_chain.contracts if c.cp == 'call']
    qqq_puts = [c for c in qqq_chain.contracts if c.cp == 'put']
    qqq_total_call_vol = sum(c.volume for c in qqq_calls)
    qqq_total_put_vol = sum(c.volume for c in qqq_puts)
    qqq_pcr = qqq_total_put_vol / qqq_total_call_vol if qqq_total_call_vol > 0 else 0

    # QQQ ATM straddle
    qqq_atm_calls = [c for c in qqq_calls if abs(c.strike - qqq_spot) < 5]
    qqq_atm_puts = [c for c in qqq_puts if abs(c.strike - qqq_spot) < 5]
    qqq_atm_straddle = 0
    qqq_expected_pct = 0
    if qqq_atm_calls and qqq_atm_puts:
        best_call = min(qqq_atm_calls, key=lambda c: abs(c.strike - qqq_spot))
        best_put = min(qqq_atm_puts, key=lambda c: abs(c.strike - qqq_spot))
        call_mid = (best_call.bid + best_call.ask) / 2 if best_call.bid > 0 else best_call.last
        put_mid = (best_put.bid + best_put.ask) / 2 if best_put.bid > 0 else best_put.last
        qqq_atm_straddle = round(call_mid + put_mid, 2)
        qqq_expected_pct = round((call_mid + put_mid) / qqq_spot * 100, 2)

    qqq_stock = {
        'symbol': 'QQQ.US',
        'name': 'QQQ',
        'weight': 0,
        'price': qqq_spot,
        'expiry': qqq_chain.expiry,
        'dte': 0,
        'total_call_vol': qqq_total_call_vol,
        'total_put_vol': qqq_total_put_vol,
        'pcr_volume': round(qqq_pcr, 3),
        'atm_straddle': qqq_atm_straddle,
        'expected_move_pct': qqq_expected_pct,
        'skew': 0,
        'change_pct': 0,
        'strikes': [],
    }
    stocks_data.insert(0, qqq_stock)  # QQQ放在最前面
    print(f"  QQQ: {len(qqq_chain.contracts)} contracts, spot=${qqq_spot:.2f}, PCR={qqq_pcr:.3f}")

# Save
out = {
    'fetch_time': now_str,
    'stocks': stocks_data
}

out_dir = os.path.join(os.path.dirname(__file__), 'data', 'intraday')
out_file = os.path.join(out_dir, f'top10_options_{time.strftime("%Y%m%d_%H%M")}.json')
with open(out_file, 'w', encoding='utf-8') as f:
    json.dump(out, f, ensure_ascii=False, indent=2, default=str)

print(f"\nSaved to {out_file}")
print(f"Total: {len(stocks_data)} stocks")
