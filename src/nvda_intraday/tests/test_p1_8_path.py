# -*- coding: utf-8 -*-
"""P1.8 Intraday Path Model 单元测试"""
import pytest

from src.nvda_intraday.path_model import calibrate_probs, path_model

KEYS = {"gamma_magnet": 100.0, "support": [95.0, 97.5], "resistance": [105.0, 110.0],
        "breakout": 105.0, "breakdown": 95.0}


def test_default_probs():
    p = calibrate_probs(50.0, 25.0, 25.0)
    assert (p["base"], p["bull"], p["bear"]) == (50.0, 25.0, 25.0)
    assert p["notes"] == []


def test_gamma_positive():
    p = calibrate_probs(50.0, 25.0, 25.0, gamma_regime="POSITIVE")
    assert (p["base"], p["bull"], p["bear"]) == (70.0, 15.0, 15.0)
    assert len(p["notes"]) == 1


def test_conflict_high_plus_gamma_negative():
    p = calibrate_probs(50.0, 25.0, 25.0, dte_conflict="HIGH", gamma_regime="NEGATIVE")
    # base: 50+10-10=50, bull: 25-5+10=30, bear: 30 → 归一化 45.5/27.3/27.3
    assert p["base"] == pytest.approx(45.5, abs=0.1)
    assert p["bull"] == pytest.approx(27.3, abs=0.1)
    assert p["bear"] == pytest.approx(27.3, abs=0.1)
    assert len(p["notes"]) == 2


def test_iv_rank_high():
    p = calibrate_probs(50.0, 25.0, 25.0, iv_rank=85.0)
    assert (p["base"], p["bull"], p["bear"]) == (40.0, 30.0, 30.0)


def test_min_prob_clamp():
    p = calibrate_probs(50.0, 5.0, 25.0, dte_conflict="HIGH")  # bull: 5-5=0 → clamp 5
    assert p["bull"] == pytest.approx(5.9, abs=0.1)  # 60/5/20 → 70.6/5.9/23.5
    assert p["base"] == pytest.approx(70.6, abs=0.1)


def test_path_model_targets():
    res = path_model(spot=100.0, key_strikes=KEYS, expected_move=3.0)
    assert res["bull"]["trigger"] == 105.0
    assert res["bull"]["targets"] == [106.5, 108.0]
    assert res["bear"]["trigger"] == 95.0
    assert res["bear"]["targets"] == [93.5, 92.0]
    assert res["base"]["range"] == [95.0, 110.0]  # support 低点 ~ resistance 高点
    assert res["calibrated"] is False


def test_path_model_no_key_strikes():
    res = path_model(spot=100.0, key_strikes={}, expected_move=2.0)
    assert res["base"]["range"] == [98.0, 102.0]  # 回退 spot±EM
    assert res["bull"]["trigger"] is None
    assert res["bear"]["trigger"] is None


def test_path_model_calibrated():
    res = path_model(spot=100.0, key_strikes=KEYS, expected_move=3.0,
                     dte_conflict="HIGH", gamma_regime="NEGATIVE")
    assert res["calibrated"] is True
    assert res["base"]["prob"] == pytest.approx(45.5, abs=0.1)
