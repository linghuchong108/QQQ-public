#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QQQ 前十权重股实时快照分析报告"""

import os
import sys
import json
import time
from datetime import datetime, date
from decimal import Decimal

# 手动加载 .env 文件
_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
if os.path.exists(_env_path):
    with open(_env_path, encoding='utf-8-sig') as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and '=' in _line and not _line.startswith('#'):
                _k, _v = _line.split('=', 1)
                os.environ.setdefault(_k.strip(), _v.strip())

# 映射 LONGPORT_* -> LONGBRIDGE_*
for _key in ['APP_KEY', 'APP_SECRET', 'ACCESS_TOKEN']:
    _longport = f'LONGPORT_{_key}'
    _longbridge = f'LONGBRIDGE_{_key}'
    if os.environ.get(_longport) and not os.environ.get(_longbridge):
        os.environ[_longbridge] = os.environ[_longport]

# 权重股列表
WEIGHT_STOCKS = [
    {"symbol": "NVDA.US",  "name": "NVIDIA",      "weight": 0.0851},
    {"symbol": "AAPL.US",  "name": "Apple",       "weight": 0.0727},
    {"symbol": "MSFT.US",  "name": "Microsoft",   "weight": 0.0515},
    {"symbol": "MU.US",    "name": "Micron",      "weight": 0.0520},
    {"symbol": "AMZN.US",  "name": "Amazon",      "weight": 0.0433},
    {"symbol": "AMD.US",   "name": "AMD",         "weight": 0.0369},
    {"symbol": "AVGO.US",  "name": "Broadcom",    "weight": 0.0359},
    {"symbol": "TSLA.US",  "name": "Tesla",       "weight": 0.0332},
    {"symbol": "GOOGL.US", "name": "Alphabet A",  "weight": 0.0331},
    {"symbol": "GOOG.US",  "name": "Alphabet C",  "weight": 0.0306},
]


def fetch_stock_quotes(quote_ctx, symbols):
    """批量获取股票行情"""
    results = []
    try:
        quotes = quote_ctx.quote(symbols)
        for q in quotes:
            try:
                results.append({
                    "last_done": float(q.last_done) if q.last_done else 0,
                    "prev_close": float(q.prev_close) if q.prev_close else 0,
                    "open": float(q.open) if q.open else 0,
                    "high": float(q.high) if q.high else 0,
                    "low": float(q.low) if q.low else 0,
                    "volume": int(q.volume) if q.volume else 0,
                    "turnover": float(q.turnover) if q.turnover else 0,
                })
            except Exception as e:
                results.append({"error": str(e)})
    except Exception as e:
        print(f"[WARN] 批量行情获取失败: {e}")
    return results


