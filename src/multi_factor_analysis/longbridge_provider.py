#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
LongBridge 数据提供者适配器

将 LongBridge SDK 的 QuoteContext 接口适配为 DataCollector 需要的标准接口。
启动模式与 live_trader.py 完全一致：
  - 使用 D:/.env 加载凭据
  - 使用 Config.from_apikey_env() 初始化
  - 使用 QuoteContext 获取数据和计算 Greeks

依赖:
  pip install longbridge-openapi
"""

import os
import sys
import logging
import math
from datetime import datetime, timedelta, date
from typing import Dict, List, Any, Optional, Tuple
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

TZ_ET = ZoneInfo("America/New_York")

# 硬编码 .env 路径（与 live_trader.py 保持一致）
ENV_FILE_PATH = 'D:/.env'

# 需要计算的 Greeks 列表
GREEK_INDEXES = None  # 延迟导入


def _lazy_greek_indexes():
    """延迟加载 LongBridge CalcIndex 枚举"""
    global GREEK_INDEXES
    if GREEK_INDEXES is None:
        try:
            from longbridge.openapi import CalcIndex
            GREEK_INDEXES = [
                CalcIndex.Delta,
                CalcIndex.Gamma,
                CalcIndex.Theta,
                CalcIndex.Vega,
                CalcIndex.ImpliedVolatility,
                CalcIndex.OpenInterest,
                CalcIndex.Volume,
            ]
        except ImportError:
            GREEK_INDEXES = []
    return GREEK_INDEXES


class LongBridgeDataProvider:
    """
    LongBridge 数据提供者

    用法:
        provider = LongBridgeDataProvider()
        provider.connect()  # 从 .env 初始化 SDK
        quote = provider.get_quote('QQQ.US')
        chain = provider.get_option_chain('QQQ.US')
    """

    def __init__(self):
        self.quote_ctx = None
        self._connected = False

    def connect(self) -> bool:
        """
        初始化 LongBridge SDK 连接
        从 D:/.env 读取凭据，使用 Config.from_apikey_env()
        """
        if self._connected:
            return True

        try:
            from longbridge.openapi import Config, QuoteContext

            # 加载 .env（与 live_trader.py 同一逻辑）
            self._load_env()

            config = Config.from_apikey_env()
            self.quote_ctx = QuoteContext(config)
            self._connected = True
            logger.info("[LB-Provider] LongBridge 连接成功")
            return True

        except ImportError:
            logger.error("[LB-Provider] longbridge-openapi 未安装: pip install longbridge-openapi")
            return False
        except Exception as e:
            logger.error(f"[LB-Provider] 连接失败: {e}")
            return False

    def disconnect(self):
        """断开连接"""
        if self.quote_ctx:
            try:
                self.quote_ctx.disconnect()
            except Exception:
                pass
        self.quote_ctx = None
        self._connected = False
        logger.info("[LB-Provider] 已断开")

    # ================================================================== #
    #  标准接口 — 供 DataCollector 调用
    # ================================================================== #

    def get_quote(self, symbol: str) -> Dict[str, Any]:
        """
        获取实时行情

        Args:
            symbol: 股票代码（如 'QQQ.US' 或 'AAPL.US'）

        Returns:
            dict: price, open, high, low, volume, change_pct, prev_close
        """
        self._ensure_connected()

        try:
            from longbridge.openapi import SubType

            quotes = self.quote_ctx.quote([symbol])
            if not quotes or len(quotes) == 0:
                logger.warning(f"[LB-Provider] 未获取到 {symbol} 行情")
                return {}

            q = quotes[0]
            last_done = float(q.last_done or 0)
            prev_close = float(q.prev_close or 0)
            change_pct = 0.0
            if prev_close > 0 and last_done > 0:
                change_pct = round((last_done - prev_close) / prev_close * 100, 2)
            return {
                'price': last_done,
                'open': float(q.open or 0),
                'high': float(q.high or 0),
                'low': float(q.low or 0),
                'volume': int(q.volume or 0),
                'change_pct': change_pct,
                'prev_close': prev_close,
            }
        except Exception as e:
            logger.error(f"[LB-Provider] get_quote({symbol}) 失败: {e}")
            return {}

    def get_kline(self, symbol: str, count: int = 30,
                  period: str = '1m') -> List[Dict[str, Any]]:
        """
        获取K线数据

        Args:
            symbol: 股票代码
            count: K线数量
            period: 周期 ('1m'='Min_1', '5m'='Min_5')

        Returns:
            list of dict: [{open, high, low, close, volume}, ...]
        """
        self._ensure_connected()

        try:
            from longbridge.openapi import Period, AdjustType, TradeSessions

            period_map = {
                '1m': Period.Min_1,
                '5m': Period.Min_5,
                '15m': Period.Min_15,
                '30m': Period.Min_30,
                '60m': Period.Min_60,
                '1d': Period.Day,
            }
            p = period_map.get(period, Period.Min_1)

            candles = self.quote_ctx.candlesticks(
                symbol, p, count, AdjustType.NoAdjust, TradeSessions.All
            )
            if not candles:
                return []

            result = []
            for c in candles:
                result.append({
                    'open': float(c.open),
                    'high': float(c.high),
                    'low': float(c.low),
                    'close': float(c.close),
                    'volume': int(c.volume),
                    'timestamp': str(c.timestamp),
                })
            return result

        except Exception as e:
            logger.error(f"[LB-Provider] get_kline({symbol}) 失败: {e}")
            return []

    def get_option_chain(self, symbol: str) -> Dict[float, Dict]:
        """
        获取期权链（含 Greeks）

        策略：
          1. 先获取现货价格
          2. 只请求现货价 ±50 范围内的行权价（约 100 个 = 200 个期权代码）
          3. 仅用 calc_indexes 一次调用获取 Greeks+OI+Volume+IV
          4. 分批请求，每批之间加延时防限流

        Args:
            symbol: 标的代码（如 'QQQ.US'）

        Returns:
            dict: {strike: {call: {delta, gamma, open_interest, volume, iv},
                             put:  {delta, gamma, open_interest, volume, iv}}}
        """
        self._ensure_connected()

        try:
            from longbridge.openapi import CalcIndex

            # 1. 先拿现货价格
            quote = self.get_quote(symbol)
            spot_price = quote.get('price', 0)
            if spot_price <= 0:
                logger.warning(f"[LB-Provider] {symbol} 无法获取现货价")
                return {}

            # 2. 获取到期日列表
            expiry_dates = self.quote_ctx.option_chain_expiry_date_list(symbol)
            if not expiry_dates:
                logger.warning(f"[LB-Provider] {symbol} 无到期日数据")
                return {}

            target_expiry = self._select_expiry(expiry_dates)
            logger.info(f"[LB-Provider] {symbol} 选到期日: {target_expiry}, "
                         f"现价={spot_price}")

            # 3. 获取期权链
            strike_infos = self.quote_ctx.option_chain_info_by_date(
                symbol, target_expiry)
            if not strike_infos:
                logger.warning(f"[LB-Provider] {symbol} {target_expiry} 无期权链")
                return {}

            # 4. 只保留现货价 ±50 范围内的行权价
            PRICE_BAND = 50.0
            filtered = [
                info for info in strike_infos
                if abs(float(info.price) - spot_price) <= PRICE_BAND
            ]
            logger.info(f"[LB-Provider] {symbol} 行权价: {len(strike_infos)} 总数, "
                         f"{len(filtered)} 在 {spot_price} +/- {PRICE_BAND} 范围内")

            if not filtered:
                return {}

            # 5. 收集期权代码
            all_symbols = []
            strike_map = {}
            for info in filtered:
                strike = float(info.price)
                call_sym = str(info.call_symbol)
                put_sym = str(info.put_symbol)
                all_symbols.append(call_sym)
                all_symbols.append(put_sym)
                strike_map[call_sym] = strike
                strike_map[put_sym] = strike

            # 6. 一次获取 Greeks（calc_indexes 同时返回 delta/gamma/OI/volume/IV）
            greek_indexes = _lazy_greek_indexes()
            greeks_data = self._batch_get_greeks(all_symbols, greek_indexes)

            # 7. 组装结果
            result: Dict[float, Dict] = {}
            for info in filtered:
                strike = float(info.price)
                call_sym = str(info.call_symbol)
                put_sym = str(info.put_symbol)

                cg = greeks_data.get(call_sym, {})
                pg = greeks_data.get(put_sym, {})

                result[strike] = {
                    'call': {
                        'delta': cg.get('delta', 0),
                        'gamma': cg.get('gamma', 0),
                        'theta': cg.get('theta', 0),
                        'vega': cg.get('vega', 0),
                        'open_interest': cg.get('open_interest', 0),
                        'volume': cg.get('volume', 0),
                        'iv': cg.get('iv', 0),
                    },
                    'put': {
                        'delta': pg.get('delta', 0),
                        'gamma': pg.get('gamma', 0),
                        'theta': pg.get('theta', 0),
                        'vega': pg.get('vega', 0),
                        'open_interest': pg.get('open_interest', 0),
                        'volume': pg.get('volume', 0),
                        'iv': pg.get('iv', 0),
                    },
                }

            logger.info(f"[LB-Provider] {symbol} 期权链完成: {len(result)} 行权价")
            return result

        except Exception as e:
            logger.error(f"[LB-Provider] get_option_chain({symbol}) 失败: {e}")
            return {}

    # ================================================================== #
    #  Level 2 采集 — 关键 Strike 精简（Phase 0 Spike 结论落地）
    # ================================================================== #

    def get_key_strike_chain(self, symbol: str, key_levels: Optional[Dict] = None,
                             band_pct: float = 0.03, max_strikes: int = 20,
                             min_strikes: int = 10) -> Dict[float, Dict]:
        """
        Level 2: 只拉现货±band_pct 且靠近关键位的行权价 Greeks。

        目的：避免盘中全链拉取触发 301607 限流（实测窗口约 440~520 合约/分钟）。
        10~20 个 strike/股 × 2 边 = 20~40 合约/股，10 股 ≈ 200~400 合约，一分钟内完成。

        Args:
            symbol: 标的代码（如 'NVDA.US'）
            key_levels: 关键位缓存 dict {max_pain, call_wall, put_wall, gamma_flip}
                        为 None 时退化为纯 ATM ± band 选择
            band_pct: 现货价带比例（默认 ±3%）
            max_strikes: 最多选择行权价数（默认 20）
            min_strikes: 最少选择行权价数（默认 10，保证分布覆盖）

        Returns:
            {strike: {call: {...greeks}, put: {...greeks}}} 仅含选定行权价
        """
        self._ensure_connected()

        try:
            from longbridge.openapi import CalcIndex

            # 1. 现货价
            quote = self.get_quote(symbol)
            spot = quote.get('price', 0)
            if spot <= 0:
                logger.warning(f"[LB-Provider] {symbol} 无法获取现货价")
                return {}

            # 2. 到期日
            expiry_dates = self.quote_ctx.option_chain_expiry_date_list(symbol)
            if not expiry_dates:
                return {}
            expiry = self._select_expiry(expiry_dates)

            # 3. 链信息（元数据调用，不按合约计费/限流）
            strike_infos = self.quote_ctx.option_chain_info_by_date(symbol, expiry)
            if not strike_infos:
                return {}
            all_strikes = [float(i.price) for i in strike_infos]

            # 4. 选择关键行权价
            selected = self._select_strikes(
                all_strikes, spot, key_levels, band_pct, max_strikes, min_strikes)
            if not selected:
                logger.warning(f"[LB-Provider] {symbol} 无符合条件的行权价")
                return {}
            selected_set = set(selected)

            # 5. 收集选中行权价的期权代码
            all_symbols = []
            strike_map = {}
            for info in strike_infos:
                strike = float(info.price)
                if strike not in selected_set:
                    continue
                call_sym = str(info.call_symbol)
                put_sym = str(info.put_symbol)
                all_symbols.append(call_sym)
                all_symbols.append(put_sym)
                strike_map[call_sym] = strike
                strike_map[put_sym] = strike

            if not all_symbols:
                return {}

            # 6. 只对选中合约批量取 Greeks（限流重试已内置）
            greek_indexes = _lazy_greek_indexes()
            greeks_data = self._batch_get_greeks(all_symbols, greek_indexes)

            # 7. 组装结果
            result: Dict[float, Dict] = {}
            for info in strike_infos:
                strike = float(info.price)
                if strike not in selected_set:
                    continue
                cg = greeks_data.get(str(info.call_symbol), {})
                pg = greeks_data.get(str(info.put_symbol), {})
                result[strike] = {
                    'call': {
                        'delta': cg.get('delta', 0),
                        'gamma': cg.get('gamma', 0),
                        'theta': cg.get('theta', 0),
                        'vega': cg.get('vega', 0),
                        'open_interest': cg.get('open_interest', 0),
                        'volume': cg.get('volume', 0),
                        'iv': cg.get('iv', 0),
                    },
                    'put': {
                        'delta': pg.get('delta', 0),
                        'gamma': pg.get('gamma', 0),
                        'theta': pg.get('theta', 0),
                        'vega': pg.get('vega', 0),
                        'open_interest': pg.get('open_interest', 0),
                        'volume': pg.get('volume', 0),
                        'iv': pg.get('iv', 0),
                    },
                }

            logger.info(f"[LB-Provider] {symbol} 关键Strike采集完成: "
                         f"{len(selected)} strikes, spot=${spot:.2f}")
            return result

        except Exception as e:
            logger.error(f"[LB-Provider] get_key_strike_chain({symbol}) 失败: {e}")
            return {}

    @staticmethod
    def _select_strikes(all_strikes: List[float], spot: float,
                        key_levels: Optional[Dict] = None,
                        band_pct: float = 0.03, max_strikes: int = 20,
                        min_strikes: int = 10) -> List[float]:
        """
        选择关键行权价：现货±band_pct 内，优先靠近关键位与 ATM。

        策略：
          1. 候选 = 现货 ± band_pct 内全部行权价
          2. 锚点 = 最贴近现货 + 每个关键位(在带内)最近的行权价
          3. 按「到最近锚点的距离 → 到现货距离」排序，取 max_strikes
          4. 不足 min_strikes 时用离现货最近的补足（保证覆盖）
        """
        if not all_strikes or spot <= 0:
            return []

        lo, hi = spot * (1 - band_pct), spot * (1 + band_pct)
        candidates = sorted(s for s in all_strikes if lo <= s <= hi)
        if not candidates:
            return []

        # 锚点：ATM + 各关键位最近行权价（限带内）
        anchors = {min(candidates, key=lambda s: abs(s - spot))}
        if key_levels:
            for lv in (key_levels.get('max_pain'), key_levels.get('call_wall'),
                       key_levels.get('put_wall'), key_levels.get('gamma_flip')):
                if lv and lo <= lv <= hi:
                    anchors.add(min(candidates, key=lambda s: abs(s - lv)))

        def score(s: float):
            nearest_anchor = min(abs(s - a) for a in anchors)
            return (nearest_anchor, abs(s - spot))

        selected = sorted(candidates, key=score)[:max_strikes]

        # 补足到 min_strikes（按离现货距离）
        if len(selected) < min_strikes:
            by_spot = sorted(candidates, key=lambda s: abs(s - spot))
            for s in by_spot:
                if len(selected) >= min_strikes:
                    break
                if s not in selected:
                    selected.append(s)

        return sorted(selected)

    # ================================================================== #
    #  内部方法
    # ================================================================== #

    def _load_env(self):
        """加载 .env 文件到环境变量（与 live_trader.py 一致）"""
        if os.path.exists(ENV_FILE_PATH):
            with open(ENV_FILE_PATH, encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line and '=' in line and not line.startswith('#'):
                        k, v = line.split('=', 1)
                        v = v.strip('"').strip("'")
                        if 'LONGPORT' in k or 'MINIMAX' in k:
                            os.environ[k] = v
        else:
            logger.error(f"[LB-Provider] .env 文件不存在: {ENV_FILE_PATH}")

    def _ensure_connected(self):
        """确保已连接"""
        if not self._connected:
            ok = self.connect()
            if not ok:
                raise ConnectionError("LongBridge 未连接")

    def _select_expiry(self, expiry_dates: List[date]) -> date:
        """
        选择最近的到期日
        优先选择今日（0DTE），否则选下一个最近的

        Returns:
            date 对象
        """
        today_et = datetime.now(TZ_ET).date()

        # 先看今天（0DTE）
        for d in expiry_dates:
            if d == today_et:
                return d

        # 否则选最近未来的
        closest = None
        closest_diff = 999
        for d in expiry_dates:
            diff = (d - today_et).days
            if 0 <= diff < closest_diff:
                closest = d
                closest_diff = diff

        return closest or expiry_dates[0]

    def _batch_get_greeks(self, symbols: List[str],
                          indexes: List) -> Dict[str, Dict]:
        """
        批量获取 Greeks（含 301607 限流重试，失败显式记录）

        Phase 0 Spike 结论 (2026-08-13):
          - 301607 = 每分钟期权合约请求总量上限，实测窗口约 440~520 合约/分钟
          - 旧实现 catch 后静默继续 → 调用方看到"OK"但 Greeks 为空（假成功）
          - 本实现: 301607 时 sleep 60s 重试（复用 data_fetcher.py 已验证模式），
            每批最多 MAX_ATTEMPTS 次；最终仍失败的批次显式记录并计入返回值，
            由调用方决定是否降级，杜绝静默丢数据。

        Args:
            symbols: 期权代码列表
            indexes: CalcIndex 列表

        Returns:
            {symbol: {delta, gamma, theta, vega, iv, open_interest, volume}}
        """
        if not symbols or not indexes:
            return {}

        import time as _time

        BATCH_SIZE = 20          # 每批 20 个（远比 50 安全）
        BATCH_DELAY = 0.3        # 批之间延时 300ms
        MAX_ATTEMPTS = 3         # 每批最多尝试次数（含首次）
        RATE_WAIT_S = 60         # 301607 等待秒数（窗口滑动重置）

        all_data = {}
        failed_batches = []      # (batch_index, error) 显式记录

        total_batches = (len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE

        for i in range(0, len(symbols), BATCH_SIZE):
            batch = symbols[i:i + BATCH_SIZE]
            batch_num = i // BATCH_SIZE
            batch_ok = False

            for attempt in range(MAX_ATTEMPTS):
                try:
                    results = self.quote_ctx.calc_indexes(batch, indexes)
                    if results:
                        for item in results:
                            sym = str(item.symbol)
                            all_data[sym] = {
                                'delta': self._safe_get(item, 'delta', 0),
                                'gamma': self._safe_get(item, 'gamma', 0),
                                'theta': self._safe_get(item, 'theta', 0),
                                'vega': self._safe_get(item, 'vega', 0),
                                'iv': self._safe_get(item, 'implied_volatility', 0),
                                'open_interest': self._safe_get(item, 'open_interest', 0),
                                'volume': self._safe_get(item, 'volume', 0),
                            }
                    batch_ok = True
                    break
                except Exception as e:
                    err = str(e)
                    if '301607' in err and attempt < MAX_ATTEMPTS - 1:
                        logger.warning(
                            f"[LB-Provider] 301607 限流，等待 {RATE_WAIT_S}s 重试 "
                            f"(批次 {batch_num}/{total_batches}, 尝试 {attempt + 1}/{MAX_ATTEMPTS})")
                        _time.sleep(RATE_WAIT_S)
                    else:
                        logger.error(
                            f"[LB-Provider] Greeks 批次 {batch_num}/{total_batches} "
                            f"最终失败: {e}")
                        failed_batches.append((batch_num, str(e)[:200]))
                        break

            _time.sleep(BATCH_DELAY)

        if failed_batches:
            logger.error(
                f"[LB-Provider] 本批采集有 {len(failed_batches)}/{total_batches} 批次最终失败，"
                f"数据不完整: {failed_batches}")
            # 将失败信息附加到返回值，调用方可据此降级/告警
            all_data['_failed_batches'] = failed_batches

        return all_data

    def _batch_get_quotes(self, symbols: List[str]) -> Dict[str, Dict]:
        """批量获取期权报价"""
        if not symbols:
            return {}

        try:
            batch_size = 50
            all_data = {}

            for i in range(0, len(symbols), batch_size):
                batch = symbols[i:i + batch_size]
                try:
                    quotes = self.quote_ctx.option_quote(batch)
                    if quotes:
                        for q in quotes:
                            sym = str(q.symbol)
                            all_data[sym] = {
                                'price': float(q.last_done or 0),
                                'open_interest': int(q.open_interest or 0),
                                'volume': int(q.volume or 0),
                                'implied_volatility': float(q.implied_volatility or 0),
                                'prev_close': float(q.prev_close or 0),
                            }
                except Exception as e:
                    logger.warning(f"[LB-Provider] 报价批次 {i//batch_size} 失败: {e}")

            return all_data

        except Exception as e:
            logger.error(f"[LB-Provider] batch_get_quotes 失败: {e}")
            return {}

    @staticmethod
    def _safe_get(obj, attr: str, default=0):
        """安全获取属性（支持 namedtuple/object/dict）"""
        try:
            if hasattr(obj, attr):
                val = getattr(obj, attr)
                return float(val) if val is not None else default
            if isinstance(obj, dict):
                return obj.get(attr, default)
        except Exception:
            pass
        return default

    @property
    def connected(self) -> bool:
        return self._connected
