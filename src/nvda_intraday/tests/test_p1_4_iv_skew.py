# -*- coding: utf-8 -*-
"""P1.4 IV / Skew / Term Structure 单元测试"""
import pytest

from src.nvda_intraday.iv_skew import (
    atm_iv_for, find_iv_at_delta, iv_rank, iv_skew_engine, term_structure,
)


def make_contract(strike, cp, dte, oi, iv=0.5, delta=None, expiry="2026-08-19"):
    return {
        "symbol": f"NVDA{dte}{cp}{int(strike*1000)}.US", "strike": float(strike), "cp": cp,
        "expiry": expiry, "dte": dte, "last": 1.0, "volume": 100,
        "open_interest": oi, "iv": iv, "delta": delta, "gamma": None,
        "theta": 0.0, "vega": 0.0, "greeks_source": "test",
    }


def test_atm_iv_mean_of_call_put():
    chain = [
        make_contract(100, "call", 1, 100, iv=0.45, delta=0.5),
        make_contract(100, "put", 1, 100, iv=0.47, delta=-0.5),
        make_contract(95, "call", 1, 100, iv=0.40, delta=0.6),
        make_contract(105, "call", 1, 100, iv=0.55, delta=0.4),
    ]
    assert atm_iv_for(chain, spot=100.0) == pytest.approx(0.46, abs=1e-9)  # (0.45+0.47)/2


def test_atm_iv_uses_nearest_strike():
    chain = [
        make_contract(101, "call", 1, 100, iv=0.50, delta=0.5),
        make_contract(101, "put", 1, 100, iv=0.52, delta=-0.5),
    ]
    assert atm_iv_for(chain, spot=100.0) == pytest.approx(0.51, abs=1e-9)


def test_atm_iv_empty():
    assert atm_iv_for([], spot=100.0) is None
    assert atm_iv_for([make_contract(100, "call", 1, 100, iv=None)], spot=100.0) is None


def test_find_iv_at_delta_picks_nearest():
    chain = [
        make_contract(110, "put", 30, 100, iv=0.52, delta=-0.30),
        make_contract(105, "put", 30, 100, iv=0.50, delta=-0.26),
        make_contract(100, "put", 30, 100, iv=0.45, delta=-0.50),
    ]
    res = find_iv_at_delta(chain, -0.25, "put", spot=100.0, rate=0.05)
    assert res["strike"] == 105.0
    assert res["iv"] == pytest.approx(0.50, abs=1e-9)


def test_find_iv_at_delta_call_side():
    chain = [
        make_contract(95, "call", 30, 100, iv=0.48, delta=0.26),
        make_contract(90, "call", 30, 100, iv=0.46, delta=0.23),
    ]
    res = find_iv_at_delta(chain, 0.25, "call", spot=100.0, rate=0.05)
    assert res["strike"] == 95.0
    assert res["iv"] == pytest.approx(0.48, abs=1e-9)


def test_find_iv_at_delta_expiry_filter():
    chain = [
        make_contract(105, "put", 30, 100, iv=0.50, delta=-0.26, expiry="2026-09-18"),
    ]
    assert find_iv_at_delta(chain, -0.25, "put", spot=100.0, rate=0.05,
                            expiry="2026-08-19") is None
    assert find_iv_at_delta(chain, -0.25, "put", spot=100.0, rate=0.05,
                            expiry="2026-09-18") is not None


def test_term_structure_buckets():
    chain = [
        make_contract(100, "call", 0, 100, iv=0.55, delta=0.5, expiry="2026-08-18"),
        make_contract(100, "call", 1, 100, iv=0.50, delta=0.5),
        make_contract(100, "call", 2, 100, iv=0.45, delta=0.5),
        make_contract(100, "call", 5, 100, iv=0.40, delta=0.5),
        make_contract(100, "call", 15, 100, iv=0.35, delta=0.5),
    ]
    ts = term_structure(chain, spot=100.0, buckets=[0, 1, 3, 7, 30])
    ivs = {x["bucket"]: x["atm_iv"] for x in ts}
    assert ivs["0DTE"] == pytest.approx(0.55, abs=1e-9)
    assert ivs["1DTE"] == pytest.approx(0.50, abs=1e-9)
    assert ivs["2-3DTE"] == pytest.approx(0.45, abs=1e-9)
    assert ivs["4-7DTE"] == pytest.approx(0.40, abs=1e-9)
    assert ivs["8-30DTE"] == pytest.approx(0.35, abs=1e-9)


def test_iv_rank_sufficient_history():
    hist = [{"atm_iv": 0.30 + i * 0.005} for i in range(41)]  # 0.30 ~ 0.50
    res = iv_rank(0.45, hist, min_days=30)
    assert res["rank"] == pytest.approx(75.0, abs=0.1)  # (0.45-0.30)/(0.50-0.30)*100
    assert res["days"] == 41
    assert res["note"] == ""


def test_iv_rank_insufficient_history():
    hist = [{"atm_iv": 0.30 + i * 0.005} for i in range(10)]
    res = iv_rank(0.45, hist, min_days=30)
    assert res["rank"] is None
    assert "历史数据不足" in res["note"]


def test_iv_rank_flat_history():
    hist = [{"atm_iv": 0.40} for _ in range(35)]
    res = iv_rank(0.40, hist, min_days=30)
    assert res["rank"] == 50.0


def test_iv_skew_engine_full():
    chain = [
        # ATM
        make_contract(100, "call", 15, 100, iv=0.45, delta=0.5),
        make_contract(100, "put", 15, 100, iv=0.47, delta=-0.5),
        # 25Δ
        make_contract(105, "put", 15, 100, iv=0.50, delta=-0.26),
        make_contract(95, "call", 15, 100, iv=0.48, delta=0.26),
    ]
    hist = [{"atm_iv": 0.30 + i * 0.005} for i in range(41)]
    res = iv_skew_engine(chain, spot=100.0, cfg={"risk_free_rate": 0.05, "p1": {}},
                         history=hist)
    assert res["atm_iv"] == pytest.approx(0.46, abs=1e-9)
    assert res["iv_25d_put"]["iv"] == pytest.approx(0.50, abs=1e-9)
    assert res["iv_25d_call"]["iv"] == pytest.approx(0.48, abs=1e-9)
    assert res["put_skew"] == pytest.approx(0.02, abs=1e-9)
    assert res["iv_rank"]["rank"] == pytest.approx(80.0, abs=0.1)  # (0.46-0.30)/0.20*100
    assert len(res["term_structure"]) == 5
    assert res["skew_label"] == "中性"
    assert "Model" not in res["note"]