def calculate_pcr(quote_ctx, qqq_price):
    """计算 QQQ 期权 PCR (采样 ATM附近行权价)"""
    try:
        dates = quote_ctx.option_chain_expiry_date_list("QQQ.US")
        today = date.today()
        nearest = None
        for d in dates:
            if d >= today:
                nearest = d
                break
        if not nearest:
            return None, None, None

        chain = quote_ctx.option_chain_info_by_date("QQQ.US", nearest)
        if not chain:
            return None, None, None

        # 找 ATM 附近的行权价 (±2%)
        atm_range = qqq_price * 0.02
        atm_strikes = []
        for item in chain:
            strike = float(item.price)
            if abs(strike - qqq_price) <= atm_range:
                atm_strikes.append(item)

        if not atm_strikes:
            # 降级：找最接近的5个
            sorted_chain = sorted(chain, key=lambda x: abs(float(x.price) - qqq_price))
            atm_strikes = sorted_chain[:10]

        # 获取这些期权的行情
        call_symbols = [s.call_symbol for s in atm_strikes if s.call_symbol]
        put_symbols = [s.put_symbol for s in atm_strikes if s.put_symbol]

        call_volume_total = 0
        put_volume_total = 0
        call_oi_total = 0
        put_oi_total = 0
        call_count = 0
        put_count = 0

        # 分批获取 call 行情
        if call_symbols:
            try:
                call_quotes = quote_ctx.option_quote(call_symbols)
                for cq in call_quotes:
                    vol = int(getattr(cq, 'volume', 0) or 0)
                    oi = int(getattr(cq, 'open_interest', 0) or 0)
                    call_volume_total += vol
                    call_oi_total += oi
                    call_count += 1
            except Exception as e:
                print(f"  [WARN] Call行情获取失败: {e}")

        # 分批获取 put 行情
        if put_symbols:
            try:
                put_quotes = quote_ctx.option_quote(put_symbols)
                for pq in put_quotes:
                    vol = int(getattr(pq, 'volume', 0) or 0)
                    oi = int(getattr(pq, 'open_interest', 0) or 0)
                    put_volume_total += vol
                    put_oi_total += oi
                    put_count += 1
            except Exception as e:
                print(f"  [WARN] Put行情获取失败: {e}")

        pcr_volume = put_volume_total / call_volume_total if call_volume_total > 0 else None
        pcr_oi = put_oi_total / call_oi_total if call_oi_total > 0 else None

        return pcr_volume, pcr_oi, {
            'expiry': str(nearest),
            'atm_strikes': len(atm_strikes),
            'call_count': call_count,
            'put_count': put_count,
            'call_volume': call_volume_total,
            'put_volume': put_volume_total,
            'call_oi': call_oi_total,
            'put_oi': put_oi_total,
        }
    except Exception as e:
        print(f"  [WARN] PCR计算失败: {e}")
        return None, None, None


