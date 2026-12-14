# -*- coding: utf-8 -*-
"""P1.1 DTE Engine 单元测试（合成数据，手算可验）

合成链设计（spot=100，全部 strike=100 便于手算）：
  short call: dte=0  OI=100 vol=100 gamma=0.010 delta=+0.5
  short put : dte=0  OI=50  vol=50  gamma=0.010 delta=-0.5
  long  call: dte=30 OI=40  vol=10  gamma=0.005 delta=+0.5
  long  put : dte=30 OI=20  vol=5   gamma=0.005 delta=-0.5

预期值：
  short OI share   = 150/210 = 0.7143
  short Vol share  = 150/165 = 0.9091
  short Gamma share= 15000/18000 = 0.8333
  short ATM share  = 150/210 = 0.7143 (全部在 spot±1%)
  short Delta share= 7500/10500 = 0.7143
  Short Score = 100*(0.35*0.8333+0.25*0.9091+0.2*0.7143+0.1*0.7143+0.1*0.7143) = 80.5
  Long Score  = 100*(0.2*0.2857+0.2*0.5+0.2*0.0909+0.2*0.6+0.2*0.3333) = 36.2
  Dominance: SHORT (gap 44.3 > 15)
"""
import pytest

from src.nvda_intraday.dte import classify_dte
from src.nvda_intraday.dte_engine import (
    dte_conflict, dte_engine, long_dte_score, short_dte_dominance,
)


def make_contract(strike, cp, dte, oi, volume, iv=0.5, delta=0.5, gamma=0.01):
    return {
        "symbol": f"NVDA26{dte}C{int(strike*1000)}.US" if cp == "call" else f"NVDA26{dte}P{int(strike*1000)}.US",
        "strike": float(strike), "cp": cp, "expiry": "2026-08-19", "dte": dte,
        "last": 1.0, "volume": volume, "open_interest": oi, "iv": iv,
        "delta": delta, "gamma": gamma, "theta": 0.0, "vega": 0.0,
        "greeks_source": "test",
    }


@pytest.fixture
def chain():
    return [
        make_contract(100, "call", 0, 100, 100, iv=0.5, delta=0.5, gamma=0.010),
        make_contract(100, "put", 0, 50, 50, iv=0.5, delta=-0.5, gamma=0.010),
        make_contract(100, "call", 30, 40, 10, iv=0.3, delta=0.5, gamma=0.005),
        make_contract(100, "put", 30, 20, 5, iv=0.3, delta=-0.5, gamma=0.005),
    ]


def test_classify_dte_labels():
    assert classify_dte(0, [0, 1, 3, 7, 30, 60]) == "0DTE"
    assert classify_dte(1, [0, 1, 3, 7, 30, 60]) == "1DTE"
    assert classify_dte(2, [0, 1, 3, 7, 30, 60]) == "2-3DTE"
    assert classify_dte(7, [0, 1, 3, 7, 30, 60]) == "4-7DTE"
    assert classify_dte(8, [0, 1, 3, 7, 30, 60]) == "8-30DTE"
    assert classify_dte(31, [0, 1, 3, 7, 30, 60]) == "31-60DTE"
    assert classify_dte(61, [0, 1, 3, 7, 30, 60]) == "61+DTE"
    assert classify_dte(-1, [0, 1, 3, 7, 30, 60]) == "EXPIRED"


def test_short_dte_dominance_score_and_factors(chain):
    res = short_dte_dominance(chain, spot=100.0)
    assert res["n_short"] == 2
    assert res["n_total"] == 4
    assert res["score"] == pytest.approx(80.5, abs=0.15)
    assert res["factors"]["gamma_share"] == pytest.approx(0.8333, abs=0.001)
    assert res["factors"]["volume_share"] == pytest.approx(0.9091, abs=0.001)
    assert res["factors"]["oi_share"] == pytest.approx(0.7143, abs=0.001)
    assert res["factors"]["atm_oi_share"] == pytest.approx(0.7143, abs=0.001)
    assert res["factors"]["delta_share"] == pytest.approx(0.7143, abs=0.001)


