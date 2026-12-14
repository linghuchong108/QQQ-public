# -*- coding: utf-8 -*-
"""P1 报告构建：JSON 落盘 + 控制台输出 + 飞书卡片 ①-⑩（规范 v1.1 P1.10）"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from .dte import dte_summary, nearest_expiry, top5_oi
from .max_pain import max_pain, max_pain_all

TZ_ET = ZoneInfo("America/New_York")

_STATE_LEAN = {
    "STRONG_BULL": "强烈偏多", "BULL": "偏多", "BULLISH_RANGE": "震荡偏多",
    "NEUTRAL": "震荡", "PINNED": "震荡（Gamma Pin 风险）", "BEARISH_RANGE": "震荡偏空",
    "BEAR": "偏空", "STRONG_BEAR": "强烈偏空", "EVENT": "事件日观望", "NO_TRADE": "不交易",
}
_STATE_COLOR = {
    "STRONG_BULL": "red", "BULL": "red", "BULLISH_RANGE": "orange",
    "NEUTRAL": "blue", "PINNED": "orange", "BEARISH_RANGE": "turquoise",
    "BEAR": "green", "STRONG_BEAR": "green", "EVENT": "purple", "NO_TRADE": "grey",
}


def build_report(snapshot: Dict[str, Any], quality: Dict[str, Any],
                 cfg: Dict[str, Any], engines: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """组装完整 P1 报告（①-⑩ 全部区块数据）。"""
    spot_info = snapshot.get("spot", {})
    spot = spot_info.get("last", 0.0) or 0.0
    prev_close = spot_info.get("prev_close", 0.0) or 0.0
    change_pct = ((spot - prev_close) / prev_close * 100.0) if prev_close > 0 else None

    contracts = quality.get("valid_contracts", [])
    windows = cfg["dte_windows"]
    ne = nearest_expiry(contracts) if contracts else None
    eng = engines or {}

    report: Dict[str, Any] = {
        "date": datetime.now(TZ_ET).strftime("%Y-%m-%d"),
        "fetch_time": snapshot.get("fetch_time"),
        "data_source": snapshot.get("data_source"),
        "engine_version": "nvda_intraday_v0.2.0_p1",
        "data_quality": {k: quality[k] for k in (
            "status", "issues", "contracts_total", "contracts_valid", "contracts_invalid",
            "spread_check", "greeks_source",
        )},
        "spot": {
            **spot_info,
            "change_pct": round(change_pct, 4) if change_pct is not None else None,
            **{k: v for k, v in snapshot.get("indicators", {}).items()},
        },
        "nearest_expiry": ne,
        "top5": {},
        "max_pain": {},
        "dte_summary": dte_summary(contracts, windows),
        # P1 引擎
        "dte_engine": eng.get("dte"),
        "gex_engine": eng.get("gex"),
        "dealer_delta": eng.get("dealer"),
        "iv_skew": eng.get("iv"),
        "flow": eng.get("flow"),
        "key_strike": eng.get("keys"),
        "price_action": eng.get("pa"),
        "path_model": eng.get("paths"),
        "composite": eng.get("composite"),
        "state_machine": eng.get("state"),
        "influence": eng.get("influence"),
        "shadow_mode": bool(cfg.get("p1", {}).get("shadow_mode", True)),
    }

    if ne:
        exp = ne["date"]
        report["top5"]["call"] = top5_oi(contracts, exp, "call", spot, windows)
        report["top5"]["put"] = top5_oi(contracts, exp, "put", spot, windows)
        report["max_pain"]["nearest_expiry"] = max_pain(contracts, exp)
        report["max_pain"]["all"] = max_pain_all(contracts)
    return report


def save_report(report: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    d = datetime.now(TZ_ET).strftime("%Y%m%d")
    path = os.path.join(cfg["paths"]["report_dir"], f"NVDA_{d}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return path


def _fmt_money(v) -> str:
    return f"${v:,.2f}" if isinstance(v, (int, float)) else "N/A"


def _fmt_num(v) -> str:
    return f"{int(v):,}" if isinstance(v, (int, float)) else "N/A"


def console_print(report: Dict[str, Any]) -> None:
    q = report["data_quality"]
    s = report["spot"]
    ne = report["nearest_expiry"]
    c = report.get("composite") or {}
    st = report.get("state_machine") or {}
    gex = report.get("gex_engine") or {}
    dte = report.get("dte_engine") or {}
    inf = report.get("influence") or {}

    print("\n" + "=" * 64, flush=True)
    print(f"🟢 NVDA 独立期权日内分析 | {report['date']} | {report.get('fetch_time')}", flush=True)
    print("=" * 64, flush=True)
    print(f"Quality: {q['status']} ({q['contracts_valid']}/{q['contracts_total']}) | "
          f"spread={q['spread_check']} | greeks={q['greeks_source']}", flush=True)
    print(f"① 状态: {st.get('state', 'N/A')} | NVDA {_fmt_money(s.get('last'))} "
          f"{s.get('change_pct'):+.2f}%" if s.get("change_pct") is not None
          else f"① 状态: {st.get('state', 'N/A')} | NVDA {_fmt_money(s.get('last'))}", flush=True)
    print(f"   Regime: {gex.get('gamma_regime', 'N/A')} + {dte.get('dominance', 'N/A')}", flush=True)
    print(f"② 综合: Bull {c.get('bull_score')} | Bear {c.get('bear_score')} | "
          f"Vol {c.get('volatility_score')} | Conf {c.get('confidence')}", flush=True)
    if ne:
        print(f"③ 最近到期: {ne['date']} DTE {ne['dte']}", flush=True)
        for cp, label in (("call", "CALL"), ("put", "PUT")):
            print(f"{'④' if cp == 'call' else '⑤'} {label} Top5: " +
                  ", ".join(f"{r['strike']:.1f}(OI {_fmt_num(r['oi'])})" for r in report["top5"][cp]),
                  flush=True)
    print(f"⑥ Dealer: GEX {_fmt_num(gex.get('gex'))} ({gex.get('gex_method')}) | "
          f"Flip {_fmt_money(gex.get('gamma_flip'))} | Pin {report.get('dealer_delta', {}).get('pin_risk')}",
          flush=True)
    print(f"⑦ DTE: Short {dte.get('short_dte', {}).get('score')} | Long "
          f"{dte.get('long_dte', {}).get('score')} | {dte.get('dominance')} | "
          f"Conflict {dte.get('conflict')}", flush=True)
    ks = report.get("key_strike") or {}
    print(f"⑧ 关键位: Magnet {_fmt_money(ks.get('gamma_magnet'))} | S {ks.get('support')} | "
          f"R {ks.get('resistance')} | BO {_fmt_money(ks.get('breakout'))} | BD {_fmt_money(ks.get('breakdown'))}",
          flush=True)
    pm = report.get("path_model") or {}
    b = pm.get("base") or {}
    bu = pm.get("bull") or {}
    be = pm.get("bear") or {}
    print(f"⑨ 路径: Base {b.get('prob')}% {b.get('range')} | Bull {bu.get('prob')}% "
          f"@ {_fmt_money(bu.get('trigger'))} → {bu.get('targets')} | Bear {be.get('prob')}% "
          f"@ {_fmt_money(be.get('trigger'))} → {be.get('targets')}", flush=True)
    print(f"⑩ QQQ影响: {inf.get('influence_score')} (Shadow Mode, 未接入)", flush=True)
    print("=" * 64, flush=True)


def build_feishu_card(report: Dict[str, Any]) -> Dict[str, Any]:
    """飞书卡片 ①-⑩ 完整版。"""
    q = report["data_quality"]
    s = report["spot"]
    ne = report["nearest_expiry"]
    c = report.get("composite") or {}
    st = report.get("state_machine") or {}
    gex = report.get("gex_engine") or {}
    dte = report.get("dte_engine") or {}
    dl = report.get("dealer_delta") or {}
    iv = report.get("iv_skew") or {}
    fl = report.get("flow") or {}
    ks = report.get("key_strike") or {}
    pm = report.get("path_model") or {}
    inf = report.get("influence") or {}

    state = st.get("state", "N/A")
    q_icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "🚫"}.get(q["status"], "❓")

    def _regime_label() -> str:
        parts = []
        if dte.get("dominance"):
            parts.append(f"SHORT-DTE {'DOMINANT' if dte['dominance'] == 'SHORT' else dte['dominance']}")
        if gex.get("gamma_regime"):
            parts.append(f"{gex['gamma_regime']} GAMMA")
        return " + ".join(parts) if parts else "N/A"

    lines = [
        f"**① 当前状态**",
        f"NVDA: {_fmt_money(s.get('last'))} | 日内 {s.get('change_pct'):+.2f}%" if s.get("change_pct") is not None else f"NVDA: {_fmt_money(s.get('last'))}",
        f"Regime: {_regime_label()}",
        f"状态: **{state}**（{_STATE_LEAN.get(state, '')}）",
        f"数据质量: {q_icon} {q['status']} ({q['contracts_valid']}/{q['contracts_total']} 合约) | 盘口降级 | BS Greeks",
    ]
    elements = [
        {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(x for x in lines if x)}},
        {"tag": "hr"},
    ]

    # ② 综合判断
    lean = _STATE_LEAN.get(state, "N/A")
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content":
        f"**② 综合判断**\nBull: {c.get('bull_score')} | Bear: {c.get('bear_score')} | "
        f"Volatility: {c.get('volatility_score')} | Confidence: {c.get('confidence')}\n"
        f"日内倾向: {lean}"}})
    elements.append({"tag": "hr"})

    # ③ 最近到期日
    if ne:
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content":
            f"**③ 最近到期日**\n{ne['date']} | DTE: {ne['dte']}"}})
        elements.append({"tag": "hr"})

        # ④⑤ Top5 OI
        for cp, label in (("call", "④ CALL Top 5 OI"), ("put", "⑤ PUT Top 5 OI")):
            rows = [f"**{label}**",
                    f"`{'#':<2} {'Strike':<8} {'OI':>10} {'Vol':>8} {'IV':>6} {'Δ':>6} {'距现价':>7}`"]
            for r in report["top5"][cp]:
                ivs = f"{r['iv']*100:.0f}%" if r.get("iv") else "-"
                dl_ = f"{r['delta']:+.2f}" if r.get("delta") is not None else "-"
                rows.append(f"`{r['rank']:<2} {r['strike']:<8.2f} {_fmt_num(r['oi']):>10} "
                            f"{_fmt_num(r['volume']):>8} {ivs:>6} {dl_:>6} {r['dist_pct']*100:>+6.1f}%`")
            elements.append({"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(rows)}})
            elements.append({"tag": "hr"})

    # ⑥ Dealer 结构
    up = dl.get("scenario_up") or {}
    down = dl.get("scenario_down") or {}
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content":
        f"**⑥ Dealer 结构（Model Estimated）**\n"
        f"GEX: {_fmt_num(gex.get('gex'))} ({gex.get('gex_method')}) | Gamma Flip: {_fmt_money(gex.get('gamma_flip'))}\n"
        f"Dealer Delta: {_fmt_num(dl.get('dealer_delta'))}\n"
        f"若 +1%: {up.get('action', '-')} ≈ {_fmt_money(up.get('amount'))} | 若 −1%: {down.get('action', '-')} ≈ {_fmt_money(down.get('amount'))}\n"
        f"Pin Risk: {dl.get('pin_risk')}/100"}})
    elements.append({"tag": "hr"})

    # ⑦ DTE 结构
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content":
        f"**⑦ DTE 结构**\nShort DTE: {dte.get('short_dte', {}).get('score')} | "
        f"Long DTE: {dte.get('long_dte', {}).get('score')} | Dominance: {dte.get('dominance')}\n"
        f"DTE Conflict: {dte.get('conflict')}（{dte.get('conflict_interpretation', '')}）"}})
    elements.append({"tag": "hr"})

    # ⑧ 关键价位
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content":
        f"**⑧ 关键价位**\nGamma Magnet: {_fmt_money(ks.get('gamma_magnet'))} | "
        f"支撑: {ks.get('support')} | 阻力: {ks.get('resistance')}\n"
        f"突破位: {_fmt_money(ks.get('breakout'))} | 失守位: {_fmt_money(ks.get('breakdown'))}"}})
    elements.append({"tag": "hr"})

    # ⑨ 日内路径
    b, bu, be = pm.get("base") or {}, pm.get("bull") or {}, pm.get("bear") or {}
    calib = "概率已按 Regime/Conflict/IVRank 校准" if pm.get("calibrated") else "概率为基准配置"
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content":
        f"**⑨ 日内路径**（{calib}）\n"
        f"Base ({b.get('prob')}%): {b.get('range')}\n"
        f"Bull ({bu.get('prob')}%): 触发 {_fmt_money(bu.get('trigger'))} → 目标 {bu.get('targets')}\n"
        f"Bear ({be.get('prob')}%): 触发 {_fmt_money(be.get('trigger'))} → 目标 {be.get('targets')}"}})
    elements.append({"tag": "hr"})

    # ⑩ QQQ 影响（Shadow Mode）
    shadow_note = "观察中（P1 Shadow Mode，不参与 QQQ 信号）" if report.get("shadow_mode") else "已接入"
    elements.append({"tag": "div", "text": {"tag": "lark_md", "content":
        f"**⑩ QQQ 影响（Shadow Mode）**\nNVDA Influence Score: {inf.get('influence_score'):+}" if isinstance(inf.get("influence_score"), (int, float)) else
        f"**⑩ QQQ 影响（Shadow Mode）**\nNVDA Influence Score: N/A\n"
        f"动态权重: {inf.get('dynamic_weight')} | 对 QQQ 综合模型: {shadow_note}"}})

    elements.append({"tag": "note", "elements": [{"tag": "plain_text",
        "content": f"NVDA Intraday Engine v0.2.0 (P1) · {report.get('data_source')} · "
                    f"Dealer 结论均为 Model Estimated · Shadow Mode {report.get('shadow_mode', True)}"}]})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": _STATE_COLOR.get(state, "blue"),
            "title": {"tag": "plain_text",
                      "content": f"🟢 NVDA 独立期权日内分析 | {report['date']}"},
        },
        "elements": elements,
    }