def main():
    from longbridge.openapi import QuoteContext, Config

    config = Config.from_apikey_env()
    quote_ctx = QuoteContext(config)
    print("[OK] LongBridge 已连接\n")

    # ===== 1. 获取10只权重股行情 =====
    symbols = [s["symbol"] for s in WEIGHT_STOCKS]
    print(f"[*] 获取 {len(symbols)} 只权重股实时行情...")
    stock_quotes = fetch_stock_quotes(quote_ctx, symbols)

    results = []
    for i, sq in enumerate(stock_quotes):
        info = WEIGHT_STOCKS[i]
        if "error" in sq:
            results.append({**info, "rank": i + 1, "error": sq["error"]})
            continue

        prev = sq["prev_close"]
        last = sq["last_done"]
        change_pct = ((last - prev) / prev * 100) if prev > 0 else 0
        intraday_range = ((sq["high"] - sq["low"]) / prev * 100) if prev > 0 and sq["high"] > 0 else 0

        results.append({
            **info,
            "rank": i + 1,
            "price": last,
            "prev_close": prev,
            "open": sq["open"],
            "high": sq["high"],
            "low": sq["low"],
            "change_pct": change_pct,
            "intraday_range": intraday_range,
            "volume": sq["volume"],
            "turnover": sq["turnover"],
        })

    # ===== 2. 获取 QQQ 行情 =====
    print("[*] 获取 QQQ 实时行情...")
    qqq_data = fetch_stock_quotes(quote_ctx, ["QQQ.US"])
    qqq = qqq_data[0] if qqq_data and "error" not in qqq_data[0] else None
    qqq_price = qqq["last_done"] if qqq else 0
    qqq_prev = qqq["prev_close"] if qqq else 0
    qqq_change = ((qqq_price - qqq_prev) / qqq_prev * 100) if qqq and qqq_prev > 0 else 0

    # ===== 3. 获取 QQQ 期权 PCR =====
    print("[*] 获取 QQQ 期权链 (ATM附近)...")
    pcr_vol, pcr_oi, pcr_detail = calculate_pcr(quote_ctx, qqq_price)

    # ===== 4. 获取权重股 ATM 期权快照 =====
    print("[*] 获取权重股 ATM 期权...")
    option_snapshots = []
    for r in results:
        if "error" in r or r.get("price", 0) <= 0:
            option_snapshots.append(None)
            continue
        try:
            # 获取该股票的期权到期日
            dates = quote_ctx.option_chain_expiry_date_list(r["symbol"])
            today = date.today()
            nearest = None
            for d in dates:
                if d >= today:
                    nearest = d
                    break
            if not nearest:
                option_snapshots.append(None)
                continue

            chain = quote_ctx.option_chain_info_by_date(r["symbol"], nearest)
            if not chain:
                option_snapshots.append(None)
                continue

            # 找最接近 ATM 的行权价
            stock_price = r["price"]
            closest = min(chain, key=lambda x: abs(float(x.price) - stock_price))
            strike = float(closest.price)

            # 获取 ATM call 和 put 的行情
            call_sym = closest.call_symbol
            put_sym = closest.put_symbol
            opt_data = {"strike": strike, "expiry": str(nearest)}

            if call_sym:
                try:
                    cq = quote_ctx.option_quote([call_sym])
                    if cq:
                        o = cq[0]
                        opt_data["call_price"] = float(o.last_done) if o.last_done else 0
                        opt_data["call_volume"] = int(o.volume) if o.volume else 0
                        opt_data["call_oi"] = int(getattr(o, 'open_interest', 0) or 0)
                        opt_data["call_iv"] = float(getattr(o, 'implied_volatility', 0) or 0)
                        opt_data["call_delta"] = float(getattr(o, 'delta', 0) or 0)
                        opt_data["call_gamma"] = float(getattr(o, 'gamma', 0) or 0)
                        opt_data["call_theta"] = float(getattr(o, 'theta', 0) or 0)
                except:
                    pass

            if put_sym:
                try:
                    pq = quote_ctx.option_quote([put_sym])
                    if pq:
                        o = pq[0]
                        opt_data["put_price"] = float(o.last_done) if o.last_done else 0
                        opt_data["put_volume"] = int(o.volume) if o.volume else 0
                        opt_data["put_oi"] = int(getattr(o, 'open_interest', 0) or 0)
                        opt_data["put_iv"] = float(getattr(o, 'implied_volatility', 0) or 0)
                        opt_data["put_delta"] = float(getattr(o, 'delta', 0) or 0)
                        opt_data["put_gamma"] = float(getattr(o, 'gamma', 0) or 0)
                        opt_data["put_theta"] = float(getattr(o, 'theta', 0) or 0)
                except:
                    pass

            option_snapshots.append(opt_data)
        except Exception as e:
            option_snapshots.append(None)

    # ===== 生成报告 =====
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    sep = "=" * 70

    print(f"\n{sep}")
    print(f"  QQQ 前十权重股 + 期权快照分析报告")
    print(f"  生成时间: {ts}")
    print(f"{sep}")

    # QQQ 概览
    print(f"\n{sep}")
    print(f"  [QQQ 概览]")
    print(f"{sep}")
    if qqq:
        arrow = "▲" if qqq_change > 0 else "▼" if qqq_change < 0 else "─"
        print(f"  当前价格: ${qqq_price:.2f}")
        print(f"  昨收:     ${qqq_prev:.2f}")
        print(f"  涨跌幅:   {arrow}{abs(qqq_change):.2f}%")
        print(f"  日内范围: ${qqq['low']:.2f} - ${qqq['high']:.2f}")
        print(f"  成交量:   {qqq['volume']:,}")
    else:
        print("  [数据不可用]")

    # 权重股行情表
    print(f"\n{sep}")
    print(f"  [权重股实时行情]")
    print(f"{sep}")
    print(f"{'#':<3} {'名称':<10} {'权重':>5} {'价格':>10} {'涨跌%':>8} {'日内幅':>7} {'成交量':>12}")
    print("-" * 70)

    up_count = down_count = flat_count = 0
    weighted_change = 0
    total_weight = 0

    for r in results:
        if "error" in r:
            print(f"{r['rank']:<3} {r['name']:<10} {r['weight']*100:>4.1f}% {'[ERR]':>10}")
            continue

        c = r["change_pct"]
        if c > 0.01:
            up_count += 1; arrow = "▲"
        elif c < -0.01:
            down_count += 1; arrow = "▼"
        else:
            flat_count += 1; arrow = "─"

        weighted_change += c * r["weight"]
        total_weight += r["weight"]

        print(f"{r['rank']:<3} {r['name']:<10} {r['weight']*100:>4.1f}% ${r['price']:>9.2f} {arrow}{abs(c):>6.2f}% {r['intraday_range']:>6.2f}% {r['volume']:>12,}")

    w_change_norm = weighted_change / total_weight if total_weight > 0 else 0

    # 期权快照
    print(f"\n{sep}")
    print(f"  [权重股 ATM 期权快照]")
    print(f"{sep}")
    print(f"{'名称':<10} {'行权价':>8} {'Call价':>8} {'CallVol':>8} {'CallOI':>8} {'Put价':>8} {'PutVol':>8} {'PutOI':>8} {'IV差':>6}")
    print("-" * 70)

    for i, r in enumerate(results):
        if "error" in r:
            continue
        opt = option_snapshots[i]
        if not opt:
            print(f"{r['name']:<10} {'N/A':>8}")
            continue

        call_p = opt.get('call_price', 0)
        put_p = opt.get('put_price', 0)
        call_vol = opt.get('call_volume', 0)
        put_vol = opt.get('put_volume', 0)
        call_oi = opt.get('call_oi', 0)
        put_oi = opt.get('put_oi', 0)
        call_iv = opt.get('call_iv', 0)
        put_iv = opt.get('put_iv', 0)
        iv_diff = put_iv - call_iv if call_iv > 0 and put_iv > 0 else 0

        print(
            f"{r['name']:<10} "
            f"${opt['strike']:>7.2f} "
            f"${call_p:>7.2f} "
            f"{call_vol:>8,} "
            f"{call_oi:>8,} "
            f"${put_p:>7.2f} "
            f"{put_vol:>8,} "
            f"{put_oi:>8,} "
            f"{iv_diff:>+5.1%}"
        )

    # QQQ PCR
    print(f"\n{sep}")
    print(f"  [QQQ 期权 PCR 分析]")
    print(f"{sep}")
    if pcr_vol is not None:
        print(f"  到期日: {pcr_detail['expiry']}")
        print(f"  采样范围: ATM ±2% ({pcr_detail['atm_strikes']}个行权价)")
        print(f"  Call: {pcr_detail['call_count']}个合约, 成交量 {pcr_detail['call_volume']:,}, OI {pcr_detail['call_oi']:,}")
        print(f"  Put:  {pcr_detail['put_count']}个合约, 成交量 {pcr_detail['put_volume']:,}, OI {pcr_detail['put_oi']:,}")
        print(f"  PCR(成交量): {pcr_vol:.3f}")
        if pcr_oi is not None:
            print(f"  PCR(OI):     {pcr_oi:.3f}")

        if pcr_vol < 0.5:
            print("  → 极度看多 (PCR<0.5)")
        elif pcr_vol < 0.7:
            print("  → 偏多 (PCR<0.7)")
        elif pcr_vol < 1.0:
            print("  → 中性偏多")
        elif pcr_vol < 1.2:
            print("  → 中性偏空")
        elif pcr_vol < 1.5:
            print("  → 偏空 (PCR>1.2)")
        else:
            print("  → 极度看空 (PCR>1.5), 注意反转信号")
    else:
        print("  [PCR 数据不可用]")

    # 统计汇总
    print(f"\n{sep}")
    print(f"  [统计汇总]")
    print(f"{sep}")
    print(f"  上涨: {up_count}  下跌: {down_count}  平盘: {flat_count}")
    print(f"  前十加权涨跌: {w_change_norm:+.3f}% (覆盖 {total_weight*100:.1f}% 权重)")

    # 集中度分析
    valid = [r for r in results if "error" not in r and r.get("price", 0) > 0]
    if valid:
        strongest = max(valid, key=lambda x: x["change_pct"])
        weakest = min(valid, key=lambda x: x["change_pct"])
        most_vol = max(valid, key=lambda x: x.get("intraday_range", 0))
        print(f"  最强: {strongest['name']} ({strongest['change_pct']:+.2f}%)")
        print(f"  最弱: {weakest['name']} ({weakest['change_pct']:+.2f}%)")
        print(f"  最波动: {most_vol['name']} ({most_vol.get('intraday_range',0):.2f}%)")

        # 方向一致性
        bull_w = sum(r["weight"] for r in valid if r["change_pct"] > 0.1)
        bear_w = sum(r["weight"] for r in valid if r["change_pct"] < -0.1)
        total_vw = sum(r["weight"] for r in valid)
        consistency = max(bull_w, bear_w) / total_vw * 100 if total_vw > 0 else 0
        direction = "多头" if bull_w > bear_w else "空头" if bear_w > bull_w else "分歧"
        print(f"  方向一致性: {consistency:.1f}% {direction}")

    # WSS
    print(f"\n{sep}")
    print(f"  [WSS 情绪分析]")
    print(f"{sep}")

    wss = w_change_norm / 100
    pcr_adj = 0
    if pcr_vol is not None:
        if pcr_vol < 0.7:
            pcr_adj = 0.2
        elif pcr_vol > 1.2:
            pcr_adj = -0.2
    wss += pcr_adj

    print(f"  基础(加权涨跌): {w_change_norm/100:+.4f}")
    if pcr_adj != 0:
        print(f"  PCR调整:        {pcr_adj:+.4f}")
    print(f"  最终 WSS:       {wss:+.4f}")

    if wss > 0.3:
        s = "强烈看多 (+++)"
    elif wss > 0.1:
        s = "温和看多 (++)"
    elif wss > 0.03:
        s = "轻微看多 (+)"
    elif wss > -0.03:
        s = "中性 (=)"
    elif wss > -0.1:
        s = "轻微看空 (-)"
    elif wss > -0.3:
        s = "温和看空 (--)"
    else:
        s = "强烈看空 (---)"
    print(f"  市场情绪: {s}")

    # 策略建议
    print(f"\n{sep}")
    print(f"  [策略建议]")
    print(f"{sep}")

    if wss > 0.1 and direction == "多头":
        print("  [OK] 宏观偏多, Call信号可放宽")
    elif wss < -0.1 and direction == "空头":
        print("  [OK] 宏观偏空, Put信号可放宽")
    elif abs(wss) < 0.03:
        print("  [!!] 宏观中性, 以技术信号为主, 需更严格确认")
    else:
        print("  [!!] 宏观面存在分歧, 建议缩小仓位")

    if pcr_vol is not None:
        if pcr_vol > 1.5:
            print("  [!!] PCR极高, 市场过度悲观, 注意反转")
        elif pcr_vol < 0.5:
            print("  [!!] PCR极低, 市场过度乐观, 注意回调")

    # IV 分析
    high_iv_stocks = []
    for i, r in enumerate(results):
        if "error" in r or not option_snapshots[i]:
            continue
        opt = option_snapshots[i]
        call_iv = opt.get('call_iv', 0)
        put_iv = opt.get('put_iv', 0)
        avg_iv = (call_iv + put_iv) / 2 if call_iv > 0 and put_iv > 0 else max(call_iv, put_iv)
        if avg_iv > 0.4:
            high_iv_stocks.append((r['name'], avg_iv))

    if high_iv_stocks:
        print(f"\n  [!] 高IV标的 (IV>40%):")
        for name, iv in high_iv_stocks:
            print(f"    {name}: {iv:.1%}")

    print(f"\n{sep}")
    print(f"  报告结束")
    print(f"{sep}\n")


if __name__ == "__main__":
    main()
