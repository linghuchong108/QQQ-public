#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MRVL 期权链数据获取与分析
"""
import os, sys, io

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
from report_builder import _build_stock_card
from feishu_sender import send_card, send_text

FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"


def fetch_and_analyze_mrvl():
    """获取MRVL期权链并分析"""
    print(f"\n{'='*60}", flush=True)
    print(f"  MRVL 期权链分析", flush=True)
    print(f"{'='*60}", flush=True)

    # 1. 连接API
    print("\n[1/3] 连接 LongBridge API...", flush=True)
    fetcher = DataFetcher()
    if not fetcher.connect():
        print("  FAIL: 连接失败", flush=True)
        return False

    # 2. 获取MRVL期权链
    print("\n[2/3] 获取 MRVL 期权链...", flush=True)
    chain = fetcher.fetch_single('MRVL.US', max_expiry_days=14)
    if not chain or not chain.contracts:
        print("  FAIL: 数据获取失败", flush=True)
        return False

    print(f"  获取到 {len(chain.contracts)} 个合约", flush=True)
    print(f"  现价: ${chain.spot_price:.2f}", flush=True)
    print(f"  到期日: {chain.expiry}", flush=True)

    # 3. 分析
    print("\n[3/3] 期权深度分析...", flush=True)
    analysis = analyze_stock(chain)

    # 输出分析结果
    kl = analysis.key_levels
    em = analysis.expected_move
    gp = analysis.gamma_profile
    sk = analysis.skew
    de = analysis.delta_exposure
    vp = analysis.volume_profile

    print(f"\n  === MRVL 期权分析报告 ===", flush=True)
    print(f"  现价: ${analysis.spot_price:.2f}", flush=True)
    print(f"  到期日: {analysis.expiry}", flush=True)

    print(f"\n  【关键价位】", flush=True)
    print(f"  Call墙(阻力): ${kl.call_wall:.0f} (OI={kl.call_wall_oi:,}, {kl.call_wall_strength})", flush=True)
    print(f"  Put墙(支撑): ${kl.put_wall:.0f} (OI={kl.put_wall_oi:,}, {kl.put_wall_strength})", flush=True)
    print(f"  成交量加权阻力: ${kl.vol_weighted_resistance:.0f}", flush=True)
    print(f"  成交量加权支撑: ${kl.vol_weighted_support:.0f}", flush=True)
    print(f"  Max Pain: ${kl.max_pain:.0f}", flush=True)

    print(f"\n  【预期波动】", flush=True)
    print(f"  日内预期波动: ${em.daily_move:.2f} ({em.daily_pct:.1f}%)", flush=True)
    print(f"  周预期波动: ${em.weekly_move:.2f} ({em.weekly_pct:.1f}%)", flush=True)
    print(f"  核心区间: ${em.support_band[0]:.0f} ~ ${em.resistance_band[1]:.0f}", flush=True)

    print(f"\n  【情绪指标】", flush=True)
    print(f"  Put Skew: {sk.put_skew:+.1f}% ({sk.put_skew_label})", flush=True)
    print(f"  Call Skew: {sk.call_skew:+.1f}% ({sk.call_skew_label})", flush=True)
    print(f"  ATM IV: {analysis.atm_iv:.1%}", flush=True)
    print(f"  成交量PCR: {vp.volume_pcr:.2f}", flush=True)

    print(f"\n  【Delta暴露】", flush=True)
    print(f"  净Delta: {de.net_delta:+.0f} ({de.net_delta_pct:+.1%})", flush=True)
    print(f"  方向偏向: {de.directional_bias}", flush=True)
    print(f"  Delta加权价格: ${de.delta_weighted_price:.0f} (持仓重心)", flush=True)

    print(f"\n  【Gamma状态】", flush=True)
    print(f"  净Gamma: {gp.net_gamma:+.6f}", flush=True)
    print(f"  倾向: {gp.gamma_tendency}", flush=True)

    print(f"\n  【成交量分布】", flush=True)
    print(f"  Call成交量: {vp.total_call_volume:,}", flush=True)
    print(f"  Put成交量: {vp.total_put_volume:,}", flush=True)
    print(f"  Call VWAP: ${vp.call_vwap:.0f}", flush=True)
    print(f"  Put VWAP: ${vp.put_vwap:.0f}", flush=True)

    if analysis.anomalies:
        print(f"\n  【异常活动】", flush=True)
        for anom in analysis.anomalies[:10]:
            print(f"  {anom.detail} ({anom.severity})", flush=True)

    # 构建飞书卡片
    print("\n  === 生成飞书卡片 ===", flush=True)
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f" MRVL 期权分析 | ${analysis.spot_price:.2f}"},
            "template": "blue",
        },
        "elements": [
            {"tag": "markdown", "content": _build_stock_card(analysis, [{'symbol': 'MRVL', 'strike': 0, 'cp': '', 'type': '', 'detail': '', 'severity': ''}])},
        ],
    }

    success = send_card(FEISHU_OPEN_ID, card)
    if success:
        print("  ✅ MRVL分析卡片已推送", flush=True)
    else:
        # 降级为纯文本
        text = _build_text_report(analysis)
        send_text(FEISHU_OPEN_ID, text)
        print("  ⚠️ 卡片发送失败，已用纯文本推送", flush=True)

    print(f"\n{'='*60}", flush=True)
    print(f"  分析完成", flush=True)
    print(f"{'='*60}", flush=True)
    return True


def _build_text_report(analysis) -> str:
    """构建纯文本报告"""
    kl = analysis.key_levels
    em = analysis.expected_move
    sk = analysis.skew
    de = analysis.delta_exposure
    gp = analysis.gamma_profile

    lines = [
        f"MRVL 期权分析报告",
        "=" * 40,
        f"现价: ${analysis.spot_price:.2f}",
        f"到期日: {analysis.expiry}",
        "",
        "【关键价位】",
        f"  Call墙(阻力): ${kl.call_wall:.0f} ({kl.call_wall_strength})",
        f"  Put墙(支撑): ${kl.put_wall:.0f} ({kl.put_wall_strength})",
        f"  成交量加权阻力: ${kl.vol_weighted_resistance:.0f}",
        f"  成交量加权支撑: ${kl.vol_weighted_support:.0f}",
        f"  Max Pain: ${kl.max_pain:.0f}",
        "",
        "【预期波动】",
        f"  日内预期: ${em.daily_move:.2f} ({em.daily_pct:.1f}%)",
        f"  核心区间: ${em.support_band[0]:.0f} ~ ${em.resistance_band[1]:.0f}",
        "",
        "【情绪指标】",
        f"  Put Skew: {sk.put_skew:+.1f}% ({sk.put_skew_label})",
        f"  ATM IV: {analysis.atm_iv:.1%}",
        f"  成交量PCR: {analysis.volume_profile.volume_pcr:.2f}",
        "",
        "【Delta暴露】",
        f"  净Delta: {de.net_delta:+.0f} ({de.net_delta_pct:+.1%})",
        f"  方向偏向: {de.directional_bias}",
        "",
        "【Gamma状态】",
        f"  净Gamma: {gp.net_gamma:+.6f}",
        f"  倾向: {gp.gamma_tendency}",
    ]

    if analysis.anomalies:
        lines.append("")
        lines.append("【异常活动】")
        for anom in analysis.anomalies[:5]:
            lines.append(f"  {anom.detail}")

    return "\n".join(lines)


if __name__ == '__main__':
    fetch_and_analyze_mrvl()
