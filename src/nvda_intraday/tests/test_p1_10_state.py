# -*- coding: utf-8 -*-
"""P1.10 State Machine 单元测试"""
from src.nvda_intraday.state_machine import state_machine


def base(**over):
    d = {
        "bull": 50.0, "bear": 50.0, "gamma_regime": "NEUTRAL",
        "price_status": "NEUTRAL", "pin_risk": 30.0, "dte": 5,
        "event_mode": False, "quality_status": "PASS", "liquidity_ok": True,
    }
    d.update(over)
    return d


def test_no_trade_on_quality_fail():
    assert state_machine(base(quality_status="FAIL"))["state"] == "NO_TRADE"
    assert state_machine(base(liquidity_ok=False))["state"] == "NO_TRADE"


def test_event_mode():
    res = state_machine(base(event_mode=True))
    assert res["state"] == "EVENT"
    assert "财报" in res["reasons"][0]


def test_pinned():
    res = state_machine(base(gamma_regime="POSITIVE", pin_risk=80.0, dte=0))
    assert res["state"] == "PINNED"
    # 非临近到期 → 不 PINNED
    assert state_machine(base(gamma_regime="POSITIVE", pin_risk=80.0, dte=10))["state"] != "PINNED"


def test_strong_bull():
    res = state_machine(base(bull=80.0, bear=20.0, gamma_regime="NEGATIVE",
                             price_status="BULL_CONFIRMED"))
    assert res["state"] == "STRONG_BULL"
    # 缺趋势确认 → 降级 BULL
    assert state_machine(base(bull=80.0, bear=20.0, gamma_regime="NEGATIVE",
                              price_status="NEUTRAL"))["state"] == "BULL"


def test_strong_bear():
    res = state_machine(base(bull=20.0, bear=80.0, gamma_regime="NEGATIVE",
                             price_status="BEAR_CONFIRMED"))
    assert res["state"] == "STRONG_BEAR"


def test_bull():
    assert state_machine(base(bull=70.0, bear=40.0))["state"] == "BULL"


def test_bear():
    assert state_machine(base(bull=40.0, bear=70.0))["state"] == "BEAR"


def test_bullish_range():
    res = state_machine(base(bull=60.0, bear=50.0, gamma_regime="POSITIVE"))
    assert res["state"] == "BULLISH_RANGE"


def test_bearish_range():
    res = state_machine(base(bull=50.0, bear=60.0, gamma_regime="POSITIVE"))
    assert res["state"] == "BEARISH_RANGE"


def test_neutral():
    assert state_machine(base(bull=55.0, bear=50.0))["state"] == "NEUTRAL"


def test_fallback():
    # bull 60 bear 45：差 15 不 <15，方向 65 不满足 → 兜底 BULLISH_RANGE
    assert state_machine(base(bull=60.0, bear=45.0))["state"] == "BULLISH_RANGE"
    assert state_machine(base(bull=45.0, bear=60.0))["state"] == "BEARISH_RANGE"


def test_pinned_priority_over_bull():
    # PINNED 优先于 BULL：Bull 70 但正 Gamma + 高 Pin + 0DTE
    res = state_machine(base(bull=70.0, bear=40.0, gamma_regime="POSITIVE",
                             pin_risk=75.0, dte=0))
    assert res["state"] == "PINNED"