def test_short_direction_bullish(chain):
    res = short_dte_dominance(chain, spot=100.0)
    assert res["direction"] == "bullish"  # net delta = (0.5*100 - 0.5*50)*100 = +2500


def test_short_direction_bearish():
    bear = [
        make_contract(100, "call", 0, 10, 10, delta=0.5, gamma=0.01),
        make_contract(100, "put", 0, 200, 200, delta=-0.5, gamma=0.01),
        make_contract(100, "call", 30, 40, 10, delta=0.5, gamma=0.005),
        make_contract(100, "put", 30, 20, 5, delta=-0.5, gamma=0.005),
    ]
    res = short_dte_dominance(bear, spot=100.0)
    assert res["direction"] == "bearish"  # net = (0.5*10 - 0.5*200)*100 = -9500


def test_long_dte_score(chain):
    res = long_dte_score(chain, spot=100.0)
    assert res["n_long"] == 2
    assert res["score"] == pytest.approx(36.2, abs=0.3)
    assert res["direction"] == "bullish"  # net = (0.5*40 - 0.5*20)*100 = +1000
    assert res["data_note"] != ""  # 无 prev_contracts → 中性提示


def test_long_dte_oi_change_factor_with_prev(chain):
    prev = [
        make_contract(100, "call", 30, 40, 10),   # ΔOI=0
        make_contract(100, "put", 30, 20, 5),     # ΔOI=0
        make_contract(100, "call", 0, 100, 100),  # ΔOI=0
        make_contract(100, "put", 0, 50, 50),     # ΔOI=0
    ]
    res = long_dte_score(chain, spot=100.0, prev_contracts=prev)
    # 全链 ΔOI=0 → diff_all=0 → 因子保 0.5（除零保护）
    assert res["factors"]["oi_change_factor"] == 0.5

    prev2 = [
        make_contract(100, "call", 30, 20, 10),   # long Δ=+20
        make_contract(100, "put", 30, 20, 5),     # long Δ=0
        make_contract(100, "call", 0, 100, 100),  # short Δ=0
        make_contract(100, "put", 0, 50, 50),     # short Δ=0
    ]
    res2 = long_dte_score(chain, spot=100.0, prev_contracts=prev2)
    assert res2["factors"]["oi_change_factor"] == pytest.approx(1.0, abs=0.001)


def test_conflict_matrix():
    assert dte_conflict("bullish", "bearish")["conflict"] == "HIGH"
    assert "禁止追多" in dte_conflict("bullish", "bearish")["interpretation"]
    assert dte_conflict("bearish", "bullish")["conflict"] == "HIGH"
    assert "禁止追空" in dte_conflict("bearish", "bullish")["interpretation"]
    assert dte_conflict("bullish", "bullish")["conflict"] == "NONE"
    assert dte_conflict("neutral", "bullish")["conflict"] == "LOW"


def test_dte_engine_full(chain):
    cfg = {"dte_windows": [0, 1, 3, 7, 30, 60], "p1": {}}
    res = dte_engine(chain, spot=100.0, cfg=cfg)
    assert res["dominance"] == "SHORT"
    assert res["short_long_gap"] == pytest.approx(44.3, abs=0.5)
    assert res["conflict"] == "NONE"  # short bullish & long bullish
    assert res["direction"] == "Short-term Bullish / Long-term Bullish"
    assert len(res["dte_summary"]) == 2  # 0DTE 与 8-30DTE 两个桶
    assert res["short_dte"]["score"] == pytest.approx(80.5, abs=0.15)


def test_dte_engine_empty_chain():
    cfg = {"dte_windows": [0, 1, 3, 7, 30, 60], "p1": {}}
    res = dte_engine([], spot=100.0, cfg=cfg)
    assert res["short_dte"]["score"] == 0.0
    assert res["long_dte"]["score"] == 0.0
    assert res["dominance"] == "BALANCED"
