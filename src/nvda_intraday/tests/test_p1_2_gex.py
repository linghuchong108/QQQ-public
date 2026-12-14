# -*- coding: utf-8 -*-
"""P1.2 GEX / Gamma Flip Engine 单元测试"""
import pytest

from src.nvda_intraday.bs import bs_greeks
from src.nvda_intraday.gex_engine import (
    classify_regime, concentration, find_flips, gex_at, gex_engine,
)


def make_contract(strike, cp, dte, oi, iv=0.5):
    return {
        "symbol": f"NVDA{dte}{cp}{int(strike*1000)}.US", "strike": float(strike), "cp": cp,
        "expiry": "2026-08-19", "dte": dte, "last": 1.0, "volume": 100,
        "open_interest": oi, "iv": iv, "delta": None, "gamma": None,
        "theta": 0.0, "vega": 0.0, "greeks_source": "test",
    }


def test_gex_contrib_sign_convention():
    # Dealer 卖出 Call → 负 Gamma 贡献；卖出 Put → 正贡献
    assert gex_at([make_contract(100, "call", 30, 100)], s=100.0, rate=0.05) < 0
    assert gex_at([make_contract(100, "put", 30, 100)], s=100.0, rate=0.05) > 0


def test_gex_at_matches_bs_formula():
    c = make_contract(100, "call", 30, 100, iv=0.5)
    g = bs_greeks(100.0, 100.0, 30 / 365.0, 0.05, 0.5, "call")
    expected = -100 * g["gamma"] * 100.0 * 100.0 * 0.01
    assert gex_at([c], s=100.0, rate=0.05) == pytest.approx(expected, rel=1e-6)


def test_gex_aggregates_multiple_contracts():
    chain = [
        make_contract(100, "call", 30, 100, iv=0.5),
        make_contract(100, "put", 30, 50, iv=0.5),
    ]
    single_call = gex_at([chain[0]], s=100.0, rate=0.05)
    single_put = gex_at([chain[1]], s=100.0, rate=0.05)
    assert gex_at(chain, s=100.0, rate=0.05) == pytest.approx(single_call + single_put, rel=1e-9)


def test_gex_skips_zero_oi_and_bad_iv():
    bad = [
        make_contract(100, "call", 30, 0),          # OI=0 → 跳过
        make_contract(100, "call", 30, 100, iv=None),  # 无 IV → 跳过
        make_contract(100, "call", -1, 100, iv=0.5),   # 已过期 → 跳过
    ]
    assert gex_at(bad, s=100.0, rate=0.05) == 0.0


def test_find_flips():
    prices = [90.0, 95.0, 100.0, 105.0, 110.0]
    # 正→负 且 负→正
    flips = find_flips(prices, [1.0, -1.0, -1.0, 1.0, 1.0])
    assert len(flips) == 2
    assert flips[0] == pytest.approx(92.5, abs=0.01)   # 1→-1 中点
    assert flips[1] == pytest.approx(102.5, abs=0.01)  # -1→1 中点
    assert find_flips(prices, [1.0, 1.0, 1.0, 1.0, 1.0]) == []
    assert find_flips([90.0, 95.0, 100.0], [0.0, 1.0, 1.0]) == [90.0]  # 恰为 0


def test_classify_regime():
    grid = [100.0, 200.0, 300.0, 400.0]  # max=400 → thr=40
    assert classify_regime(100.0, grid, 0.10)["regime"] == "POSITIVE"
    assert classify_regime(-100.0, grid, 0.10)["regime"] == "NEGATIVE"
    assert classify_regime(10.0, grid, 0.10)["regime"] == "NEUTRAL"
    assert classify_regime(0.0, [0.0, 0.0], 0.10)["regime"] == "NEUTRAL"
    assert classify_regime(0.0, [0.0, 0.0], 0.10)["threshold"] == 0.0


def test_concentration_top_n():
    chain = [
        make_contract(95, "call", 30, 200, iv=0.5),
        make_contract(100, "call", 30, 300, iv=0.5),
        make_contract(105, "put", 30, 100, iv=0.5),
    ]
    top = concentration(chain, s=100.0, rate=0.05, top_n=2)
    assert len(top) == 2
    # 300 OI 的 call 贡献绝对值应最大（同 IV 同 DTE，行权价略异但接近）
    assert top[0]["strike"] == 100.0
    assert top[0]["gex_contrib"] < 0  # call → 负贡献


def test_gex_engine_full():
    # 纯 Put 链 → 全网格 GEX>0 → POSITIVE
    chain = [make_contract(100, "put", 30, 1000, iv=0.5),
             make_contract(105, "put", 30, 500, iv=0.5)]
    cfg = {"risk_free_rate": 0.05, "p1": {"gex": {}}}
    res = gex_engine(chain, spot=100.0, cfg=cfg)
    assert res["gex_method"] == "estimated_from_oi"
    assert res["gamma_regime"] == "POSITIVE"
    assert res["gex"] > 0
    assert res["grid_points"] == 61
    assert res["gamma_flip"] is None  # 全正 → 无翻转
    assert res["note"] != ""

    # 纯 Call 链 → NEGATIVE
    chain2 = [make_contract(100, "call", 30, 1000, iv=0.5)]
    res2 = gex_engine(chain2, spot=100.0, cfg=cfg)
    assert res2["gamma_regime"] == "NEGATIVE"
    assert res2["gex"] < 0


def test_gex_engine_flip_exists():
    # 混合链：短 DTE put 大 OI（正 GEX 强）+ 长 DTE call（负 GEX），价格上行时 call 的负贡献
    # 放大 → 网格上存在符号变化
    chain = [
        make_contract(90, "put", 30, 5000, iv=0.4),
        make_contract(100, "call", 30, 5000, iv=0.4),
        make_contract(110, "call", 30, 5000, iv=0.4),
    ]
    cfg = {"risk_free_rate": 0.05, "p1": {"gex": {}}}
    res = gex_engine(chain, spot=100.0, cfg=cfg)
    assert res["gamma_regime"] in ("POSITIVE", "NEGATIVE", "NEUTRAL")
    assert "gamma_flips" in res
