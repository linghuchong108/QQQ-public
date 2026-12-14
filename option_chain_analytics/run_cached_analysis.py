#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从缓存文件加载今日数据并运行分析流水线（跳过LongBridge API）
"""
import os, sys, json, traceback
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from data_fetcher import DataFetcher, StockOptionChain
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from data_validator import validate_all, get_valid_analyses
from anomaly_interpreter import generate_anomaly_analysis
from sentiment_diagnostician import generate_diagnosis
from level_analyzer import generate_level_battle_analysis
from qqq_predictor import QQQPredictor

TZ_ET = ZoneInfo("America/New_York")

def load_from_cache():
    now_et = datetime.now(TZ_ET)
    date_compact = now_et.strftime('%Y%m%d')
    fetcher = DataFetcher()
    
    SYMBOLS = ["QQQ.US", "NVDA.US", "AAPL.US", "MSFT.US", "AMZN.US", "MU.US",
               "AMD.US", "GOOGL.US", "TSLA.US", "GOOG.US", "AVGO.US"]
    
    chains = {}
    qqq_chain = None
    
    for sym in SYMBOLS:
        chain = fetcher.load_cache(sym, date_compact)
        if chain:
            key = sym.replace('.US', '')
            if key == 'QQQ':
                qqq_chain = chain
            else:
                chains[key] = chain
            print(f"  ✓ {sym}: spot=${chain.spot_price:.2f}, {len(chain.contracts)} contracts")
        else:
            print(f"  ✗ {sym}: no cached data for {date_compact}")
    
    return chains, qqq_chain, date_compact

def main():
    print(f"\n{'='*60}")
    print(f"  纳指前十期权日报 - 缓存分析模式")
    print(f"  {datetime.now(TZ_ET).strftime('%Y-%m-%d %H:%M ET')}")
    print(f"{'='*60}")
    
    # Step 1: Load from cache
    print("\n[1] 从缓存加载数据...")
    chains, qqq_chain, date_compact = load_from_cache()
    date_str = datetime.now(TZ_ET).strftime('%Y-%m-%d')
    
    if not chains:
        print("❌ 没有缓存数据可用")
        return False
    
    print(f"\n  加载 {len(chains)} 只股票，QQQ: {'✅' if qqq_chain else '❌'}")
    
    # Step 2: Analyze
    print("\n[2] 个股深度分析...")
    analyses = {}
    for sym, chain in chains.items():
        try:
            analysis = analyze_stock(chain)
            analyses[sym] = analysis
            kl = analysis.key_levels
            print(f"  {sym}: ${analysis.spot_price:.1f} | "
                  f"支撑=${kl.put_wall:.0f} 阻力=${kl.call_wall:.0f} | "
                  f"Skew={analysis.skew.put_skew:+.1f}% IV={analysis.atm_iv:.0%}", flush=True)
        except Exception as e:
            print(f"  FAIL {sym}: {e}", flush=True)
            traceback.print_exc()
    
    if not analyses:
        print("❌ 分析失败")
        return False
    
    # Step 3: Validate
    print("\n[3] 数据质量验证...")
    validation = validate_all(analyses, date_str)
    print(f"  {validation.validation_summary}", flush=True)
    valid_analyses = get_valid_analyses(analyses, validation)
    print(f"  有效: {len(valid_analyses)}/{len(analyses)}", flush=True)
    
    # Step 4: Aggregate
    print("\n[4] 市场情绪聚合...")
    sentiment = aggregate(valid_analyses, date_str)
    print(f"  {sentiment.summary}", flush=True)
    
    # Step 5: Anomaly interpretation
    print("\n[5] 异常行为解读...")
    anomaly_analysis = generate_anomaly_analysis(valid_analyses, date_str)
    print(f"  异常信号: {len(anomaly_analysis.interpretations)} 个")
    if anomaly_analysis.high_severity_count > 0:
        print(f"  ⚠️ 高严重度: {anomaly_analysis.high_severity_count}")
    
    # Step 6: Sentiment diagnosis
    print("\n[6] 情绪深度诊断...")
    sentiment_diagnosis = generate_diagnosis(valid_analyses, date_str)
    print(f"  诊断: {sentiment_diagnosis.diagnosis_summary}")
    
    # Step 7: QQQ prediction
    print("\n[7] QQQ预测...")
    prediction = None
    qqq_analysis = None
    if qqq_chain:
        try:
            predictor = QQQPredictor()
            prediction = predictor.predict_from_chain(qqq_chain, chains)
            qqq_analysis = prediction.qqq_analysis if hasattr(prediction, 'qqq_analysis') else None
            print(f"  QQQ: ${prediction.qqq_spot:.2f} | 多空: {prediction.sentiment.label} ({prediction.sentiment.score}/100)")
        except Exception as e:
            print(f"  FAIL QQQ: {e}")
            traceback.print_exc()
    
    battle_analysis = generate_level_battle_analysis(valid_analyses, qqq_analysis, date_str)
    
    # Step 8: Build summary JSON
    print("\n[8] 构建摘要JSON...")
    summary_json = {
        'date': date_str,
        'source': 'open',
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
            'symbol': sym,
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
        summary_json['anomalies'].append({
            'symbol': a['symbol'], 'severity': a['severity'], 'detail': a['detail']
        })
    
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
    
    summary_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', f'summary_{date_compact}.json')
    with open(summary_path, 'w', encoding='utf-8') as f:
        json.dump(summary_json, f, indent=2, ensure_ascii=False)
    print(f"  ✅ 摘要已导出: {summary_path}")
    print(f"\n{'='*60}")
    print(f"  完成 | {datetime.now(TZ_ET).strftime('%H:%M ET')}")
    print(f"{'='*60}")
    return True

if __name__ == '__main__':
    main()
