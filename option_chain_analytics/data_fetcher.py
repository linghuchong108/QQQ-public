#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
期权链数据获取器 - LongBridge API (v3)
获取纳指前十期权链数据并缓存

核心发现：
- 301607 是「每分钟合约请求总量」限制，不是单次500上限
- 减小batch_size没用，需要等60秒让滑动窗口过期
- SDK处理301606(频率)，但不处理301607(每分钟总量)
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, date
from typing import Optional, Dict, List
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

TZ_ET = ZoneInfo("America/New_York")
from longbridge.openapi import QuoteContext, Config


@dataclass
class OptionContract:
    symbol: str
    strike: float
    cp: str
    bid: float = 0.0
    ask: float = 0.0
    last: float = 0.0
    volume: int = 0
    open_interest: int = 0
    iv: float = 0.0
    delta: float = 0.0
    gamma: float = 0.0
    theta: float = 0.0
    vega: float = 0.0
    expiry: str = ""


@dataclass
class StockOptionChain:
    symbol: str
    spot_price: float
    expiry: str
    fetch_time: str
    contracts: List[OptionContract] = field(default_factory=list)


# ── spot_price 合理性阈值 ──
# symbol → (min_price, max_price)，超出则判定为异常
SPOT_PRICE_BOUNDS: Dict[str, tuple] = {
    'QQQ.US':   (300.0, 1200.0),
    'NVDA.US':  (50.0, 500.0),
    'AAPL.US':  (100.0, 500.0),
    'MSFT.US':  (200.0, 700.0),
    'AMZN.US':  (100.0, 400.0),
    'MU.US':    (200.0, 1500.0),
    'AMD.US':   (50.0, 800.0),
    'GOOGL.US': (100.0, 500.0),
    'TSLA.US':  (100.0, 700.0),
    'GOOG.US':  (100.0, 500.0),
    'AVGO.US':  (100.0, 700.0),
}

# 偏离缓存超过此比例视为异常
SPOT_CACHE_DEVIATION_THRESHOLD = 0.20  # 20%


