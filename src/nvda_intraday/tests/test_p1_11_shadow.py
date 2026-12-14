# -*- coding: utf-8 -*-
"""P1.11 Shadow Mode 反馈库 + 归因 单元测试"""
import os
import tempfile

import pytest

from src.nvda_intraday.shadow import (
    attribution_report, build_prediction, load_predictions, save_prediction, update_actual,
)


@pytest.fixture
def cfg(tmp_path):
    return {"paths": {"history_dir": str(tmp_path)}}


def _pred(date_str, bull, bear, direction, close, spot=100.0,
          regime="POSITIVE", conflict="NONE", support=(95.0,), resistance=(105.0,),
          low=97.0, high=103.0, **extra):
    d = {
        "date": date_str, "spot": spot, "nearest_expiry": "2026-08-19", "dte": 1,
        "bull_score": bull, "bear_score": bear, "confidence": 60.0,
        "volatility_score": 50.0, "state": "", "short_dte_score": 70.0,
        "long_dte_score": 40.0, "dte_dominance": "SHORT", "dte_conflict": conflict,
        "gex": 1000000.0, "gamma_regime": regime, "gamma_flip": 99.0,
        "dealer_delta": -100000.0, "pin_risk": 55.0, "support": support,
        "resistance": resistance, "gamma_magnet": 100.0, "path_base": [97.0, 103.0],
        "path_bull_prob": 25.0, "path_bear_prob": 25.0,
        "predicted_direction": direction, "predicted_range": "[97, 103]",
        "actual_high": high, "actual_low": low, "actual_close": close,
        "prediction_result": "pending",
    }
    d.update(extra)
    return d


def test_save_and_load_roundtrip(cfg):
    p = _pred("2026-08-18", 72.0, 41.0, "bull", 0.0)
    path = save_prediction(p, cfg)
    assert os.path.exists(path)
    loaded = load_predictions(cfg)
    assert len(loaded) == 1
    assert loaded[0]["bull_score"] == 72.0


def test_update_actual_hit_miss(cfg):
    save_prediction(_pred("2026-08-18", 72.0, 41.0, "bull", 0.0), cfg)
    assert update_actual(105.0, 98.0, 103.0, cfg, "2026-08-18") is True
    pred = load_predictions(cfg)[0]
    assert pred["actual_close"] == 103.0
    assert pred["prediction_result"] == "hit"      # bull 且收盘 > spot 100

    save_prediction(_pred("2026-08-19", 30.0, 70.0, "bear", 0.0), cfg)
    update_actual(101.0, 96.0, 98.0, cfg, "2026-08-19")
    pred2 = load_predictions(cfg)[1]
    assert pred2["prediction_result"] == "hit"     # bear 且收盘 < spot

    save_prediction(_pred("2026-08-20", 30.0, 70.0, "bear", 0.0), cfg)
    update_actual(102.0, 99.0, 101.0, cfg, "2026-08-20")
    assert load_predictions(cfg)[2]["prediction_result"] == "miss"


def test_update_actual_missing_file(cfg):
    assert update_actual(100.0, 99.0, 100.5, cfg, "2026-08-01") is False


def test_attribution_insufficient(cfg):
    preds = [_pred(f"2026-08-{i:02d}", 60.0, 40.0, "bull", 100.0) for i in range(1, 5)]
    res = attribution_report(preds, min_days=20)
    assert res["status"] == "insufficient"
    assert res["days_with_result"] == 0  # 未回填 → 不计入 done


def test_attribution_ready_with_correlation():
    # bull_score 与实际收益正相关 → bull_ic 高；bear 反之
    preds = []
    for i in range(20):
        spot = 100.0 + i
        close = spot + (i - 10) * 0.5  # 收益随 i 上升
        preds.append(_pred(
            f"2026-08-{i+1:02d}", 50.0 + (i - 10) * 2.0, 50.0 - (i - 10) * 2.0,
            "bull" if i >= 10 else "bear", close, spot=spot,
            regime="NEGATIVE" if i % 2 else "POSITIVE",
            low=spot - 1.0, high=spot + 1.0,
            prediction_result="hit",
        ))
    res = attribution_report(preds, min_days=20)
    assert res["status"] == "ready"
    assert res["days"] == 20
    assert res["bull_ic"] is not None and res["bull_ic"] > 0.5
    assert res["bear_ic"] is not None and res["bear_ic"] < -0.5
    assert res["direction_hit_rate"] == pytest.approx(1.0, abs=0.01)
    assert "Bull Score 有效" in res["conclusion"]


def test_build_prediction_fields(cfg):
    report = {"spot": {"last": 100.0}, "nearest_expiry": {"date": "2026-08-19", "dte": 1}}
    composite = {"bull_score": 72.0, "bear_score": 41.0, "confidence": 60.0,
                 "volatility_score": 50.0}
    dte = {"short_dte": {"score": 82.0}, "long_dte": {"score": 41.0},
           "dominance": "SHORT", "conflict": "LOW"}
    gex = {"gex": 59718824.0, "gamma_regime": "POSITIVE", "gamma_flip": 99.5}
    dealer = {"dealer_delta": -8339898.0, "pin_risk": 55.0}
    ks = {"support": [95.0], "resistance": [105.0], "gamma_magnet": 100.0}
    paths = {"base": {"range": [97.0, 103.0]}, "bull": {"prob": 25.0}, "bear": {"prob": 25.0}}
    p = build_prediction(report, composite, dte, gex, dealer, ks, paths)
    assert p["predicted_direction"] == "bull"
    assert p["short_dte_score"] == 82.0
    assert p["gamma_flip"] == 99.5
    assert p["prediction_result"] == "pending"
    assert p["actual_close"] == 0
