# -*- coding: utf-8 -*-
"""P1.5 Flow Probability 单元测试"""
import pytest

from src.nvda_intraday.flow_prob import _activity_label, _semantics, flow_engine


def make_contract(cp, oi, volume, iv=0.40, dte=10):
    return {
        "symbol": f"NVDA{dte}{cp}100000.US", "strike": 100.0, "cp": cp,
        "expiry": "2026-08-28", "dte": dte, "last": 1.0, "volume": volume,
        "open_interest": oi, "iv": iv, "delta": 0.5 if cp == "call" else -0.5,
        "gamma": 0.01, "theta": 0.0, "vega": 0.0, "greeks_source": "test",
    }


def _history(call_vols, prev_call_oi=10000, prev_call_iv=0.40):
    """构造历史快照：call_vols 为逐日 call 成交量，最后一天作为前日快照。"""
    hist = []
    for i, v in enumerate(call_vols):
        is_last = (i == len(call_vols) - 1)
        snap = {
            "spot_price": 100.0,
            "contracts": [
                make_contract("call", prev_call_oi if is_last else 10000,
                              v, prev_call_iv if is_last else 0.40),
                make_contract("put", 5000, v // 2, 0.38),
            ],
        }
        hist.append({"date": f"2026080{i}", "snapshot": snap})
    return hist


def test_semantics_matrix():
    call_hot = {"volume_z": 2.0, "oi_change": 1000, "iv_change": 0.02}
    call_cover = {"volume_z": 2.0, "oi_change": -1000, "iv_change": 0.02}
    put_hot = {"volume_z": 2.0, "oi_change": 1000, "iv_change": 0.02}
    put_liq = {"volume_z": 2.0, "oi_change": -1000, "iv_change": 0.02}
    cold = {"volume_z": 0.5, "oi_change": 0, "iv_change": 0.0}

    assert "真实买盘" in _semantics(True, call_hot, cold)
    assert "空头回补" in _semantics(True, call_cover, cold)
    assert "真实卖盘" in _semantics(False, cold, put_hot)
    assert "多头平仓" in _semantics(False, cold, put_liq)
    assert "无法确认" in _semantics(True, cold, cold)


def test_activity_label_boundaries():
    assert _activity_label(80) == "EXTREME"
    assert _activity_label(60) == "HIGH"
    assert _activity_label(40) == "MODERATE"
    assert _activity_label(39.9) == "LOW"


def test_flow_engine_no_history():
    contracts = [make_contract("call", 10000, 50000), make_contract("put", 5000, 10000)]
    res = flow_engine(contracts, spot=100.0, prev_close=99.0, cfg={"p1": {}}, history=[])
    assert res["bid_ask_available"] is False
    assert res["direction_confidence"] == "LOW"
    assert res["call"]["volume_z"] == 0.0
    assert res["call"]["score"] == 0.0
    assert res["call"]["activity"] == "LOW"
    assert res["spot_direction"] == "up"


def test_flow_engine_zscore_and_semantics_bull():
    hist = _history([8000] * 5 + [7000] * 5)  # mean=7500 std=500
    today = [make_contract("call", 12000, 50000, iv=0.45),
             make_contract("put", 5000, 10000, iv=0.38)]
    res = flow_engine(today, spot=101.0, prev_close=100.0, cfg={"p1": {}}, history=hist)
    call = res["call"]
    assert call["volume_z"] == pytest.approx(85.0, abs=0.5)      # (50000-7500)/500
    assert call["oi_change"] == 2000
    assert call["iv_change"] == pytest.approx(0.05, abs=1e-9)
    assert call["activity"] == "HIGH"
    assert "真实买盘" in res["semantics"]
    assert res["spot_direction"] == "up"


def test_flow_engine_short_covering():
    hist = _history([8000] * 5 + [7000] * 5)
    today = [make_contract("call", 8000, 50000, iv=0.45),  # OI 减少 → 空头回补
             make_contract("put", 5000, 10000, iv=0.38)]
    res = flow_engine(today, spot=101.0, prev_close=100.0, cfg={"p1": {}}, history=hist)
    assert res["call"]["oi_change"] == -2000
    assert "空头回补" in res["semantics"]


def test_flow_engine_bearish():
    hist = _history([4000] * 5 + [3500] * 5)  # put 均量 1750
    today = [make_contract("call", 10000, 5000, iv=0.40),
             make_contract("put", 8000, 20000, iv=0.50)]  # put 放量+OI增+IV升
    res = flow_engine(today, spot=99.0, prev_close=100.0, cfg={"p1": {}}, history=hist)
    assert res["spot_direction"] == "down"
    assert res["put"]["volume_z"] > 1.0
    assert res["put"]["oi_change"] > 0
    assert "真实卖盘" in res["semantics"]


def test_flow_engine_long_liquidation():
    hist = _history([4000] * 5 + [3500] * 5)
    today = [make_contract("call", 10000, 5000, iv=0.40),
             make_contract("put", 3000, 20000, iv=0.50)]  # OI 减少 → 多头平仓
    res = flow_engine(today, spot=99.0, prev_close=100.0, cfg={"p1": {}}, history=hist)
    assert "多头平仓" in res["semantics"]


def test_flow_engine_no_prev_close():
    hist = _history([8000] * 5 + [7000] * 5)
    today = [make_contract("call", 12000, 50000, iv=0.45),
             make_contract("put", 5000, 10000, iv=0.38)]
    res = flow_engine(today, spot=101.0, prev_close=0.0, cfg={"p1": {}}, history=hist)
    assert res["spot_direction"] == "unknown"
    assert "缺少昨收价" in res["semantics"]
