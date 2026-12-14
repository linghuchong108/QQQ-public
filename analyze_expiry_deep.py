#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
单到期日深度拆解工具 (参数化)
=================================================
对 ASTS_2m / 任意多因子分析 JSON 产物中的指定到期日链,
做逐行权价结构拆解并输出控制台摘要 + Markdown 报告:

  1. GEX 剖面     : 逐行权价 Call/Put/Net GEX, 负 Gamma 区与 Flip
  2. OI 墙        : Call Wall / Put Wall / 双侧重仓平衡带
  3. Dealer Delta : 逐行权价对冲贡献 + 累计曲线
  4. IV Skew      : ATM IV, 25D Call/Put IV, Skew
  5. 成交量       : 当日热点行权价, P/C 流量比
  6. Max Pain     : 模板口径 + 低置信(伪影)自动提示
  7. 综合解读     : 支撑/阻力/钉扎/路径推演

用法:
  python analyze_expiry_deep.py                              # 默认: JSON 内 2026-09-18
  python analyze_expiry_deep.py --json data/analysis_results/ASTS_2m_2026-09-03.json
  python analyze_expiry_deep.py --expiry 2026-09-11
  python analyze_expiry_deep.py --list-expiries             # 列出 JSON 内可用到期日
  python analyze_expiry_deep.py --expiry 2026-09-18 --spot 62.40

输出:
  - 控制台表格
  - reports/expiry_deep_<SYMBOL>_<EXPIRY>.md  (Markdown 报告)
