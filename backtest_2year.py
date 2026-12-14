# -*- coding: utf-8 -*-
"""
QQQ 0DTE 双路径突破策略 - 2年回测引擎
基于 live_trader.py v6.2 策略逻辑，使用554天1分钟K线数据

策略信号：
1. Classic突破 (LB3): 价格突破近N根K线高/低点 + 量能确认 + 预加载滤镜
2. Accelerated突破 (LB2): 更短窗口突破
3. 衰竭反转: 从高点跌0.12%后反弹0.06%做多，反之做空
4. 前置突破(Pre-breakout): 实时价格突破即触发（仓位减半）
5. 慢趋势(Slow Trend): 连续同向K线 + VWAP确认

市场状态自适应：trending / neutral / choppy
"""
import os, sys, json, math, time
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from typing import Optional, Dict, List, Tuple

# 确保UTF-8输出
sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np

# ────────────────────────────────────────────
# 时区工具
# ────────────────────────────────────────────
# 北京时间 = UTC+8
TZ_BEIJING = timezone(timedelta(hours=8))

# 美国东部时间 - 用pytz/zoneinfo自动处理夏令时
# EDT (夏令时 UTC-4): 3月第二个周日 ~ 11月第一个周日
# EST (冬令时 UTC-5): 其余时间
def is_edt(dt):
    """判断给定UTC日期是否在EDT（夏令时）期间"""
    year = dt.year
    # 3月第二个周日
    march_first = datetime(year, 3, 1, tzinfo=timezone.utc)
    dst_start = march_first + timedelta(days=(6 - march_first.weekday()) % 7 + 7)
    # 11月第一个周日
    nov_first = datetime(year, 11, 1, tzinfo=timezone.utc)
    dst_end = nov_first + timedelta(days=(6 - nov_first.weekday()) % 7)
    return dst_start <= dt.replace(tzinfo=timezone.utc) < dst_end

def beijing_to_et_hour_min(ts_str):
    """
    将北京时间字符串转为美东时间的(小时, 分钟)元组
    ts_str: "2024-06-21 21:30:00" 格式
    """
    dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
    dt_utc = dt.replace(tzinfo=TZ_BEIJING).astimezone(timezone.utc)
    offset = -4 if is_edt(dt_utc) else -5
    et_dt = dt_utc + timedelta(hours=offset)
    return et_dt.hour, et_dt.minute

def beijing_to_et_date(ts_str):
    """将北京时间字符串转为美东交易日期字符串"""
    # 用完整时间戳转换，不能只用日期部分
    dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
    dt_utc = dt.replace(tzinfo=TZ_BEIJING).astimezone(timezone.utc)
    offset = -4 if is_edt(dt_utc) else -5
    et_dt = dt_utc + timedelta(hours=offset)
    # 如果ET时间在凌晨0-4点，属于前一个交易日（因为北京时间晚上=ET早上）
    if et_dt.hour < 4:
        et_dt = et_dt - timedelta(days=1)
    return et_dt.strftime("%Y-%m-%d")

def et_minutes_to_hm(minutes):
    """ET分钟数转 HH:MM 字符串"""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"

# ────────────────────────────────────────────
# 期权定价模拟器
# ────────────────────────────────────────────
class OptionSimulator:
    """0DTE期权定价器 - Black-Scholes模型"""

    IV_0DTE = 0.35  # 0DTE期权隐含波动率假设35%
    RISK_FREE = 0.05  # 无风险利率5%

    def _norm_cdf(self, x):
        """标准正态累积分布函数（Abramowitz近似）"""
        a1, a2, a3, a4, a5 = 0.254829592, -0.284496736, 1.421413741, -1.453152027, 1.061405429
        p = 0.3275911
        sign = 1 if x >= 0 else -1
        x = abs(x) / math.sqrt(2)
        t = 1.0 / (1.0 + p * x)
        y = 1.0 - (((((a5 * t + a4) * t) + a3) * t + a2) * t + a1) * t * math.exp(-x * x)
        return 0.5 * (1.0 + sign * y)

    def _norm_pdf(self, x):
        """标准正态概率密度函数"""
        return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)

    def bs_price(self, S, K, T, cp, iv=None, r=None):
        """Black-Scholes期权定价
        S: 标的价格, K: 行权价, T: 到期时间(年), cp: 'call'/'put'
        iv: 隐含波动率, r: 无风险利率
        """
        if iv is None:
            iv = self.IV_0DTE
        if r is None:
            r = self.RISK_FREE
        if S <= 0 or K <= 0 or T <= 0:
            return max(0.01, max(0, S - K) if cp == 'call' else max(0, K - S))
        sqrt_T = math.sqrt(T)
        d1 = (math.log(S / K) + (r + 0.5 * iv * iv) * T) / (iv * sqrt_T)
        d2 = d1 - iv * sqrt_T
        if cp == 'call':
            price = S * self._norm_cdf(d1) - K * math.exp(-r * T) * self._norm_cdf(d2)
        else:
            price = K * math.exp(-r * T) * self._norm_cdf(-d2) - S * self._norm_cdf(-d1)
        return max(0.01, price)

    def bs_greeks(self, S, K, T, cp, iv=None, r=None):
        """Black-Scholes Greeks计算"""
        if iv is None:
            iv = self.IV_0DTE
        if r is None:
            r = self.RISK_FREE
        if S <= 0 or K <= 0 or T <= 0:
            return {'delta': 0.5, 'gamma': 0.01, 'theta': -0.01}
        sqrt_T = math.sqrt(T)
        d1 = (math.log(S / K) + (r + 0.5 * iv * iv) * T) / (iv * sqrt_T)
        d2 = d1 - iv * sqrt_T
        nd1 = self._norm_pdf(d1)
        # Delta
        if cp == 'call':
            delta = self._norm_cdf(d1)
        else:
            delta = self._norm_cdf(d1) - 1
        # Gamma
        gamma = nd1 / (S * iv * sqrt_T)
        # Theta (per calendar day)
        if cp == 'call':
            theta = (-(S * nd1 * iv) / (2 * sqrt_T) - r * K * math.exp(-r * T) * self._norm_cdf(d2)) / 365
        else:
            theta = (-(S * nd1 * iv) / (2 * sqrt_T) + r * K * math.exp(-r * T) * self._norm_cdf(-d2)) / 365
        return {'delta': delta, 'gamma': gamma, 'theta': theta}

    def estimate_price(self, stock_price, strike, cp, time_to_expiry_hours):
        """用BS模型估算期权价格"""
        T = max(time_to_expiry_hours, 0.01) / (252 * 6.5)  # 转为年
        return self.bs_price(stock_price, strike, T, cp)

    def calc_greeks(self, stock_price, strike, cp, time_hours, iv=None):
        """计算Greeks"""
        T = max(time_hours, 0.01) / (252 * 6.5)  # 转为年
        return self.bs_greeks(stock_price, strike, T, cp, iv=iv)

    def update_price(self, base_price, stock_move, delta, gamma, theta, bars=1):
        """用Greeks更新期权价格（一阶近似 + Gamma二阶修正）"""
        d = delta * stock_move
        g = 0.5 * gamma * stock_move ** 2
        t = theta * bars
        return max(0.01, base_price + d + g + t)


