#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用缓存数据执行增强版期权日报
从本地cache加载2026-06-01数据，执行完整流水线并推送飞书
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

from data_fetcher import DataFetcher
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from report_builder import (
    build_enhanced_card, build_enhanced_text_report,
    build_qqq_card, build_qqq_text_report
)
from qqq_predictor import QQQPredictor
from feishu_sender import send_card, send_text

# 增强模块
from data_validator import validate_all, get_valid_analyses
from anomaly_interpreter import generate_anomaly_analysis
from sentiment_diagnostician import generate_diagnosis
from level_analyzer import generate_level_battle_analysis

FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"
CACHE_DATE = "20260601"


def run_enhanced_cached_report():
    """使用缓存数据执行增强版日报"""
    print(f"\n{'='*60}", flush=True)
    print(f"  纳指前十期权日报（增强版） | 数据日期: 2026-06-01 (缓存)", flush=True)
    print(f"{'='*60}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 1: 加载缓存数据
    # ═══════════════════════════════════════════════════════════
    print("\n[1/8] 加载缓存期权链数据...", flush=True)
    fetcher = DataFetcher()
    chains = {}
    for sym in ["NVDA", "AAPL", "MSFT", "AMZN", "MU", "AMD", "GOOGL", "TSLA", "GOOG", "AVGO"]:
        chain = fetcher.load_cache(sym, CACHE_DATE)
        if chain:
            chains[sym] = chain
            print(f"  {sym}: {len(chain.contracts)} contracts, spot=${chain.spot_price:.2f}", flush=True)

    if not chains:
        send_text(FEISHU_OPEN_ID, "FAIL 缓存数据加载失败")
        return False

    # 加载QQQ缓存
    qqq_chain = fetcher.load_cache('QQQ', CACHE_DATE)
    if qqq_chain:
        print(f"  QQQ期权链: {len(qqq_chain.contracts)} 张合约, spot=${qqq_chain.spot_price:.2f}", flush=True)

    print(f"\n  加载完成: {len(chains)}/10 只股票", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 2: 个股深度分析
    # ═══════════════════════════════════════════════════════════
    print("\n[2/8] 个股深度分析...", flush=True)
    analyses = {}
    for sym, chain in chains.items():
        try:
            analysis = analyze_stock(chain)
            analyses[sym] = analysis
            kl = analysis.key_levels
            print(f"  {sym}: ${analysis.spot_price:.1f} | "
                  f"支撑=${kl.put_wall:.0f} 阻力=${kl.call_wall:.0f} | "
                  f"Skew={analysis.skew.put_skew:+.1f}% IV={analysis.atm_iv:.0%} | "
                  f"Delta={analysis.delta_exposure.directional_bias}", flush=True)
        except Exception as e:
            print(f"  FAIL {sym}: {e}", flush=True)
            import traceback; traceback.print_exc()

    # ═══════════════════════════════════════════════════════════
    # Step 3: 数据验证
    # ═══════════════════════════════════════════════════════════
    print("\n[3/8] 数据质量验证...", flush=True)
    validation = validate_all(analyses, "2026-06-01")
    print(validation.validation_summary, flush=True)

    valid_analyses = get_valid_analyses(analyses, validation)
    print(f"\n  有效分析: {len(valid_analyses)}/{len(analyses)} 只股票", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 4: 市场情绪聚合
    # ═══════════════════════════════════════════════════════════
    print("\n[4/8] 市场情绪聚合...", flush=True)
    sentiment = aggregate(valid_analyses, "2026-06-01")
    print(f"  {sentiment.summary}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 5: 异常行为解读
    # ═══════════════════════════════════════════════════════════
    print("\n[5/8] 异常行为深度解读...", flush=True)
    anomaly_analysis = generate_anomaly_analysis(valid_analyses, "2026-06-01")
    print(f"  发现 {len(anomaly_analysis.interpretations)} 个异常信号", flush=True)
    if anomaly_analysis.high_severity_count > 0:
        print(f"  ⚠️ {anomaly_analysis.high_severity_count} 个高严重度异常", flush=True)
    print(f"  {anomaly_analysis.summary}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 6: 情绪深度诊断
    # ═══════════════════════════════════════════════════════════
    print("\n[6/8] 市场情绪深度诊断...", flush=True)
    sentiment_diagnosis = generate_diagnosis(valid_analyses, "2026-06-01")
    print(f"  一致性风险: {sentiment_diagnosis.consistency.risk_level}", flush=True)
    print(f"  IV-Skew背离: {sentiment_diagnosis.iv_skew_divergence.divergence_type}", flush=True)
    print(f"  投机信号: {len(sentiment_diagnosis.speculative_signals)} 个", flush=True)
    print(f"  矛盾情绪: {len(sentiment_diagnosis.contradictions)} 个", flush=True)
    print(f"\n  综合诊断:", flush=True)
    print(f"    {sentiment_diagnosis.diagnosis_summary}", flush=True)
    print(f"\n  交易建议:", flush=True)
    print(f"    {sentiment_diagnosis.trading_advice}", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 7: 攻防推演
    # ═══════════════════════════════════════════════════════════
    print("\n[7/8] 关键价位攻防推演...", flush=True)

    # QQQ预测（从缓存）
    qqq_chain = fetcher.load_cache("QQQ", CACHE_DATE)
    qqq_analysis = None
    if qqq_chain:
        qqq_analysis = analyze_stock(qqq_chain)
        print(f"  QQQ现价: ${qqq_analysis.spot_price:.2f}", flush=True)

    battle_analysis = generate_level_battle_analysis(valid_analyses, qqq_analysis, "2026-06-01")
    print(f"  生成 {len(battle_analysis.stock_battles)} 只股票攻防推演", flush=True)

    # 显示重点股票推演
    for sym in ["NVDA", "TSLA", "AAPL"]:
        if sym in battle_analysis.stock_battles:
            battle = battle_analysis.stock_battles[sym]
            print(f"\n  {sym}:", flush=True)
            print(f"    {battle.battle_summary[:120]}...", flush=True)

    # ═══════════════════════════════════════════════════════════
    # Step 8: 生成报告并推送飞书
    # ═══════════════════════════════════════════════════════════
    print("\n[8/8] 生成报告并推送飞书...", flush=True)

    # 推送增强版卡片
    try:
        card = build_enhanced_card(
            sentiment=sentiment,
            anomaly_analysis=anomaly_analysis,
            sentiment_diagnosis=sentiment_diagnosis,
            battle_analysis=battle_analysis,
            validation=validation,
            qqq_chain=qqq_chain,
        )
        success = send_card(FEISHU_OPEN_ID, card)
        if success:
            print("  ✅ 增强版日报卡片已推送", flush=True)
        else:
            # 降级为纯文本
            text = build_enhanced_text_report(
                sentiment=sentiment,
                anomaly_analysis=anomaly_analysis,
                sentiment_diagnosis=sentiment_diagnosis,
                battle_analysis=battle_analysis,
                validation=validation,
                qqq_chain=qqq_chain,
            )
            send_text(FEISHU_OPEN_ID, text)
            print("  ⚠️ 卡片发送失败，已用纯文本推送", flush=True)
    except Exception as e:
        print(f"  ❌ 推送失败: {e}", flush=True)
        import traceback; traceback.print_exc()

    print(f"\n{'='*60}", flush=True)
    print(f"  增强版日报完成", flush=True)
    print(f"{'='*60}", flush=True)
    return True


if __name__ == '__main__':
    run_enhanced_cached_report()
