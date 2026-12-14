#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从缓存生成summary JSON"""
import os, sys, io, json, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from datetime import datetime
from zoneinfo import ZoneInfo
from data_fetcher import StockOptionChain, OptionContract
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from data_validator import validate_all, get_valid_analyses
from anomaly_interpreter import generate_anomaly_analysis
from sentiment_diagnostician import generate_diagnosis
from level_analyzer import generate_level_battle_analysis
from qqq_predictor import QQQPredictor

TZ_ET = ZoneInfo("America/New_York")

def load_chain(filepath):
    with open(filepath, 'r', encoding='utf-8') as f:
        data = json.load(f)
    contracts = [OptionContract(
        symbol=c.get('symbol',''), strike=float(c.get('strike',0)),
        cp=c.get('cp',''), bid=float(c.get('bid',0)), ask=float(c.get('ask',0)),
        last=float(c.get('last',0)), volume=int(c.get('volume',0)),
        open_interest=int(c.get('open_interest',0)), iv=float(c.get('iv',0)),
        delta=float(c.get('delta',0)), gamma=float(c.get('gamma',0)),
        theta=float(c.get('theta',0)), vega=float(c.get('vega',0)),
        expiry=c.get('expiry','')
    ) for c in data.get('contracts',[])]
    return StockOptionChain(
        symbol=data.get('symbol',''), spot_price=float(data.get('spot_price',0)),
        expiry=data.get('expiry',''), fetch_time=data.get('fetch_time',''),
        contracts=contracts
    )

def main():
    now_et = datetime.now(TZ_ET)
    date_str = now_et.strftime('%Y-%m-%d')
    date_compact = now_et.strftime('%Y%m%d')
    cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache')

    symbols = ["QQQ","NVDA","AAPL","MSFT","AMZN","MU","AMD","GOOGL","TSLA","GOOG","AVGO"]
    chains = {}
    qqq_chain = None
    for sym in symbols:
        fpath = os.path.join(cache_dir, f'{sym}_{date_compact}.json')
        if not os.path.exists(fpath):
            continue
        chain = load_chain(fpath)
        if sym == 'QQQ':
            qqq_chain = chain
        else:
            chains[sym] = chain

    analyses = {}
    for sym, chain in chains.items():
        try:
            analyses[sym] = analyze_stock(chain)
        except:
            pass

    validation = validate_all(analyses, date_str)
    valid_analyses = get_valid_analyses(analyses, validation)
    sentiment = aggregate(valid_analyses, date_str)
    anomaly_analysis = generate_anomaly_analysis(valid_analyses, date_str)
    sentiment_diagnosis = generate_diagnosis(valid_analyses, date_str)

    prediction = None
    qqq_analysis = None
    try:
        predictor = QQQPredictor()
        prediction = predictor.predict_from_chain(qqq_chain, chains, max_expiry_days=5)
        qqq_analysis = prediction.qqq_analysis if hasattr(prediction, 'qqq_analysis') else None
    except:
        pass

    battle_analysis = generate_level_battle_analysis(valid_analyses, qqq_analysis, date_str)

    summary_json = {
        'date': date_str,
        'source': 'cache',
        'market_sentiment': {
            'avg_put_skew': sentiment.avg_put_skew,
            'skew_consistency': sentiment.skew_bullish_count / 10 if sentiment else 0,
            'avg_atm_iv': sentiment.avg_atm_iv,
            'iv_dispersion': sentiment.iv_dispersion,
            'gamma_tendency': sentiment.gamma_tendency,
            'weighted_net_delta': sentiment.weighted_net_delta_pct,
            'weighted_pcr_volume': sentiment.weighted_volume_pcr,
            'summary': sentiment.summary,
        },
        'stocks': [],
        'anomalies': [],
        'qqq': None,
    }
    for sym, a in valid_analyses.items():
        kl = a.key_levels
        stock_data = {
            'symbol': sym.replace('.US',''),
            'price': a.spot_price,
            'support': {'put_wall': kl.put_wall, 'put_wall_strength': kl.put_wall_strength},
            'resistance': {'call_wall': kl.call_wall, 'call_wall_strength': kl.call_wall_strength},
            'expected_day_move': a.expected_move.daily_move,
            'expected_day_move_pct': a.expected_move.daily_pct,
            'expected_week_move': a.expected_move.weekly_move,
            'put_skew': a.skew.put_skew,
            'atm_iv': a.atm_iv,
            'gamma': a.gamma_profile.gamma_tendency,
            'unusual_contracts': [
                {'type': c.type, 'strike': c.strike, 'detail': c.detail, 'severity': c.severity}
                for c in (a.anomalies[:5] if a.anomalies else [])
            ],
        }
        summary_json['stocks'].append(stock_data)
    for a in sentiment.all_anomalies:
        summary_json['anomalies'].append({'symbol': a['symbol'], 'severity': a['severity'], 'detail': a['detail']})
    if prediction and prediction.qqq_spot > 0:
        summary_json['qqq'] = {
            'spot': prediction.qqq_spot,
            'sentiment_label': prediction.sentiment.label,
            'sentiment_score': prediction.sentiment.score,
        }
    if qqq_chain:
        qqq_contracts = qqq_chain.contracts
        calls = [c for c in qqq_contracts if c.cp == 'call']
        puts = [c for c in qqq_contracts if c.cp == 'put']
        total_call_vol = sum(c.volume for c in calls)
        total_put_vol = sum(c.volume for c in puts)
        total_call_oi = sum(c.open_interest for c in calls)
        total_put_oi = sum(c.open_interest for c in puts)
        pcr_vol = total_put_vol / total_call_vol if total_call_vol > 0 else 0
        pcr_oi = total_put_oi / total_call_oi if total_call_oi > 0 else 0
        atm_calls = [c for c in calls if abs(c.strike - qqq_chain.spot_price) <= 3]
        atm_puts = [c for c in puts if abs(c.strike - qqq_chain.spot_price) <= 3]
        atm_iv = 0.0
        if atm_calls:
            atm_iv = sum(c.iv for c in atm_calls) / len(atm_calls)
        elif atm_puts:
            atm_iv = sum(c.iv for c in atm_puts) / len(atm_puts)
        summary_json['qqq_chain'] = {
            'spot': qqq_chain.spot_price,
            'pcr_vol': pcr_vol,
            'pcr_oi': pcr_oi,
            'atm_iv': atm_iv,
            'total_call_vol': total_call_vol,
            'total_put_vol': total_put_vol,
            'total_call_oi': total_call_oi,
            'total_put_oi': total_put_oi,
            'contracts_count': len(qqq_contracts),
        }

    summary_path = os.path.join(cache_dir, f'summary_{date_compact}.json')
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary_json, f, indent=2, ensure_ascii=False)
    print(f"OK: {summary_path}")

if __name__ == '__main__':
    main()
