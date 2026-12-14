#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据采集器 — QQQ + 前20权重股 + 期权链

职责：
1. 获取 QQQ 实时行情（价格、涨跌幅、成交量、VWAP）
2. 获取 20 只权重股的实时行情 + 简化的趋势判断
3. 获取 QQQ 0DTE/本周到期 期权链（Delta/Gamma/OI/Volume）

数据源接口抽象为 provider，支持：
- longbridge（首选）
- polygon.io（备选）
- mock（测试用）
"""

import logging
import time
from datetime import datetime, timezone
from typing import Dict, List, Any, Optional, Callable
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

TZ_ET = ZoneInfo("America/New_York")
TZ_CN = ZoneInfo("Asia/Shanghai")

# 前20权重股及占比（2026-07 最新）
DEFAULT_TOP20_WEIGHTS: Dict[str, float] = {
    'NVDA': 8.01,
    'AAPL': 7.26,
    'MU': 4.78,
    'MSFT': 4.49,
    'AMZN': 4.14,
    'AMD': 3.94,
    'GOOGL': 3.26,
    'TSLA': 3.19,
    'META': 3.11,
    'GOOG': 3.04,
    'AVGO': 2.97,
    'WMT': 2.41,
    'INTC': 2.39,
    'AMAT': 2.07,
    'CSCO': 2.07,
    'LRCX': 1.90,
    'COST': 1.76,
    'NFLX': 1.34,
    'KLAC': 1.31,
    'PLTR': 1.26,
}


class DataCollector:
    """数据采集器"""

    def __init__(self, config: Dict, data_provider: Any = None):
        """
        Args:
            config: 配置字典（含 data_source, top_20_weights）
            data_provider: 数据提供者实例（模拟接口）
        """
        self.config = config
        self.provider = data_provider
        self.top_20_weights = config.get('top_20_weights', DEFAULT_TOP20_WEIGHTS)
        self.max_retries = config.get('data_source', {}).get('retries', 3)
        self.timeout = config.get('data_source', {}).get('timeout_seconds', 30)

    def collect(self, session: str = 'open') -> Dict[str, Any]:
        """
        采集所有数据

        Args:
            session: 分析时段 (open/mid_morning/noon/close)

        Returns:
            dict: {
                'qqq': QQQ 行情 + 期权链,
                'top_20': {ticker: 行情 + 趋势信息},
                'collected_at': ISO 时间戳,
                'session': session,
            }
        """
        logger.info(f"[Collector] 开始采集数据 (session={session})")

        result = {
            'collected_at': datetime.now(TZ_ET).isoformat(),
            'session': session,
            'qqq': {},
            'top_20': {},
        }

        # 1. 采集 QQQ 行情
        result['qqq']['price'] = self._safe_call(self._fetch_qqq_price)
        if result['qqq']['price'] is None:
            logger.error("[Collector] QQQ 行情获取失败")
            result['qqq']['price'] = {}

        # 2. 采集 QQQ 期权链
        result['qqq']['option_chain'] = self._safe_call(
            lambda: self._fetch_option_chain('QQQ'))
        if result['qqq']['option_chain'] is None:
            logger.warning("[Collector] QQQ 期权链获取失败")
            result['qqq']['option_chain'] = {}

        # 3. 采集 QQQ K线数据（用于趋势计算）
        result['qqq']['kline'] = self._safe_call(
            lambda: self._fetch_kline('QQQ'))
        if result['qqq']['kline'] is None:
            result['qqq']['kline'] = []

        # 4. 采集前20权重股行情 + 简单趋势
        for ticker in self.top_20_weights:
            price_info = self._safe_call(
                lambda t=ticker: self._fetch_stock_price(t))
            if price_info:
                result['top_20'][ticker] = price_info
            time.sleep(0.05)  # 防限流

        qqq_price = result['qqq'].get('price', {}) or {}
        if isinstance(qqq_price, dict):
            qqq_val = qqq_price.get('price', 'N/A')
        else:
            qqq_val = 'N/A'
        logger.info(f"[Collector] 采集完成: QQQ={qqq_val}, "
                    f"top20_loaded={len(result['top_20'])}/{len(self.top_20_weights)}")

        return result

    def _smart_symbol(self, ticker: str) -> str:
        """将 ticker 转换为 provider 所需的格式

        LongBridge: 'QQQ' -> 'QQQ.US'
        其他 provider 或 mock: 保持不变
        """
        # 判断是否为 LongBridge 风格 provider（有 .US 后缀需求）
        if self.provider is not None:
            from .longbridge_provider import LongBridgeDataProvider
            if isinstance(self.provider, LongBridgeDataProvider):
                if not ticker.endswith('.US'):
                    return f'{ticker}.US'
        return ticker

    def _fetch_qqq_price(self) -> Dict[str, Any]:
        """获取 QQQ 实时行情"""
        if self.provider and hasattr(self.provider, 'get_quote'):
            quote = self.provider.get_quote(self._smart_symbol('QQQ'))
            return self._normalize_quote(quote)
        # Mock 数据（用于测试/开发）
        return self._mock_qqq_price()

    def _fetch_stock_price(self, ticker: str) -> Dict[str, Any]:
        """获取个股行情 + 简单趋势"""
        if self.provider and hasattr(self.provider, 'get_quote'):
            quote = self.provider.get_quote(self._smart_symbol(ticker))
            return self._normalize_quote(quote)
        # Mock
        return self._mock_stock_price(ticker)

    def _fetch_option_chain(self, ticker: str) -> Dict[float, Dict]:
        """获取期权链"""
        if self.provider and hasattr(self.provider, 'get_option_chain'):
            result = self.provider.get_option_chain(self._smart_symbol(ticker))
            return self._normalize_option_chain(result)
        return self._mock_option_chain()

    def _fetch_kline(self, ticker: str) -> List[Dict]:
        """获取K线数据"""
        if self.provider and hasattr(self.provider, 'get_kline'):
            return self.provider.get_kline(self._smart_symbol(ticker), count=30)
        return self._mock_kline()

    def _normalize_quote(self, quote: Dict) -> Dict[str, Any]:
        """标准化行情字段"""
        return {
            'price': quote.get('price', 0.0) or quote.get('last', 0.0),
            'open': quote.get('open', 0.0) or 0.0,
            'high': quote.get('high', 0.0) or 0.0,
            'low': quote.get('low', 0.0) or 0.0,
            'volume': quote.get('volume', 0) or 0,
            'change_pct': quote.get('change_pct', 0.0) or 0.0,
            'prev_close': quote.get('prev_close', 0.0) or 0.0,
        }

    def _normalize_option_chain(self, raw: Dict) -> Dict[float, Dict]:
        """标准化期权链"""
        result = {}
        for strike, data in raw.items():
            result[float(strike)] = {
                'call': {
                    'delta': data.get('call', {}).get('delta', 0) or 0,
                    'gamma': data.get('call', {}).get('gamma', 0) or 0,
                    'open_interest': data.get('call', {}).get('open_interest', 0) or 0,
                    'volume': data.get('call', {}).get('volume', 0) or 0,
                    'iv': data.get('call', {}).get('iv', 0) or 0,
                },
                'put': {
                    'delta': data.get('put', {}).get('delta', 0) or 0,
                    'gamma': data.get('put', {}).get('gamma', 0) or 0,
                    'open_interest': data.get('put', {}).get('open_interest', 0) or 0,
                    'volume': data.get('put', {}).get('volume', 0) or 0,
                    'iv': data.get('put', {}).get('iv', 0) or 0,
                },
            }
        return result

    def _safe_call(self, func: Callable, *args, **kwargs) -> Any:
        """安全调用包装（含重试）"""
        for attempt in range(self.max_retries):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                logger.warning(f"[Collector] 调用 {func.__name__} 失败 (尝试 {attempt + 1}/{self.max_retries}): {e}")
                if attempt < self.max_retries - 1:
                    time.sleep(1)
        return None

    # ---- Mock 数据（开发和测试用） ----
    @staticmethod
    def _mock_qqq_price() -> Dict[str, Any]:
        return {
            'price': 691.49,
            'open': 690.00,
            'high': 693.20,
            'low': 689.10,
            'volume': 18_500_000,
            'change_pct': 0.28,
            'prev_close': 689.57,
        }

    @staticmethod
    def _mock_stock_price(ticker: str) -> Dict[str, Any]:
        import random
        base = {
            'NVDA': 231.5, 'AAPL': 315.2, 'MU': 109.3, 'MSFT': 385.1,
            'AMZN': 245.3, 'AMD': 187.9, 'GOOGL': 357.2, 'TSLA': 407.8,
            'META': 532.1, 'GOOG': 355.0, 'AVGO': 240.5, 'WMT': 75.3,
            'INTC': 42.8, 'AMAT': 230.5, 'CSCO': 62.3, 'LRCX': 95.6,
            'COST': 850.0, 'NFLX': 680.0, 'KLAC': 140.0, 'PLTR': 58.0,
        }
        b = base.get(ticker, 100.0)
        change = random.uniform(-1.5, 1.5)
        return {
            'price': round(b + change * 0.5, 2),
            'open': round(b, 2),
            'high': round(b + 1.0, 2),
            'low': round(b - 1.0, 2),
            'volume': random.randint(1_000_000, 10_000_000),
            'change_pct': round(change / b * 100, 2),
            'prev_close': b,
            'trend': random.choice(['bullish', 'bearish', 'neutral']),
            'strength': random.choice(['strong', 'weak', 'neutral']),
        }

    @staticmethod
    def _mock_option_chain() -> Dict[float, Dict]:
        import random
        chain = {}
        spot = 691.0
        for strike in range(660, 720, 2):
            dist = abs(strike - spot)
            # 更真实的 Gamma 分布：ATM最大，OTM递减
            gamma = round(0.06 * (1 - dist / 25) ** 2 + 0.005, 4)
            gamma = max(0.001, min(gamma, 0.08))
            # OI 更多地集中在 ATM 附近
            oi = int(5000 * (1 - dist / 30) + 1000)
            oi = max(500, min(oi, 10000))
            vol = random.randint(100, 1500)
            raw_call_delta = (spot - strike) / 20 + 0.5
            call_delta = round(max(0.0, min(1.0, raw_call_delta)), 4)
            put_delta = round(call_delta - 1.0, 4)
            chain[float(strike)] = {
                'call': {
                    'delta': call_delta,
                    'gamma': gamma,
                    'open_interest': oi,
                    'volume': vol,
                    'iv': round(0.25 + dist / 200, 3),
                },
                'put': {
                    'delta': put_delta,
                    'gamma': gamma,
                    'open_interest': oi - random.randint(0, 500),
                    'volume': vol + random.randint(0, 200),
                    'iv': round(0.25 + dist / 200, 3),
                },
            }
        return chain

    @staticmethod
    def _mock_kline() -> List[Dict]:
        base = 689.0
        bars = []
        for i in range(30):
            h = base + i * 0.1 + 0.5
            l = base + i * 0.1 - 0.5
            bars.append({
                'open': round(base + i * 0.1, 2),
                'high': round(h, 2),
                'low': round(max(l, base + i * 0.1 - 0.3), 2),
                'close': round(base + i * 0.1 + 0.2, 2),
                'volume': int(5_000_000 + i * 100_000),
            })
        return bars
