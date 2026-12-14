# -*- coding: utf-8 -*-
"""NVDA Intraday Engine CLI 入口（P1 完整流水线）

流水线：抓取 → 质量门 → DTE → GEX → Dealer → IV/Skew → Flow → Key Strike
       → Price Action → Path → Composite → State Machine → Influence(Shadow)
       → 报告落盘 → 反馈库落盘 → 飞书卡片 ①-⑩

用法：
  python -m src.nvda_intraday.run                   # 在线抓取 + 全流程 + 推送
  python -m src.nvda_intraday.run --offline         # 用最近缓存
  python -m src.nvda_intraday.run --offline --date 20260818
  python -m src.nvda_intraday.run --no-push         # 不推飞书
  python -m src.nvda_intraday.run --no-shadow       # 不写反馈库
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Dict, Optional

from .composite import composite_score
from .config import load_config
from .data_fetcher import NvdaDataFetcher
from .dealer_delta import dealer_delta_engine
from .dte_engine import dte_engine
from .feishu import send_card
from .flow_prob import flow_engine
from .gex_engine import gex_engine
from .history import load_history
from .influence import influence_score
from .iv_skew import iv_skew_engine
from .key_strike import key_strike_engine
from .path_model import path_model
from .price_action import price_action_engine
from .quality import check_quality
from .report import build_feishu_card, build_report, console_print, save_report
from .shadow import build_prediction, save_prediction
from .state_machine import state_machine


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def run_pipeline(snapshot: Dict[str, Any], cfg: Dict[str, Any],
                 push: bool = True, write_shadow: bool = True) -> int:
    """完整 P1 流水线。返回退出码。"""
    # ── 质量门 ──
    quality = check_quality(snapshot, cfg)
    if quality["status"] == "FAIL":
        print("🚫 NVDA DATA QUALITY = FAIL，不输出任何信号（状态机 → NO_TRADE）", flush=True)
        print("   ", "; ".join(quality["issues"]), flush=True)
        return 2

    contracts = quality["valid_contracts"]
    spot_info = snapshot.get("spot", {})
    spot = float(spot_info.get("last", 0.0) or 0.0)
    prev_close = float(spot_info.get("prev_close", 0.0) or 0.0)
    indicators = snapshot.get("indicators", {})
    hist = load_history()
    prev_contracts = hist[-1]["snapshot"].get("contracts", []) if hist else None

    print("🔧 P1 引擎计算中...", flush=True)
    # ── 各引擎 ──
    dte = dte_engine(contracts, spot, cfg, prev_contracts)
    gex = gex_engine(contracts, spot, cfg)
    dealer = dealer_delta_engine(contracts, spot, cfg)
    iv = iv_skew_engine(contracts, spot, cfg, history=hist)
    flow = flow_engine(contracts, spot, prev_close, cfg, history=hist)

    expected_move = indicators.get("atr14") or spot * 0.01
    keys = key_strike_engine(contracts, spot, expected_move, prev_contracts, cfg)
    pa = price_action_engine(spot, indicators, keys, cfg=cfg)
    paths = path_model(spot, keys, expected_move, dte.get("conflict", "NONE"),
                       (iv.get("iv_rank") or {}).get("rank"), gex.get("gamma_regime"), cfg)

    mp = {"nearest_expiry": {"strike": None}, "all": {"strike": None}}
    if contracts:
        from .dte import nearest_expiry as _ne
        from .max_pain import max_pain, max_pain_all
        exp = _ne(contracts)
        if exp:
            mp["nearest_expiry"] = max_pain(contracts, exp["date"])
            mp["all"] = max_pain_all(contracts)

    composite = composite_score({
        "dte": dte, "gex": gex, "dealer": dealer, "flow": flow, "iv": iv,
        "key_strike": keys, "price_action": pa, "max_pain": mp, "spot": spot,
    }, cfg)

    state = state_machine({
        "bull": composite["bull_score"], "bear": composite["bear_score"],
        "gamma_regime": gex.get("gamma_regime"), "price_status": pa.get("status"),
        "pin_risk": dealer.get("pin_risk"), "dte": (nearest_expiry_dte(contracts)),
        "event_mode": False, "quality_status": quality["status"],
        "liquidity_ok": quality["contracts_valid"] >= 20,
    }, cfg)

    influence = influence_score(composite["bull_score"], composite["bear_score"],
                                composite["confidence"],
                                (dte.get("short_dte") or {}).get("score"), cfg)

    engines = {"dte": dte, "gex": gex, "dealer": dealer, "iv": iv, "flow": flow,
               "keys": keys, "pa": pa, "paths": paths, "composite": composite,
               "state": state, "influence": influence, "max_pain": mp}

    # ── 报告 ──
    report = build_report(snapshot, quality, cfg, engines)
    if cfg["output"].get("save_to_file", True):
        rp = save_report(report, cfg)
        print(f"💾 报告已存: {rp}", flush=True)
    console_print(report)

    # ── Shadow Mode 反馈库 ──
    if write_shadow:
        pred = build_prediction(report, composite, dte, gex, dealer, keys, paths)
        pred["state"] = state.get("state", "")
        sp = save_prediction(pred, cfg)
        print(f"💾 Shadow 预测已存: {sp}", flush=True)

    # ── 飞书推送 ──
    if push and cfg["output"].get("feishu_card_enabled", True):
        card = build_feishu_card(report)
        open_id = cfg["output"].get("open_id", "")
        if open_id:
            send_card(open_id, card)
        else:
            print("⚠️ 未配置 open_id，跳过飞书推送", flush=True)
    return 0


def nearest_expiry_dte(contracts) -> Optional[int]:
    active = [c for c in contracts if c.get("dte", -1) >= 0]
    return min(c["dte"] for c in active) if active else None


def main(argv: Optional[list] = None) -> int:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="NVDA Intraday Options Intelligence Engine (P1)")
    parser.add_argument("--offline", action="store_true", help="使用最近缓存而非在线抓取")
    parser.add_argument("--date", type=str, default=None, help="离线指定缓存日期 YYYYMMDD")
    parser.add_argument("--legacy", type=str, default=None,
                        help="离线用旧版 option_chain_analytics 缓存文件路径")
    parser.add_argument("--no-push", action="store_true", help="不推送飞书")
    parser.add_argument("--no-shadow", action="store_true", help="不写 Shadow 反馈库")
    args = parser.parse_args(argv)

    cfg = load_config()
    if not cfg.get("enabled", True):
        print("⏹ nvda_intraday_engine 已禁用 (enabled=false)", flush=True)
        return 0

    fetcher = NvdaDataFetcher(cfg)

    if args.offline or args.legacy:
        if args.legacy:
            snapshot = NvdaDataFetcher.from_legacy_cache(args.legacy, cfg)
            print(f"📂 离线(legacy): {args.legacy}", flush=True)
        else:
            snapshot = fetcher.load_cache(args.date)
            if snapshot is None:
                print("❌ 未找到缓存快照", flush=True)
                return 1
            print(f"📂 离线(缓存): {snapshot.get('fetch_time')}", flush=True)
    else:
        if not fetcher.connect():
            return 1
        try:
            print("🔄 在线抓取 NVDA 快照...", flush=True)
            snapshot = fetcher.fetch_snapshot()
            path = fetcher.save_snapshot(snapshot)
            print(f"💾 快照已存: {path}", flush=True)
        finally:
            fetcher.close()

    return run_pipeline(snapshot, cfg, push=not args.no_push, write_shadow=not args.no_shadow)


if __name__ == "__main__":
    sys.exit(main())
