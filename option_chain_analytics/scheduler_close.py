#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
纳指前十期权链 - 盘后快照采集+分析+飞书推送
"""
import sys
import os
import io
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

from data_fetcher import DataFetcher
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from report_builder import build_card, build_text_report, build_qqq_card, build_qqq_text_report
from qqq_predictor import QQQPredictor
from feishu_sender import send_card, send_text
import json

FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"


def run_close_report():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    TZ_ET = ZoneInfo("America/New_York")
    now_et = datetime.now(TZ_ET)
    date_str = now_et.strftime('%Y-%m-%d')

    print(f"\n{'='*50}")
    print(f"  纳指前十期权日报(盘后) | {date_str}")
    print(f"{'='*50}")

    fetcher = DataFetcher()
    if not fetcher.connect():
        send_text(FEISHU_OPEN_ID, f" {date_str} 盘后期权日报：LongBridge连接失败")
        return

    chains, qqq_chain = fetcher.fetch_all(max_expiry_days=5)
    if not chains:
        send_text(FEISHU_OPEN_ID, f" {date_str} 盘后期权日报：数据获取失败")
        return

    if qqq_chain:
        print(f"  QQQ期权链: {len(qqq_chain.contracts)} 张合约, spot=${qqq_chain.spot_price:.2f}", flush=True)
    else:
        print(f"  ⚠️ QQQ期权链获取失败", flush=True)

    analyses = {}
    for sym, chain in chains.items():
        try:
            analyses[sym] = analyze_stock(chain)
        except Exception as e:
            print(f"   {sym}: {e}")

    if not analyses:
        send_text(FEISHU_OPEN_ID, f" {date_str} 盘后期权日报：分析失败")
        return

    sentiment = aggregate(analyses, f"{date_str} 盘后")

    # QQQ预测（使用已获取的数据）
    prediction = None
    if qqq_chain:
        try:
            predictor = QQQPredictor()
            prediction = predictor.predict_from_chain(qqq_chain, chains)
            print(f"  QQQ现价: ${prediction.qqq_spot:.2f}", flush=True)
            print(f"  多空: {prediction.sentiment.label} ({prediction.sentiment.score}/100)", flush=True)
        except Exception as e:
            print(f"  ⚠️ QQQ预测失败: {e}", flush=True)

    # 导出情绪数据（供V5.3 P1-A读取）
    try:
        skew_bullish = sentiment.skew_bullish_count if sentiment else 0
        delta_bullish = sentiment.delta_bullish_count if sentiment else 0
        delta_bearish = sentiment.delta_bearish_count if sentiment else 0
        pcr = sentiment.weighted_volume_pcr if sentiment else 1.0
        bullish_signals = 0
        bearish_signals = 0
        if skew_bullish >= 6: bullish_signals += 1
        elif skew_bullish <= 4: bearish_signals += 1
        if delta_bullish > delta_bearish + 2: bullish_signals += 1
        elif delta_bearish > delta_bullish + 2: bearish_signals += 1
        if pcr < 0.8: bullish_signals += 1
        elif pcr > 1.2: bearish_signals += 1
        if bullish_signals >= 2 and bullish_signals > bearish_signals:
            final = 'bullish'
        elif bearish_signals >= 2 and bearish_signals > bullish_signals:
            final = 'bearish'
        elif abs(bullish_signals - bearish_signals) <= 1:
            final = 'divergent'
        else:
            final = 'neutral'
        sentiment_data = {
            'sentiment': final,
            'indicators': {
                'skew_bullish_count': skew_bullish,
                'delta_bullish': delta_bullish,
                'delta_bearish': delta_bearish,
                'weighted_volume_pcr': pcr,
                'bullish_signals': bullish_signals,
                'bearish_signals': bearish_signals,
                'summary': sentiment.summary if sentiment else '',
                'source': 'close',
            },
        }
        sentiment_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'sentiment.json')
        with open(sentiment_path, 'w', encoding='utf-8') as f:
            json.dump(sentiment_data, f, indent=2, ensure_ascii=False)
        print(f"  [OK] 盘后情绪数据已导出: {final}")
    except Exception as e:
        print(f"  [WARN] 盘后情绪导出失败: {e}")

    # 导出结构化摘要JSON（供skill模板 nasdaq_daily_deep_strategist.md 使用）
    try:
        summary = {
            'date': date_str,
            'source': 'close',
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
        for sym, a in analyses.items():
            kl = a.key_levels
            stock_data = {
                'symbol': sym.replace('.US', ''),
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
            summary['stocks'].append(stock_data)
        # 异动汇总
        for a in sentiment.all_anomalies:
            summary['anomalies'].append({'symbol': a['symbol'], 'severity': a['severity'], 'detail': a['detail']})
        # QQQ
        if prediction and prediction.qqq_spot > 0:
            summary['qqq'] = {
                'spot': prediction.qqq_spot,
                'sentiment_label': prediction.sentiment.label,
                'sentiment_score': prediction.sentiment.score,
            }
        # QQQ期权链详情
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
            summary['qqq_chain'] = {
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
        summary_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', f'summary_{date_str.replace("-", "")}.json')
        with open(summary_path, 'w', encoding='utf-8') as f:
            json.dump(summary, f, indent=2, ensure_ascii=False)
        print(f"  [OK] 结构化摘要已导出: {summary_path}")
    except Exception as e:
        print(f"  [WARN] 摘要导出失败: {e}")

    # 推送个股日报卡片
    try:
        card = build_card(sentiment, qqq_chain=qqq_chain)
        success = send_card(FEISHU_OPEN_ID, card)
        if not success:
            text = build_text_report(sentiment, qqq_chain=qqq_chain)
            send_text(FEISHU_OPEN_ID, text)
    except Exception:
        text = build_text_report(sentiment, qqq_chain=qqq_chain)
        send_text(FEISHU_OPEN_ID, text)

    # 推送QQQ预测卡片
    if prediction and prediction.qqq_spot > 0:
        try:
            qqq_card = build_qqq_card(prediction, qqq_chain=qqq_chain)
            success = send_card(FEISHU_OPEN_ID, qqq_card)
            if not success:
                text = build_qqq_text_report(prediction, qqq_chain=qqq_chain)
                send_text(FEISHU_OPEN_ID, text)
            else:
                print("  OK QQQ预测卡片已推送", flush=True)
        except Exception as e:
            print(f"  ⚠️ QQQ推送失败: {e}", flush=True)
            text = build_qqq_text_report(prediction, qqq_chain=qqq_chain)
            send_text(FEISHU_OPEN_ID, text)

    print("\n 盘后期权日报已推送飞书")


if __name__ == '__main__':
    run_close_report()

