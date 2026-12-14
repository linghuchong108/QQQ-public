#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试增强版期权日报流水线
使用缓存数据执行完整流水线：
1. options-analyst（主分析）
2. data-cross-validator（数据验证）
3. anomaly-interpreter（异动解读）
4. sentiment-diagnostician（情绪诊断）
5. level-attack-defense（攻防推演）
"""
import os, sys, io

# Windows encoding fix
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    os.environ['PYTHONIOENCODING'] = 'utf-8'

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data_fetcher import DataFetcher
from individual_analyzer import analyze_stock
from market_aggregator import aggregate
from data_validator import validate_all, get_valid_analyses
from anomaly_interpreter import generate_anomaly_analysis
from sentiment_diagnostician import generate_diagnosis
from level_analyzer import generate_level_battle_analysis

CACHE_DATE = "20260601"


def test_pipeline():
    """测试完整流水线"""
    print(f"\n{'='*60}", flush=True)
    print(f"  测试增强版期权日报流水线 | 数据日期: 2026-06-01", flush=True)
    print(f"{'='*60}", flush=True)

    # 1. 加载缓存数据
    print("\n[1/6] 加载缓存数据...", flush=True)
    fetcher = DataFetcher()
    chains = {}
    for sym in ["NVDA", "AAPL", "MSFT", "AMZN", "MU", "AMD", "GOOGL", "TSLA", "GOOG", "AVGO"]:
        chain = fetcher.load_cache(sym, CACHE_DATE)
        if chain:
            chains[sym] = chain
            print(f"  {sym}: {len(chain.contracts)} contracts, spot=${chain.spot_price:.2f}", flush=True)

    print(f"\n  加载完成: {len(chains)}/10 只股票", flush=True)

    # 2. 个股分析
    print("\n[2/6] 个股深度分析...", flush=True)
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

    # 3. 数据验证
    print("\n[3/6] 数据质量验证...", flush=True)
    validation = validate_all(analyses, "2026-06-01")
    print(validation.validation_summary, flush=True)

    # 过滤有效分析
    valid_analyses = get_valid_analyses(analyses, validation)
    print(f"\n  有效分析: {len(valid_analyses)}/{len(analyses)} 只股票", flush=True)

    # 4. 异动解读
    print("\n[4/6] 异常行为深度解读...", flush=True)
    anomaly_analysis = generate_anomaly_analysis(valid_analyses, "2026-06-01")
    print(f"  发现 {len(anomaly_analysis.interpretations)} 个异常信号", flush=True)
    print(f"  高严重度: {anomaly_analysis.high_severity_count} 个", flush=True)
    print(f"  摘要: {anomaly_analysis.summary}", flush=True)

    # 显示Top 3异动
    for i, interp in enumerate(anomaly_analysis.interpretations[:3], 1):
        print(f"\n  异动#{i}: {interp.symbol} ${interp.strike:.0f} {interp.cp.upper()}", flush=True)
        print(f"    意图: {interp.intent}", flush=True)
        print(f"    解读: {interp.interpretation}", flush=True)
        print(f"    关注: {interp.follow_up}", flush=True)

    # 5. 情绪诊断
    print("\n[5/6] 市场情绪深度诊断...", flush=True)
    sentiment_diagnosis = generate_diagnosis(valid_analyses, "2026-06-01")
    print(f"  一致性风险: {sentiment_diagnosis.consistency.risk_level}", flush=True)
    print(f"    {sentiment_diagnosis.consistency.diagnosis}", flush=True)
    print(f"  IV-Skew背离: {sentiment_diagnosis.iv_skew_divergence.divergence_type}", flush=True)
    print(f"    {sentiment_diagnosis.iv_skew_divergence.diagnosis}", flush=True)
    print(f"  投机信号: {len(sentiment_diagnosis.speculative_signals)} 个", flush=True)
    print(f"  矛盾情绪: {len(sentiment_diagnosis.contradictions)} 个", flush=True)
    print(f"\n  综合诊断:", flush=True)
    print(f"    {sentiment_diagnosis.diagnosis_summary}", flush=True)
    print(f"\n  交易建议:", flush=True)
    print(f"    {sentiment_diagnosis.trading_advice}", flush=True)

    # 6. 攻防推演
    print("\n[6/6] 关键价位攻防推演...", flush=True)
    battle_analysis = generate_level_battle_analysis(valid_analyses, None, "2026-06-01")
    print(f"  生成 {len(battle_analysis.stock_battles)} 只股票攻防推演", flush=True)

    # 显示重点股票推演
    for sym in ["NVDA", "TSLA", "AAPL"]:
        if sym in battle_analysis.stock_battles:
            battle = battle_analysis.stock_battles[sym]
            print(f"\n  {sym} 攻防推演:", flush=True)
            print(f"    {battle.battle_summary}", flush=True)

            # 阻力评估
            for r in battle.resistance_levels[:2]:
                print(f"    阻力 ${r.level:.0f}: {r.quality} - {r.description}", flush=True)

            # 支撑评估
            for s in battle.support_levels[:1]:
                print(f"    支撑 ${s.level:.0f}: {s.quality} - {s.description}", flush=True)

    print(f"\n{'='*60}", flush=True)
    print(f"  流水线测试完成", flush=True)
    print(f"{'='*60}", flush=True)


if __name__ == '__main__':
    test_pipeline()
