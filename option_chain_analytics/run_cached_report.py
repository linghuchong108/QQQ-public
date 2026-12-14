#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用缓存数据执行期权日报分析
从本地cache加载2026-06-01数据，执行完整分析流程并推送飞书
"""
import os, sys, io

# Windows encoding fix
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    os.environ['PYTHONIOENCODING'] = 'utf-8'

# Load env
env_path = "D:/.env"
if os.path.exists(env_path):
    with open(env_path, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and '=' in line and not line.startswith('#'):
                k, v = line.split('=', 1)
                v = v.strip('"').strip("'")
                if 'LONGPORT' in k:
                    os.environ[k] = v

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data_fetcher import DataFetcher, StockOptionChain
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from report_builder import build_card, build_text_report, build_qqq_card, build_qqq_text_report
from qqq_predictor import QQQPredictor
from feishu_sender import send_card, send_text

FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"
CACHE_DATE = "20260601"


class CachedFetcher:
    """模拟DataFetcher，但从本地缓存加载"""
    def __init__(self, fetcher: DataFetcher, date_str: str):
        self._fetcher = fetcher
        self._date = date_str

    def fetch_single(self, symbol: str, max_expiry_days: int = 14):
        sym = symbol.replace('.US', '')
        return self._fetcher.load_cache(sym, self._date)


def run_cached_report():
    """使用缓存数据执行完整分析"""
    print(f"\n{'='*50}", flush=True)
    print(f"  纳指前十期权日报 | 数据日期: 2026-06-01 (缓存)", flush=True)
    print(f"{'='*50}", flush=True)

    # 1. 加载缓存数据
    print("\n[1/5] 加载缓存期权链数据...", flush=True)
    fetcher = DataFetcher()
    cached_fetcher = CachedFetcher(fetcher, CACHE_DATE)

    chains = {}
    for sym in ["NVDA", "AAPL", "MSFT", "AMZN", "MU", "AMD", "GOOGL", "TSLA", "GOOG", "AVGO", "QQQ"]:
        chain = fetcher.load_cache(sym, CACHE_DATE)
        if chain:
            chains[sym] = chain
            print(f"   {sym}: {len(chain.contracts)} contracts, spot=${chain.spot_price:.2f}", flush=True)
        else:
            print(f"   {sym}: 缓存未找到", flush=True)

    if not chains:
        send_text(FEISHU_OPEN_ID, "FAIL 缓存数据加载失败")
        return False

    stock_chains = {k: v for k, v in chains.items() if k != "QQQ"}
    qqq_chain = chains.get("QQQ")

    print(f"\n  加载完成: {len(stock_chains)}/10 只权重股" + (", QQQ ✓" if qqq_chain else ", QQQ ✗"), flush=True)

    # 2. 个股分析
    print("\n[2/5] 个股深度分析...", flush=True)
    analyses = {}
    for sym, chain in stock_chains.items():
        try:
            analysis = analyze_stock(chain)
            analyses[sym] = analysis
            kl = analysis.key_levels
            print(f"  {sym}: ${analysis.spot_price:.1f} | "
                  f"支撑=${kl.put_wall:.0f} 阻力=${kl.call_wall:.0f} | "
                  f"Skew={analysis.skew.put_skew:+.1f}% IV={analysis.atm_iv:.0%}", flush=True)
        except Exception as e:
            print(f"  FAIL {sym} 分析失败: {e}", flush=True)
            import traceback; traceback.print_exc()

    if not analyses:
        send_text(FEISHU_OPEN_ID, "FAIL 个股分析失败")
        return False

    # 3. 市场聚合
    print("\n[3/5] 市场情绪聚合...", flush=True)
    sentiment = aggregate(analyses, "2026-06-01")
    print(f"  {sentiment.summary}", flush=True)

    # 4. QQQ日内走势预测
    print("\n[4/5] QQQ日内走势预测...", flush=True)
    prediction = None
    try:
        predictor = QQQPredictor()
        # 使用CachedFetcher，从缓存加载而非API
        prediction = predictor.predict(cached_fetcher, max_expiry_days=14)
        print(f"  QQQ现价: ${prediction.qqq_spot:.2f}", flush=True)
        print(f"  多空: {prediction.sentiment.label} ({prediction.sentiment.score}/100)", flush=True)
        print(f"  预期波动: +/-${prediction.volatility.daily_move_abs:.2f} ({prediction.volatility.daily_move_pct:.1f}%)", flush=True)
        print(f"  阻力: ${prediction.key_levels.strong_resistance:.2f} ({prediction.key_levels.strong_resistance_src})", flush=True)
        print(f"  支撑: ${prediction.key_levels.strong_support:.2f} ({prediction.key_levels.strong_support_src})", flush=True)
        if prediction.risk_alerts:
            for a in prediction.risk_alerts:
                print(f"  !! [{a.severity}] {a.detail}", flush=True)
    except Exception as e:
        print(f"  FAIL QQQ预测失败: {e}", flush=True)
        import traceback; traceback.print_exc()

    # 5. 推送飞书
    print("\n[5/5] 推送飞书...", flush=True)

    # 推送个股日报卡片
    try:
        card = build_card(sentiment, qqq_chain=qqq_chain)
        success = send_card(FEISHU_OPEN_ID, card)
        if not success:
            text = build_text_report(sentiment, qqq_chain=qqq_chain)
            send_text(FEISHU_OPEN_ID, text)
            print("  WARN 个股卡片发送失败，已用纯文本推送", flush=True)
        else:
            print("  OK 个股日报卡片已推送", flush=True)
    except Exception as e:
        print(f"  FAIL 个股推送失败: {e}", flush=True)
        import traceback; traceback.print_exc()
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
                print("  WARN QQQ卡片发送失败，已用纯文本推送", flush=True)
            else:
                print("  OK QQQ预测卡片已推送", flush=True)
        except Exception as e:
            print(f"  FAIL QQQ推送失败: {e}", flush=True)
            import traceback; traceback.print_exc()
            text = build_qqq_text_report(prediction, qqq_chain=qqq_chain)
            send_text(FEISHU_OPEN_ID, text)

    print(f"\n{'='*50}", flush=True)
    print(f"  日报完成", flush=True)
    print(f"{'='*50}", flush=True)
    return True


if __name__ == '__main__':
    run_cached_report()
