#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ASTS 两月期权链多因子分析脚本
================================
调用 LongBridge API 获取 ASTS 未来两个月（默认 60 天）内全部到期日的
期权链（含 Greeks: Delta/Gamma/Theta/Vega/IV/OI/Volume），并复用
多因子期权分析系统 (src/multi_factor_analysis) 的分析模板逐到期日计算:

  1. Max Pain          (MaxPainCalculator)
  2. Gamma Exposure    (GammaExposureCalculator)  → 正/负Gamma + Flip
  3. Dealer Net Delta  (DealerDeltaCalculator)    → 做市商对冲方向
  4. Trend Filter      (TrendFilter, 日线30根)     → 标的趋势
  5. MultiFactorScorer 加权评分 → 综合方向 (模板阈值 ±0.15)

用法:
  python analyze_asts_options.py                          # ASTS 默认参数
  python analyze_asts_options.py --symbol ASTS.US --days 60
  python analyze_asts_options.py --band-pct 0.5 --max-strikes 80

输出:
  - 控制台分到期日表格 + 汇总
  - data/analysis_results/<SYMBOL>_2m_YYYY-MM-DD.json (完整链+因子+评分,文件名跟随 --symbol)
"""

import argparse
import json
import os
import sys
import time as time_module
from datetime import datetime, date, timedelta
from typing import Dict, List, Any, Optional, Tuple
from zoneinfo import ZoneInfo

# 保证可从任意 cwd 以仓库根为 import 根
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.multi_factor_analysis.factors import (
    MaxPainCalculator,
    GammaExposureCalculator,
    DealerDeltaCalculator,
    TrendFilter,
)
from src.multi_factor_analysis.scorer import MultiFactorScorer
from src.multi_factor_analysis.longbridge_provider import (
    LongBridgeDataProvider,
    _lazy_greek_indexes,
)

TZ_ET = ZoneInfo("America/New_York")
TZ_CN = ZoneInfo("Asia/Shanghai")

# 模板评分方向阈值（与 scorer._classify_direction 一致）
DIR_THRESHOLD = 0.15

SYMBOL_LB = 'ASTS.US'


# ────────────────────────────────────────────── #
#  工具
# ────────────────────────────────────────────── #

def _as_date(v: Any) -> date:
    """把 LongBridge 返回的到期日字段归一化为 date"""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        return date.fromisoformat(v[:10])
    try:
        if hasattr(v, 'date'):
            return v.date()
    except Exception:
        pass
    raise TypeError(f'无法解析到期日: {v!r}')


def _fmt_gex(x: float) -> str:
    if abs(x) >= 1e6:
        return f'{x / 1e6:.1f}M'
    if abs(x) >= 1e3:
        return f'{x / 1e3:.1f}K'
    return f'{x:.0f}'


def _fmt_delta(x: float) -> str:
    if abs(x) >= 1e6:
        return f'{x / 1e6:+.1f}M'
    if abs(x) >= 1e3:
        return f'{x / 1e3:+.1f}K'
    return f'{x:+.0f}'


# ────────────────────────────────────────────── #
#  采集：逐到期日拉期权链
# ────────────────────────────────────────────── #

def fetch_expiry_list(provider: LongBridgeDataProvider,
                      symbol: str) -> List[date]:
    """获取该标的全部可选到期日（升序）"""
    ctx = provider.quote_ctx
    raw = ctx.option_chain_expiry_date_list(symbol)
    dates = sorted({_as_date(d) for d in raw})
    return dates


def fetch_chain_for_expiry(
    provider: LongBridgeDataProvider,
    symbol: str,
    expiry: date,
    spot: float,
    band_pct: float = 0.35,
    max_strikes: int = 60,
    min_strikes: int = 15,
) -> Tuple[Dict[float, Dict], int, List[str]]:
    """
    拉取单个到期日的期权链（行权价现货±band_pct，上限 max_strikes）

    Returns:
        (chain, total_strikes_in_listing, warnings)
        chain: {strike: {call: {delta,gamma,theta,vega,iv,open_interest,volume},
                          put:  {...}}}
    """
    ctx = provider.quote_ctx
    warnings: List[str] = []

    strike_infos = ctx.option_chain_info_by_date(symbol, expiry)
    if not strike_infos:
        return {}, 0, ['该到期日无期权链数据']

    # (strike, call_symbol, put_symbol)
    items: List[Tuple[float, str, str]] = []
    for info in strike_infos:
        try:
            strike = float(info.price)
            items.append((strike, str(info.call_symbol), str(info.put_symbol)))
        except Exception:
            continue

    total_in_listing = len(items)
    if not items:
        return {}, total_in_listing, ['该到期日无有效行权价']

    # 现货 ± band_pct 内的行权价
    lo, hi = spot * (1 - band_pct), spot * (1 + band_pct)
    in_band = sorted((s for s, _, _ in items if lo <= s <= hi))

    # 不足 min_strikes → 按离现货距离补足
    if len(in_band) < min_strikes:
        by_dist = sorted(items, key=lambda t: abs(t[0] - spot))
        selected = list(in_band)
        for s, cs, ps in by_dist:
            if len(selected) >= min_strikes:
                break
            if s not in selected:
                selected.append(s)
    else:
        selected = in_band

    # 超过 max_strikes → 保留离现货最近的 max_strikes 个
    if len(selected) > max_strikes:
        selected = sorted(selected, key=lambda s: abs(s - spot))[:max_strikes]

    selected_set = set(selected)

    # 组装期权代码
    syms: List[str] = []
    for s, cs, ps in items:
        if s not in selected_set:
            continue
        syms.append(cs)
        syms.append(ps)

    # 批量 Greeks（provider 内部已处理 301607 限流重试 + 批次延时）
    greeks = provider._batch_get_greeks(syms, _lazy_greek_indexes())
    if greeks.get('_failed_batches'):
        warnings.append(f'{len(greeks["_failed_batches"])} 批 Greeks 拉取失败(限流)')

    # 组装 chain
    chain: Dict[float, Dict] = {}
    call_sym_by_strike: Dict[float, str] = {}
    put_sym_by_strike: Dict[float, str] = {}
    for s, cs, ps in items:
        if s not in selected_set:
            continue
        call_sym_by_strike[s] = cs
        put_sym_by_strike[s] = ps

    for strike in sorted(selected_set):
        cg = greeks.get(call_sym_by_strike.get(strike, ''), {})
        pg = greeks.get(put_sym_by_strike.get(strike, ''), {})
        # 长桥 calc_indexes 的 IV 为百分数×100（如 82.89=82.89%），归一为小数 0.8289
        def _norm_iv(v):
            try:
                f = float(v or 0)
            except (TypeError, ValueError):
                return 0.0
            return round(f / 100.0, 6) if f > 3.0 else f

        chain[strike] = {
            'call': {
                'delta': cg.get('delta', 0),
                'gamma': cg.get('gamma', 0),
                'theta': cg.get('theta', 0),
                'vega': cg.get('vega', 0),
                'iv': _norm_iv(cg.get('iv', 0)),
                'open_interest': cg.get('open_interest', 0),
                'volume': cg.get('volume', 0),
            },
            'put': {
                'delta': pg.get('delta', 0),
                'gamma': pg.get('gamma', 0),
                'theta': pg.get('theta', 0),
                'vega': pg.get('vega', 0),
                'iv': _norm_iv(pg.get('iv', 0)),
                'open_interest': pg.get('open_interest', 0),
                'volume': pg.get('volume', 0),
            },
        }

    return chain, total_in_listing, warnings


# ────────────────────────────────────────────── #
#  多因子模板分析（逐到期日）
# ────────────────────────────────────────────── #

def run_template_analysis(spot: float,
                          chain: Dict[float, Dict],
                          trend_result: Dict[str, Any],
                          atm_iv: float,
                          dte: int) -> Dict[str, Any]:
    """对一个期权链执行多因子模板分析"""
    max_pain_calc = MaxPainCalculator()
    gex_calc = GammaExposureCalculator()
    dealer_calc = DealerDeltaCalculator()
    scorer = MultiFactorScorer()  # 默认权重 = config.yaml 一致

    # 1) Max Pain
    max_pain = max_pain_calc.calculate(spot, chain)

    # 2) Gamma Exposure
    gex = gex_calc.calculate(spot, chain)

    # 3) Dealer Net Delta
    dealer = dealer_calc.calculate(spot, chain)

    # 4) Trend（全链共用标的趋势）
    trend = trend_result

    # 5) 模板评分（单标的：无前20权重股修正，取 raw 分）
    factors = {
        'max_pain': max_pain,
        'gamma_exposure': gex,
        'dealer_delta': dealer,
        'trend_filter': trend,
    }
    score = scorer.score(factors, {})
    raw = score.get('raw_qqq_score', 0.0)
    factor_scores = score.get('factor_scores', {})
    direction = ('bullish' if raw > DIR_THRESHOLD
                 else 'bearish' if raw < -DIR_THRESHOLD
                 else 'neutral')

    # 预期波动（ATMs IV × sqrt(DTE/365)）
    exp_move_pct = (atm_iv * (dte / 365.0) ** 0.5 * 100) if (atm_iv and dte > 0) else 0.0

    return {
        'factors': {
            'max_pain': max_pain,
            'gamma_exposure': {k: v for k, v in gex.items() if k != 'gex_profile'},
            'dealer_delta': dealer,
            'trend_filter': trend,
        },
        'factor_scores': factor_scores,
        'score': {
            'raw_qqq_score': raw,
            'direction': direction,
            'direction_label': {'bullish': 'LONG', 'bearish': 'SHORT',
                                'neutral': 'NEUTRAL'}[direction],
        },
        'atm_iv': atm_iv,
        'expected_move_pct': round(exp_move_pct, 2),
        'expected_move_abs': round(spot * exp_move_pct / 100, 2),
    }


def _chain_is_empty(chain: Dict[float, Dict]) -> bool:
    """检测链是否无有效数据（全部希腊值/OI/IV 为零 → calc 返回空）"""
    if not chain:
        return True
    nonzero = 0
    for d in chain.values():
        c, p = d.get('call', {}), d.get('put', {})
        if (c.get('delta') or c.get('iv') or c.get('open_interest') or
                p.get('delta') or p.get('iv') or p.get('open_interest')):
            nonzero += 1
            if nonzero >= 3:
                return False
    return True


def estimate_atm_iv(chain: Dict[float, Dict], spot: float) -> float:
    """最近行权价 Call/Put IV 均值"""
    if not chain:
        return 0.0
    nearest = min(chain.keys(), key=lambda k: abs(k - spot))
    d = chain[nearest]
    call_iv = d.get('call', {}).get('iv', 0) or 0
    put_iv = d.get('put', {}).get('iv', 0) or 0
    if call_iv and put_iv:
        return round((call_iv + put_iv) / 2, 4)
    return round(max(call_iv, put_iv), 4)


def estimate_pcr(chain: Dict[float, Dict]) -> Dict[str, float]:
    """链级 Put/Call 比率（OI 与 Volume）"""
    call_oi = sum(d.get('call', {}).get('open_interest', 0) or 0 for d in chain.values())
    put_oi = sum(d.get('put', {}).get('open_interest', 0) or 0 for d in chain.values())
    call_vol = sum(d.get('call', {}).get('volume', 0) or 0 for d in chain.values())
    put_vol = sum(d.get('put', {}).get('volume', 0) or 0 for d in chain.values())
    return {
        'pcr_oi': round(put_oi / call_oi, 3) if call_oi else 0.0,
        'pcr_volume': round(put_vol / call_vol, 3) if call_vol else 0.0,
        'call_oi': int(call_oi),
        'put_oi': int(put_oi),
        'call_volume': int(call_vol),
        'put_volume': int(put_vol),
    }


# ────────────────────────────────────────────── #
#  展示
# ────────────────────────────────────────────── #

def print_table(symbol: str, spot: float, rows: List[Dict[str, Any]]):
    """打印逐到期日结果表"""
    sym_base = symbol.replace('.US', '')
    print('\n' + '=' * 132)
    print(f"  {sym_base} 两月期权链 · 多因子模板分析    标的现价 ${spot:,.2f}")
    print('=' * 132)
    header = (f"{'到期日':<12}{'DTE':>4}{'链':>5} {'MaxPain':>9}{'距%':>7}"
              f"{'GEX模式':>10}{'TotalGEX':>9}{'Flip':>9} {'NetΔ':>9}{'仓位':>9}"
              f"{'ATM IV':>7}{'Δ±%':>6} {'PCR':>6} {'评分':>7} 方向")
    print(header)
    print('-' * 132)

    for r in rows:
        mp = r['analysis']['factors']['max_pain']
        gex = r['analysis']['factors']['gamma_exposure']
        dd = r['analysis']['factors']['dealer_delta']
        score = r['analysis']['score']
        pcr = r['pcr']
        d = r['expiry']
        dte = r['dte']
        mp_dist = mp.get('distance_pct', 0)
        mp_arrow = '↑' if mp_dist > 0 else ('↓' if mp_dist < 0 else '=')
        gex_mode = '正Γ震荡' if gex.get('mode') == 'oscillating' else (
            '负Γ趋势' if gex.get('mode') == 'trending' else '未知')
        flip = gex.get('flip_price')
        pos = dd.get('position', 'neutral')
        pos_cn = {'net_short': '净空头', 'net_long': '净多头',
                  'neutral': '中性'}.get(pos, pos)
        dir_sym = {'LONG': '▲多', 'SHORT': '▼空', 'NEUTRAL': '=观'}[
            score['direction_label']]
        print(
            f"{d:<12}{dte:>4}{r['strikes_n']:>5} "
            f"{mp.get('max_pain', 0):>9.2f}{mp_dist:>+6.1f}%{mp_arrow} "
            f"{gex_mode:>9} {_fmt_gex(gex.get('total_gex', 0)):>9} "
            f"{flip if flip else '-':>9} "
            f"{_fmt_delta(dd.get('net_delta', 0)):>9} {pos_cn:>9} "
            f"{r['analysis']['atm_iv'] * 100:>6.1f}% "
            f"{r['analysis']['expected_move_pct']:>+5.1f}% "
            f"{pcr['pcr_oi']:>6.2f} "
            f"{score['raw_qqq_score']:>+7.3f} {dir_sym}"
        )

    print('-' * 132)
    # 汇总行
    longs = sum(1 for r in rows if r['analysis']['score']['direction'] == 'bullish')
    shorts = sum(1 for r in rows if r['analysis']['score']['direction'] == 'bearish')
    neuts = sum(1 for r in rows if r['analysis']['score']['direction'] == 'neutral')
    print(f"  汇总: 到期日 {len(rows)} 个 | ▲多 {longs}  ▼空 {shorts}  =观 {neuts}  "
          f"(模板方向阈值 ±{DIR_THRESHOLD})")
    print('=' * 132)


# ────────────────────────────────────────────── #
#  主流程
# ────────────────────────────────────────────── #

def main():
    ap = argparse.ArgumentParser(description='两月期权链多因子分析(通用标的,输出文件名跟随 --symbol)')
    ap.add_argument('--symbol', default='ASTS.US', help='长桥标的代码')
    ap.add_argument('--days', type=int, default=60, help='到期窗口天数(默认60=两个月)')
    ap.add_argument('--band-pct', type=float, default=0.35,
                    help='行权价带：现货±比例(默认0.35)')
    ap.add_argument('--max-strikes', type=int, default=60,
                    help='单到期日最大行权价数(默认60)')
    ap.add_argument('--min-strikes', type=int, default=15,
                    help='单到期日最小行权价数(默认15)')
    ap.add_argument('--max-expiries', type=int, default=14,
                    help='最多处理到期日个数(默认14)')
    ap.add_argument('--output', default=None, help='JSON 输出路径(默认自动)')
    args = ap.parse_args()

    # 长桥标的带 .US
    symbol = args.symbol if args.symbol.endswith('.US') else args.symbol + '.US'

    print(f"[{symbol.replace('.US','')}-MF] 连接 LongBridge...")
    provider = LongBridgeDataProvider()
    if not provider.connect():
        print('[FAIL] LongBridge 连接失败')
        sys.exit(1)
    print('[OK]   LongBridge 连接成功')

    try:
        # 1) 现货
        quote = provider.get_quote(symbol)
        spot = quote.get('price', 0)
        if spot <= 0:
            print(f'[FAIL] 无法获取 {symbol} 行情')
            sys.exit(1)
        print(f"[DATA] {symbol} 现价 ${spot:,.2f}  "
              f"涨跌 {quote.get('change_pct', 0):+.2f}%")

        # 2) 标的趋势（日线30根，全链共用）
        daily = provider.get_kline(symbol, count=30, period='1d')
        trend_filter = TrendFilter()
        trend_result = trend_filter.calculate(daily, vwap=None)
        print(f"[DATA] 日线趋势: {trend_result.get('trend', 'neutral')} "
              f"({trend_result.get('strength', '')}) VWAP="
              f"{trend_result.get('vwap', 0)}")

        # 3) 到期日列表（今日 → 未来 args.days 天）
        today_et = datetime.now(TZ_ET).date()
        horizon = today_et + timedelta(days=args.days)
        all_dates = fetch_expiry_list(provider, symbol)
        window = [d for d in all_dates if today_et <= d <= horizon][:args.max_expiries]
        if not window:
            print(f'[FAIL] {today_et} ~ {horizon} 内无到期日')
            sys.exit(1)
        print(f"[DATA] 窗口 {today_et} ~ {horizon}: {len(window)} 个到期日 "
              f"(共列示 {len(all_dates)} 个)")

        # 4) 逐到期日拉链 + 模板分析
        rows: List[Dict[str, Any]] = []
        total_warnings: List[str] = []
        for i, expiry in enumerate(window, 1):
            dte = (expiry - today_et).days
            print(f"[{i}/{len(window)}] 拉取 {expiry} (DTE={dte})...", flush=True)
            t0 = time_module.time()
            chain, total_listed, warns = fetch_chain_for_expiry(
                provider, symbol, expiry, spot,
                band_pct=args.band_pct,
                max_strikes=args.max_strikes,
                min_strikes=args.min_strikes,
            )
            # 全零链 → 重试一次（可能瞬时限流/calc 空返回）
            if _chain_is_empty(chain):
                print(f"       检测到空数据，重试一次...", flush=True)
                time_module.sleep(5)
                chain, _, warns2 = fetch_chain_for_expiry(
                    provider, symbol, expiry, spot,
                    band_pct=args.band_pct,
                    max_strikes=args.max_strikes,
                    min_strikes=args.min_strikes,
                )
                warns = warns + warns2
            if _chain_is_empty(chain):
                print(f"       跳过（重试后仍无数据）")
                total_warnings.append(f'{expiry}: calc 返回空数据，已跳过')
                continue
            atm_iv = estimate_atm_iv(chain, spot)
            analysis = run_template_analysis(spot, chain, trend_result, atm_iv, dte)
            pcr = estimate_pcr(chain)
            rows.append({
                'expiry': expiry.isoformat(),
                'dte': dte,
                'strikes_n': len(chain),
                'strikes_listed': total_listed,
                'pcr': pcr,
                'analysis': analysis,
                'chain': chain,
            })
            for w in warns:
                total_warnings.append(f'{expiry}: {w}')
            print(f"       完成 {len(chain)} 个行权价 "
                  f"({time_module.time() - t0:.0f}s)")

        if not rows:
            print('[FAIL] 无任何可用期权链')
            sys.exit(1)

        # 5) 展示
        print_table(symbol, spot, rows)

        # 趋势汇总说明
        tr = rows[0]['analysis']['factors']['trend_filter']
        print(f"  标的趋势(全链共用): {tr.get('summary', '')}")

        # 6) 保存
        sym_base = symbol.replace('.US', '')
        out = args.output or os.path.join(
            'data', 'analysis_results',
            f"{sym_base}_2m_{datetime.now(TZ_CN).strftime('%Y-%m-%d')}.json")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        payload = {
            'symbol': symbol,
            'spot': spot,
            'quote': {k: quote.get(k) for k in
                      ('open', 'high', 'low', 'volume', 'change_pct', 'prev_close')},
            'trend_filter': tr,
            'analyzed_at_cn': datetime.now(TZ_CN).isoformat(timespec='seconds'),
            'window_days': args.days,
            'config': {'band_pct': args.band_pct, 'max_strikes': args.max_strikes},
            'expiries': [{k: v for k, v in r.items() if k != 'chain'} for r in rows],
            'chains_by_expiry': {r['expiry']: r['chain'] for r in rows},
            'warnings': total_warnings,
        }
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2, default=str)
        print(f"[SAVE] 结果已保存: {out}")

        if total_warnings:
            print(f"[WARN] {len(total_warnings)} 条警告:")
            for w in total_warnings[:10]:
                print(f"       - {w}")

    finally:
        provider.disconnect()


if __name__ == '__main__':
    main()
