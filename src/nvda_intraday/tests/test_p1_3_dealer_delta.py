# -*- coding: utf-8 -*-
"""P1.3 Dealer Delta / Hedge Pressure 单元测试"""
import pytest

from src.nvda_intraday.dealer_delta import _dealer_delta_at, _pin_risk, dealer_delta_engine


def make_contract(strike, cp, dte, oi, iv=0.5, expiry="2026-08-19"):
    return {
        "symbol": f"NVDA{dte}{cp}{int(strike*1000)}.US", "strike": float(strike), "cp": cp,
        "expiry": expiry, "dte": dte, "last": 1.0, "volume": 100,
        "open_interest": oi, "iv": iv, "delta": None, "gamma": None,
        "theta": 0.0, "vega": 0.0, "greeks_source": "test",
    }


def test_dealer_delta_is_negative_customer():
    # 客户买 Call（delta 正）→ Dealer Delta 为负
    chain = [make_contract(100, "call", 30, 100, iv=0.5)]
    d = _dealer_delta_at(chain, s=100.0, rate=0.05)
    assert d < 0
    # 客户买 Put（delta 负）→ Dealer Delta 为正
    chain2 = [make_contract(100, "put", 30, 100, iv=0.5)]
    d2 = _dealer_delta_at(chain2, s=100.0, rate=0.05)
    assert d2 > 0


def test_call_heavy_gamma_squeeze_buy_on_rally():
    """短 Call 重仓书：+1% 时做市商需买入对冲（追涨）→ action=BUY（规范示例一致）"""
    chain = [make_contract(100, "call", 1, 5000, iv=0.4)]
    res = dealer_delta_engine(chain, spot=100.0, cfg={"risk_free_rate": 0.05, "p1": {}})
    assert res["dealer_delta"] < 0
    assert res["scenario_up"]["action"] == "BUY"
    assert res["scenario_up"]["amount"] > 0
    assert res["scenario_down"]["action"] == "SELL"  # -1%：delta 变正 → 卖出（杀跌）


def test_put_heavy_buy_back_hedge_on_rally():
    """短 Put 重仓书：+1% 时做市商空头对冲减少 → 买回股票 = BUY；-1% 时需加空 = SELL"""
    chain = [make_contract(100, "put", 1, 5000, iv=0.4)]
    res = dealer_delta_engine(chain, spot=100.0, cfg={"risk_free_rate": 0.05, "p1": {}})
    assert res["dealer_delta"] > 0
    assert res["scenario_up"]["action"] == "BUY"     # 空头对冲 -40 → -35，买回 5
    assert res["scenario_down"]["action"] == "SELL"  # 空头对冲 -40 → -45，追加 5


def test_amount_scale():
    """金额 ≈ |ΔDealerDelta| × S'：量纲为美元"""
    chain = [make_contract(100, "call", 1, 5000, iv=0.4)]
    res = dealer_delta_engine(chain, spot=100.0, cfg={"risk_free_rate": 0.05, "p1": {}})
    up = res["scenario_up"]
    assert up["amount"] == pytest.approx(abs(up["delta_change"]) * 100.0 * 1.01, rel=1e-6)


def test_method_labels():
    chain = [make_contract(100, "call", 1, 100, iv=0.4)]
    res = dealer_delta_engine(chain, spot=100.0, cfg={"risk_free_rate": 0.05, "p1": {}})
    assert res["method"] == "model_estimated"
    assert "Model Estimated" in res["note"]
    assert res["customer_delta"] == pytest.approx(-res["dealer_delta"], rel=1e-9)


def test_pin_risk_components():
    # 全部 OI 集中在 ATM 且 0DTE → Pin Risk 高
    chain = [
        make_contract(100, "call", 0, 1000, iv=0.4, expiry="2026-08-18"),
        make_contract(100, "put", 0, 1000, iv=0.4, expiry="2026-08-18"),
    ]
    pin = _pin_risk(chain, spot=100.0)
    assert pin["pin_risk"] == pytest.approx(50.0 + 25.0 + 25.0, abs=0.1)  # ATM满分+MP满分+0DTE满分
    assert pin["factors"]["atm_share"] == pytest.approx(1.0, abs=1e-6)

    # 远到期 + 远行权价 → Pin Risk 低
    chain2 = [
        make_contract(80, "call", 30, 1000, iv=0.4, expiry="2026-09-18"),
        make_contract(120, "put", 30, 1000, iv=0.4, expiry="2026-09-18"),
    ]
    pin2 = _pin_risk(chain2, spot=100.0)
    assert pin2["pin_risk"] < 20.0


def test_dealer_delta_engine_empty():
    res = dealer_delta_engine([], spot=100.0, cfg={"risk_free_rate": 0.05, "p1": {}})
    assert res["dealer_delta"] == 0.0
    assert res["scenario_up"]["action"] == "NEUTRAL"
    assert res["pin_risk"] == 0.0