class DataFetcher:
    SYMBOLS = ["QQQ.US", "NVDA.US", "AAPL.US", "MSFT.US", "AMZN.US", "MU.US",
               "AMD.US", "GOOGL.US", "TSLA.US", "GOOG.US", "AVGO.US"]

    def __init__(self, cache_dir: str = None):
        self.cache_dir = cache_dir or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "cache")
        os.makedirs(self.cache_dir, exist_ok=True)
        self.quote_ctx: Optional[QuoteContext] = None
        self.connected = False
        self.batch_size = 500  # 官方单次上限

    def connect(self) -> bool:
        try:
            env_path = "D:/.env"
            if os.path.exists(env_path):
                with open(env_path, encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if line and '=' in line and not line.startswith('#'):
                            k, v = line.split('=', 1)
                            v = v.strip('"').strip("'")
                            if 'LONGPORT' in k:
                                os.environ[k] = v
            config = Config.from_apikey_env()
            self.quote_ctx = QuoteContext(config)
            self.connected = True
            print(" LongBridge API connected", flush=True)
            return True
        except Exception as e:
            print(f" Connection failed: {e}", flush=True)
            return False

    def fetch_all(self, max_expiry_days: int = 5) -> tuple:
        """
        获取所有symbol的期权链数据。
        返回 (stock_chains, qqq_chain)：
          - stock_chains: 前十权重股 dict (不含QQQ)
          - qqq_chain: QQQ的StockOptionChain，获取失败则为None
        """
        if not self.connected:
            print(" Not connected", flush=True)
            return {}, None

        all_results = {}
        total = len(self.SYMBOLS)
        for idx, sym in enumerate(self.SYMBOLS):
            print(f"\n[{idx+1}/{total}] {sym}", flush=True)
            try:
                chain = self.fetch_single(sym, max_expiry_days)
                if chain:
                    all_results[sym.replace('.US', '')] = chain
                    print(f"   OK {len(chain.contracts)} contracts", flush=True)
            except Exception as e:
                print(f"   FAIL {e}", flush=True)

        # 分离QQQ和权重股
        qqq_chain = all_results.pop('QQQ', None)
        return all_results, qqq_chain

    def fetch_single(self, symbol: str, max_expiry_days: int = 5) -> Optional[StockOptionChain]:
        now_et = datetime.now(TZ_ET)
        today = date.today()

        # 1. 现价
        spot = 0.0
        try:
            quotes = self.quote_ctx.quote([symbol])
            if quotes:
                spot = float(quotes[0].last_done)
        except Exception:
            pass

        # 1.5 合理性校验
        spot, spot_warnings = self._validate_spot_price(symbol, spot)
        for w in spot_warnings:
            print(f"   ⚠️ {w}", flush=True)

        # 2. 到期日列表
        try:
            expiry_dates = self.quote_ctx.option_chain_expiry_date_list(symbol)
        except Exception as e:
            print(f"   Expiry list failed: {e}", flush=True)
            return None

        # 3. 筛选到期日
        target_expiries = []
        for exp in expiry_dates:
            exp_date = datetime.strptime(str(exp), '%Y-%m-%d').date() if isinstance(exp, str) else exp
            if 0 <= (exp_date - today).days <= max_expiry_days:
                target_expiries.append(exp_date)

        if not target_expiries:
            print(f"   No expiry within {max_expiry_days}d", flush=True)
            return None

        # 4. 收集所有到期日的合约symbol
        all_symbols = []
        strike_map = {}
        nearest_expiry = str(target_expiries[0])

        for exp_date in target_expiries:
            try:
                chain_info = self.quote_ctx.option_chain_info_by_date(symbol, exp_date)
                exp_str = str(exp_date)
                for sp in chain_info:
                    csym = getattr(sp, 'call_symbol', None)
                    psym = getattr(sp, 'put_symbol', None)
                    price = float(getattr(sp, 'price', 0) or getattr(sp, 'strike_price', 0) or 0)
                    if csym:
                        all_symbols.append(csym)
                        strike_map[csym] = (price, 'call', exp_str)
                    if psym:
                        all_symbols.append(psym)
                        strike_map[psym] = (price, 'put', exp_str)
            except Exception as e:
                print(f"   Chain {exp_date} failed: {e}", flush=True)

        if not all_symbols:
            return None

        # 5. 批量获取期权快照
        all_quotes = self._fetch_quotes(all_symbols)

        # 6. 构建合约列表
        contracts = []
        for q in all_quotes:
            sym = q.symbol
            if sym in strike_map:
                strike, cp, exp_str = strike_map[sym]
            else:
                strike, cp = self._parse_option_symbol(sym)
                exp_str = self._extract_expiry(sym)
                if strike <= 0:
                    continue

            contracts.append(OptionContract(
                symbol=sym, strike=strike, cp=cp,
                last=float(getattr(q, 'last_done', 0) or 0),
                volume=int(getattr(q, 'volume', 0) or 0),
                open_interest=int(getattr(q, 'open_interest', 0) or 0),
                iv=float(getattr(q, 'implied_volatility', 0) or 0),
                delta=float(getattr(q, 'delta', 0) or 0),
                gamma=float(getattr(q, 'gamma', 0) or 0),
                theta=float(getattr(q, 'theta', 0) or 0),
                vega=float(getattr(q, 'vega', 0) or 0),
                expiry=exp_str,
            ))

        if not contracts:
            return None

        chain_obj = StockOptionChain(
            symbol=symbol, spot_price=spot,
            expiry=nearest_expiry,
            fetch_time=now_et.strftime('%Y-%m-%d %H:%M:%S ET'),
            contracts=contracts,
        )
        self._save_cache(chain_obj)
        return chain_obj

    def _fetch_quotes(self, all_symbols: List[str]) -> list:
        """每批500，301607直接等60秒重试（不减半，没用）"""
        all_quotes = []
        total = len(all_symbols)
        n_batches = (total + self.batch_size - 1) // self.batch_size

        for i in range(0, total, self.batch_size):
            batch = all_symbols[i:i + self.batch_size]
            batch_num = i // self.batch_size + 1

            for attempt in range(3):
                try:
                    quotes = self.quote_ctx.option_quote(batch)
                    all_quotes.extend(quotes)
                    if n_batches > 1:
                        print(f"   [{batch_num}/{n_batches}] {len(quotes)} quotes", flush=True)
                    break
                except Exception as e:
                    err = str(e)
                    if '301607' in err and attempt < 2:
                        print(f"   [{batch_num}/{n_batches}] 301607, wait 60s...", flush=True)
                        time.sleep(60)
                    elif '301606' in err and attempt < 2:
                        print(f"   [{batch_num}/{n_batches}] 301606, wait 10s...", flush=True)
                        time.sleep(10)
                    else:
                        print(f"   [{batch_num}/{n_batches}] failed: {e}", flush=True)
                        break

        return all_quotes

    @staticmethod
    def _parse_option_symbol(sym: str) -> tuple:
        try:
            s = sym.replace('.US', '')
            cp_pos = -1
            for i in range(len(s) - 1, -1, -1):
                if s[i] in ('C', 'P'):
                    cp_pos = i
                    break
            if cp_pos < 0:
                return (0.0, '')
            cp = 'call' if s[cp_pos] == 'C' else 'put'
            strike_str = s[cp_pos + 1:]
            if not strike_str.isdigit():
                return (0.0, '')
            return (int(strike_str) / 1000.0, cp)
        except Exception:
            return (0.0, '')

    @staticmethod
    def _extract_expiry(sym: str) -> str:
        try:
            s = sym.replace('.US', '')
            cp_pos = -1
            for i in range(len(s) - 1, -1, -1):
                if s[i] in ('C', 'P'):
                    cp_pos = i
                    break
            if cp_pos < 6:
                return ""
            ds = s[cp_pos - 6:cp_pos]
            if not ds.isdigit():
                return ""
            return f"20{ds[:2]}-{ds[2:4]}-{ds[4:6]}"
        except Exception:
            return ""

    def _validate_spot_price(self, symbol: str, spot: float) -> tuple:
        """
        校验 spot_price 合理性。
        返回 (validated_spot, warnings)。
        若校验失败返回 0.0，调用方应跳过或使用 fallback。
        """
        warnings = []

        # 基础：正数
        if spot <= 0:
            warnings.append(f"{symbol} spot_price={spot} <= 0，API返回异常")
            return 0.0, warnings

        # 绝对范围检查
        bounds = SPOT_PRICE_BOUNDS.get(symbol)
        if bounds:
            lo, hi = bounds
            if spot < lo or spot > hi:
                warnings.append(
                    f"{symbol} spot_price={spot:.2f} 超出合理范围 [{lo:.0f}, {hi:.0f}]，"
                    f"疑似API数据异常"
                )
                # 尝试用缓存 fallback
                cached_spot = self._get_cached_spot(symbol)
                if cached_spot > 0:
                    deviation = abs(cached_spot - spot) / cached_spot
                    if deviation < SPOT_CACHE_DEVIATION_THRESHOLD:
                        # 偏差不大，可能是区间边界问题，保留API值但标记警告
                        warnings.append(
                            f"  但与缓存值${cached_spot:.2f}偏差仅{deviation:.1%}，保留API值"
                        )
                    else:
                        # 偏差过大，使用缓存值
                        warnings.append(
                            f"  与缓存值${cached_spot:.2f}偏差{deviation:.1%}，"
                            f"回退到缓存值"
                        )
                        return cached_spot, warnings
                else:
                    # 无缓存，返回0让调用方处理
                    warnings.append(f"  无缓存可回退，跳过{symbol}")
                    return 0.0, warnings

        # 与缓存交叉验证（对所有symbol生效）
        if spot > 0:
            cached_spot = self._get_cached_spot(symbol)
            if cached_spot > 0:
                deviation = abs(cached_spot - spot) / cached_spot
                if deviation > SPOT_CACHE_DEVIATION_THRESHOLD:
                    warnings.append(
                        f"{symbol} spot_price={spot:.2f} 与缓存值${cached_spot:.2f}"
                        f"偏差{deviation:.1%}，使用缓存值"
                    )
                    return cached_spot, warnings

        return spot, warnings

    def _get_cached_spot(self, symbol: str) -> float:
        """从最近缓存获取 spot_price 作为 fallback"""
        from datetime import timedelta
        sym = symbol.replace('.US', '')
        # 尝试今天和昨天的缓存
        for delta in range(0, 3):
            d = (datetime.now(TZ_ET) - timedelta(days=delta)).strftime('%Y%m%d')
            path = os.path.join(self.cache_dir, f"{sym}_{d}.json")
            if os.path.exists(path):
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                        cached = float(data.get('spot_price', 0))
                        if cached > 0:
                            return cached
                except Exception:
                    pass
        return 0.0

    def _save_cache(self, chain: StockOptionChain):
        today = datetime.now(TZ_ET).strftime('%Y%m%d')
        filepath = os.path.join(self.cache_dir, f"{chain.symbol.replace('.US','')}_{today}.json")
        data = {
            'symbol': chain.symbol, 'spot_price': chain.spot_price,
            'expiry': chain.expiry, 'fetch_time': chain.fetch_time,
            'contracts': [
                {'symbol': c.symbol, 'strike': c.strike, 'cp': c.cp,
                 'bid': c.bid, 'ask': c.ask, 'last': c.last,
                 'volume': c.volume, 'open_interest': c.open_interest,
                 'iv': c.iv, 'delta': c.delta, 'gamma': c.gamma,
                 'theta': c.theta, 'vega': c.vega, 'expiry': c.expiry}
                for c in chain.contracts
            ]
        }
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def load_cache(self, symbol: str, date_str: str = None) -> Optional[StockOptionChain]:
        if date_str is None:
            date_str = datetime.now(TZ_ET).strftime('%Y%m%d')
        filepath = os.path.join(self.cache_dir, f"{symbol.replace('.US','')}_{date_str}.json")
        if not os.path.exists(filepath):
            return None
        with open(filepath, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return StockOptionChain(
            symbol=data['symbol'], spot_price=data['spot_price'],
            expiry=data['expiry'], fetch_time=data['fetch_time'],
            contracts=[OptionContract(**c) for c in data.get('contracts', [])],
        )
