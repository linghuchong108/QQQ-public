# -*- coding: utf-8 -*-
"""Greek 敞口实时监控"""
import logging
from datetime import datetime
from typing import Optional
from collections import defaultdict

from .models import GreekExposure

logger = logging.getLogger("monitor.greeks")


class GreekMonitor:
    """
    组合 Greek 敞口监控
    - Delta / Gamma / Theta / Vega 聚合
    - 敞口趋势追踪
    - 阈值检测
    """

    def __init__(self, underlying_price: float = 500.0):
        self._underlying_price = underlying_price
        self._positions: list[dict] = []  # 当前持仓 Greeks
        self._history: list[GreekExposure] = []

    def update_positions(self, positions: list[dict]):
        """
        更新持仓列表
        positions: [{"symbol", "qty", "delta", "gamma", "theta", "vega", "dte"}]
        """
        self._positions = positions

    def compute_exposure(self, underlying: str = "QQQ",
                          underlying_price: float = None) -> GreekExposure:
        """计算当前组合 Greek 敞口"""
        if underlying_price:
            self._underlying_price = underlying_price

        net_delta = 0.0
        net_gamma = 0.0
        net_theta = 0.0
        net_vega = 0.0
        vega_list = []
        dte_list = []

        for pos in self._positions:
            qty = pos.get("qty", 0)
            multiplier = 100  # 期权合约乘数

            net_delta += pos.get("delta", 0) * qty * multiplier
            net_gamma += pos.get("gamma", 0) * qty * multiplier
            net_theta += pos.get("theta", 0) * qty * multiplier
            net_vega += pos.get("vega", 0) * qty * multiplier

            vega_list.append(abs(pos.get("vega", 0) * qty))
            dte_list.append(pos.get("dte", 0))

        # Vega 集中度
        total_vega_abs = sum(vega_list)
        vega_concentration = 0.0
        if total_vega_abs > 0 and vega_list:
            max_vega = max(vega_list)
            vega_concentration = max_vega / total_vega_abs

        # 加权平均 DTE
        total_qty = sum(abs(p.get("qty", 0)) for p in self._positions)
        dte_weighted = 0.0
        if total_qty > 0:
            dte_weighted = sum(
                p.get("dte", 0) * abs(p.get("qty", 0)) for p in self._positions
            ) / total_qty

        exposure = GreekExposure(
            timestamp=datetime.now(),
            underlying=underlying,
            net_delta=net_delta,
            net_gamma=net_gamma,
            net_theta=net_theta,
            net_vega=net_vega,
            delta_exposure_usd=net_delta * self._underlying_price,
            gamma_exposure_usd=net_gamma * self._underlying_price ** 2 / 100,
            theta_decay_daily=net_theta,
            vega_concentration=vega_concentration,
            dte_weighted_avg=dte_weighted,
        )

        self._history.append(exposure)
        return exposure

    # ------------------------------------------------------------------ #
    #  阈值检测
    # ------------------------------------------------------------------ #
    def check_thresholds(self, exposure: GreekExposure,
                          limits: dict = None) -> list[dict]:
        """
        检查 Greek 敞口是否超限
        limits: {"delta": 50000, "gamma": 5000, "theta": -500, "vega": 10000}
        """
        if limits is None:
            limits = {
                "delta": 50000,
                "gamma": 5000,
                "theta": -500,
                "vega": 10000,
                "vega_concentration": 0.8,
            }

        violations = []

        if abs(exposure.delta_exposure_usd) > limits.get("delta", float("inf")):
            violations.append({
                "greek": "delta",
                "current": exposure.delta_exposure_usd,
                "limit": limits["delta"],
                "severity": "warning",
            })

        if abs(exposure.gamma_exposure_usd) > limits.get("gamma", float("inf")):
            violations.append({
                "greek": "gamma",
                "current": exposure.gamma_exposure_usd,
                "limit": limits["gamma"],
                "severity": "warning",
            })

        if exposure.theta_decay_daily < limits.get("theta", float("-inf")):
            violations.append({
                "greek": "theta",
                "current": exposure.theta_decay_daily,
                "limit": limits["theta"],
                "severity": "info",
            })

        if abs(exposure.net_vega) > limits.get("vega", float("inf")):
            violations.append({
                "greek": "vega",
                "current": exposure.net_vega,
                "limit": limits["vega"],
                "severity": "warning",
            })

        if exposure.vega_concentration > limits.get("vega_concentration", float("inf")):
            violations.append({
                "greek": "vega_concentration",
                "current": exposure.vega_concentration,
                "limit": limits["vega_concentration"],
                "severity": "warning",
            })

        return violations

    # ------------------------------------------------------------------ #
    #  趋势分析
    # ------------------------------------------------------------------ #
    def get_trend(self, lookback: int = 20) -> dict:
        """获取 Greek 敞口趋势"""
        recent = self._history[-lookback:] if self._history else []
        if not recent:
            return {}

        return {
            "delta_trend": [e.net_delta for e in recent],
            "gamma_trend": [e.net_gamma for e in recent],
            "theta_trend": [e.net_theta for e in recent],
            "vega_trend": [e.net_vega for e in recent],
            "delta_current": recent[-1].net_delta,
            "gamma_current": recent[-1].net_gamma,
            "theta_current": recent[-1].net_theta,
            "vega_current": recent[-1].net_vega,
        }