# ────────────────────────────────────────────
# FilterEngine（预加载滤镜 + 市场状态检测）
# ────────────────────────────────────────────
class FilterEngine:
    """从 live_trader.py 提取的滤镜引擎"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.closes = []
        self.volumes = []
        self.bars = []
        self.session_high = 0
        self.session_low = 999999
        # VWAP
        self.vwap_cum_tp_vol = 0.0
        self.vwap_cum_vol = 0
        self.vwap = 0.0
        # MACD
        self.ema12 = None
        self.ema26 = None
        self.macd_line = 0.0
        self.signal_line = 0.0
        self.macd_hist = 0.0
        self._macd_bars = 0
        self._macd_line_history = []

    def reset_day(self):
        self.closes = []
        self.volumes = []
        self.bars = []
        self.session_high = 0
        self.session_low = 999999
        self.vwap_cum_tp_vol = 0.0
        self.vwap_cum_vol = 0
        self.vwap = 0.0
        self.ema12 = None
        self.ema26 = None
        self.macd_line = 0.0
        self.signal_line = 0.0
        self.macd_hist = 0.0
        self._macd_bars = 0
        self._macd_line_history = []

    def update(self, bar):
        self.bars.append(bar)
        self.closes.append(bar['close'])
        self.volumes.append(bar['volume'])
        self.session_high = max(self.session_high, bar['high'])
        self.session_low = min(self.session_low, bar['low'])
        if len(self.closes) > 500:
            self.closes = self.closes[-500:]
            self.volumes = self.volumes[-500:]
            self.bars = self.bars[-500:]

        ch = self.closes
        price = bar['close']

        # VWAP
        tp = (bar['high'] + bar['low'] + bar['close']) / 3.0
        self.vwap_cum_tp_vol += tp * bar['volume']
        self.vwap_cum_vol += bar['volume']
        self.vwap = self.vwap_cum_tp_vol / self.vwap_cum_vol if self.vwap_cum_vol > 0 else price

        # MACD
        self._macd_bars += 1
        ema12_mult = 2.0 / 13
        ema26_mult = 2.0 / 27
        signal_mult = 2.0 / 10
        if self.ema12 is None:
            self.ema12 = np.mean(ch[-12:]) if len(ch) >= 12 else price
            self.ema26 = np.mean(ch[-26:]) if len(ch) >= 26 else price
        else:
            self.ema12 = self.ema12 + ema12_mult * (price - self.ema12)
            self.ema26 = self.ema26 + ema26_mult * (price - self.ema26)
        self.macd_line = self.ema12 - self.ema26
        self._macd_line_history.append(self.macd_line)
        if len(self._macd_line_history) > 50:
            self._macd_line_history = self._macd_line_history[-50:]
        if self._macd_bars < 9:
            self.signal_line = np.mean(self._macd_line_history) if self._macd_line_history else self.macd_line
        elif self._macd_bars == 9:
            self.signal_line = np.mean(self._macd_line_history[-9:])
        else:
            self.signal_line = self.signal_line + signal_mult * (self.macd_line - self.signal_line)
        self.macd_hist = 2.0 * (self.macd_line - self.signal_line)

    def check_preloaded(self, sig_dir, regime=None):
        """检查6个预加载滤镜，返回 (all_ok, filter_dict, bonus_count)"""
        ch = self.closes
        cs = self.bars
        price = ch[-1] if ch else 0

        # SMA20
        sma20 = np.mean(ch[-20:]) if len(ch) >= 20 else None
        sma20_prev = np.mean(ch[-21:-1]) if len(ch) >= 21 else sma20
        sma20_rising = sma20 > sma20_prev if sma20 is not None and sma20_prev is not None else True
        sma20_ok = True
        if sma20 is not None:
            if sig_dir == 'call' and (price < sma20 or not sma20_rising):
                sma20_ok = False
            if sig_dir == 'put' and (price > sma20 or sma20_rising):
                sma20_ok = False

        # SMA50
        sma50 = np.mean(ch[-50:]) if len(ch) >= 50 else None
        sma50_ok = True
        if sma50 is not None:
            if sig_dir == 'call' and price < sma50:
                sma50_ok = False
            if sig_dir == 'put' and price > sma50:
                sma50_ok = False

        # Price position
        price_pos = 0.5
        if self.session_high > self.session_low:
            price_pos = (price - self.session_low) / (self.session_high - self.session_low)
        pos_ok = True
        pp_cfg = self.cfg.get('price_position', {})
        max_long = pp_cfg.get(regime or 'choppy', {}).get('max_long', 0.85)
        min_short = pp_cfg.get(regime or 'choppy', {}).get('min_short', 0.15)
        if sig_dir == 'call' and price_pos > max_long:
            pos_ok = False
        if sig_dir == 'put' and price_pos < min_short:
            pos_ok = False

        # Trend (5 bars)
        trend_ok = True
        bull = bear = 0
        if len(cs) >= 5:
            for b in cs[-5:]:
                if b['close'] >= b['open']:
                    bull += 1
                else:
                    bear += 1
            if sig_dir == 'call' and bull < 3:
                trend_ok = False
            if sig_dir == 'put' and bear < 3:
                trend_ok = False

        # VWAP
        vwap_ok = True
        if self.vwap > 0:
            if sig_dir == 'call' and price < self.vwap:
                vwap_ok = False
            if sig_dir == 'put' and price > self.vwap:
                vwap_ok = False

        # MACD
        macd_ok = True
        if self._macd_bars >= 9:
            if sig_dir == 'call' and self.macd_hist <= 0:
                macd_ok = False
            if sig_dir == 'put' and self.macd_hist >= 0:
                macd_ok = False

        if regime == 'trending':
            bonus_passed = sum([sma20_ok, sma50_ok, pos_ok, trend_ok, vwap_ok])
            all_ok = bonus_passed >= 3
        else:
            bonus_passed = sum([sma20_ok, sma50_ok, pos_ok, trend_ok, vwap_ok, macd_ok])
            all_ok = bonus_passed >= 3

        return all_ok, {
            'sma20': {'ok': sma20_ok},
            'sma50': {'ok': sma50_ok},
            'price_pos': {'ok': pos_ok},
            'trend': {'ok': trend_ok},
            'vwap': {'ok': vwap_ok},
            'macd': {'ok': macd_ok},
        }, bonus_passed

    def detect_regime(self):
        """检测市场状态：trending / neutral / choppy"""
        if len(self.bars) < 20:
            return 'neutral'
        recent = self.bars[-20:]
        recent_range = np.mean([b['high'] - b['low'] for b in recent[-5:]])
        older_range = np.mean([b['high'] - b['low'] for b in recent[:-5]])
        range_ratio = recent_range / older_range if older_range > 0 else 1.0
        bull = sum(1 for b in recent if b['close'] >= b['open'])
        consistency = max(bull, 20 - bull) / 20.0
        highs = [b['high'] for b in recent]
        lows = [b['low'] for b in recent]
        new_highs = sum(1 for i in range(1, len(highs)) if highs[i] >= max(highs[:i]))
        new_lows = sum(1 for i in range(1, len(lows)) if lows[i] <= min(lows[:i]))
        trend_strength = (new_highs + new_lows) / 19.0
        atr = np.mean([b['high'] - b['low'] for b in recent[-10:]])
        atr_pct = atr / self.closes[-1] if self.closes[-1] > 0 else 0

        trending_score = trend_strength * 0.4 + consistency * 0.3 + (1 if range_ratio > 1 else 0) * 0.3
        choppy_score = (1 - trend_strength) * 0.4 + (1 - consistency) * 0.3 + (1 if range_ratio < 1 else 0) * 0.3
        if atr_pct > 0.003:
            trending_score += 0.1
            choppy_score -= 0.1
        elif atr_pct < 0.0015:
            choppy_score += 0.15
            trending_score -= 0.15

        if trending_score > choppy_score + 0.2:
            return 'trending'
        elif choppy_score > trending_score + 0.2:
            return 'choppy'
        return 'neutral'

    def get_regime_params(self):
        """根据市场状态返回动态参数"""
        regime = self.detect_regime()
        cfg = self.cfg
        if regime == 'trending':
            return {
                'regime': 'trending', 'lookback': 3, 'pullback': True,
                'vol_mult': 0.5, 'min_body': 0.0001, 'preloaded_pass': 3,
                'gap_mult': 1.5, 'tp_partial_pct': 1.00, 'sl_pct': 0.25,
                'timeout_bars': 15, 'pos_mult': 0.7,
            }
        elif regime == 'choppy':
            return {
                'regime': 'choppy', 'lookback': 2, 'pullback': False,
                'vol_mult': 0.5, 'min_body': 0.00005, 'preloaded_pass': 3,
                'gap_mult': 2.0, 'tp_partial_pct': 0.50, 'sl_pct': 0.30,
                'timeout_bars': 15, 'pos_mult': 0.8,
            }
        else:  # neutral
            return {
                'regime': 'neutral', 'lookback': 3, 'pullback': False,
                'vol_mult': 0.5, 'min_body': 0.0001, 'preloaded_pass': 2,
                'gap_mult': 1.0, 'tp_partial_pct': 0.80, 'sl_pct': 0.25,
                'timeout_bars': 15, 'pos_mult': 0.4,
            }


# ────────────────────────────────────────────
# MicroRegimeDetector（5分钟微状态）
# ────────────────────────────────────────────
class MicroRegimeDetector:
    def __init__(self, cfg):
        self.cfg = cfg
        self.slope_threshold = cfg.get('micro_regime_mid_term_slope', 0.0005)
        self.mid_term_bars = cfg.get('micro_regime_mid_term_bars', 15)
        self._atr_cache = []
        self._vol_cache = []
        self.regime = 'micro_neutral'
        self._bars_since_start = 0

    def reset(self):
        self._atr_cache = []
        self._vol_cache = []
        self.regime = 'micro_neutral'
        self._bars_since_start = 0

    def update(self, bars, closes):
        self._bars_since_start += 1
        if len(bars) < 5 or len(closes) < 5:
            self.regime = 'micro_neutral'
            return
        if self._bars_since_start < 5:
            self.regime = 'micro_neutral'
            return

        recent_5 = bars[-5:]
        slope = (closes[-1] - closes[-5]) / 5.0 if closes[-5] > 0 else 0
        slope_norm = slope / closes[-5] if closes[-5] > 0 else 0

        recent_tr = [b['high'] - b['low'] for b in recent_5]
        atr_recent = np.mean(recent_tr)
        self._atr_cache.append(atr_recent)
        if len(self._atr_cache) > 100:
            self._atr_cache = self._atr_cache[-100:]
        atr_older = np.mean(self._atr_cache[-15:]) if len(self._atr_cache) >= 15 else atr_recent
        vol_shock = atr_recent / atr_older if atr_older > 0 else 1.0

        vol_recent = np.mean([b['volume'] for b in recent_5])
        self._vol_cache.append(vol_recent)
        if len(self._vol_cache) > 100:
            self._vol_cache = self._vol_cache[-100:]

        slope_score = min(1.0, abs(slope_norm) / (self.slope_threshold * 3))
        shock_score = min(1.0, vol_shock / 1.8)
        trending_score = slope_score * 0.5 + shock_score * 0.5

        # 中期趋势确认
        if len(closes) >= self.mid_term_bars:
            mid_slope = (closes[-1] - closes[-self.mid_term_bars]) / self.mid_term_bars
            mid_slope_norm = mid_slope / closes[-self.mid_term_bars] if closes[-self.mid_term_bars] > 0 else 0
            if abs(mid_slope_norm) > self.slope_threshold:
                self.regime = 'micro_trending'
                return

        if trending_score > 0.7:
            self.regime = 'micro_trending'
        elif trending_score < 0.3:
            self.regime = 'micro_choppy'
        else:
            self.regime = 'micro_neutral'


# ────────────────────────────────────────────
# RSI 增量计算器
# ────────────────────────────────────────────
class RSICalculator:
    def __init__(self, period=14):
        self.period = period
        self.avg_gain = None
        self.avg_loss = None
        self.prev_close = None
        self.initialized = False

    def reset(self):
        self.avg_gain = None
        self.avg_loss = None
        self.prev_close = None
        self.initialized = False

    def update(self, closes):
        """传入完整close_history，返回RSI"""
        if len(closes) < self.period + 1:
            return 50.0
        current = closes[-1]
        if not self.initialized:
            deltas = [closes[i] - closes[i-1] for i in range(1, min(self.period + 1, len(closes)))]
            gains = [max(d, 0) for d in deltas]
            losses = [max(-d, 0) for d in deltas]
            self.avg_gain = sum(gains) / self.period if gains else 0
            self.avg_loss = sum(losses) / self.period if losses else 0
            self.prev_close = closes[min(self.period, len(closes) - 1)]
            self.initialized = True
        else:
            delta = current - self.prev_close
            self.avg_gain = (self.avg_gain * (self.period - 1) + max(delta, 0)) / self.period
            self.avg_loss = (self.avg_loss * (self.period - 1) + max(-delta, 0)) / self.period
        self.prev_close = current
        if self.avg_loss == 0:
            return 100.0
        rs = self.avg_gain / self.avg_loss
        return 100 - (100 / (1 + rs))


# ────────────────────────────────────────────
# 交易记录
# ────────────────────────────────────────────
class Trade:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)
        self.exit_time = ''
        self.exit_stock = 0.0
        self.exit_opt = 0.0
        self.exit_reason = ''
        self.pnl_pct = 0.0
        self.pnl_usd = 0.0
        self.bars_held = 0
        self.peak_opt = kwargs.get('entry_opt', 0)
        self.signal_type = kwargs.get('signal_type', 'breakout')
        self.regime = kwargs.get('regime', 'neutral')
        self.score = kwargs.get('score', 0)

    def to_dict(self):
        return {
            'date': self.date, 'time_open': self.time_open,
            'time_close': self.exit_time, 'dir': self.direction,
            'entry_stock': self.entry_stock, 'exit_stock': self.exit_stock,
            'entry_opt': round(self.entry_opt, 2),
            'exit_opt': round(self.exit_opt, 2),
            'strike': self.strike,
            'pnl_pct': round(self.pnl_pct, 2),
            'pnl_usd': round(self.pnl_usd, 0),
            'bars_held': self.bars_held,
            'reason_open': self.reason_open,
            'reason_close': self.exit_reason,
            'signal_type': self.signal_type,
            'regime': self.regime,
            'score': self.score,
        }


# ────────────────────────────────────────────
# 回测引擎
# ────────────────────────────────────────────
class Backtester:
    def __init__(self, settings):
        self.settings = settings
        self.opt_sim = OptionSimulator()
        self.cfg = settings

        # Debug filter tracking
        self.debug_kills = defaultdict(int)
        self.debug_candidates = 0
        self.debug_passed = 0

        # 策略参数
        self.capital = settings.get('capital', 100000)
        self.order_pct = 8  # 回测强制8%仓位（忽略settings.json的15%）
        self.sl_pct = settings.get('sl', 0.25)
        self.tp_pct = settings.get('tp', 0.30)
        self.tp_partial_pct = settings.get('tp_partial_pct', 1.00)
        self.tp_trail_drop = settings.get('tp_trail_drop', 0.30)
        self.stock_trail_pct = settings.get('stock_trail_pct', 0.003)
        self.trail_activate = settings.get('trail_activate', 0.10)
        self.trail_drop = settings.get('trail_drop', 0.05)
        self.timeout_stage1 = settings.get('timeout_stage1_bars', 8)
        self.timeout_stage1_min = settings.get('timeout_stage1_min', 0.30)
        self.timeout_stage2 = settings.get('timeout_stage2_bars', 12)
        self.timeout_stage2_min = settings.get('timeout_stage2_min', 0.60)
        self.timeout_stage3 = settings.get('timeout_stage3_bars', 15)
        self.daily_limit = settings.get('daily_limit', 25)
        self.max_trades = settings.get('max_trades', 999)
        self.option_offset = 1.0  # 回测强制$1 OTM（忽略settings.json的3.0）
        self.contract_mult = settings.get('contract_multiplier', 100)
        self.hard_stop_pct = settings.get('hard_stop_pct', -0.80)  # 80%期权止损（很宽）
        self.realtime_stop_loss_pct = settings.get('realtime_stop_loss_pct', 26)
        self.pre_breakout_pos_mult = settings.get('pre_breakout_pos_mult', 0.5)
        self.pre_breakout_timeout_min = settings.get('pre_breakout_timeout_min', 8)

        # 策略参数 (from signal section)
        sig = settings.get('signal', {})
        self.max_gap = sig.get('max_gap', 0.005)
        self.vol_mult = sig.get('vol_mult', 0.5)
        self.min_body = sig.get('min_body', 0.0003)
        self.reversal_drop = sig.get('reversal_drop', 0.0012)
        self.reversal_bounce = sig.get('reversal_bounce', 0.0006)
        self.max_vwap_dev = sig.get('max_vwap_deviation', 0.005)
        self.min_signal_score = sig.get('min_signal_score', 60)
        self.min_signal_score_call = sig.get('min_signal_score_call', 60)
        self.min_signal_score_put = sig.get('min_signal_score_put', 50)
        self.rsi_period = sig.get('rsi_period', 14)
        self.rsi_ob = sig.get('rsi_overbought', 75)
        self.rsi_os = sig.get('rsi_oversold', 25)
        self.pre_breakout_enabled = sig.get('pre_breakout_enabled', False)
        self.slow_trend_cfg = sig.get('slow_trend', {})
        self.dynamic_threshold_cfg = sig.get('dynamic_threshold', {})

        # 价格位置配置
        self.price_position_cfg = settings.get('price_position', {
            'trending': {'max_long': 1.0, 'min_short': 0.0},
            'choppy': {'max_long': 0.95, 'min_short': 0.05},
            'neutral': {'max_long': 0.95, 'min_short': 0.05},
        })

        # 交易时间窗口
        # settings.json中时间是北京时间，回测需要ET时间
        # 夏令时: 21:35 Beijing = 09:35 ET, 03:50 Beijing = 15:50 ET
        # 冬令时: 22:35 Beijing = 09:35 ET, 04:50 Beijing = 15:50 ET
        # 直接使用ET标准时间
        self.start_et = 9 * 60 + 35   # 09:35 ET
        self.end_et = 15 * 60 + 50     # 15:50 ET
        self.no_open_after = 15 * 60 + 20  # 15:20 ET

        # FilterEngine 配置
        fe_cfg = dict(settings.get('signal', {}))
        fe_cfg['price_position'] = self.price_position_cfg
        fe_cfg['session_params'] = settings.get('session_params', {})
        self.engine = FilterEngine(fe_cfg)
        self.micro_regime = MicroRegimeDetector(fe_cfg)
        self.rsi_calc = RSICalculator(self.rsi_period)

        # 状态
        self.trades: List[Trade] = []
        self.position: Optional[Trade] = None
        self.pos_delta = 0.0
        self.pos_gamma = 0.0
        self.pos_theta = 0.0
        self.pos_current_opt = 0.0
        self.pos_peak_opt = 0.0

        # 日内统计
        self.daily_pnl = defaultdict(float)
        self.daily_trades_count = defaultdict(int)
        self.daily_wins = defaultdict(int)
        self.daily_losses_count = defaultdict(int)
        self.consecutive_losses = 0
        self.last_loss_dir = None
        self.cooldown_remaining = 0
        self.reversal_fired = defaultdict(bool)

        # 方向一致性
        self.recent_trades_dir = []
        self.recent_trades_pnl = []
        self.consecutive_dir_losses = 0
        self.daily_dir_losses = defaultdict(lambda: defaultdict(int))

        # 慢趋势状态
        self.slow_trend_active = False
        self.slow_trend_direction = None
        self.slow_trend_trade_count = 0
        self.slow_trend_consecutive_losses = 0

        # 计数
        self.total_bars_processed = 0
        self.signal_stats = defaultdict(int)
        self.regime_stats = defaultdict(int)

    def _get_strike(self, price, direction):
        offset = self.option_offset
        if direction == 'call':
            strike = math.floor(price + offset)
            if strike <= price:
                strike = int(price) + 1
        else:
            strike = math.ceil(price - offset)
            if strike >= price:
                strike = int(price) - 1
        return float(strike)

    def _make_option_price(self, stock_price, strike, cp, bars_held=0):
        remaining_min = max(1, 390 - bars_held)
        expiry_hours = remaining_min / 60
        return self.opt_sim.estimate_price(stock_price, strike, cp, expiry_hours)

    def _in_0dte_window(self, et_min):
        return self.start_et <= et_min < self.end_et

    def _can_open(self, et_min):
        if et_min >= self.no_open_after:
            return False
        if self.consecutive_losses >= 4:
            return False
        return True

    def _check_direction_consistency(self, sig_dir):
        if not self.recent_trades_dir:
            return True, '', 1.0
        last_dir = self.recent_trades_dir[-1] if self.recent_trades_dir else None
        last_pnl = self.recent_trades_pnl[-1] if self.recent_trades_pnl else 0

        # L3: 同方向连续亏损 → 递减仓位
        if sig_dir == last_dir and self.consecutive_dir_losses >= 1:
            decay = 0.5
            min_mult = 0.2
            pos_mult = max(min_mult, decay ** self.consecutive_dir_losses)
            return True, '', pos_mult

        return True, '', 1.0

    def _record_trade_result(self, direction, pnl_usd):
        self.recent_trades_dir.append(direction)
        self.recent_trades_pnl.append(pnl_usd)
        if len(self.recent_trades_dir) > 10:
            self.recent_trades_dir = self.recent_trades_dir[-10:]
            self.recent_trades_pnl = self.recent_trades_pnl[-10:]
        if pnl_usd < 0:
            if self.recent_trades_dir and len(self.recent_trades_dir) >= 2 and self.recent_trades_dir[-2] == direction:
                self.consecutive_dir_losses += 1
            else:
                self.consecutive_dir_losses = 1
        else:
            self.consecutive_dir_losses = 0

    def _calculate_signal_score(self, sig_dir, bar, vol_avg, regime, preloaded_bonus, core_ok, vwap_ok, macd_ok):
        """信号综合评分 (0-100)"""
        score = 0
        # 1. 趋势综合 (30分)
        trend_sub = min(30, int(preloaded_bonus / 6.0 * 30))
        score += trend_sub
        # 2. 量能强度 (18分)
        cur_vol = bar['volume']
        vol_ratio = cur_vol / vol_avg if vol_avg > 0 else 1.0
        vol_score = min(18, int(vol_ratio / 2.0 * 18))
        score += vol_score
        # 3. 动量确认 (14分)
        mom_score = 0
        is_bull = bar['close'] >= bar['open']
        if (sig_dir == 'call' and is_bull) or (sig_dir == 'put' and not is_bull):
            mom_score += 8
        body_pct = abs(bar['close'] - bar['open']) / bar['open'] * 100 if bar['open'] else 0
        if body_pct >= 0.1:
            mom_score += 3
        elif body_pct >= 0.05:
            mom_score += 1
        if body_pct >= 0.2:
            mom_score += 3
        score += min(14, mom_score)
        # 4. 波动率环境 (15分)
        vol_env = 8
        if len(self.engine.bars) >= 20:
            trs = [b['high'] - b['low'] for b in self.engine.bars[-20:]]
            current_atr = np.mean(trs)
            sorted_trs = sorted(trs)
            rank = sum(1 for t in sorted_trs if t <= current_atr)
            pct = rank / len(sorted_trs)
            if pct >= 0.8: vol_env = 15
            elif pct >= 0.6: vol_env = 12
            elif pct >= 0.4: vol_env = 9
            elif pct >= 0.2: vol_env = 6
            else: vol_env = 3
        score += vol_env
        # 5. 时间因子 (13分)
        time_score = 8
        score += time_score
        # 6. 宏观情绪 (10分) - 回测中设为中性
        score += 5
        return min(100, score)

    def _open_position(self, bar, direction, et_min, reason, signal_type='breakout',
                       regime='neutral', score=0, pos_mult_override=None):
        """开仓"""
        if self.position:
            return
        if not self._can_open(et_min):
            return

        stock_price = bar['close']
        strike = self._get_strike(stock_price, direction)
        opt_price = self._make_option_price(stock_price, strike, direction, 0)
        if opt_price <= 0:
            return

        # 仓位计算
        risk_amount = self.capital * self.order_pct / 100
        pos_mult = 1.0
        if pos_mult_override is not None:
            pos_mult = pos_mult_override
        elif signal_type == 'pre_breakout':
            pos_mult = self.pre_breakout_pos_mult
        elif signal_type == 'slow_trend':
            pos_mult = self.slow_trend_cfg.get('risk', {}).get('position_mult', 0.5)

        risk_amount *= pos_mult
        qty = max(1, int(risk_amount / (opt_price * self.contract_mult)))

        # 方向一致性调整
        dir_allowed, _, dir_mult = self._check_direction_consistency(direction)
        if not dir_allowed:
            return
        qty = max(1, int(qty * dir_mult))

        trade = Trade(
            date='', time_open='', direction=direction,
            entry_stock=stock_price, entry_opt=opt_price,
            strike=strike, reason_open=reason,
            open_bar_index=self.total_bars_processed,
            signal_type=signal_type, regime=regime, score=score,
        )
        trade.contracts = qty
        trade.date = bar.get('date', '')  # 设置交易日期
        self.position = trade
        self.pos_peak_opt = opt_price

        # Greeks
        remaining_hours = 6.5
        greeks = self.opt_sim.calc_greeks(stock_price, strike, direction, remaining_hours)
        self.pos_delta = greeks['delta']
        self.pos_gamma = greeks['gamma']
        self.pos_theta = greeks['theta']
        self.pos_current_opt = opt_price

        self.signal_stats[signal_type] += 1
        self.regime_stats[regime] += 1

    def _close_position(self, bar, reason, bar_index=None):
        """平仓"""
        if not self.position:
            return
        pos = self.position
        stock_price = bar['close']
        pos.exit_stock = stock_price
        pos.bars_held = (self.total_bars_processed - pos.open_bar_index) if bar_index is None else bar_index

        # 更新期权价格
        stock_move = stock_price - pos.entry_stock
        pos.exit_opt = self.pos_current_opt  # 使用BS模型计算的当前价格
        pos.exit_time = ''
        pos.exit_reason = reason
        pos.pnl_pct = (pos.exit_opt - pos.entry_opt) / pos.entry_opt * 100 if pos.entry_opt > 0 else 0
        pos.pnl_usd = (pos.exit_opt - pos.entry_opt) * self.contract_mult * pos.contracts

        self.trades.append(pos)
        date = pos.date
        self.daily_pnl[date] += pos.pnl_usd
        self.daily_trades_count[date] += 1

        if pos.pnl_usd > 0:
            self.daily_wins[date] += 1
            self.consecutive_losses = 0
        else:
            self.daily_losses_count[date] += 1
            self.consecutive_losses += 1
            self.cooldown_remaining = 1
            self.last_loss_dir = pos.direction

        self._record_trade_result(pos.direction, pos.pnl_usd)
        self.position = None

    def _manage_position(self, bar, et_min):
        """持仓管理：止损/止盈/跟踪/时间"""
        if not self.position:
            return

        pos = self.position
        stock_price = bar['close']
        stock_move = stock_price - pos.entry_stock

        # 用BS模型直接重新定价（比Greeks近似更准确）
        bars_held = self.total_bars_processed - pos.open_bar_index
        remaining_min = max(1, 390 - bars_held)
        remaining_hours = remaining_min / 60
        self.pos_current_opt = self.opt_sim.estimate_price(
            stock_price, pos.strike, pos.direction, remaining_hours
        )
        if self.pos_current_opt > self.pos_peak_opt:
            self.pos_peak_opt = self.pos_current_opt

        pnl_pct = (self.pos_current_opt - pos.entry_opt) / pos.entry_opt * 100 if pos.entry_opt > 0 else 0
        bars_held = self.total_bars_processed - pos.open_bar_index

        # 1. 硬止损（期权亏损超阈值）
        if pnl_pct <= self.hard_stop_pct * 100:
            self._close_position(bar, f"硬止损({pnl_pct:.1f}%)")
            return

        # 2. 快速止盈（0DTE期权时间衰减极快，必须快速获利）
        if pnl_pct >= 30 and bars_held <= 3:
            self._close_position(bar, f"快速止盈({pnl_pct:.1f}%,{bars_held}bar)")
            return

        # 3. 快速止损（前3根K线内期权亏损>25%立即止损）
        if pnl_pct <= -25 and bars_held <= 3:
            self._close_position(bar, f"快速止损({pnl_pct:.1f}%,{bars_held}bar)")
            return

        # 4. 正股方向确认止损（持有>3bar且正股反向运动）
        if bars_held >= 3:
            stock_sl_key = f"stock_stop_loss_{pos.regime}"
            stock_sl = max(self.cfg.get(stock_sl_key, 0.001), 0.005)  # 至少0.5%
            if pos.direction == 'call':
                stock_pnl = (stock_price - pos.entry_stock) / pos.entry_stock
                if stock_pnl < -stock_sl:
                    self._close_position(bar, f"正股止损({stock_pnl*100:.2f}%)")
                    return
            else:
                stock_pnl = (pos.entry_stock - stock_price) / pos.entry_stock
                if stock_pnl < -stock_sl:
                    self._close_position(bar, f"正股止损({stock_pnl*100:.2f}%)")
                    return

        # 5. 动量反转止损（正股连续反向运动）
        if bars_held >= 2 and len(self.engine.bars) >= 3:
            last3 = self.engine.bars[-3:]
            if pos.direction == 'call':
                consec_down = sum(1 for b in last3 if b['close'] < b['open'])
                if consec_down >= 3 and pnl_pct < 0:
                    self._close_position(bar, f"动量反转止损({pnl_pct:.1f}%)")
                    return
            else:
                consec_up = sum(1 for b in last3 if b['close'] >= b['open'])
                if consec_up >= 3 and pnl_pct < 0:
                    self._close_position(bar, f"动量反转止损({pnl_pct:.1f}%)")
                    return

        # 6. 正股跟踪止损
        if pos.direction == 'call':
            if stock_price > pos.entry_stock:
                if not hasattr(pos, 'stock_peak') or stock_price > pos.stock_peak:
                    pos.stock_peak = stock_price
                drawdown = (pos.stock_peak - stock_price) / pos.stock_peak
                if pnl_pct > 10 and drawdown >= 0.003:
                    self._close_position(bar, f"正股跟踪止损(回撤{drawdown*100:.2f}%)")
                    return
        else:
            if stock_price < pos.entry_stock:
                if not hasattr(pos, 'stock_trough') or stock_price < pos.stock_trough:
                    pos.stock_trough = stock_price
                bounce = (stock_price - pos.stock_trough) / pos.stock_trough if pos.stock_trough > 0 else 0
                if pnl_pct > 10 and bounce >= 0.003:
                    self._close_position(bar, f"正股跟踪止损(反弹{bounce*100:.2f}%)")
                    return

        # 7. 期权跟踪止盈
        if self.pos_peak_opt > 0:
            peak_pnl = (self.pos_peak_opt - pos.entry_opt) / pos.entry_opt * 100
            if peak_pnl >= 20:
                drawdown = (self.pos_peak_opt - self.pos_current_opt) / self.pos_peak_opt
                if drawdown >= 0.30:
                    self._close_position(bar, f"期权跟踪止盈(峰值{peak_pnl:.1f}%回撤{drawdown*100:.0f}%)")
                    return

        # 8. 时间止损（0DTE期权5分钟后必须有利润）
        if bars_held >= 5 and pnl_pct <= 5:
            self._close_position(bar, f"时间止损({bars_held}min,{pnl_pct:.1f}%)")
            return

        # 9. 0DTE强制平仓 (13:59 ET)
        if pos.signal_type != 'pre_breakout' and et_min >= 13 * 60 + 59 and et_min < self.end_et:
            self._close_position(bar, "0DTE强制平仓")
            return

        # 10. 收盘强制平仓 (15:50 ET)
        if et_min >= self.end_et:
            self._close_position(bar, "收盘强制平仓")
            return

    def _detect_slow_trend(self):
        """检测慢涨/慢跌行情"""
        cfg = self.slow_trend_cfg
        if not cfg.get('enabled', False):
            return False, None
        det = cfg.get('detection', {})
        min_bars = det.get('min_consecutive_bars', 2)
        cs = self.engine.bars
        if len(cs) < min_bars + 1:
            return False, None

        lookback = max(min_bars, 10)
        recent = cs[-lookback:]
        vwap = self.engine.vwap
        current_price = cs[-1]['close']

        def _check_dir(direction):
            is_pos = (lambda c: c['close'] >= c['open']) if direction == 'up' else (lambda c: c['close'] < c['open'])
            consecutive = 0
            for c in reversed(recent):
                if is_pos(c):
                    consecutive += 1
                else:
                    break
            if consecutive < min_bars:
                return False
            if direction == 'up':
                move_pct = (current_price - recent[-consecutive]['open']) / recent[-consecutive]['open']
            else:
                move_pct = (recent[-consecutive]['open'] - current_price) / recent[-consecutive]['open']
            min_move = det.get('min_total_move_pct', 0.001)
            max_move = det.get('max_total_move_pct', 0.02)
            if move_pct < min_move or move_pct > max_move:
                return False
            if det.get('vwap_check_enabled', True) and vwap > 0:
                if direction == 'up' and current_price < vwap:
                    return False
                if direction == 'down' and current_price > vwap:
                    return False
            return True

        if _check_dir('up'):
            return True, 'up'
        if _check_dir('down'):
            return True, 'down'
        return False, None

    def _check_breakout(self, bar, et_min):
        """突破信号检测"""
        self.debug_kills['entered'] += 1
        if not self._in_0dte_window(et_min):
            self.debug_kills['not_0dte_window'] += 1
            return
            return
        if self.position:
            return
        if not self._can_open(et_min):
            return

        # 冷却检查
        if self.cooldown_remaining > 0 and self.last_loss_dir is not None:
            self.cooldown_remaining -= 1

        # 慢趋势分支
        if self.slow_trend_active:
            self._check_slow_breakout(bar, et_min)
            return

        # RSI
        rsi = self.rsi_calc.update(self.engine.closes)
        if rsi > self.rsi_ob or rsi < self.rsi_os:
            self.debug_kills['rsi'] += 1
            return

        # 市场状态
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']
        lb = regime_params['lookback']

        cs = self.engine.bars
        if len(cs) < lb + 1:
            self.debug_kills['few_bars'] += 1
            return

        entry_price = bar['close']
        upper = max(c['high'] for c in cs[-lb - 1:-1])
        lower = min(c['low'] for c in cs[-lb - 1:-1])

        gap_up = (entry_price - upper) / upper if upper > 0 else 999
        gap_dn = (lower - entry_price) / lower if lower > 0 else 999
        max_gap = self.max_gap * regime_params['gap_mult']

        sig_dir = None
        if entry_price > upper and gap_up < max_gap:
            sig_dir = 'call'
        elif entry_price < lower and gap_dn < max_gap:
            sig_dir = 'put'

        if not sig_dir:
            return

        self.debug_candidates += 1

        # 动量确认
        mom_ok = (bar['close'] >= bar['open']) if sig_dir == 'call' else (bar['close'] <= bar['open'])
        if not mom_ok:
            self.debug_kills['momentum'] += 1
            return

        # 量能确认
        vh = self.engine.volumes
        vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
        cur_vol = bar['volume']
        vol_ok = cur_vol >= vol_avg * regime_params['vol_mult'] if vol_avg > 0 else True
        if not vol_ok:
            self.debug_kills['volume'] += 1
            return

        # 实体确认
        cur_body = abs(bar['close'] - bar['open']) / bar['open'] if bar['open'] else 0
        body_ok = cur_body >= regime_params['min_body']
        if not body_ok:
            self.debug_kills['body'] += 1
            return

        # VWAP偏离度过滤
        if self.engine.vwap > 0:
            vwap_dev = abs(entry_price - self.engine.vwap) / self.engine.vwap
            if vwap_dev > self.max_vwap_dev:
                if sig_dir == 'call' and entry_price > self.engine.vwap:
                    self.debug_kills['vwap_dev'] += 1
                    return
                if sig_dir == 'put' and entry_price < self.engine.vwap:
                    self.debug_kills['vwap_dev'] += 1
                    return

        self.debug_kills['after_vwap'] += 1

        # 价格位置过滤
        if self.engine.session_high > self.engine.session_low:
            price_pos = (entry_price - self.engine.session_low) / (self.engine.session_high - self.engine.session_low)
            pp_cfg = self.price_position_cfg
            if sig_dir == 'call':
                max_long = pp_cfg.get(regime, {}).get('max_long', 0.85)
                if price_pos > max_long:
                    self.debug_kills['price_pos'] += 1
                    return
            if sig_dir == 'put':
                min_short = pp_cfg.get(regime, {}).get('min_short', 0.15)
                if price_pos < min_short:
                    self.debug_kills['price_pos'] += 1
                    return

        # 回踩确认（趋势市）
        if regime_params['pullback']:
            recent_3 = cs[-3:] if len(cs) >= 3 else cs
            if sig_dir == 'call':
                consec_bull = sum(1 for b in recent_3 if b['close'] >= b['open'])
                if consec_bull < 3:
                    prev = cs[-2] if len(cs) >= 2 else None
                    if prev and prev['close'] > prev['open']:
                        self.debug_kills['pullback'] += 1
                        return
            elif sig_dir == 'put':
                consec_bear = sum(1 for b in recent_3 if b['close'] <= b['open'])
                if consec_bear < 3:
                    prev = cs[-2] if len(cs) >= 2 else None
                    if prev and prev['close'] < prev['open']:
                        self.debug_kills['pullback'] += 1
                        return

        self.debug_kills['after_pullback'] += 1

        # 预加载滤镜
        pre_ok, pre_filters, bonus_count = self.engine.check_preloaded(sig_dir, regime=regime)
        preloaded_pass = regime_params['preloaded_pass']
        if bonus_count < preloaded_pass:
            self.debug_kills[f'preloaded({bonus_count}<{preloaded_pass})'] += 1
            return

        self.debug_kills['after_preloaded'] += 1

        vwap_ok = pre_filters.get('vwap', {}).get('ok', False)
        macd_ok = pre_filters.get('macd', {}).get('ok', False)

        # 信号评分
        sig_score = self._calculate_signal_score(
            sig_dir, bar, vol_avg, regime, bonus_count, True, vwap_ok, macd_ok
        )

        # 动态评分阈值
        min_score = self.min_signal_score_put if sig_dir == 'put' else self.min_signal_score_call
        dyn_cfg = self.dynamic_threshold_cfg
        if dyn_cfg.get('enabled', False):
            dyn_score = dyn_cfg.get(regime)
            if dyn_score is not None:
                min_score = min(min_score, dyn_score)

        if sig_score < min_score:
            self.debug_kills[f'score({sig_score}<{min_score})'] += 1
            return

        self.debug_passed += 1
        self.debug_kills['passed'] += 1

        # 方向一致性降权
        _, _, dir_mult = self._check_direction_consistency(sig_dir)
        pos_mult = regime_params['pos_mult'] * dir_mult

        gap_pct = gap_up if sig_dir == 'call' else gap_dn
        direction = 'call' if sig_dir == 'call' else 'put'
        self._open_position(
            bar, direction, et_min,
            reason=f'{regime}突破(LB{lb}, gap{gap_pct*100:.2f}%)',
            signal_type='breakout', regime=regime,
            score=sig_score, pos_mult_override=pos_mult,
        )

    def _check_reversal(self, bar, et_min):
        """衰竭反转信号"""
        if not self._in_0dte_window(et_min):
            return
        if self.position:
            return
        if not self._can_open(et_min):
            return
        if self.reversal_fired[bar.get('date', '')]:
            return

        cs = self.engine.bars
        if len(cs) < 3:
            return

        entry = bar['close']
        # 超跌反弹（做多）
        if self.engine.session_high > 0:
            drop = (self.engine.session_high - entry) / self.engine.session_high
            if drop >= self.reversal_drop:
                prev = cs[-2] if len(cs) >= 2 else cs[-1]
                bounce_body = abs(prev['close'] - prev['open']) / prev['open'] if prev['open'] else 0
                if prev['close'] >= prev['open'] and bounce_body >= self.reversal_bounce:
                    rsi = self.rsi_calc.update(self.engine.closes)
                    if rsi > self.rsi_ob:
                        return
                    rev_score = 50
                    rev_score += min(20, int(drop / self.reversal_drop * 10))
                    rev_score += min(15, int(bounce_body / self.reversal_bounce * 8))
                    ch = self.engine.closes
                    if len(ch) >= 20 and ch[-1] < np.mean(ch[-20:]):
                        rev_score += 10
                    min_score = self.min_signal_score_call
                    if rev_score < min_score:
                        return
                    self.reversal_fired[bar.get('date', '')] = True
                    self._open_position(
                        bar, 'call', et_min,
                        reason=f'超跌反弹(跌{drop*100:.1f}%)',
                        signal_type='reversal', regime='neutral',
                        score=rev_score,
                    )
                    return

        # 超涨回调（做空）
        if self.engine.session_low < 999999:
            rise = (entry - self.engine.session_low) / self.engine.session_low
            if rise >= self.reversal_drop:
                prev = cs[-2] if len(cs) >= 2 else cs[-1]
                bounce_body = abs(prev['close'] - prev['open']) / prev['open'] if prev['open'] else 0
                if prev['close'] <= prev['open'] and bounce_body >= self.reversal_bounce:
                    rsi = self.rsi_calc.update(self.engine.closes)
                    if rsi < self.rsi_os:
                        return
                    rev_score = 50
                    rev_score += min(20, int(rise / self.reversal_drop * 10))
                    rev_score += min(15, int(bounce_body / self.reversal_bounce * 8))
                    ch = self.engine.closes
                    if len(ch) >= 20 and ch[-1] > np.mean(ch[-20:]):
                        rev_score += 10
                    min_score = self.min_signal_score_put
                    if rev_score < min_score:
                        return
                    self.reversal_fired[bar.get('date', '')] = True
                    self._open_position(
                        bar, 'put', et_min,
                        reason=f'超涨回调(涨{rise*100:.1f}%)',
                        signal_type='reversal', regime='neutral',
                        score=rev_score,
                    )

    def _check_slow_breakout(self, bar, et_min):
        """慢趋势专用信号通道"""
        cfg = self.slow_trend_cfg
        risk_cfg = cfg.get('risk', {})
        if self.slow_trend_trade_count >= risk_cfg.get('max_daily_signals', 3):
            return
        if self.slow_trend_consecutive_losses >= risk_cfg.get('max_consecutive_losses', 2):
            return

        direction = 'call' if self.slow_trend_direction == 'up' else 'put'
        entry_cfg = cfg.get('entry', {})

        if direction == 'call' and bar['close'] <= bar['open']:
            return
        if direction == 'put' and bar['close'] >= bar['open']:
            return

        # 连续收盘确认
        consec_bars = entry_cfg.get('consecutive_close_bars', 2)
        cs = self.engine.bars
        if len(cs) < consec_bars:
            return
        if direction == 'call':
            if not all(cs[-i]['close'] >= cs[-i]['open'] for i in range(1, consec_bars + 1)):
                return
        else:
            if not all(cs[-i]['close'] <= cs[-i]['open'] for i in range(1, consec_bars + 1)):
                return

        # RSI检查
        rsi = self.rsi_calc.update(self.engine.closes)
        if direction == 'call' and rsi > entry_cfg.get('rsi_limit_long', 80):
            return
        if direction == 'put' and rsi < entry_cfg.get('rsi_limit_short', 25):
            return

        pos_mult = risk_cfg.get('position_mult', 0.5)
        self.slow_trend_trade_count += 1
        self._open_position(
            bar, direction, et_min,
            reason=f'慢趋势({self.slow_trend_direction})',
            signal_type='slow_trend', regime='slow_trend',
            score=80, pos_mult_override=pos_mult,
        )

    def _process_day(self, date_str, bars):
        """处理单日数据"""
        self.engine.reset_day()
        self.micro_regime.reset()
        self.rsi_calc.reset()
        self.reversal_fired[date_str] = False
        self.consecutive_losses = 0  # 每日重置连续亏损
        self.slow_trend_active = False
        self.slow_trend_direction = None
        self.slow_trend_trade_count = 0
        self.slow_trend_consecutive_losses = 0

        for bar in bars:
            self.total_bars_processed += 1
            bar['date'] = date_str

            # 更新引擎
            self.engine.update(bar)
            if self.cfg.get('signal', {}).get('micro_regime_enabled', True):
                self.micro_regime.update(self.engine.bars, self.engine.closes)

            # 计算ET时间
            et_min = bar['et_minutes']

            # 只在交易时间窗口内处理
            if et_min < self.start_et:
                continue
            if et_min > self.end_et:
                if self.position:
                    self._close_position(bar, "收盘强制平仓")
                continue

            # 持仓管理
            if self.position:
                self._manage_position(bar, et_min)

            # 慢趋势检测（每根K线）
            if not self.position and self.slow_trend_cfg.get('enabled', False):
                is_st, st_dir = self._detect_slow_trend()
                if is_st and st_dir:
                    if not self.slow_trend_active:
                        self.slow_trend_active = True
                        self.slow_trend_direction = st_dir
                elif self.slow_trend_active:
                    # 退出条件检查
                    cs = self.engine.bars
                    if len(cs) >= 2:
                        last2 = cs[-2:]
                        vwap = self.engine.vwap
                        if self.slow_trend_direction == 'up':
                            if (last2[0]['close'] < last2[0]['open'] and
                                last2[1]['close'] < last2[1]['open'] and
                                vwap > 0 and last2[1]['close'] < vwap):
                                self.slow_trend_active = False
                                self.slow_trend_direction = None
                        elif self.slow_trend_direction == 'down':
                            if (last2[0]['close'] > last2[0]['open'] and
                                last2[1]['close'] > last2[1]['open'] and
                                vwap > 0 and last2[1]['close'] > vwap):
                                self.slow_trend_active = False
                                self.slow_trend_direction = None

            # 信号检测（无持仓时）
            if not self.position and self._can_open(et_min):
                self.debug_kills['signal_check'] += 1
                # 突破信号
                self._check_breakout(bar, et_min)
                # 衰竭反转
                if not self.position:
                    self._check_reversal(bar, et_min)

        # 日末强制平仓
        if self.position and bars:
            self._close_position(bars[-1], "日末平仓")

    def run(self, data_dir):
        """执行完整回测"""
        print("=" * 60)
        print("  QQQ 0DTE 策略回测 - 2年数据")
        print("=" * 60)

        # 获取所有数据文件
        files = sorted([f for f in os.listdir(data_dir) if f.startswith('QQQ_') and f.endswith('.json')])
        print(f"数据文件: {len(files)} 个")

        # 1. 加载所有文件，按ET交易日分组
        #    关键：北京时间跨日 = 同一个ET交易日
        #    例：2024-06-21 21:30 Beijing = 2024-06-21 09:30 ET (morning)
        #        2024-06-22 00:00 Beijing = 2024-06-21 12:00 ET (afternoon)
        print("加载数据文件...")
        et_day_bars = defaultdict(list)

        for fi, f in enumerate(files):
            filepath = os.path.join(data_dir, f)
            try:
                with open(filepath, 'r', encoding='utf-8-sig') as fh:
                    raw_bars = json.load(fh)
            except Exception:
                continue

            if not raw_bars:
                continue

            for b in raw_bars:
                if b.get('volume', 0) <= 0:
                    continue
                ts = b.get('timestamp') or b.get('time')
                if not ts:
                    continue

                # 计算ET时间
                et_h, et_m = beijing_to_et_hour_min(ts)
                et_min = et_h * 60 + et_m

                # 只保留市场时段 (9:28-16:02 ET)
                if not (9 * 60 + 28 <= et_min <= 16 * 60 + 2):
                    continue

                # 计算ET日期
                et_date = beijing_to_et_date(ts)

                bar = {
                    'open': float(b['open']),
                    'high': float(b['high']),
                    'low': float(b['low']),
                    'close': float(b['close']),
                    'volume': int(b['volume']),
                    'et_minutes': et_min,
                    'date': et_date,
                }
                et_day_bars[et_date].append(bar)

        # 按ET时间排序每天的K线
        for et_date in et_day_bars:
            et_day_bars[et_date].sort(key=lambda x: x['et_minutes'])

        sorted_dates = sorted(et_day_bars.keys())
        print(f"ET交易日: {len(sorted_dates)} 天")
        print(f"日期范围: {sorted_dates[0]} ~ {sorted_dates[-1]}")
        total_bars = sum(len(v) for v in et_day_bars.values())
        print(f"总K线: {total_bars:,} 根")
        print(f"开始回测...\n")

        start_time = time.time()
        processed_days = 0

        for di, et_date in enumerate(sorted_dates):
            bars = et_day_bars[et_date]
            if len(bars) < 20:  # 至少20根K线才算有效交易日
                continue

            self._process_day(et_date, bars)
            processed_days += 1

            if (di + 1) % 50 == 0:
                elapsed = time.time() - start_time
                print(f"  已处理 {di + 1}/{len(sorted_dates)} 天... "
                      f"({processed_days}交易日, {len(self.trades)}笔交易, "
                      f"耗时{elapsed:.1f}s)")

        elapsed = time.time() - start_time
        print(f"\n回测完成! 耗时{elapsed:.1f}s")
        print(f"  交易日: {processed_days}")
        print(f"  总交易: {len(self.trades)} 笔")
        print(f"  处理K线: {self.total_bars_processed:,} 根")
        print(f"\n  [DEBUG] 信号候选: {self.debug_candidates}")
        print(f"  [DEBUG] 通过全部: {self.debug_passed}")
        print(f"  [DEBUG] 过滤统计:")
        for k, v in sorted(self.debug_kills.items(), key=lambda x: -x[1]):
            print(f"    {k}: {v}")

    def generate_report(self) -> dict:
        """生成完整回测报告"""
        if not self.trades:
            return {'error': '无交易记录'}

        total = len(self.trades)
        wins = sum(1 for t in self.trades if t.pnl_usd > 0)
        losses = total - wins
        total_pnl = sum(t.pnl_usd for t in self.trades)
        win_pnl = sum(t.pnl_usd for t in self.trades if t.pnl_usd > 0)
        loss_pnl = sum(t.pnl_usd for t in self.trades if t.pnl_usd < 0)
        win_rate = wins / total * 100 if total else 0

        avg_win = win_pnl / wins if wins else 0
        avg_loss = loss_pnl / losses if losses else 0
        profit_factor = abs(win_pnl / loss_pnl) if loss_pnl else float('inf')
        expectancy = total_pnl / total if total else 0

        # 累计P&L & 最大回撤
        cum = 0
        peak = 0
        max_dd = 0
        equity_curve = []
        for t in self.trades:
            cum += t.pnl_usd
            equity_curve.append(cum)
            peak = max(peak, cum)
            dd = peak - cum
            max_dd = max(max_dd, dd)

        # 夏普比率（假设每笔交易为一个收益样本）
        returns = [t.pnl_usd for t in self.trades]
        if len(returns) > 1:
            mean_ret = np.mean(returns)
            std_ret = np.std(returns, ddof=1)
            sharpe = (mean_ret / std_ret) * math.sqrt(252) if std_ret > 0 else 0
        else:
            sharpe = 0

        # 最大连续亏损
        max_consec = 0
        cur_consec = 0
        for t in self.trades:
            if t.pnl_usd < 0:
                cur_consec += 1
                max_consec = max(max_consec, cur_consec)
            else:
                cur_consec = 0

        # 方向统计
        call_trades = [t for t in self.trades if t.direction == 'call']
        put_trades = [t for t in self.trades if t.direction == 'put']
        call_pnl = sum(t.pnl_usd for t in call_trades)
        put_pnl = sum(t.pnl_usd for t in put_trades)
        call_wr = sum(1 for t in call_trades if t.pnl_usd > 0) / len(call_trades) * 100 if call_trades else 0
        put_wr = sum(1 for t in put_trades if t.pnl_usd > 0) / len(put_trades) * 100 if put_trades else 0

        # 月度统计
        monthly = defaultdict(lambda: {'pnl': 0, 'trades': 0, 'wins': 0})
        for t in self.trades:
            ym = t.date[:7]
            monthly[ym]['pnl'] += t.pnl_usd
            monthly[ym]['trades'] += 1
            if t.pnl_usd > 0:
                monthly[ym]['wins'] += 1

        # 按市场状态统计
        regime_trades = defaultdict(lambda: {'count': 0, 'pnl': 0, 'wins': 0})
        for t in self.trades:
            r = t.regime
            regime_trades[r]['count'] += 1
            regime_trades[r]['pnl'] += t.pnl_usd
            if t.pnl_usd > 0:
                regime_trades[r]['wins'] += 1

        # 按信号类型统计
        sig_trades = defaultdict(lambda: {'count': 0, 'pnl': 0, 'wins': 0})
        for t in self.trades:
            s = t.signal_type
            sig_trades[s]['count'] += 1
            sig_trades[s]['pnl'] += t.pnl_usd
            if t.pnl_usd > 0:
                sig_trades[s]['wins'] += 1

        # 最佳/最差
        best = max(self.trades, key=lambda t: t.pnl_usd)
        worst = min(self.trades, key=lambda t: t.pnl_usd)

        # 日统计
        all_dates = sorted(set(t.date for t in self.trades))
        best_day = max(all_dates, key=lambda d: self.daily_pnl[d]) if all_dates else ""
        worst_day = min(all_dates, key=lambda d: self.daily_pnl[d]) if all_dates else ""

        # 平均持仓
        avg_bars = sum(t.bars_held for t in self.trades) / total

        # 组装结果
        result = {
            'summary': {
                'total_trades': total,
                'total_pnl': round(total_pnl, 2),
                'win_rate': round(win_rate, 2),
                'profit_factor': round(profit_factor, 2),
                'expectancy': round(expectancy, 2),
                'max_drawdown': round(max_dd, 2),
                'sharpe_ratio': round(sharpe, 3),
                'max_consecutive_losses': max_consec,
                'avg_bars_held': round(avg_bars, 1),
                'trading_days': len(all_dates),
                'date_range': f"{all_dates[0]} ~ {all_dates[-1]}" if all_dates else "",
            },
            'direction': {
                'call': {
                    'trades': len(call_trades), 'pnl': round(call_pnl, 2),
                    'win_rate': round(call_wr, 2),
                    'avg_pnl': round(call_pnl / len(call_trades), 2) if call_trades else 0,
                },
                'put': {
                    'trades': len(put_trades), 'pnl': round(put_pnl, 2),
                    'win_rate': round(put_wr, 2),
                    'avg_pnl': round(put_pnl / len(put_trades), 2) if put_trades else 0,
                },
            },
            'by_regime': {
                r: {
                    'trades': d['count'],
                    'pnl': round(d['pnl'], 2),
                    'win_rate': round(d['wins'] / d['count'] * 100, 2) if d['count'] > 0 else 0,
                }
                for r, d in regime_trades.items()
            },
            'by_signal_type': {
                s: {
                    'trades': d['count'],
                    'pnl': round(d['pnl'], 2),
                    'win_rate': round(d['wins'] / d['count'] * 100, 2) if d['count'] > 0 else 0,
                }
                for s, d in sig_trades.items()
            },
            'monthly': {
                ym: {
                    'pnl': round(d['pnl'], 2),
                    'trades': d['trades'],
                    'win_rate': round(d['wins'] / d['trades'] * 100, 2) if d['trades'] > 0 else 0,
                }
                for ym, d in sorted(monthly.items())
            },
            'best_trade': best.to_dict(),
            'worst_trade': worst.to_dict(),
            'best_day': {'date': best_day, 'pnl': round(self.daily_pnl.get(best_day, 0), 2)},
            'worst_day': {'date': worst_day, 'pnl': round(self.daily_pnl.get(worst_day, 0), 2)},
            'signal_stats': dict(self.signal_stats),
            'regime_stats': dict(self.regime_stats),
        }
        return result

    def generate_markdown_report(self, result: dict) -> str:
        """生成Markdown格式报告"""
        s = result['summary']
        lines = []
        lines.append("# QQQ 0DTE 策略回测报告（2年）\n")
        lines.append(f"**回测周期**: {s['date_range']}")
        lines.append(f"**交易天数**: {s['trading_days']}")
        lines.append(f"**总交易笔数**: {s['total_trades']}")
        lines.append("")

        lines.append("## 📊 核心指标\n")
        lines.append(f"| 指标 | 值 |")
        lines.append(f"|------|-----|")
        lines.append(f"| 累计P&L | ${s['total_pnl']:,.0f} |")
        lines.append(f"| 胜率 | {s['win_rate']:.1f}% |")
        lines.append(f"| 盈亏比(利润因子) | {s['profit_factor']:.2f} |")
        lines.append(f"| 期望值 | ${s['expectancy']:,.0f}/笔 |")
        lines.append(f"| 最大回撤 | ${s['max_drawdown']:,.0f} |")
        lines.append(f"| 夏普比率 | {s['sharpe_ratio']:.3f} |")
        lines.append(f"| 最大连续亏损 | {s['max_consecutive_losses']}笔 |")
        lines.append(f"| 平均持仓 | {s['avg_bars_held']:.1f}分钟 |")
        lines.append("")

        # 方向分析
        d = result['direction']
        lines.append("## 🎯 方向分析\n")
        lines.append(f"| 方向 | 交易数 | P&L | 胜率 | 平均P&L |")
        lines.append(f"|------|--------|-----|------|---------|")
        lines.append(f"| Call | {d['call']['trades']} | ${d['call']['pnl']:,.0f} | {d['call']['win_rate']:.1f}% | ${d['call']['avg_pnl']:,.0f} |")
        lines.append(f"| Put | {d['put']['trades']} | ${d['put']['pnl']:,.0f} | {d['put']['win_rate']:.1f}% | ${d['put']['avg_pnl']:,.0f} |")
        lines.append("")

        # 市场状态统计
        lines.append("## 📈 按市场状态统计\n")
        lines.append(f"| 状态 | 交易数 | P&L | 胜率 |")
        lines.append(f"|------|--------|-----|------|")
        for r, d in result['by_regime'].items():
            emoji = "🟢" if d['pnl'] > 0 else "🔴"
            lines.append(f"| {emoji} {r} | {d['trades']} | ${d['pnl']:,.0f} | {d['win_rate']:.1f}% |")
        lines.append("")

        # 信号类型统计
        lines.append("## 📡 按信号类型统计\n")
        lines.append(f"| 类型 | 交易数 | P&L | 胜率 |")
        lines.append(f"|------|--------|-----|------|")
        for s, d in result['by_signal_type'].items():
            emoji = "🟢" if d['pnl'] > 0 else "🔴"
            lines.append(f"| {emoji} {s} | {d['trades']} | ${d['pnl']:,.0f} | {d['win_rate']:.1f}% |")
        lines.append("")

        # 月度P&L
        lines.append("## 📅 月度P&L\n")
        lines.append(f"| 月份 | P&L | 交易数 | 胜率 |")
        lines.append(f"|------|-----|--------|------|")
        yearly = defaultdict(float)
        for ym, d in result['monthly'].items():
            emoji = "🟢" if d['pnl'] > 0 else "🔴"
            lines.append(f"| {emoji} {ym} | ${d['pnl']:>+12,.0f} | {d['trades']} | {d['win_rate']:.1f}% |")
            yearly[ym[:4]] += d['pnl']
        lines.append("")

        # 年度汇总
        lines.append("## 📊 年度汇总\n")
        lines.append(f"| 年份 | P&L |")
        lines.append(f"|------|-----|")
        for y, pnl in sorted(yearly.items()):
            emoji = "🟢" if pnl > 0 else "🔴"
            lines.append(f"| {emoji} {y} | ${pnl:>+12,.0f} |")
        lines.append("")

        # 最佳/最差
        best = result['best_trade']
        worst = result['worst_trade']
        lines.append("## 🏆 极值记录\n")
        lines.append(f"- **最佳单笔**: ${best['pnl_usd']:,.0f} ({best['date']} {best['dir']} {best['signal_type']})")
        lines.append(f"- **最差单笔**: ${worst['pnl_usd']:,.0f} ({worst['date']} {worst['dir']} {worst['signal_type']})")
        lines.append(f"- **最佳日**: {result['best_day']['date']} ${result['best_day']['pnl']:,.0f}")
        lines.append(f"- **最差日**: {result['worst_day']['date']} ${result['worst_day']['pnl']:,.0f}")
        lines.append("")

        # 信号统计
        lines.append("## 📡 信号触发统计\n")
        for sig_type, count in result['signal_stats'].items():
            lines.append(f"- {sig_type}: {count} 次")
        lines.append("")

        lines.append("---\n")
        lines.append(f"*生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")

        return "\n".join(lines)


# ────────────────────────────────────────────
# 主程序
# ────────────────────────────────────────────
if __name__ == '__main__':
    # 加载配置
    settings_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'settings.json')
    with open(settings_path, 'r', encoding='utf-8-sig') as f:
        settings = json.load(f)

    # 数据目录
    data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'klines')

    # 创建回测引擎
    bt = Backtester(settings)

    # 执行回测
    bt.run(data_dir)

    # 生成报告
    result = bt.generate_report()

    # 保存JSON结果
    result_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backtest_2year_result.json')
    with open(result_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n结果已保存: {result_path}")

    # 保存交易明细
    trades_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backtest_2year_trades.json')
    trades_data = [t.to_dict() for t in bt.trades]
    with open(trades_path, 'w', encoding='utf-8') as f:
        json.dump(trades_data, f, ensure_ascii=False, indent=2)
    print(f"交易明细已保存: {trades_path}")

    # 生成Markdown报告
    report = bt.generate_markdown_report(result)
    report_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backtest_2year_report.md')
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(report)
    print(f"报告已保存: {report_path}")

    # 打印摘要
    print("\n" + "=" * 60)
    s = result['summary']
    print(f"  累计P&L: ${s['total_pnl']:,.0f}")
    print(f"  胜率: {s['win_rate']:.1f}%")
    print(f"  利润因子: {s['profit_factor']:.2f}")
    print(f"  夏普比率: {s['sharpe_ratio']:.3f}")
    print(f"  最大回撤: ${s['max_drawdown']:,.0f}")
    print(f"  最大连续亏损: {s['max_consecutive_losses']}笔")
    print(f"  总交易: {s['total_trades']}笔 / {s['trading_days']}天")
    print("=" * 60)
