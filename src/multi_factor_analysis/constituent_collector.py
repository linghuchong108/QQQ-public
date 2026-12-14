#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
成分股期权采集编排器 (Level 1 + Level 2)

Phase 0 Spike 结论落地 (2026-08-13):
  - 301607 = 每分钟期权合约请求总量上限, 实测窗口约 440~520 合约/分钟
  - Top10 全量一轮 ≈ 760 合约 → 必然超限, 且旧实现会静默丢 Greeks (已修)
  - 方案: 盘前/首时段全链算关键位 → 盘中只拉关键 Strike (现货±3% 内 10~20 个)

采集节奏 (沿用现有 4 时段调度, 不加新触发点):
  - Level 1 (全链): 09:30 时段, Top10 全链 + 限流重试, 计算关键位并缓存
  - Level 2 (精简): 10:30 / 12:00 / 16:05 时段, 读缓存关键位 + 当前现货,
    只拉现货±3% 且靠近关键位的 10~20 个 strike/股, 一分钟内完成

输出: {symbol: {spot, expiry, key_levels, chain, collected_at}}
缓存: data/cache/constituent/{SYMBOL}_{YYYYMMDD}.json (仅关键位, 不存全链)
"""

import json
import logging
import os
from datetime import datetime
from typing import Dict, List, Optional, Any
from zoneinfo import ZoneInfo

from .longbridge_provider import LongBridgeDataProvider

logger = logging.getLogger(__name__)

TZ_ET = ZoneInfo("America/New_York")

# 关键位字段列表（缓存 + 选择器共用）
KEY_LEVEL_FIELDS = ['max_pain', 'call_wall', 'put_wall', 'gamma_flip']


class ConstituentCollector:
    """成分股期权采集编排器"""

    def __init__(self, provider: Optional[LongBridgeDataProvider] = None,
                 cache_dir: Optional[str] = None,
                 top10: Optional[List[str]] = None,
                 band_pct: float = 0.03,
                 max_strikes: int = 20,
                 min_strikes: int = 10):
        """
        Args:
            provider: LongBridge 数据提供者（未传则内部创建）
            cache_dir: 关键位缓存目录（默认 data/cache/constituent）
            top10: 采集标的列表（默认 NVDA/AAPL/MU/MSFT/AMZN/AMD/GOOGL/TSLA/META/GOOG）
            band_pct: 现货价带比例（默认 ±3%）
            max_strikes: 单股最多行权价数（默认 20）
            min_strikes: 单股最少行权价数（默认 10）
        """
        self.provider = provider or LongBridgeDataProvider()
        self.cache_dir = cache_dir or os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            'data', 'cache', 'constituent')
        self.top10 = top10 or ['NVDA', 'AAPL', 'MU', 'MSFT', 'AMZN',
                               'AMD', 'GOOGL', 'TSLA', 'META', 'GOOG']
        self.band_pct = band_pct
        self.max_strikes = max_strikes
        self.min_strikes = min_strikes
        os.makedirs(self.cache_dir, exist_ok=True)

    # ────────────────────────────────────────────── #
    #  Level 1: 全链采集 + 关键位计算 + 缓存
    # ────────────────────────────────────────────── #

    def collect_full(self, symbols: Optional[List[str]] = None,
                     connect: bool = True) -> Dict[str, Dict]:
        """
        Level 1: 全链采集（盘前/首时段）。

        对每只股票拉全链（现货±50带, 内置 301607 限流重试），
        计算关键位（Max Pain / Call Wall / Put Wall / Gamma Flip），
        缓存到 data/cache/constituent/ 供盘中 Level 2 复用。

        Returns:
            {symbol: {spot, expiry, key_levels, strikes_count, chain}}
        """
        if connect and not self.provider.connected:
            self.provider.connect()

        symbols = symbols or self.top10
        result = {}
        for sym in symbols:
            try:
                chain = self.provider.get_option_chain(f"{sym}.US")
                if not chain:
                    logger.warning(f"[Constituent] {sym} 全链采集为空")
                    result[sym] = {'error': 'empty_chain'}
                    continue

                spot = self._get_spot(sym)
                key_levels = self._compute_key_levels(chain, spot)
                self._save_cache(sym, spot, key_levels)

                result[sym] = {
                    'spot': spot,
                    'expiry': self._get_expiry(sym),
                    'key_levels': key_levels,
                    'strikes_count': len(chain),
                    'chain': chain,
                }
                logger.info(f"[Constituent] {sym} 全链完成: "
                            f"{len(chain)} strikes, spot=${spot:.2f}")
            except Exception as e:
                logger.error(f"[Constituent] {sym} 全链失败: {e}")
                result[sym] = {'error': str(e)[:200]}

        return result

    # ────────────────────────────────────────────── #
    #  Level 2: 关键 Strike 精简采集（盘中）
    # ────────────────────────────────────────────── #

    def collect_intraday(self, symbols: Optional[List[str]] = None,
                         connect: bool = True) -> Dict[str, Dict]:
        """
        Level 2: 关键 Strike 精简采集（盘中）。

        读缓存关键位（无缓存则退化全链），只拉现货±3% 且靠近关键位的
        10~20 个 strike/股，10 股合计 200~400 合约，一分钟内完成。

        Returns:
            {symbol: {spot, expiry, key_levels, strikes, chain}}
        """
        if connect and not self.provider.connected:
            self.provider.connect()

        symbols = symbols or self.top10
        result = {}
        for sym in symbols:
            try:
                cached = self._load_cache(sym)
                key_levels = cached.get('key_levels') if cached else None

                chain = self.provider.get_key_strike_chain(
                    f"{sym}.US", key_levels=key_levels,
                    band_pct=self.band_pct,
                    max_strikes=self.max_strikes,
                    min_strikes=self.min_strikes,
                )
                if not chain:
                    logger.warning(f"[Constituent] {sym} 精简采集为空")
                    result[sym] = {'error': 'empty_chain'}
                    continue

                spot = self._get_spot(sym)
                result[sym] = {
                    'spot': spot,
                    'expiry': self._get_expiry(sym),
                    'key_levels': key_levels or {},
                    'strikes': sorted(chain.keys()),
                    'strikes_count': len(chain),
                    'chain': chain,
                }
                logger.info(f"[Constituent] {sym} 精简完成: "
                            f"{len(chain)} strikes, spot=${spot:.2f}")
            except Exception as e:
                logger.error(f"[Constituent] {sym} 精简采集失败: {e}")
                result[sym] = {'error': str(e)[:200]}

        return result

    # ────────────────────────────────────────────── #
    #  关键位计算（复用现有因子计算器）
    # ────────────────────────────────────────────── #

    def _compute_key_levels(self, chain: Dict[float, Dict],
                            spot: float) -> Dict[str, Optional[float]]:
        """从全链计算关键位"""
        from .factors.max_pain import MaxPainCalculator
        from .factors.gamma_exposure import GammaExposureCalculator

        levels: Dict[str, Optional[float]] = {
            'max_pain': None, 'call_wall': None,
            'put_wall': None, 'gamma_flip': None,
        }

        try:
            mp = MaxPainCalculator().calculate(spot, chain)
            levels['max_pain'] = mp.get('max_pain')
        except Exception as e:
            logger.warning(f"[Constituent] MaxPain 计算失败: {e}")

        try:
            gex = GammaExposureCalculator().calculate(spot, chain)
            levels['gamma_flip'] = gex.get('flip_price')
        except Exception as e:
            logger.warning(f"[Constituent] GEX 计算失败: {e}")

        # Call/Put Wall: OI × |Delta| 最大的行权价（与老系统 individual_analyzer 一致）
        try:
            call_wall, call_wall_score = 0.0, -1.0
            put_wall, put_wall_score = 0.0, -1.0
            for strike, data in chain.items():
                c = data.get('call', {})
                p = data.get('put', {})
                c_oi = c.get('open_interest', 0) or 0
                c_delta = abs(c.get('delta', 0) or 0)
                p_oi = p.get('open_interest', 0) or 0
                p_delta = abs(p.get('delta', 0) or 0)
                if c_oi > 0 and c_delta > 0 and c_oi * c_delta > call_wall_score:
                    call_wall, call_wall_score = strike, c_oi * c_delta
                if p_oi > 0 and p_delta > 0 and p_oi * p_delta > put_wall_score:
                    put_wall, put_wall_score = strike, p_oi * p_delta
            if call_wall_score > 0:
                levels['call_wall'] = call_wall
            if put_wall_score > 0:
                levels['put_wall'] = put_wall
        except Exception as e:
            logger.warning(f"[Constituent] Wall 计算失败: {e}")

        return levels

    # ────────────────────────────────────────────── #
    #  缓存（仅关键位 + 元信息，不存全链）
    # ────────────────────────────────────────────── #

    def _cache_path(self, symbol: str) -> str:
        today = datetime.now(TZ_ET).strftime('%Y%m%d')
        return os.path.join(self.cache_dir, f"{symbol}_{today}.json")

    def _save_cache(self, symbol: str, spot: float,
                    key_levels: Dict) -> None:
        path = self._cache_path(symbol)
        data = {
            'symbol': symbol,
            'spot': spot,
            'key_levels': key_levels,
            'updated_at': datetime.now(TZ_ET).isoformat(),
        }
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info(f"[Constituent] 关键位缓存已保存: {path}")
        except Exception as e:
            logger.warning(f"[Constituent] 缓存保存失败 {path}: {e}")

    def _load_cache(self, symbol: str) -> Optional[Dict]:
        path = self._cache_path(symbol)
        if not os.path.exists(path):
            logger.info(f"[Constituent] 无当日关键位缓存: {path}")
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"[Constituent] 缓存读取失败 {path}: {e}")
            return None

    # ────────────────────────────────────────────── #
    #  辅助
    # ────────────────────────────────────────────── #

    def _get_spot(self, symbol: str) -> float:
        """获取现货价（失败返回 0）"""
        try:
            q = self.provider.get_quote(f"{symbol}.US")
            return float(q.get('price', 0) or 0)
        except Exception:
            return 0.0

    def _get_expiry(self, symbol: str) -> str:
        """获取最近到期日字符串（失败返回 ''）"""
        try:
            expiries = self.provider.quote_ctx.option_chain_expiry_date_list(
                f"{symbol}.US")
            if not expiries:
                return ''
            return str(self.provider._select_expiry(expiries))
        except Exception:
            return ''
