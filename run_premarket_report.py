#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
QQQ 盘前前十期权日报 - Pre-market Top 10 Options Daily Report
使用 Longbridge Paper Trading API
"""

import sys, io, json, os, logging
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Any
from zoneinfo import ZoneInfo
from pathlib import Path

from longbridge.openapi import (
    QuoteContext, Config, Language, Period, AdjustType,
)

TZ_ET = ZoneInfo("America/New_York")
TZ_CN = ZoneInfo("Asia/Shanghai")
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
WEIGHTS_FILE = DATA_DIR / "qqq_weights.json"

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("pm_report")

# ── helpers ──

def load_env() -> dict:
    p = "D:/.env"
    env = {}
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    return env

def load_weights() -> List[Dict]:
    if not WEIGHTS_FILE.exists():
        return []
    with open(WEIGHTS_FILE, "r", encoding="utf-8") as f:
        return json.load(f).get("weights", [])

def get_ctx() -> Optional[QuoteContext]:
    env = load_env()
    app_key = env.get("LONGPORT_APP_KEY", "")
    app_secret = env.get("LONGPORT_APP_SECRET", "")
    access_token = env.get("LONGPORT_ACCESS_TOKEN", "")
    if not app_key or not access_token:
        return None
    cfg = Config.from_apikey(app_key, app_secret, access_token, language=Language.ZH_CN)
    return QuoteContext(cfg)

def parse_strike_from_symbol(sym: str) -> Optional[float]:
    """Parse strike from option symbol like QQQ260720C495000.US -> 495.0"""
    if not sym:
        return None
    base = sym.replace(".US", "")
    # Find C or P position
    for i, ch in enumerate(base):
        if ch in ("C", "P") and i > 5:
            strike_str = base[i+1:]
            try:
                return float(strike_str) / 1000.0  # 495000 -> 495.0
            except:
                return None
    return None

def extract_strike(price_attr, symbol) -> float:
    """Get strike price from price attribute (it is the actual strike)"""
    try:
        return float(price_attr)
    except (TypeError, ValueError):
        parsed = parse_strike_from_symbol(symbol)
        if parsed:
            return parsed
    return 0.0

# ── data fetching ──

def fetch_stocks(ctx: QuoteContext, symbols: List[str]) -> List[Dict]:
    """Batch stock snapshots"""
    if not symbols:
        return []
    quotes = ctx.quote(symbols)
    results = []
    for q in quotes:
        try:
            sym = str(getattr(q, "symbol", "")).replace(".US", "")
            ld = float(getattr(q, "last_done", 0) or 0)
            pc = float(getattr(q, "prev_close", 0) or 0)
            vol = int(getattr(q, "volume", 0) or 0)
            o = float(getattr(q, "open", 0) or 0)
            h = float(getattr(q, "high", 0) or 0)
            l = float(getattr(q, "low", 0) or 0)
            ask = float(getattr(q, "ask_price", 0) or 0)
            bid = float(getattr(q, "bid_price", 0) or 0)

            chg_val = ld - pc if ld > 0 and pc > 0 else 0
            chg_pct = (chg_val / pc * 100) if pc > 0 else 0

            results.append({
                "symbol": sym, "price": ld, "prev_close": pc,
                "change": round(chg_val, 2), "change_pct": round(chg_pct, 2),
                "volume": vol, "open": o, "high": h, "low": l,
                "ask": ask, "bid": bid,
            })
        except Exception as e:
            logger.warning(f"  skip {sym}: {e}")
    return results

def fetch_qqq_options(ctx: QuoteContext) -> Optional[Dict]:
    """QQQ 0DTE option chain + top 10 by volume"""
    today_et = datetime.now(TZ_ET).date()

    # get expiry list
    exp_resp = ctx.option_chain_expiry_date_list("QQQ.US")
    exp_dates = exp_resp if isinstance(exp_resp, list) else getattr(exp_resp, "dates", [])
    if not exp_dates:
        return None

    # find nearest expiry >= today
    target = None
    for d in sorted(exp_dates):
        if isinstance(d, date) and d >= today_et:
            target = d
            break
    if target is None:
        target = sorted(exp_dates)[0]

    chain = ctx.option_chain_info_by_date("QQQ.US", target)
    if not chain:
        return None

    dte = (target - today_et).days

    # collect all option symbols
    call_syms = []
    put_syms = []
    strike_map = {}  # symbol -> strike
    for s in chain:
        strike = extract_strike(getattr(s, "price", 0), getattr(s, "call_symbol", "") or "")
        cs = str(getattr(s, "call_symbol", "") or "")
        ps = str(getattr(s, "put_symbol", "") or "")
        if cs:
            call_syms.append(cs)
            strike_map[cs] = strike
        if ps:
            put_syms.append(ps)
            strike_map[ps] = strike

    # batch fetch option quotes
    all_syms = call_syms + put_syms
    qmap = {}
    batch_size = 50
    for i in range(0, len(all_syms), batch_size):
        batch = all_syms[i:i+batch_size]
        try:
            for oq in ctx.quote(batch):
                sym = str(getattr(oq, "symbol", ""))
                qmap[sym] = oq
        except Exception as e:
            logger.warning(f"  option quote batch {i} error: {e}")

    calls, puts = [], []
    call_vol, put_vol = 0, 0
    call_oi, put_oi = 0, 0

    for sym in call_syms:
        if sym not in qmap:
            continue
        oq = qmap[sym]
        vol = int(getattr(oq, "volume", 0) or 0)
        oi = int(getattr(oq, "open_interest", 0) or 0)
        last = float(getattr(oq, "last_done", 0) or 0)
        iv = float(getattr(oq, "implied_volatility", 0) or 0)
        strike = strike_map.get(sym, 0)
        calls.append({"strike": strike, "price": last, "volume": vol, "oi": oi, "iv": iv})
        call_vol += vol
        call_oi += oi

    for sym in put_syms:
        if sym not in qmap:
            continue
        oq = qmap[sym]
        vol = int(getattr(oq, "volume", 0) or 0)
        oi = int(getattr(oq, "open_interest", 0) or 0)
        last = float(getattr(oq, "last_done", 0) or 0)
        iv = float(getattr(oq, "implied_volatility", 0) or 0)
        strike = strike_map.get(sym, 0)
        puts.append({"strike": strike, "price": last, "volume": vol, "oi": oi, "iv": iv})
        put_vol += vol
        put_oi += oi

    # PCR
    pcr_v = round(put_vol / call_vol, 3) if call_vol > 0 else None
    pcr_o = round(put_oi / call_oi, 3) if call_oi > 0 else None

    # sort by volume
    calls.sort(key=lambda x: x["volume"], reverse=True)
    puts.sort(key=lambda x: x["volume"], reverse=True)

    all_opts = [{"strike": c["strike"], "price": c["price"], "volume": c["volume"],
                 "oi": c["oi"], "iv": c["iv"], "type": "C"} for c in calls]
    all_opts += [{"strike": p["strike"], "price": p["price"], "volume": p["volume"],
                  "oi": p["oi"], "iv": p["iv"], "type": "P"} for p in puts]
    all_opts.sort(key=lambda x: x["volume"], reverse=True)

    # max pain: strike w/ max (call_oi + put_oi)
    oi_by_strike = {}
    for c in calls:
        oi_by_strike[c["strike"]] = oi_by_strike.get(c["strike"], 0) + c["oi"]
    for p in puts:
        oi_by_strike[p["strike"]] = oi_by_strike.get(p["strike"], 0) + p["oi"]
    max_pain = max(oi_by_strike, key=oi_by_strike.get) if oi_by_strike else None

    return {
        "expiry": str(target), "dte": dte,
        "call_cnt": len(calls), "put_cnt": len(puts),
        "call_vol": call_vol, "put_vol": put_vol,
        "call_oi": call_oi, "put_oi": put_oi,
        "pcr_vol": pcr_v, "pcr_oi": pcr_o,
        "max_pain": max_pain,
        "top_calls": calls[:10], "top_puts": puts[:10],
        "top_all": all_opts[:10],
    }

# ── report formatting ──

def gen_report(stocks: List[Dict], opt: Optional[Dict]) -> str:
    now_et = datetime.now(TZ_ET)
    now_cn = datetime.now(TZ_CN)
    is_premarket = now_et.hour < 9 or (now_et.hour == 9 and now_et.minute < 30)

    lines = []
    lines.append("📊 **QQQ 盘前前十期权日报**")
    lines.append(f"⏱️ {now_et.strftime('%H:%M ET')} / {now_cn.strftime('%H:%M CST')} | {now_et.strftime('%Y-%m-%d %A')}")
    if is_premarket:
        lines.append("🔔 盘前时段 (Pre-market) — 距开盘约 {:.0f} 分钟".format(
            (9*60+30) - (now_et.hour*60+now_et.minute)))
    lines.append("")

    # ── QQQ ──
    qqq = next((s for s in stocks if s["symbol"] == "QQQ"), None)
    if qqq:
        icon = "🟢" if qqq["change_pct"] > 0 else ("🔴" if qqq["change_pct"] < 0 else "⚪")
        lines.append(f"**QQQ** {icon} ${qqq['price']:.2f} {'盘前' if is_premarket else ''} {qqq['change_pct']:+.2f}% ({qqq['change']:+.2f})")
        lines.append(f"  前收 ${qqq['prev_close']:.2f} | 量 {qqq['volume']:,}")
        if qqq["ask"] > 0 or qqq["bid"] > 0:
            lines.append(f"  盘口 ${qqq['bid']:.2f} ← ${qqq['price']:.2f} → ${qqq['ask']:.2f}")
        lines.append("")

    # ── Top 10 holdings ──
    holdings = [s for s in stocks if s["symbol"] != "QQQ"]
    lines.append("**前十大权重股盘前**")
    header = f"{'代码':>5}  {'现价':>7}  {'涨跌':>7}  {'涨幅':>7}  {'量':>8}"
    lines.append(header)
    lines.append("-" * len(header))
    up = dn = 0
    for s in holdings:
        icon = "🟢" if s["change_pct"] > 0 else ("🔴" if s["change_pct"] < 0 else "⚪")
        if s["change_pct"] > 0: up += 1
        elif s["change_pct"] < 0: dn += 1
        lines.append(f"{icon} {s['symbol']:>5}  ${s['price']:>7.2f}  {s['change']:>+7.2f}  {s['change_pct']:>+7.2f}%  {s['volume']:>8,}")
    lines.append(f"{'':>5}{up}涨 / {dn}跌 / {len(holdings)-up-dn}平")
    lines.append("")

    # ── Options overview ──
    if opt:
        exp_label = "☀️ 0DTE(今日)" if opt["dte"] == 0 else f"📅 {opt['dte']}DTE"
        lines.append(f"**期权链概览** — 到期 {opt['expiry']} ({exp_label})")
        lines.append(f"  Call {opt['call_cnt']}档 / Put {opt['put_cnt']}档 + 合计 {opt['call_cnt']+opt['put_cnt']}档")

        if opt["pcr_vol"] is not None:
            pcr_i = "🐻" if opt["pcr_vol"] > 1.2 else ("🐂" if opt["pcr_vol"] < 0.7 else "⚖️")
            lines.append(f"  {pcr_i} PCR(量) {opt['pcr_vol']:.2f} | "
                         f"Call {opt['call_vol']:,} / Put {opt['put_vol']:,}")
        if opt["pcr_oi"] is not None:
            lines.append(f"  📦 PCR(OI) {opt['pcr_oi']:.2f} | "
                         f"Call OI {opt['call_oi']:,} / Put {opt['put_oi']:,}")
        if opt["max_pain"]:
            lines.append(f"  🎯 Max Pain ${opt['max_pain']:.2f}")
        lines.append("")

        # Top 10 options
        lines.append("**📊 Top 10 期权（按成交量）**")
        hdr2 = f"{'#':>2}  {'类型':>4}  {'行权价':>7}  {'现价':>7}  {'成交量':>8}  {'OI':>8}  {'IV':>6}"
        lines.append(hdr2)
        lines.append("-" * len(hdr2))
        for i, o in enumerate(opt["top_all"][:10]):
            ot = "CALL 📈" if o["type"] == "C" else "PUT  📉"
            iv_str = f"{o['iv']*100:.1f}%" if o["iv"] else "N/A"
            lines.append(
                f"{i+1:>2}  {ot}  ${o['strike']:>7.2f}  "
                f"${o['price']:>6.2f}  {o['volume']:>8,}  "
                f"{o['oi']:>8,}  {iv_str:>6}")
        lines.append("")
    else:
        lines.append("❌ 期权链数据获取失败\n")

    # ── Market reading ──
    lines.append("**💡 盘前解读**")
    if qqq:
        if qqq["change_pct"] > 0.5:
            lines.append("  🟢 QQQ 盘前偏强 (>+0.5%)，关注开盘能否延续")
        elif qqq["change_pct"] < -0.5:
            lines.append("  🔴 QQQ 盘前偏弱 (<-0.5%)，关注开盘承接力度")
        else:
            lines.append("  ⚪ QQQ 盘前窄幅震荡，等待开盘方向确认")

    if opt:
        pv = opt.get("pcr_vol")
        if pv is not None:
            if pv > 1.2:
                lines.append("  🐻 PCR(量)>1.2，期权市场偏PUT，看空情绪占优")
            elif pv < 0.7:
                lines.append("  🐂 PCR(量)<0.7，期权市场偏CALL，看多情绪积极")
            else:
                lines.append("  ⚖️ PCR(量)中性区间，无明显方向偏好")
        if opt.get("max_pain"):
            lines.append(f"  🎯 Max Pain ${opt['max_pain']:.2f}，若开盘偏离此价位可能回归")

    if up + dn > 0:
        total = up + dn
        if up / total > 0.7:
            lines.append("  📈 权重股普涨 (>70%)，纳指开盘偏强预期")
        elif dn / total > 0.7:
            lines.append("  📉 权重股普跌 (>70%)，纳指开盘偏弱预期")

    lines.append("")
    lines.append("---")
    lines.append(f"_数据: Longbridge Paper | {now_cn.strftime('%H:%M CST')}_")
    return "\n".join(lines)


# ── main ──

def main():
    print("=" * 48)
    print("  QQQ 盘前前十期权日报")
    print("=" * 48)
    print()

    weights = load_weights()
    if not weights:
        print("❌ 权重数据缺失")
        return

    symbols = [w["symbol"] for w in weights] + ["QQQ.US"]
    print(f"📡 获取 {len(symbols)} 只标的 ...")

    ctx = get_ctx()
    if not ctx:
        print("❌ Longbridge 连接失败")
        return
    print("✅ Longbridge 已连接")
    print()

    stocks = fetch_stocks(ctx, symbols)
    print(f"📊 股票快照: {len(stocks)}/{len(symbols)}")
    for s in stocks:
        chg = f"{s['change_pct']:+.2f}%" if s["price"] > 0 else "N/A"
        print(f"  {s['symbol']:>5}  ${s['price']:>7.2f}  {chg}  vol={s['volume']:,}")
    print()

    print("📊 获取 QQQ 期权链 (0DTE) ...")
    opt = fetch_qqq_options(ctx)
    if opt:
        print(f"  ✅ {opt['call_cnt']}C/{opt['put_cnt']}P  PCR(量)={opt.get('pcr_vol', 'N/A')}  Max Pain=${opt.get('max_pain', 'N/A')}")
    else:
        print("  ⚠️ 期权获取失败")
    print()

    report = gen_report(stocks, opt)
    print("=" * 48)
    print(report)

    # save
    today_str = datetime.now(TZ_CN).strftime("%Y-%m-%d")
    rdir = BASE_DIR / "reports"
    rdir.mkdir(exist_ok=True)
    rfile = rdir / f"premarket_{today_str}.md"
    with open(rfile, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"\n📁 报告已保存: {rfile}")

    # ctx cleanup - try known methods
    try:
        ctx.close()
    except:
        pass
    try:
        ctx.__del__()
    except:
        pass


if __name__ == "__main__":
    main()
