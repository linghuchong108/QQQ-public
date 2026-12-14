# -*- coding: utf-8 -*-
"""P1.7 Price Confirmation Layer（规范 v1.1）

确认规则：
- Bull Breakout 确认: Spot > VWAP 且 Spot > Gamma Magnet 且 RelVol > 1.5 且 5min 收盘站上 Breakout
- Bear Breakdown 确认: Spot < VWAP 且 Spot < Gamma Magnet 且 RelVol > 1.5 且 5min 收盘跌破 Breakdown
- 无确认: 关键位附近但缺量/价配合 → 不视为有效突破

5min 收盘：盘中更新时提供；盘前缺失 → 该条件标记 N/A 并跳过（不阻塞其余条件判断）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

VOL_CONFIRM = 1.5  # RelVol 阈值


def price_action_engine(spot: float, indicators: Dict[str, Any],
                        key_strikes: Dict[str, Any],
                        five_min_close: Optional[float] = None,
                        cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """P1.7 主入口。"""
    cfg = cfg or {}
    vwap = indicators.get("vwap")
    rel_vol = indicators.get("rel_volume")
    magnet = key_strikes.get("gamma_magnet")
    breakout = key_strikes.get("breakout")
    breakdown = key_strikes.get("breakdown")

    vwap_rel = None
    if vwap:
        vwap_rel = "above" if spot > vwap else ("below" if spot < vwap else "at")

    bull_conds = {
        "spot_above_vwap": bool(vwap and spot > vwap),
        "spot_above_magnet": bool(magnet and spot > magnet),
        "rel_volume_strong": bool(rel_vol is not None and rel_vol > VOL_CONFIRM),
        "breakout_5min": None,
    }
    bear_conds = {
        "spot_below_vwap": bool(vwap and spot < vwap),
        "spot_below_magnet": bool(magnet and spot < magnet),
        "rel_volume_strong": bool(rel_vol is not None and rel_vol > VOL_CONFIRM),
        "breakdown_5min": None,
    }
    if breakout is not None:
        if five_min_close is not None:
            bull_conds["breakout_5min"] = five_min_close >= breakout
        else:
            bull_conds["breakout_5min"] = None  # 数据不可用
    if breakdown is not None:
        if five_min_close is not None:
            bear_conds["breakdown_5min"] = five_min_close <= breakdown
        else:
            bear_conds["breakdown_5min"] = None

    bull_ok = all(v for k, v in bull_conds.items() if v is not None and k != "breakout_5min") and \
        (bull_conds["breakout_5min"] is True if breakout is not None else True)
    bear_ok = all(v for k, v in bear_conds.items() if v is not None and k != "breakdown_5min") and \
        (bear_conds["breakdown_5min"] is True if breakdown is not None else True)

    if bull_ok:
        status, msg = "BULL_CONFIRMED", f"放量突破确认：站稳 ${breakout:.2f}（VWAP 上方 + RelVol {rel_vol:.1f}）"
    elif bear_ok:
        status, msg = "BEAR_CONFIRMED", f"放量跌破确认：失守 ${breakdown:.2f}（VWAP 下方 + RelVol {rel_vol:.1f}）"
    elif bull_conds["spot_above_vwap"] and bull_conds.get("breakout_5min") is False:
        status, msg = "PENDING_BULL", "突破但 5min 未站稳，等待确认"
    elif bear_conds["spot_below_vwap"] and bear_conds.get("breakdown_5min") is False:
        status, msg = "PENDING_BEAR", "跌破但 5min 未收破，等待确认"
    else:
        bt = f"${breakout:.2f}" if breakout is not None else "N/A"
        bd = f"${breakdown:.2f}" if breakdown is not None else "N/A"
        status, msg = "NEUTRAL", f"未确认（等待突破 {bt} 或跌破 {bd}）"

    return {
        "spot": spot,
        "vwap": vwap,
        "vwap_relation": vwap_rel,
        "ema20": indicators.get("ema20"),
        "ema50": indicators.get("ema50"),
        "atr14": indicators.get("atr14"),
        "rel_volume": rel_vol,
        "status": status,
        "message": msg,
        "conditions": {"bull": bull_conds, "bear": bear_conds},
        "five_min_close_available": five_min_close is not None,
    }
