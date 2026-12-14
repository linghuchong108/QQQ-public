# -*- coding: utf-8 -*-
"""P1.11 Influence Score 单元测试"""
import pytest

from src.nvda_intraday.influence import influence_score

CFG = {
    "qqq_influence": {"base_weight": 0.08, "market_impact_high_threshold": 80,
                      "market_impact_multiplier_high": 2.0,
                      "market_impact_multiplier_normal": 1.0},
    "p1": {"shadow_mode": True},
}


def test_influence_score_formula():
    # (72-41) × 50/100 = 15.5
    res = influence_score(72.0, 41.0, 50.0, short_dte_score=60.0, cfg=CFG)
    assert res["influence_score"] == pytest.approx(15.5, abs=0.1)
    assert res["direction"] == "bullish"
    assert res["confidence_factor"] == pytest.approx(0.5, abs=1e-6)
    assert res["market_impact_factor"] == 1.0
    assert res["dynamic_weight"] == pytest.approx(0.08 * 0.5 * 1.0, abs=1e-6)


def test_high_impact_when_short_dte_extreme():
    res = influence_score(72.0, 41.0, 68.0, short_dte_score=85.0, cfg=CFG)
    assert res["market_impact_factor"] == 2.0
    assert "85" in res["market_impact_reason"]
    # 0.08 × 0.68 × 2.0
    assert res["dynamic_weight"] == pytest.approx(0.1088, abs=1e-6)


def test_shadow_mode_never_integrated():
    res = influence_score(50.0, 50.0, 100.0, short_dte_score=50.0, cfg=CFG)
    assert res["shadow_mode"] is True
    assert res["qqq_integrated"] is False
    assert res["influence_score"] == 0.0
    assert res["direction"] == "neutral"


def test_confidence_zero():
    res = influence_score(80.0, 20.0, 0.0, short_dte_score=90.0, cfg=CFG)
    assert res["influence_score"] == 0.0
    assert res["dynamic_weight"] == 0.0


def test_bearish_direction():
    res = influence_score(30.0, 70.0, 60.0, short_dte_score=50.0, cfg=CFG)
    assert res["influence_score"] == pytest.approx(-24.0, abs=0.1)
    assert res["direction"] == "bearish"
