# -*- coding: utf-8 -*-
"""P1.7 Price Confirmation Layer 单元测试"""
import pytest

from src.nvda_intraday.price_action import price_action_engine

IND = {"vwap": 104.0, "ema20": 102.0, "ema50": 100.0, "atr14": 3.0, "rel_volume": 2.0}
KEYS = {"gamma_magnet": 105.0, "breakout": 105.0, "breakdown": 95.0,
        "support": [95.0], "resistance": [105.0]}


def test_bull_confirmed():
    res = price_action_engine(106.0, IND, KEYS, five_min_close=105.5)
    assert res["status"] == "BULL_CONFIRMED"
    assert "站稳" in res["message"]
    assert res["vwap_relation"] == "above"
    assert res["conditions"]["bull"]["breakout_5min"] is True


def test_bear_confirmed():
    res = price_action_engine(94.0, IND, KEYS, five_min_close=94.5)
    assert res["status"] == "BEAR_CONFIRMED"
    assert "失守" in res["message"]


def test_neutral_when_volume_weak():
    ind = dict(IND, rel_volume=1.0)
    res = price_action_engine(106.0, ind, KEYS, five_min_close=105.5)
    assert res["status"] == "NEUTRAL"
    assert "未确认" in res["message"]


def test_pending_when_5min_fails():
    res = price_action_engine(106.0, IND, KEYS, five_min_close=104.5)
    assert res["status"] == "PENDING_BULL"
    assert "未站稳" in res["message"]


def test_missing_5min_skips_condition():
    res = price_action_engine(106.0, IND, KEYS, five_min_close=None)
    assert res["five_min_close_available"] is False
    assert res["conditions"]["bull"]["breakout_5min"] is None
    # 5min 收盘数据缺失 → 不得确认突破（风险优先），状态为 NEUTRAL
    assert res["status"] == "NEUTRAL"


def test_missing_vwap_no_crash():
    ind = {k: v for k, v in IND.items() if k != "vwap"}
    res = price_action_engine(106.0, ind, KEYS)
    assert res["vwap_relation"] is None
    assert res["status"] in ("NEUTRAL", "BULL_CONFIRMED")
