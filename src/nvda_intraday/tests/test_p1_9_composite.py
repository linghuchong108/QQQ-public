# -*- coding: utf-8 -*-
"""P1.9 Composite Score 单元测试"""
import pytest

from src.nvda_intraday.composite import composite_score

CFG = {"risk_free_rate": 0.05, "p1": {"composite_weights": {
    "dte_engine": 0.20, "gex_engine": 0.20, "dealer_hedge": 0.15, "flow": 0.15,
    "iv_skew": 0.10, "key_strike": 0.10, "price_action": 0.10, "max_pain": 0.05}}}


def neutral_inputs(**over):
    base = {
        "dte": {"short_dte": {"score": 50.0, "direction": "neutral"}, "conflict": "NONE"},
        "gex": {"gamma_regime": "NEUTRAL"},
        "dealer": {"scenario_up": {"action": "NEUTRAL", "amount": 0.0},
                   "scenario_down": {"action": "NEUTRAL", "amount": 0.0}},
        "flow": {"call": {"score": 0.0}, "put": {"score": 0.0}},
        "iv": {"put_skew": None, "iv_rank": {"rank": 50.0}},
        "key_strike": {"resistance": [], "support": []},
        "price_action": {"status": "NEUTRAL"},
        "max_pain": {"nearest_expiry": {"strike": None}},
        "spot": 100.0,
    }
    base.update(over)
    return base


def test_neutral_all_50():
    res = composite_score(neutral_inputs(), cfg=CFG)
    assert res["bull_score"] == 50.0
    assert res["bear_score"] == 50.0
    assert res["confidence"] == 100.0
    assert res["adjustments"] == []


def test_bull_dominant():
    inputs = neutral_inputs(
        dte={"short_dte": {"score": 80.0, "direction": "bullish"}, "conflict": "NONE"},
        dealer={"scenario_up": {"action": "BUY", "amount": 30_000_000.0},
                "scenario_down": {"action": "SELL", "amount": 20_000_000.0}},
        flow={"call": {"score": 90.0}, "put": {"score": 10.0}},
        iv={"put_skew": -0.02, "iv_rank": {"rank": 50.0}},
        key_strike={"resistance": [105.0], "support": [95.0]},
        price_action={"status": "BULL_CONFIRMED"},
        max_pain={"nearest_expiry": {"strike": 95.0}},
        spot=106.0,
    )
    res = composite_score(inputs, cfg=CFG)
    # 权重归一化后（×0.9524 系数）：bull≈68.6 / bear≈31.4
    assert res["bull_score"] == pytest.approx(68.6, abs=0.3)
    assert res["bear_score"] == pytest.approx(31.4, abs=0.3)
    assert res["bull_score"] > res["bear_score"]
    # 权重归一化后和 = 1.0
    assert sum(f["weight"] for f in res["factors"].values()) == pytest.approx(1.0, abs=1e-9)


def test_gamma_positive_confidence_x09():
    inputs = neutral_inputs(gex={"gamma_regime": "POSITIVE"})
    res = composite_score(inputs, cfg=CFG)
    # bull=50.95 / bear=49.05 → 基础 98.10，×0.9 = 88.3
    assert res["confidence"] == pytest.approx(88.3, abs=0.2)
    assert res["bull_score"] == pytest.approx(51.0, abs=0.1)
    assert any("Gamma POSITIVE" in a for a in res["adjustments"])


def test_conflict_high_confidence_x08():
    inputs = neutral_inputs(dte={"short_dte": {"score": 50.0, "direction": "bullish"},
                                 "conflict": "HIGH"})
    res = composite_score(inputs, cfg=CFG)
    # bull=54.76 / bear=45.24 → 基础 90.48，×0.8 = 72.4
    assert res["confidence"] == pytest.approx(72.4, abs=0.2)
    assert any("DTE Conflict HIGH" in a for a in res["adjustments"])


def test_iv_rank_high_confidence_x09():
    inputs = neutral_inputs(iv={"put_skew": None, "iv_rank": {"rank": 85.0}})
    res = composite_score(inputs, cfg=CFG)
    assert res["confidence"] == pytest.approx(90.0, abs=0.1)
    assert any("IV Rank 85>80" in a for a in res["adjustments"])


def test_combined_adjustments_multiply():
    inputs = neutral_inputs(
        gex={"gamma_regime": "POSITIVE"},
        dte={"short_dte": {"score": 50.0, "direction": "bullish"}, "conflict": "HIGH"},
        iv={"put_skew": None, "iv_rank": {"rank": 85.0}},
    )
    res = composite_score(inputs, cfg=CFG)
    # bull=55.71/bear=44.29 → 基础 88.57 × 0.8 × 0.9 × 0.9 = 57.4
    assert res["confidence"] == pytest.approx(57.4, abs=0.2)
    assert len(res["adjustments"]) == 3


def test_volatility_from_negative_gamma():
    inputs = neutral_inputs(gex={"gamma_regime": "NEGATIVE"})
    res = composite_score(inputs, cfg=CFG)
    # vol = 0.1905×80 + 0.1905×50 + 0.1429×50 + 0.1429×0 + 0.0952×50×3 + 0.0476×50 = 48.6
    assert res["volatility_score"] == pytest.approx(48.6, abs=0.1)
