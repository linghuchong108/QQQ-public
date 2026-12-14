#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dealer Net Delta + Delta Flow 计算器

做市商是期权的对手方：
- 卖出 Call → 做市商暴露正 Delta 风险 → 需卖出股票对冲 → 净空头 Delta
- 卖出 Put  → 做市商暴露负 Delta 风险 → 需买入股票对冲 → 净多头 Delta

Net Delta < 0 → 做市商净空头 → 看涨信号（做市商需卖出股票对冲）
Net Delta > 0 → 做市商净多头 → 看跌信号（做市商需买入股票对冲）

Delta Flow 使用 Volume 而不是 OI，反映日内资金流
"""

import logging
from typing import Dict, Any

logger = logging.getLogger(__name__)


class DealerDeltaCalculator:
    """Dealer Net Delta + Flow 计算器"""

    GAMMA_SQUEEZE_THRESHOLD = 100_000  # Delta units

    def calculate(self, spot_price: float,
                  option_chain: Dict[float, Dict]) -> Dict[str, Any]:
        """
        计算 Dealer Net Delta 和 Delta Flow

        Args:
            spot_price: 当前价格
            option_chain: 期权链数据 {strike: {call/put: {delta, open_interest, volume}}}

        Returns:
            dict: net_delta, delta_flow, position, flow_sentiment, gamma_squeeze_risk
        """
        if not option_chain:
            logger.warning("[DealerDelta] 期权链为空")
            return self._default_result()

        net_delta = 0.0
        delta_flow = 0.0
        total_call_delta = 0.0
        total_put_delta = 0.0

        for strike, data in option_chain.items():
            # Call 侧：做市商卖出 Call → 净 Delta 为负
            call_delta = data.get('call', {}).get('delta', 0.0) or 0.0
            call_oi = data.get('call', {}).get('open_interest', 0) or 0
            call_vol = data.get('call', {}).get('volume', 0) or 0
            # 做市商卖出 Call 时承担正 Delta（股票涨则亏）→ 需卖股票对冲
            # 但这里是简化：Delta 本身就是股票 Delta，做市商需要对冲的 = -call_delta
            call_dealer_delta = -call_delta * call_oi * 100
            call_dealer_flow = -call_delta * call_vol * 100

            net_delta += call_dealer_delta
            delta_flow += call_dealer_flow
            total_call_delta += call_dealer_delta

            # Put 侧：做市商卖出 Put → 净 Delta 为正
            put_delta = data.get('put', {}).get('delta', 0.0) or 0.0
            put_oi = data.get('put', {}).get('open_interest', 0) or 0
            put_vol = data.get('put', {}).get('volume', 0) or 0
            # 做市商卖出 Put 时承担负 Delta（股票跌则亏）→ 需买股票对冲
            put_dealer_delta = put_delta * put_oi * 100
            put_dealer_flow = put_delta * put_vol * 100

            net_delta += put_dealer_delta
            delta_flow += put_dealer_flow
            total_put_delta += put_dealer_delta

        # 判断
        if net_delta < -self.GAMMA_SQUEEZE_THRESHOLD:
            position = 'net_short'
            position_detail = '做市商大量净空头 → 看涨对冲压力'
        elif net_delta > self.GAMMA_SQUEEZE_THRESHOLD:
            position = 'net_long'
            position_detail = '做市商大量净多头 → 看跌对冲压力'
        else:
            position = 'neutral'
            position_detail = '做市商中性'

        flow_sentiment = 'bearish' if delta_flow < 0 else 'bullish'
        _, flow_detail = (
            ('净流出做空', '日内Call成交量 > Put → 做市商卖出Call对冲')
            if delta_flow < 0
            else ('净流入做多', '日内Put成交量 > Call → 做市商买入Put对冲')
        )

        gamma_squeeze = abs(net_delta) > self.GAMMA_SQUEEZE_THRESHOLD * 3

        return {
            'net_delta': round(net_delta, 2),
            'delta_flow': round(delta_flow, 2),
            'position': position,
            'position_detail': position_detail,
            'call_delta_contrib': round(total_call_delta, 2),
            'put_delta_contrib': round(total_put_delta, 2),
            'flow_sentiment': flow_sentiment,
            'flow_detail': flow_detail,
            'gamma_squeeze_risk': gamma_squeeze,
        }

    def _default_result(self) -> Dict[str, Any]:
        return {
            'net_delta': 0.0,
            'delta_flow': 0.0,
            'position': 'neutral',
            'position_detail': '数据不足',
            'call_delta_contrib': 0.0,
            'put_delta_contrib': 0.0,
            'flow_sentiment': 'neutral',
            'flow_detail': '',
            'gamma_squeeze_risk': False,
        }
