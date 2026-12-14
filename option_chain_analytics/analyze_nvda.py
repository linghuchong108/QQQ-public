#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NVDA 期权链数据获取与分析"""
import os, sys, io

if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    os.environ['PYTHONIOENCODING'] = 'utf-8'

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
from anomaly_interpreter import _parse_volume_from_detail
from feishu_sender import send_card, send_text

FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"


def fetch_and_analyze_nvda():
    print(f"\n{'='*60}", flush=True)
    print(f"  NVDA 期权链分析", flush=True)
    print(f"{'='*60}", flush=True)

    # 1. 连接
    print("\n[1/3] 连接 LongBridge API...", flush=True)
    fetcher = DataFetcher()
    if not fetcher.connect():
        print("  FAIL: 连接失败", flush=True)
        return False

    # 2. 获取数据
    print("\n[2/3] 获取 NVDA 期权链...", flush=True)
    chain = fetcher.fetch_single('NVDA.US', max_expiry_days=14)
    if not chain or not chain.contracts:
        print("  FAIL: 数据获取失败", flush=True)
        return False

    print(f"  获取到 {len(chain.contracts)} 个合约", flush=True)
    print(f"  现价: ${chain.spot_price:.2f}", flush=True)

    # 3. 分析
    print("\n[3/3] 期权深度分析...", flush=True)
    analysis = analyze_stock(chain)

    kl = analysis.key_levels
    em = analysis.expected_move
    gp = analysis.gamma_profile
    sk = analysis.skew
    de = analysis.delta_exposure
    vp = analysis.volume_profile

    # ─── 报告输出 ───
    report = []
    report.append(f"{'='*50}")
    report.append(f"  NVDA 期权分析报告 | ${analysis.spot_price:.2f}")
    report.append(f"  到期日: {analysis.expiry}")
    report.append(f"  合约数: {len(chain.contracts)}")
    report.append(f"{'='*50}")

    # 关键价位
    report.append(f"\n【关键价位】")
    report.append(f"  Call墙(阻力): ${kl.call_wall:.0f} (OI={kl.call_wall_oi:,}, {kl.call_wall_strength})")
    report.append(f"  Put墙(支撑): ${kl.put_wall:.0f} (OI={kl.put_wall_oi:,}, {kl.put_wall_strength})")
    report.append(f"  成交量加权阻力: ${kl.vol_weighted_resistance:.0f}")
    report.append(f"  成交量加权支撑: ${kl.vol_weighted_support:.0f}")
    report.append(f"  Max Pain: ${kl.max_pain:.0f}")

    # 预期波动
    report.append(f"\n【预期波动】")
    report.append(f"  日内预期: ${em.daily_move:.2f} ({em.daily_pct:.1f}%)")
    report.append(f"  周预期: ${em.weekly_move:.2f} ({em.weekly_pct:.1f}%)")
    report.append(f"  核心区间: ${em.support_band[0]:.0f} ~ ${em.resistance_band[1]:.0f}")

    # 情绪
    report.append(f"\n【情绪指标】")
    report.append(f"  Put Skew: {sk.put_skew:+.1f}% ({sk.put_skew_label})")
    report.append(f"  Call Skew: {sk.call_skew:+.1f}% ({sk.call_skew_label})")
    report.append(f"  ATM IV: {analysis.atm_iv:.1%}")
    report.append(f"  成交量PCR: {vp.volume_pcr:.2f}")

    # Delta
    report.append(f"\n【Delta暴露】")
    report.append(f"  净Delta: {de.net_delta:+.0f} ({de.net_delta_pct:+.1%})")
    report.append(f"  方向偏向: {de.directional_bias}")
    report.append(f"  持仓重心: ${de.delta_weighted_price:.0f}")

    # Gamma
    report.append(f"\n【Gamma状态】")
    report.append(f"  净Gamma: {gp.net_gamma:+.4f}")
    report.append(f"  倾向: {gp.gamma_tendency}")
    if gp.gamma_tendency == "放大":
        report.append(f"  ⚠️ 做市商追涨杀跌模式，双向加速风险")

    # 成交量
    report.append(f"\n【成交量分布】")
    report.append(f"  Call成交量: {vp.total_call_volume:,}")
    report.append(f"  Put成交量: {vp.total_put_volume:,}")
    report.append(f"  Call VWAP: ${vp.call_vwap:.0f} (多头目标)")
    report.append(f"  Put VWAP: ${vp.put_vwap:.0f} (空头防守)")

    # 异常
    if analysis.anomalies:
        report.append(f"\n【异常活动 Top10】")
        for anom in analysis.anomalies[:10]:
            report.append(f"  {anom.detail}")

    # 输出
    for line in report:
        print(line, flush=True)

    # 构建飞书卡片
    print("\n=== 生成飞书卡片 ===", flush=True)

    # 构建markdown内容
    md_content = f"**NVDA 期权分析 | ${analysis.spot_price:.2f}**\n"
    md_content += f"到期日: {analysis.expiry} | 合约数: {len(chain.contracts)}\n\n"

    md_content += f"**【关键价位】**\n"
    md_content += f"• Call墙(阻力): ${kl.call_wall:.0f} (OI={kl.call_wall_oi:,}, {kl.call_wall_strength})\n"
    md_content += f"• Put墙(支撑): ${kl.put_wall:.0f} (OI={kl.put_wall_oi:,}, {kl.put_wall_strength})\n"
    md_content += f"• 成交量加权阻力: ${kl.vol_weighted_resistance:.0f} | 支撑: ${kl.vol_weighted_support:.0f}\n"
    md_content += f"• Max Pain: ${kl.max_pain:.0f}\n\n"

    md_content += f"**【预期波动】**\n"
    md_content += f"• 日内预期: ${em.daily_move:.2f} ({em.daily_pct:.1f}%)\n"
    md_content += f"• 核心区间: ${em.support_band[0]:.0f} ~ ${em.resistance_band[1]:.0f}\n\n"

    md_content += f"**【情绪指标】**\n"
    md_content += f"• Put Skew: {sk.put_skew:+.1f}% ({sk.put_skew_label})\n"
    md_content += f"• ATM IV: {analysis.atm_iv:.1%} | PCR: {vp.volume_pcr:.2f}\n\n"

    md_content += f"**【Delta暴露】**\n"
    md_content += f"• 净Delta: {de.net_delta:+.0f} ({de.net_delta_pct:+.1%}) → {de.directional_bias}\n"
    md_content += f"• 持仓重心: ${de.delta_weighted_price:.0f}\n\n"

    md_content += f"**【Gamma状态】**\n"
    md_content += f"• 净Gamma: {gp.net_gamma:+.4f} → {gp.gamma_tendency}\n"
    if gp.gamma_tendency == "放大":
        md_content += f"• ⚠️ 做市商追涨杀跌模式\n\n"

    md_content += f"**【成交量】**\n"
    md_content += f"• Call: {vp.total_call_volume:,} (VWAP=${vp.call_vwap:.0f})\n"
    md_content += f"• Put: {vp.total_put_volume:,} (VWAP=${vp.put_vwap:.0f})\n\n"

    if analysis.anomalies:
        md_content += f"**【异常活动】**\n"
        for anom in analysis.anomalies[:5]:
            md_content += f"• {anom.detail}\n"

    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f" NVDA 期权分析 | ${analysis.spot_price:.2f}"},
            "template": "blue",
        },
        "elements": [{"tag": "markdown", "content": md_content}],
    }

    success = send_card(FEISHU_OPEN_ID, card)
    if success:
        print("  ✅ NVDA分析卡片已推送", flush=True)
    else:
        send_text(FEISHU_OPEN_ID, "\n".join(report))
        print("  ⚠️ 卡片失败，纯文本已推送", flush=True)

    print(f"\n{'='*60}", flush=True)
    print(f"  分析完成", flush=True)
    print(f"{'='*60}", flush=True)
    return True


if __name__ == '__main__':
    fetch_and_analyze_nvda()
