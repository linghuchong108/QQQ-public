# -*- coding: utf-8 -*-
"""
NVDA 专属数据抓取器 - LongBridge (USOption LV1)

能力边界（已实测确认，2026-08-18）：
- 股票行情: last/open/high/low/prev_close/volume/turnover（无 bid/ask）
- 期权行情: last/open/high/low/prev_close/volume/OI/IV/expiry/strike（无 bid/ask、无 greeks）
- 希腊字母 → Black-Scholes 本地计算（bs.py），数据源不提供
- 抓取范围: DTE <= 60（Boss 决策），跳过已过期
- 限流: 500/批；301607(每分钟总量) 等 60s；301606(频率) 等 10s
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from longbridge.openapi import AdjustType, Config, Period, QuoteContext

from .bs import bs_greeks
from .config import WORKSPACE, load_config

TZ_ET = ZoneInfo("America/New_York")
ENV_PATH = os.path.join(WORKSPACE, ".env")

BATCH_SIZE = 500
RETRY_301607_WAIT = 60  # 每分钟总量限制
RETRY_301606_WAIT = 10  # 频率限制


def _load_env() -> None:
    """加载工作区 .env 中的 LONGPORT 密钥到环境变量。"""
    if not os.path.exists(ENV_PATH):
        return
    with open(ENV_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if "LONGPORT" in k or "FEISHU" in k:
                    os.environ.setdefault(k.strip(), v)


def _to_date(x: Any) -> date:
    if isinstance(x, date):
        return x
    s = str(x).strip()
    return datetime.strptime(s[:10], "%Y-%m-%d").date()


class NvdaDataFetcher:
    def __init__(self, cfg: Optional[Dict[str, Any]] = None):
        self.cfg = cfg or load_config()
        self.symbol = self.cfg["symbol"]
        self.symbol_us = f"{self.symbol}.US"
        self.rate = float(self.cfg.get("risk_free_rate", 0.05))
        self.ctx: Optional[QuoteContext] = None

    # ───────────────────────────────────────────── #
    #  连接
    # ───────────────────────────────────────────── #
    def connect(self) -> bool:
        try:
            _load_env()
            self.ctx = QuoteContext(Config.from_apikey_env())
            return True
        except Exception as e:
            print(f"❌ LongBridge 连接失败: {e}", flush=True)
            return False

    def close(self) -> None:
        try:
            if self.ctx is not None:
                self.ctx.close()
        except Exception:
            pass

    # ───────────────────────────────────────────── #
    #  主入口：完整快照
    # ───────────────────────────────────────────── #
    def fetch_snapshot(self) -> Dict[str, Any]:
        if self.ctx is None:
            raise RuntimeError("未连接 LongBridge，先调用 connect()")
        max_dte = int(self.cfg.get("fetch_max_dte", 60))
        spot = self._fetch_spot()
        indicators = self._fetch_indicators(spot)
        contracts = self._fetch_chain(spot["last"], max_dte)
        now_et = datetime.now(TZ_ET)
        return {
            "symbol": self.symbol_us,
            "fetch_time": now_et.strftime("%Y-%m-%d %H:%M:%S ET"),
            "data_source": "longbridge_usoption_lv1",
            "max_dte": max_dte,
            "spot": spot,
            "indicators": indicators,
            "contracts": contracts,
        }

    # ───────────────────────────────────────────── #
    #  股票行情
    # ───────────────────────────────────────────── #
    def _fetch_spot(self) -> Dict[str, Any]:
        q = self.ctx.quote([self.symbol_us])[0]
        ts = getattr(q, "timestamp", None)
        ts_str = ts.strftime("%Y-%m-%d %H:%M:%S ET") if hasattr(ts, "strftime") else str(ts)
        return {
            "last": float(q.last_done or 0.0),
            "open": float(getattr(q, "open", 0.0) or 0.0),
            "high": float(getattr(q, "high", 0.0) or 0.0),
            "low": float(getattr(q, "low", 0.0) or 0.0),
            "prev_close": float(getattr(q, "prev_close", 0.0) or 0.0),
            "volume": int(getattr(q, "volume", 0) or 0),
            "turnover": float(getattr(q, "turnover", 0.0) or 0.0),
            "timestamp": ts_str,
        }

    # ───────────────────────────────────────────── #
    #  技术指标: VWAP / EMA20 / EMA50 / ATR14 / 均量 / 相对量
    # ───────────────────────────────────────────── #
    def _fetch_indicators(self, spot: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "vwap": None, "ema20": None, "ema50": None, "atr14": None,
            "avg_volume_20": None, "rel_volume": None,
        }
        # 日 K（260 根 ≈ 1 年，供 EMA/ATR/均量 + 未来 IV Rank 用）
        try:
            bars = self.ctx.candlesticks(
                self.symbol_us, period=Period.Day, count=260, adjust_type=AdjustType.NoAdjust
            )
            bars = sorted(bars, key=lambda b: b.timestamp)  # 升序
        except Exception as e:
            print(f"⚠️ 日K获取失败: {e}", flush=True)
            bars = []

        if bars:
            closes = [float(b.close) for b in bars]
            out["ema20"] = self._ema(closes, 20)
            out["ema50"] = self._ema(closes, 50)
            out["atr14"] = self._atr(bars, 14)
            vols = [int(b.volume or 0) for b in bars]
            out["avg_volume_20"] = sum(vols[-20:]) / 20.0

        # 今日 1 分钟 K → VWAP（盘前可能为空，自动降级）
        try:
            min_bars = self.ctx.realtime_candlesticks(self.symbol_us, period=Period.Min_1, count=390)
        except Exception:
            min_bars = []
        if min_bars:
            sum_pv = 0.0
            sum_v = 0.0
            for b in min_bars:
                v = float(b.volume or 0.0)
                if v > 0:
                    sum_pv += (float(b.high) + float(b.low) + float(b.close)) / 3.0 * v
                    sum_v += v
            if sum_v > 0:
                out["vwap"] = sum_pv / sum_v

        if out["avg_volume_20"] and spot["volume"] > 0:
            out["rel_volume"] = spot["volume"] / out["avg_volume_20"]
        return out

    @staticmethod
    def _ema(values: List[float], n: int) -> Optional[float]:
        if len(values) < n:
            return None
        k = 2.0 / (n + 1.0)
        ema = sum(values[:n]) / n
        for v in values[n:]:
            ema = v * k + ema * (1.0 - k)
        return ema

    @staticmethod
    def _atr(bars: List[Any], n: int) -> Optional[float]:
        if len(bars) < n + 1:
            return None
        trs = []
        for i in range(1, len(bars)):
            h, l, pc = float(bars[i].high), float(bars[i].low), float(bars[i - 1].close)
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        # Wilder 平滑
        atr = sum(trs[:n]) / n
        for tr in trs[n:]:
            atr = (atr * (n - 1) + tr) / n
        return atr

    # ───────────────────────────────────────────── #
    #  期权链（DTE <= max_dte）
    # ───────────────────────────────────────────── #
    def _fetch_chain(self, spot: float, max_dte: int) -> List[Dict[str, Any]]:
        today = datetime.now(TZ_ET).date()
        # 1) 到期日列表
        try:
            exps = self.ctx.option_chain_expiry_date_list(self.symbol_us)
        except Exception as e:
            print(f"❌ 到期日列表失败: {e}", flush=True)
            return []
        target: List[date] = []
        for e in exps:
            d = _to_date(e)
            dte = (d - today).days
            if 0 <= dte <= max_dte:
                target.append(d)
        if not target:
            print(f"⚠️ 无 DTE∈[0,{max_dte}] 的到期日", flush=True)
            return []

        # 2) 每个到期日的合约 symbol 清单
        all_symbols: List[str] = []
        meta: Dict[str, tuple] = {}  # symbol -> (strike, cp, expiry, dte)
        for exp in target:
            dte = (exp - today).days
            try:
                info = self.ctx.option_chain_info_by_date(self.symbol_us, exp)
            except Exception as e:
                print(f"⚠️ 到期日 {exp} 合约清单失败: {e}", flush=True)
                continue
            for sp in info:
                price = float(getattr(sp, "price", 0.0) or getattr(sp, "strike_price", 0.0) or 0.0)
                csym = getattr(sp, "call_symbol", None)
                psym = getattr(sp, "put_symbol", None)
                if csym:
                    all_symbols.append(csym)
                    meta[csym] = (price, "call", str(exp), dte)
                if psym:
                    all_symbols.append(psym)
                    meta[psym] = (price, "put", str(exp), dte)

        # 3) 批量行情（限流处理）
        quotes = self._fetch_quotes(all_symbols)

        # 4) 组装 + BS 希腊字母
        contracts: List[Dict[str, Any]] = []
        for q in quotes:
            sym = q.symbol
            if sym not in meta:
                continue
            strike, cp, exp_str, dte = meta[sym]
            iv = float(getattr(q, "implied_volatility", 0.0) or 0.0)
            g = bs_greeks(spot, strike, max(dte, 0) / 365.0, self.rate, iv, cp) if iv > 0 else None
            contracts.append({
                "symbol": sym,
                "strike": strike,
                "cp": cp,
                "expiry": exp_str,
                "dte": dte,
                "last": float(getattr(q, "last_done", 0.0) or 0.0),
                "volume": int(getattr(q, "volume", 0) or 0),
                "open_interest": int(getattr(q, "open_interest", 0) or 0),
                "iv": iv,
                "delta": g["delta"] if g else None,
                "gamma": g["gamma"] if g else None,
                "theta": g["theta"] if g else None,
                "vega": g["vega"] if g else None,
                "greeks_source": "black_scholes" if g else None,
            })
        return contracts

    def _fetch_quotes(self, all_symbols: List[str]) -> List[Any]:
        all_quotes: List[Any] = []
        total = len(all_symbols)
        n_batches = (total + BATCH_SIZE - 1) // BATCH_SIZE
        for i in range(0, total, BATCH_SIZE):
            batch = all_symbols[i:i + BATCH_SIZE]
            batch_no = i // BATCH_SIZE + 1
            for attempt in range(3):
                try:
                    qs = self.ctx.option_quote(batch)
                    all_quotes.extend(qs)
                    if n_batches > 1:
                        print(f"   [{batch_no}/{n_batches}] {len(qs)} 条行情", flush=True)
                    break
                except Exception as e:
                    err = str(e)
                    if "301607" in err and attempt < 2:
                        print(f"   [{batch_no}/{n_batches}] 301607 限流，等 {RETRY_301607_WAIT}s...", flush=True)
                        time.sleep(RETRY_301607_WAIT)
                    elif "301606" in err and attempt < 2:
                        print(f"   [{batch_no}/{n_batches}] 301606 限流，等 {RETRY_301606_WAIT}s...", flush=True)
                        time.sleep(RETRY_301606_WAIT)
                    else:
                        print(f"   [{batch_no}/{n_batches}] 批失败: {e}", flush=True)
                        break
            time.sleep(1)  # 批间喘息
        return all_quotes

    # ───────────────────────────────────────────── #
    #  快照落盘 / 读取
    # ───────────────────────────────────────────── #
    def save_snapshot(self, snapshot: Dict[str, Any]) -> str:
        today = datetime.now(TZ_ET).strftime("%Y%m%d")
        path = os.path.join(self.cfg["paths"]["cache_dir"], f"{self.symbol}_{today}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, ensure_ascii=False, indent=2)
        return path

    def load_cache(self, date_str: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """读取本模块快照缓存；date_str=None 时取最近一份。"""
        cache_dir = self.cfg["paths"]["cache_dir"]
        if not os.path.isdir(cache_dir):
            return None
        if date_str:
            files = [os.path.join(cache_dir, f"{self.symbol}_{date_str}.json")]
        else:
            files = sorted(
                os.path.join(cache_dir, f)
                for f in os.listdir(cache_dir)
                if f.startswith(f"{self.symbol}_") and f.endswith(".json")
            )
            files = files[::-1]  # 最新在前
        for p in files:
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
        return None

    # ───────────────────────────────────────────── #
    #  旧版缓存转换（option_chain_analytics 格式，供离线验证）
    # ───────────────────────────────────────────── #
    @staticmethod
    def from_legacy_cache(legacy_path: str, cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        cfg = cfg or load_config()
        with open(legacy_path, "r", encoding="utf-8") as f:
            d = json.load(f)
        spot = float(d.get("spot_price", 0.0) or 0.0)
        today = datetime.now(TZ_ET).date()
        contracts = []
        for c in d.get("contracts", []):
            exp = str(c.get("expiry", ""))[:10]
            try:
                dte = (datetime.strptime(exp, "%Y-%m-%d").date() - today).days
            except Exception:
                dte = -1
            strike = float(c.get("strike", 0.0) or 0.0)
            iv = float(c.get("iv", 0.0) or 0.0)
            cp = c.get("cp", "")
            rate = float(cfg.get("risk_free_rate", 0.05))
            g = bs_greeks(spot, strike, max(dte, 0) / 365.0, rate, iv, cp) if iv > 0 and dte >= 0 else None
            contracts.append({
                "symbol": c.get("symbol", ""),
                "strike": strike,
                "cp": cp,
                "expiry": exp,
                "dte": dte,
                "last": float(c.get("last", 0.0) or 0.0),
                "volume": int(c.get("volume", 0) or 0),
                "open_interest": int(c.get("open_interest", 0) or 0),
                "iv": iv,
                "delta": g["delta"] if g else None,
                "gamma": g["gamma"] if g else None,
                "theta": g["theta"] if g else None,
                "vega": g["vega"] if g else None,
                "greeks_source": "black_scholes" if g else None,
            })
        return {
            "symbol": d.get("symbol", "NVDA.US"),
            "fetch_time": d.get("fetch_time", "legacy"),
            "data_source": "legacy_cache",
            "max_dte": max((c["dte"] for c in contracts), default=0),
            "spot": {
                "last": spot, "open": 0.0, "high": 0.0, "low": 0.0,
                "prev_close": 0.0, "volume": 0, "turnover": 0.0, "timestamp": "",
            },
            "indicators": {"vwap": None, "ema20": None, "ema50": None,
                           "atr14": None, "avg_volume_20": None, "rel_volume": None},
            "contracts": contracts,
        }
