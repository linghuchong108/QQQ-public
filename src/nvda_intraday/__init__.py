# -*- coding: utf-8 -*-
"""
NVDA Intraday Options Intelligence Engine (v1.0)

独立 NVDA 深度分析引擎，与 QQQ 主系统解耦。
- NVDA 独立分析，QQQ 综合决策
- Max Pain 仅作辅助，不单独触发信号
- 数据源: LongBridge (USOption LV1)
- 希腊字母: Black-Scholes 本地计算（数据源不提供）
"""
__version__ = "0.1.0"  # P0
