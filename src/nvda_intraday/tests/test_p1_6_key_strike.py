# -*- coding: utf-8 -*-
"""P1.6 Key Strike Engine 单元测试"""
import pytest

from src.nvda_intraday.key_strike import _importance_table, key_strike_engine


def make_contract(strike, cp, oi, volume, gamma=0.01, iv=0.45, dte=15):
    return {
        "symbol": f"NVDA{dte}{cp}{int(strike*1000)}.US", "strike": float(strike), "cp": cp,
        "expiry": "2026-08-28", "dte": dte, "last": 1.0, "volume": volume,
        "open_interest": oi, "iv": iv, "delta": 0.5 if cp == "call" else -0.5,
        "gamma": gamma, "theta": 0.0, "vega": 0.0, "greeks_source": "test",
    }


@pytest.fixture
def chain():
    return [
        # ATM 组合（Gamma 磁吸候选）
        make_contract(100, "call", 4000, 8000, gamma=0.05),
        make_contract(100, "put", 3500, 4000, gamma=0.05),
        # Call 侧
        make_contract(105, "call", 10000, 5000),
        make_contract(110, "call", 2000, 1000),
        make_contract(115, "call", 500, 200),
        make_contract(95, "call", 500, 100),
        # Put 侧
        make_contract(95, "put", 9000, 4000),
        make_contract(92.5, "put", 2000, 800),
        make_contract(90, "put", 300, 100),
        make_contract(105, "put", 500, 200),
    ]


def test_key_strike_engine_full(chain):
    res = key_strike_engine(chain, spot=100.0, expected_move=3.0)
    assert res["gamma_magnet"] == 100.0          # 唯一在 ±3 内的 strike，且重要性最高
    assert res["resistance"] == [105.0, 110.0]  # Call 侧 Top2（105 OI 最大）
    assert res["support"] == [95.0, 92.5]       # Put 侧 Top2（95 OI 最大）
    assert res["breakout"] == 115.0             # 阻力 110 上方
    assert res["breakdown"] == 90.0             # 支撑 92.5 下方
    assert res["expected_move"] == 3.0


def test_magnet_requires_in_range():
    # spot=100.5，strike 100/101 距现货 0.5 > 0.1 → 无 strike 在范围内
    chain = [
        make_contract(100, "call", 1000, 500),
        make_contract(101, "call", 1000, 500),
    ]
    res = key_strike_engine(chain, spot=100.5, expected_move=0.1)
    assert res["gamma_magnet"] is None


def test_importance_single_strike():
    chain = [make_contract(100, "call", 1000, 500)]
    tbl = _importance_table(chain, spot=100.0, cp=None)
    assert tbl[100.0] == pytest.approx(100.0, abs=1e-6)  # 单 strike → min-max 全 1.0


def test_importance_normalization():
    chain = [
        make_contract(100, "call", 2000, 1000),
        make_contract(110, "call", 1000, 500),
    ]
    tbl = _importance_table(chain, spot=100.0, cp="call")
    # 100 在所有因子占优（OI/Gamma/Vol/Distance）→ 重要性更高
    assert tbl[100.0] > tbl[110.0]


def test_oi_change_factor_with_prev(chain):
    prev = [
        make_contract(100, "call", 4000, 8000, gamma=0.05),
        make_contract(100, "put", 3500, 4000, gamma=0.05),
        make_contract(105, "call", 10000, 5000),
        make_contract(110, "call", 2000, 1000),
        make_contract(115, "call", 500, 200),
        make_contract(95, "call", 500, 100),
        make_contract(95, "put", 9000, 4000),
        make_contract(92.5, "put", 2000, 800),
        make_contract(90, "put", 300, 100),
        make_contract(105, "put", 500, 200),
    ]
    # 全链 ΔOI=0 → 因子走中性 0.5，仍能正常输出
    res = key_strike_engine(chain, spot=100.0, expected_move=3.0, prev_contracts=prev)
    assert res["gamma_magnet"] == 100.0


def test_empty_chain():
    res = key_strike_engine([], spot=100.0)
    assert res["gamma_magnet"] is None
    assert res["support"] == []
    assert res["resistance"] == []
    assert res["breakout"] is None
    assert res["breakdown"] is None
