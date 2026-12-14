#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用单标的期权链分析 + 飞书推送

用法: python analyze_symbol.py NVDA [SPCX INTC ...] [--days 14]
"""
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
from feishu_sender import send_card, send_text

FEISHU_OPEN_ID = "ou_ebdece547f87fda315e77c91c21f39ed"


def build_card(symbol: str, analysis, n_contracts: int) -> dict:
    kl = analysis.key_levels
    em = analysis.expected_move
    gp = analysis.gamma_profile
    sk = analysis.skew
    de = analysis.delta_exposure
    vp = analysis.volume_profile

    md = f"**{symbol} 期权分析 | ${analysis.spot_price:.2f}**\n"
    md += f"到期日: {analysis.expiry} | 合约数: {n_contracts}\n\n"

    md += "**【关键价位】**\n"
    md += f"• Call墙(阻力): ${kl.call_wall:.2f} (OI={kl.call_wall_oi:,}, {kl.call_wall_strength})\n"
    md += f"• Put墙(支撑): ${kl.put_wall:.2f} (OI={kl.put_wall_oi:,}, {kl.put_wall_strength})\n"
    md += f"• 成交量加权阻力: ${kl.vol_weighted_resistance:.2f} | 支撑: ${kl.vol_weighted_support:.2f}\n"
    md += f"• Max Pain: ${kl.max_pain:.2f}\n\n"

    md += "**【预期波动】**\n"
    md += f"• 日内预期: ${em.daily_move:.2f} ({em.daily_pct:.1f}%)\n"
    md += f"• 周预期: ${em.weekly_move:.2f} ({em.weekly_pct:.1f}%)\n"
    md += f"• 核心区间: ${em.support_band[0]:.2f} ~ ${em.resistance_band[1]:.2f}\n\n"

    md += "**【情绪指标】**\n"
    md += f"• Put Skew: {sk.put_skew:+.1f}% ({sk.put_skew_label})\n"
    md += f"• Call Skew: {sk.call_skew:+.1f}% ({sk.call_skew_label})\n"
    md += f"• ATM IV: {analysis.atm_iv:.1%} | PCR: {vp.volume_pcr:.2f}\n\n"

    md += "**【Delta暴露】**\n"
    md += f"• 净Delta: {de.net_delta:+.0f} ({de.net_delta_pct:+.1%}) → {de.directional_bias}\n"
    md += f"• 持仓重心: ${de.delta_weighted_price:.2f}\n\n"

    md += "**【Gamma状态】**\n"
    md += f"• 净Gamma: {gp.net_gamma:+.4f} → {gp.gamma_tendency}\n"
    if gp.gamma_tendency == "放大":
        md += "• ⚠️ 做市商追涨杀跌模式，双向加速风险\n"
    md += "\n"

    md += "**【成交量】**\n"
    md += f"• Call: {vp.total_call_volume:,} (VWAP=${vp.call_vwap:.2f})\n"
    md += f"• Put: {vp.total_put_volume:,} (VWAP=${vp.put_vwap:.2f})\n\n"

    if analysis.anomalies:
        md += "**【异常活动 Top5】**\n"
        for a in analysis.anomalies[:5]:
            md += f"• {a.detail}\n"

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": f"{symbol} 期权分析 | ${analysis.spot_price:.2f}"},
            "template": "blue",
        },
        "elements": [{"tag": "markdown", "content": md}],
    }


def build_text(symbol: str, analysis) -> str:
    kl = analysis.key_levels
    em = analysis.expected_move
    gp = analysis.gamma_profile
    sk = analysis.skew
    de = analysis.delta_exposure
    vp = analysis.volume_profile
    lines = [
        f"{symbol} 期权分析报告",
        "=" * 40,
        f"现价: ${analysis.spot_price:.2f}",
        f"到期日: {analysis.expiry}",
        "",
        "【关键价位】",
        f"  Call墙(阻力): ${kl.call_wall:.2f} ({kl.call_wall_strength})",
        f"  Put墙(支撑): ${kl.put_wall:.2f} ({kl.put_wall_strength})",
        f"  Max Pain: ${kl.max_pain:.2f}",
        "",
        "【预期波动】",
        f"  日内预期: ${em.daily_move:.2f} ({em.daily_pct:.1f}%)",
        f"  核心区间: ${em.support_band[0]:.2f} ~ ${em.resistance_band[1]:.2f}",
        "",
        "【情绪指标】",
        f"  Put Skew: {sk.put_skew:+.1f}% ({sk.put_skew_label})",
        f"  ATM IV: {analysis.atm_iv:.1%} | PCR: {vp.volume_pcr:.2f}",
        "",
        "【Delta/Gamma】",
        f"  净Delta: {de.net_delta:+.0f} ({de.net_delta_pct:+.1%}) → {de.directional_bias}",
        f"  净Gamma: {gp.net_gamma:+.4f} → {gp.gamma_tendency}",
    ]
    if analysis.anomalies:
        lines.append("")
        lines.append("【异常活动】")
        for a in analysis.anomalies[:5]:
            lines.append(f"  {a.detail}")
    return "\n".join(lines)


def main():
    args = [a for a in sys.argv[1:]]
    days = 14
    if '--days' in args:
        i = args.index('--days')
        days = int(args[i + 1])
        del args[i:i + 2]
    symbols = [s.upper() for s in args]
    if not symbols:
        print("usage: python analyze_symbol.py NVDA [SPCX INTC ...] [--days 14]")
        return 2

    fetcher = DataFetcher()
    if not fetcher.connect():
        print("FAIL: 连接失败", flush=True)
        return 1

    ok, fail = [], []
    for sym in symbols:
        print(f"\n{'='*60}\n  {sym} 期权链分析\n{'='*60}", flush=True)
        try:
            chain = fetcher.fetch_single(f"{sym}.US", max_expiry_days=days)
        except Exception as e:
            print(f"  FAIL fetch: {e}", flush=True)
            fail.append(sym)
            continue
        if not chain or not chain.contracts:
            print("  FAIL: 数据获取失败", flush=True)
            fail.append(sym)
            continue
        print(f"  获取 {len(chain.contracts)} 合约, 现价 ${chain.spot_price:.2f}", flush=True)
        analysis = analyze_stock(chain)
        card = build_card(sym, analysis, len(chain.contracts))
        print(f"  spot={analysis.spot_price:.2f} maxpain={analysis.key_levels.max_pain:.2f} "
              f"iv={analysis.atm_iv:.1%} pcr={analysis.volume_profile.volume_pcr:.2f}", flush=True)
        if send_card(FEISHU_OPEN_ID, card):
            print(f"  ✅ {sym} 卡片已推送", flush=True)
            ok.append(sym)
        else:
            send_text(FEISHU_OPEN_ID, build_text(sym, analysis))
            print(f"  ⚠️ {sym} 卡片失败，已用纯文本推送", flush=True)
            ok.append(sym)

    print(f"\n完成: ok={ok} fail={fail}", flush=True)
    return 0 if not fail else 1


if __name__ == '__main__':
    sys.exit(main())