"""

import argparse
import json
import os
import sys
from datetime import datetime
from typing import Dict, List, Optional, Tuple

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# Windows 终端兼容：控制台用可打印字符，报告文件为 UTF-8
GEX_MARK_HI = ' <<'
GEX_MARK_MD = ' <'


# ────────────────────────────────────────────── #
#  工具函数
# ────────────────────────────────────────────── #

def fmt_signed(x: float) -> str:
    if abs(x) >= 1e6:
        return f"{x / 1e6:+.1f}M"
    if abs(x) >= 1e3:
        return f"{x / 1e3:+.1f}K"
    return f"{x:+.0f}"


def fmt_abs(x: float) -> str:
    if abs(x) >= 1e6:
        return f"{x / 1e6:.1f}M"
    if abs(x) >= 1e3:
        return f"{x / 1e3:.1f}K"
    return f"{x:.0f}"


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


# ────────────────────────────────────────────── #
#  核心计算
# ────────────────────────────────────────────── #

def compute_gex_rows(chain: Dict[float, Dict], spot: float) -> List[Dict]:
    """逐行权价 GEX(模板口径) + 汇总信息"""
    rows = []
    for k in sorted(chain.keys()):
        c, p = chain[k]['call'], chain[k]['put']
        c_gamma = _num(c.get('gamma'))
        p_gamma = _num(p.get('gamma'))
        c_oi = _num(c.get('open_interest'))
        p_oi = _num(p.get('open_interest'))
        c_vol = _num(c.get('volume'))
        p_vol = _num(p.get('volume'))
        c_iv = _num(c.get('iv'))
        p_iv = _num(p.get('iv'))
        c_delta = _num(c.get('delta'))
        p_delta = _num(p.get('delta'))
        c_gex = c_gamma * c_oi * spot * 100
        p_gex = p_gamma * p_oi * spot * 100
        net = c_gex - p_gex
        rows.append({
            'k': k,
            'c': {'gamma': c_gamma, 'delta': c_delta, 'oi': c_oi,
                  'vol': c_vol, 'iv': c_iv},
            'p': {'gamma': p_gamma, 'delta': p_delta, 'oi': p_oi,
                  'vol': p_vol, 'iv': p_iv},
            'c_gex': c_gex,
            'p_gex': p_gex,
            'net': net,
        })
    return rows


def find_flips(rows: List[Dict]) -> List[float]:
    flips = []
    for i in range(len(rows) - 1):
        g0, g1 = rows[i]['net'], rows[i + 1]['net']
        if g0 * g1 < 0:
            flips.append(round((rows[i]['k'] + rows[i + 1]['k']) / 2, 2))
    return flips


def estimate_atm_iv(chain: Dict[float, Dict], spot: float) -> float:
    if not chain:
        return 0.0
    nearest = min(chain.keys(), key=lambda k: abs(k - spot))
    d = chain[nearest]
    civ, piv = _num(d['call'].get('iv')), _num(d['put'].get('iv'))
    if civ and piv:
        return round((civ + piv) / 2, 4)
    return round(max(civ, piv), 4)


def find_walls(rows: List[Dict], spot: float) -> Dict:
    """Call/Put OI 墙 + 双侧重仓平衡带"""
    top_c = sorted(rows, key=lambda r: -r['c']['oi'])[:5]
    top_p = sorted(rows, key=lambda r: -r['p']['oi'])[:5]
    # 双侧重仓: call & put OI 都 > 阈值(取最大 OI 的 25%)
    max_oi = max(max(r['c']['oi'] for r in rows), max(r['p']['oi'] for r in rows))
    thr = max_oi * 0.25
    balanced = sorted(
        [r for r in rows if r['c']['oi'] >= thr and r['p']['oi'] >= thr],
        key=lambda r: r['k'])
    return {'call_walls': top_c, 'put_walls': top_p, 'balanced': balanced,
            'max_oi': max_oi}


def compute_max_pain(rows: List[Dict], spot: float,
                     oi_w: float = 0.7, vol_w: float = 0.3) -> Dict:
    """模板口径 Max Pain + 低置信检测"""
    pain = []
    for r in rows:
        call_w = oi_w * r['c']['oi'] + vol_w * r['c']['vol']
        put_w = oi_w * r['p']['oi'] + vol_w * r['p']['vol']
        val = max(spot - r['k'], 0) * call_w + max(r['k'] - spot, 0) * put_w
        pain.append((r['k'], val))
    if not pain:
        return {}
    mp = min(pain, key=lambda x: x[1])
    dist_pct = (spot - mp[0]) / spot * 100 if spot else 0.0
    # 低置信检测: MP 附近(±2 strike) Put OI 是否过小 → 伪影风险
    near = [r for r in rows if abs(r['k'] - mp[0]) <= 2.0]
    near_put_oi = sum(r['p']['oi'] for r in near)
    near_call_oi = sum(r['c']['oi'] for r in near)
    degenerate = near_put_oi < 300 and near_call_oi < 300
    return {
        'max_pain': mp[0],
        'pain_min': mp[1],
        'distance_pct': round(dist_pct, 2),
        'degenerate': degenerate,
        'near_put_oi': int(near_put_oi),
        'near_call_oi': int(near_call_oi),
        'curve': pain,
    }


# ────────────────────────────────────────────── #
#  报告渲染
# ────────────────────────────────────────────── #

def build_markdown(sym: str, expiry: str, spot: float, dte: int,
                   chain: Dict[float, Dict], rows: List[Dict],
                   flips: List[float], walls: Dict, mp: Dict,
                   atm_iv: float, skew: Dict, vol_summary: Dict,
                   dealer_rows: List[Dict], total_gex: float,
                   mode: str, pos_gex: float, neg_gex: float) -> str:
    L = []
    A = L.append
    A(f"# {sym} {expiry} (DTE={dte}) 深度拆解报告")
    A(f"\n- 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')} (GMT+8)")
    A(f"- 标的现价: ${spot:,.2f}")
    A(f"- 行权价: {len(chain)} 个")
    A(f"- 分析口径: 与 src/multi_factor_analysis 模板一致\n")

    A("## 1. 总览")
    A(f"| 指标 | 值 |")
    A(f"|---|---|")
    A(f"| Total GEX | {fmt_signed(total_gex)} |")
    A(f"| GEX 模式 | {mode} |")
    A(f"| 正 GEX 区合计 | {fmt_signed(pos_gex)} |")
    A(f"| 负 GEX 区合计 | {fmt_signed(neg_gex)} |")
    A(f"| ATM IV | {atm_iv * 100:.1f}% |")
    A(f"| Max Pain | ${mp.get('max_pain', 0):.0f} (距现价 {mp.get('distance_pct', 0):+.1f}%)"
      + (" ⚠️低置信伪影" if mp.get('degenerate') else "") + " |")
    A(f"| Gamma Flip | {', '.join(f'${f:.1f}' for f in flips) if flips else '无'} |\n")

    A("## 2. GEX 剖面")
    A("| Strike | C-GEX | P-GEX | NetGEX | C-OI | P-OI | C-vol | P-vol | C/P IV |")
    A("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        A(f"| {r['k']:.0f} | {fmt_signed(r['c_gex'])} | {fmt_signed(-r['p_gex'])} | "
          f"{fmt_signed(r['net'])} | {r['c']['oi']:.0f} | {r['p']['oi']:.0f} | "
          f"{r['c']['vol']:.0f} | {r['p']['vol']:.0f} | "
          f"{r['c']['iv']:.2f}/{r['p']['iv']:.2f} |")
    A("")

    A("## 3. OI 墙")
    A("**Call 侧最大 OI (上方阻力/磁吸):**")
    for r in walls['call_walls']:
        side = '上' if r['k'] > spot else ('下' if r['k'] < spot else 'ATM')
        A(f"- ${r['k']:.0f}  OI={r['c']['oi']:.0f}  vol={r['c']['vol']:.0f} (现货{side})")
    A("\n**Put 侧最大 OI (下方支撑):**")
    for r in walls['put_walls']:
        side = '上' if r['k'] > spot else ('下' if r['k'] < spot else 'ATM')
        A(f"- ${r['k']:.0f}  OI={r['p']['oi']:.0f}  vol={r['p']['vol']:.0f} (现货{side})")
    if walls['balanced']:
        A("\n**双侧重仓平衡带 (OI≥最大25%):** "
          + ', '.join(f"${r['k']:.0f}" for r in walls['balanced']))
    A("")

    A("## 4. Dealer Delta 累计")
    A("| 价位 | 累计 Dealer Delta | 状态 |")
    A("|---|---|---|")
    for d in dealer_rows:
        A(f"| ${d['k']:.1f} | {d['cum']:,.0f} | {d['state']} |")
    A("")

    A("## 5. IV Skew")
    A(f"- ATM({min(chain.keys(), key=lambda k: abs(k - spot)):.0f}) IV = "
      f"{atm_iv * 100:.1f}%")
    if skew.get('c25') and skew.get('p25'):
        A(f"- 25D Call({skew['c25_k']:.0f}) IV={skew['c25'] * 100:.1f}% | "
          f"25D Put({skew['p25_k']:.0f}) IV={skew['p25'] * 100:.1f}% | "
          f"Skew={skew['skew_pt']:+.1f}pt")
        A(f"- 解读: {skew['interp']}")
    A("")

    A("## 6. 当日成交量")
    A(f"- 总 Call vol={vol_summary['call_vol']:.0f} | Put vol={vol_summary['put_vol']:.0f}"
      f" | P/C={vol_summary['pc']:.2f}")
    A("- 热点: " + ", ".join(
        f"${r['k']:.0f}(C{r['c']['vol']:.0f}/P{r['p']['vol']:.0f})"
        for r in vol_summary['hot'])
    )
    A("")

    A("## 7. 综合解读")
    neg_heavy = sorted([r for r in rows if r['net'] < 0],
                       key=lambda r: r['net'])[:3]
    if neg_heavy:
        neg_range = f"${min(r['k'] for r in neg_heavy):.0f}-" \
                    f"${max(r['k'] for r in neg_heavy):.0f}"
        A(f"- 负 GEX 最重区: **{neg_range}** (波动放大区)")
    below = [f for f in flips if f < spot]
    above = [f for f in flips if f > spot]
    if below:
        A(f"- Gamma Flip 支撑区: ${min(below):.1f} ~ ${max(below):.1f}")
    if above:
        A(f"- Gamma Flip 阻力区: ${min(above):.1f} ~ ${max(above):.1f}")
    A(f"- Max Pain 钉扎位: ${mp.get('max_pain', 0):.0f}"
      + (" ⚠️低置信(该区无重仓OI, 参考真实OI平衡带)" if mp.get('degenerate') else ""))
    A("")

    A("---")
    A("*工具: analyze_expiry_deep.py (参数化复用多因子模板)*")
    return "\n".join(L)


# ────────────────────────────────────────────── #
#  主流程
# ────────────────────────────────────────────── #

def analyze(expiry: str, spot: float) -> Dict:
    chain_raw = load_expiry_chain(expiry)
    chain = {float(k): v for k, v in chain_raw.items()}
    rows = compute_gex_rows(chain, spot)

    # 汇总
    total_gex = sum(r['net'] for r in rows)
    pos_gex = sum(r['net'] for r in rows if r['net'] > 0)
    neg_gex = sum(r['net'] for r in rows if r['net'] < 0)
    mode = '正Gamma(震荡)' if total_gex > 0 else '负Gamma(趋势)'

    flips = find_flips(rows)
    walls = find_walls(rows, spot)
    mp = compute_max_pain(rows, spot)
    atm_iv = estimate_atm_iv(chain, spot)

    # Dealer Delta 累计(精确 delta 口径, 与模板一致)
    dealer_rows = []
    cum = 0.0
    for r in rows:
        call_delta = _num(r['c'].get('delta'))
        put_delta = _num(r['p'].get('delta'))
        c_dd = -call_delta * r['c']['oi'] * 100
        p_dd = put_delta * r['p']['oi'] * 100
        cum += c_dd + p_dd
        state = ('净空头(看涨对冲)' if cum < -100_000
                 else '净多头(看跌对冲)' if cum > 100_000 else '中性')
        dealer_rows.append({'k': r['k'], 'cum': cum, 'state': state,
                            'step': c_dd + p_dd})

    # IV Skew
    c25 = min((r for r in rows if 0.05 <= r['c'].get('delta', 0) <= 0.30),
              key=lambda r: abs(r['c'].get('delta', 0) - 0.25), default=None)
    p25 = min((r for r in rows if 0.05 <= -r['p'].get('delta', -1) <= 0.30),
              key=lambda r: abs(-r['p'].get('delta', -1) - 0.25), default=None)
    skew = {}
    if c25 and p25 and c25['c']['iv'] and p25['p']['iv']:
        sk = (c25['c']['iv'] - p25['p']['iv']) * 100
        skew = {
            'c25': c25['c']['iv'], 'c25_k': c25['k'],
            'p25': p25['p']['iv'], 'p25_k': p25['k'],
            'skew_pt': round(sk, 1),
            'interp': 'Put 贵 → 避险/看跌保险需求' if sk < 0
                      else 'Call 贵 → 看涨投机需求',
        }

    # 成交量
    hot = sorted(rows, key=lambda r: -(r['c']['vol'] + r['p']['vol']))[:5]
    tot_cv = sum(r['c']['vol'] for r in rows)
    tot_pv = sum(r['p']['vol'] for r in rows)
    vol_summary = {
        'call_vol': tot_cv, 'put_vol': tot_pv,
        'pc': round(tot_pv / tot_cv, 2) if tot_cv else 0.0,
        'hot': hot,
    }

    return {
        'chain': chain, 'rows': rows, 'total_gex': total_gex,
        'mode': mode, 'pos_gex': pos_gex, 'neg_gex': neg_gex,
        'flips': flips, 'walls': walls, 'mp': mp, 'atm_iv': atm_iv,
        'skew': skew, 'vol_summary': vol_summary,
        'dealer_rows': dealer_rows,
    }


def load_expiry_chain(expiry: str) -> Dict:
    if not _DATA.get('chains_by_expiry'):
        raise RuntimeError('JSON 中无 chains_by_expiry')
    if expiry not in _DATA['chains_by_expiry']:
        avail = sorted(_DATA['chains_by_expiry'].keys())
        raise KeyError(f'到期日 {expiry} 不在 JSON 中; 可用: {avail}')
    return _DATA['chains_by_expiry'][expiry]


_DATA: Dict = {}


def main():
    ap = argparse.ArgumentParser(description='单到期日期权链深度拆解')
    ap.add_argument('--json', default='data/analysis_results/ASTS_2m_2026-09-03.json',
                    help='多因子分析 JSON 产物路径')
    ap.add_argument('--expiry', default='2026-09-18', help='到期日 YYYY-MM-DD')
    ap.add_argument('--spot', type=float, default=None,
                    help='现货价(默认取 JSON 内 spot)')
    ap.add_argument('--list-expiries', action='store_true',
                    help='列出 JSON 内可用到期日并退出')
    ap.add_argument('--no-report', action='store_true',
                    help='不写 markdown 报告')
    args = ap.parse_args()

    global _DATA
    with open(args.json, encoding='utf-8') as f:
        _DATA = json.load(f)

    symbol = _DATA.get('symbol', os.path.basename(args.json))
    if args.list_expiries:
        avail = sorted(_DATA.get('chains_by_expiry', {}).keys())
        print(f"[{symbol}] JSON 内可用到期日: {avail}")
        return

    expiry = args.expiry
    spot = args.spot or _DATA.get('spot')
    if not spot:
        print('[FAIL] 无法确定现货价 (--spot 或 JSON.spot)')
        sys.exit(1)

    # DTE
    from datetime import date
    from zoneinfo import ZoneInfo
    today_et = datetime.now(ZoneInfo('America/New_York')).date()
    try:
        exp_d = date.fromisoformat(expiry)
        dte = (exp_d - today_et).days
    except ValueError:
        dte = -1

    print(f"[DeepDive] {symbol} {expiry} (DTE={dte}) spot=${spot:,.2f}")
    try:
        res = analyze(expiry, spot)
    except (KeyError, RuntimeError) as e:
        print(f"[FAIL] {e}")
        sys.exit(1)

    # ── 控制台表格 ──
    print(f"{'=' * 100}")
    print(f"  {symbol} {expiry} (DTE={dte})  |  现货 ${spot:,.2f}  |  "
          f"TotalGEX={fmt_signed(res['total_gex'])} ({res['mode']})")
    print(f"{'=' * 100}")
    print(f"  {'Strike':>6} {'C-GEX':>9} {'P-GEX':>9} {'NetGEX':>9} "
          f"{'C-OI':>7} {'P-OI':>7} {'C/P IV':>7}  备注")
    for r in res['rows']:
        mark = ''
        if abs(r['net']) > 300_000:
            mark = GEX_MARK_HI
        elif abs(r['net']) > 100_000:
            mark = GEX_MARK_MD
        if r['k'] == spot or abs(r['k'] - spot) < 0.05:
            mark += ' [ATM]'
        print(f"  {r['k']:>6.1f} {fmt_signed(r['c_gex']):>9} "
              f"{fmt_signed(-r['p_gex']):>9} {fmt_signed(r['net']):>9} "
              f"{r['c']['oi']:>7.0f} {r['p']['oi']:>7.0f} "
              f"{r['c']['iv']:.2f}/{r['p']['iv']:.2f} {mark}")

    mp = res['mp']
    mp_flag = ' [低置信伪影]' if mp.get('degenerate') else ''
    print(f"\n  Max Pain = ${mp.get('max_pain', 0):.0f} "
          f"(距现价 {mp.get('distance_pct', 0):+.1f}%){mp_flag}")
    print(f"  Gamma Flip: {', '.join(f'${f:.1f}' for f in res['flips']) if res['flips'] else '无'}")
    neg_heavy = sorted([r for r in res['rows'] if r['net'] < 0],
                       key=lambda r: r['net'])[:3]
    if neg_heavy:
        neg_range = f"${min(r['k'] for r in neg_heavy):.0f}-" \
                    f"${max(r['k'] for r in neg_heavy):.0f}"
        print(f"  负 GEX 最重区: {neg_range}")
    print(f"  ATM IV = {res['atm_iv'] * 100:.1f}%")
    if res['skew']:
        print(f"  25D Skew = {res['skew']['skew_pt']:+.1f}pt "
              f"({res['skew']['interp']})")
    print(f"  P/C vol = {res['vol_summary']['pc']:.2f} | "
          f"热点: " + ', '.join(
              f"${r['k']:.0f}(C{r['c']['vol']:.0f})" for r in res['vol_summary']['hot']))
    print(f"  Dealer 最终累计 = {res['dealer_rows'][-1]['cum']:,.0f} "
          f"({res['dealer_rows'][-1]['state']})")
    print(f"{'=' * 100}")

    # ── Markdown 报告 ──
    if not args.no_report:
        reports_dir = os.path.join('reports')
        os.makedirs(reports_dir, exist_ok=True)
        out_path = os.path.join(
            reports_dir, f"expiry_deep_{symbol.replace('.', '')}_{expiry}.md")
        md = build_markdown(symbol, expiry, spot, dte, res['chain'],
                            res['rows'], res['flips'], res['walls'], mp,
                            res['atm_iv'], res['skew'], res['vol_summary'],
                            res['dealer_rows'], res['total_gex'],
                            res['mode'], res['pos_gex'], res['neg_gex'])
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(md)
        print(f"[SAVE] 报告已保存: {out_path}")


if __name__ == '__main__':
    main()
