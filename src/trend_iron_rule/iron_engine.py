# -*- coding: utf-8 -*-
"""TrendIronRule 核心引擎 — 纯价格行为趋势跟随策略"""
import os
import time
import math
from datetime import datetime
from decimal import Decimal
from typing import Optional, Dict, List, Tuple

from .iron_config import IronConfig
from .iron_state import IronState

try:
    from zoneinfo import ZoneInfo
    TZ_ET = ZoneInfo("America/New_York")
except Exception:
    import pytz
    TZ_ET = pytz.timezone("US/Eastern")


class IronEngine:
    """TrendIronRule 核心引擎"""

    def __init__(self, raw_cfg: dict, trader):
        self.cfg = IronConfig.from_dict(raw_cfg)
        self.trader = trader
        self.state = IronState(state_dir=self._app_dir())

        # 摆动点
        self.swing_highs: List[Dict] = []  # [{idx, price, tested, broken}]
        self.swing_lows: List[Dict] = []

        # 趋势方向
        self.trend_direction: str = 'neutral'  # 'up' / 'down' / 'neutral'

        # 关键位列表
        self.key_levels: List[Dict] = []  # [{price, type, tested, broken}]

        # K线缓冲
        self.bars: List[Dict] = []
        self._bar_index = 0
        self._last_date = ""

        # VWAP 缓冲
        self._vwap_cum_tp_vol = 0.0
        self._vwap_cum_vol = 0
        self._vwap = 0.0

        # 暂停控制（连亏暂停）
        self._pause_until = 0.0

        self._log("TrendIronRule 引擎初始化")

    # ------------------------------------------------------------------ #
    #  基础工具
    # ------------------------------------------------------------------ #
    def _app_dir(self) -> str:
        if hasattr(self.trader, "_app_dir"):
            return self.trader._app_dir()
        return os.path.dirname(os.path.abspath(__file__))

    def _log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[IRON] {msg}"
        print(f"  {line}")
        try:
            self.trader.events.append({"time": ts, "msg": line, "tag": "iron"})
        except Exception:
            pass

    def _now_et(self) -> datetime:
        return datetime.now(TZ_ET)

    def _et_min(self) -> int:
        now = self._now_et()
        return now.hour * 60 + now.minute

    # ------------------------------------------------------------------ #
    #  每根K线入口
    # ------------------------------------------------------------------ #
    def on_candlestick(self, candle: dict, et_min: int = None):
        """由主策略 _on_candlestick 末尾调用"""
        if not self.cfg.enabled:
            return

        if et_min is None:
            et_min = self._et_min()

        self._maybe_reset_daily()

        bar = {
            "open": float(candle.get("open", 0)),
            "high": float(candle.get("high", 0)),
            "low": float(candle.get("low", 0)),
            "close": float(candle.get("close", 0)),
            "volume": int(candle.get("volume", 0)),
        }
        if bar["close"] <= 0:
            return

        self.bars.append(bar)
        if len(self.bars) > 200:
            self.bars = self.bars[-200:]

        # 更新 VWAP
        self._update_vwap(bar)

        # 摆动点检测
        self._detect_swing_points()

        # 趋势结构判定
        self._update_trend_structure(bar)

        # 关键位更新
        self._update_key_levels(bar)

        # 持仓管理
        if self.state.position:
            self._manage_position(bar)

        # 入场检测（无持仓 + 交易窗口内）
        if not self.state.position and self._in_trading_window(et_min):
            self._check_entry(bar, et_min)

        self._bar_index += 1
        self.state.save()

    def _maybe_reset_daily(self):
        today = self._now_et().strftime("%Y-%m-%d")
        if today != self._last_date:
            self._last_date = today
            self.state.reset_daily(today)
            # 摆动点和关键位跨日保留（开盘可能延续昨日结构）
            self._vwap_cum_tp_vol = 0.0
            self._vwap_cum_vol = 0
            self._vwap = 0.0
            self._bar_index = 0
            self._log(f"日初重置 {today}")

    def _in_trading_window(self, et_min: int) -> bool:
        """09:35 - 15:50 ET"""
        return 575 <= et_min <= 950

    # ------------------------------------------------------------------ #
    #  VWAP 计算
    # ------------------------------------------------------------------ #
    def _update_vwap(self, bar: Dict):
        typical = (bar["high"] + bar["low"] + bar["close"]) / 3.0
        vol = bar["volume"]
        self._vwap_cum_tp_vol += typical * vol
        self._vwap_cum_vol += vol
        if self._vwap_cum_vol > 0:
            self._vwap = self._vwap_cum_tp_vol / self._vwap_cum_vol

    # ------------------------------------------------------------------ #
    #  摆动点检测
    # ------------------------------------------------------------------ #
    def _detect_swing_points(self):
        """检测摆动高点和摆动低点"""
        n = self.cfg.swing_lookback  # 默认2
        bars = self.bars
        if len(bars) < 2 * n + 1:
            return

        # 只检测倒数第n根（需要后面n根确认）
        i = len(bars) - 1 - n
        if i < n:
            return

        h = bars[i]["high"]
        l = bars[i]["low"]

        # 摆动高点: 高于前后各n根
        is_swing_high = True
        for j in range(1, n + 1):
            if bars[i - j]["high"] >= h or bars[i + j]["high"] >= h:
                is_swing_high = False
                break

        if is_swing_high:
            # 避免重复记录
            if not self.swing_highs or self.swing_highs[-1]["idx"] != i:
                self.swing_highs.append({
                    "idx": i, "price": h, "tested": 0, "broken": False
                })
                if len(self.swing_highs) > 20:
                    self.swing_highs = self.swing_highs[-20:]

        # 摆动低点: 低于前后各n根
        is_swing_low = True
        for j in range(1, n + 1):
            if bars[i - j]["low"] <= l or bars[i + j]["low"] <= l:
                is_swing_low = False
                break

        if is_swing_low:
            if not self.swing_lows or self.swing_lows[-1]["idx"] != i:
                self.swing_lows.append({
                    "idx": i, "price": l, "tested": 0, "broken": False
                })
                if len(self.swing_lows) > 20:
                    self.swing_lows = self.swing_lows[-20:]

    # ------------------------------------------------------------------ #
    #  趋势结构判定 (HH/HL/LH/LL)
    # ------------------------------------------------------------------ #
    def _update_trend_structure(self, bar: Dict):
        """基于摆动点判定趋势方向"""
        highs = [s for s in self.swing_highs if not s["broken"]]
        lows = [s for s in self.swing_lows if not s["broken"]]

        up_score = 0
        down_score = 0

        # 上涨结构: 最近两个摆动低点抬高 (HL1 < HL2)
        if len(lows) >= 2:
            if lows[-2]["price"] < lows[-1]["price"]:
                up_score += 1

        # 上涨结构: 最近两个摆动高点抬高 (HH1 < HH2)
        if len(highs) >= 2:
            if highs[-2]["price"] < highs[-1]["price"]:
                up_score += 1

        # 当前价高于最近摆动低点
        if lows and bar["close"] > lows[-1]["price"]:
            up_score += 1

        # 下跌结构: 最近两个摆动高点降低 (HH1 > HH2)
        if len(highs) >= 2:
            if highs[-2]["price"] > highs[-1]["price"]:
                down_score += 1

        # 下跌结构: 最近两个摆动低点降低 (LL1 > LL2)
        if len(lows) >= 2:
            if lows[-2]["price"] > lows[-1]["price"]:
                down_score += 1

        # 当前价低于最近摆动高点
        if highs and bar["close"] < highs[-1]["price"]:
            down_score += 1

        # 综合判定: 需要至少2个条件同时满足
        require = 2
        if up_score >= require and up_score > down_score:
            self.trend_direction = "up"
        elif down_score >= require and down_score > up_score:
            self.trend_direction = "down"
        else:
            self.trend_direction = "neutral"

    # ------------------------------------------------------------------ #
    #  关键位管理
    # ------------------------------------------------------------------ #
    def _update_key_levels(self, bar: Dict):
        """维护关键位列表"""
        tolerance = self.cfg.key_level_touch_tolerance
        current = bar["close"]

        # 更新测试次数
        for kl in self.key_levels:
            if kl["broken"]:
                continue
            dist = abs(current - kl["price"]) / kl["price"] if kl["price"] > 0 else 999
            if dist <= tolerance:
                kl["tested"] += 1

        # 检测突破（支阻互换）
        for kl in self.key_levels:
            if kl["broken"]:
                continue
            if kl["type"] == "resistance" and current > kl["price"] * (1 + tolerance):
                kl["broken"] = True
                # 支阻互换: 突破后的阻力变支撑
                self.key_levels.append({
                    "price": kl["price"], "type": "support",
                    "tested": 1, "broken": False, "source": "flip"
                })
            elif kl["type"] == "support" and current < kl["price"] * (1 - tolerance):
                kl["broken"] = True
                self.key_levels.append({
                    "price": kl["price"], "type": "resistance",
                    "tested": 1, "broken": False, "source": "flip"
                })

        # 从摆动点生成新关键位
        for sh in self.swing_highs[-3:]:
            exists = any(abs(kl["price"] - sh["price"]) / sh["price"] < tolerance
                         for kl in self.key_levels if not kl["broken"])
            if not exists:
                self.key_levels.append({
                    "price": sh["price"], "type": "resistance",
                    "tested": sh["tested"], "broken": False, "source": "swing"
                })

        for sl in self.swing_lows[-3:]:
            exists = any(abs(kl["price"] - sl["price"]) / sl["price"] < tolerance
                         for kl in self.key_levels if not kl["broken"])
            if not exists:
                self.key_levels.append({
                    "price": sl["price"], "type": "support",
                    "tested": sl["tested"], "broken": False, "source": "swing"
                })

        # 添加 VWAP 作为关键位
        if self._vwap > 0:
            exists = any(abs(kl["price"] - self._vwap) / self._vwap < tolerance
                         and kl.get("source") == "vwap"
                         for kl in self.key_levels)
            if not exists:
                vwap_type = "support" if current > self._vwap else "resistance"
                self.key_levels.append({
                    "price": self._vwap, "type": vwap_type,
                    "tested": 0, "broken": False, "source": "vwap"
                })

        # 清理: 移除已突破且远离价格的关键位，保留最近的
        max_kl = self.cfg.key_level_max * 2  # 保留一些已突破的（支阻互换用）
        if len(self.key_levels) > max_kl:
            # 优先保留未突破的
            unbroken = [kl for kl in self.key_levels if not kl["broken"]]
            broken = [kl for kl in self.key_levels if kl["broken"]]
            self.key_levels = unbroken + broken[-(max_kl - len(unbroken)):]

    # ------------------------------------------------------------------ #
    #  入场信号检测
    # ------------------------------------------------------------------ #
    def _check_entry(self, bar: Dict, et_min: int):
        """检测入场信号"""
        if len(self.bars) < 10:
            return

        # ===== 持仓检查：查主系统持仓 + Broker实际持仓 =====
        try:
            trader_pos = getattr(self.trader, 'position', None)
            if trader_pos is not None:
                return  # 主系统已有持仓，IRON不开仓
            # 查长桥实际持仓
            check_pos = getattr(self.trader, '_check_longbridge_position', None)
            if check_pos is not None:
                existing = check_pos()
                if existing > 0:
                    self._log(f"[IRON] 长桥已有{existing}张持仓，跳过IRON开仓")
                    return
        except Exception as e:
            self._log(f"[IRON] 持仓检查异常: {e}")

        # 风控检查
        capital = getattr(self.trader, "actual_capital", self.cfg.risk.risk_per_trade_pct * 100000)
        can_open, reason = self.state.can_open(
            self.cfg.risk.__dict__, capital
        )
        if not can_open:
            return

        prev = self.bars[-2]
        direction = None
        signal_type = None
        key_level_price = None

        if self.trend_direction == "up":
            # 上涨趋势: 找关键支撑位附近的看涨信号
            support_levels = [kl for kl in self.key_levels
                              if kl["type"] == "support" and not kl["broken"]
                              and kl["tested"] >= self.cfg.key_level_test_count_min]
            if not support_levels:
                return

            nearest = min(support_levels,
                          key=lambda kl: abs(bar["close"] - kl["price"]))
            dist = abs(bar["close"] - nearest["price"]) / nearest["price"]
            if dist > self.cfg.key_level_touch_tolerance:
                return

            # 看涨信号
            signal_type = self._detect_bullish_signal(bar, prev)
            if signal_type:
                direction = "call"
                key_level_price = nearest["price"]

        elif self.trend_direction == "down":
            # 下跌趋势: 找关键阻力位附近的看跌信号
            resistance_levels = [kl for kl in self.key_levels
                                 if kl["type"] == "resistance" and not kl["broken"]
                                 and kl["tested"] >= self.cfg.key_level_test_count_min]
            if not resistance_levels:
                return

            nearest = min(resistance_levels,
                          key=lambda kl: abs(bar["close"] - kl["price"]))
            dist = abs(bar["close"] - nearest["price"]) / nearest["price"]
            if dist > self.cfg.key_level_touch_tolerance:
                return

            # 看跌信号
            signal_type = self._detect_bearish_signal(bar, prev)
            if signal_type:
                direction = "put"
                key_level_price = nearest["price"]

        else:
            # neutral: 双向均可，但仓位减半
            # 检查看涨信号（靠近支撑）
            support_levels = [kl for kl in self.key_levels
                              if kl["type"] == "support" and not kl["broken"]]
            if support_levels:
                nearest_s = min(support_levels,
                                key=lambda kl: abs(bar["close"] - kl["price"]))
                dist_s = abs(bar["close"] - nearest_s["price"]) / nearest_s["price"]
                if dist_s <= self.cfg.key_level_touch_tolerance:
                    signal_type = self._detect_bullish_signal(bar, prev)
                    if signal_type:
                        direction = "call"
                        key_level_price = nearest_s["price"]

            if not direction:
                resistance_levels = [kl for kl in self.key_levels
                                     if kl["type"] == "resistance" and not kl["broken"]]
                if resistance_levels:
                    nearest_r = min(resistance_levels,
                                    key=lambda kl: abs(bar["close"] - kl["price"]))
                    dist_r = abs(bar["close"] - nearest_r["price"]) / nearest_r["price"]
                    if dist_r <= self.cfg.key_level_touch_tolerance:
                        signal_type = self._detect_bearish_signal(bar, prev)
                        if signal_type:
                            direction = "put"
                            key_level_price = nearest_r["price"]

        if not direction or not signal_type:
            return

        # 成交量确认
        vol_avg = self._avg_volume(10)
        if vol_avg > 0 and bar["volume"] < vol_avg * self.cfg.volume_mult:
            self._log(f"信号{direction}({signal_type}) 量能不足: {bar['volume']}<{vol_avg*self.cfg.volume_mult:.0f}")
            return

        # 盈亏比检查
        stop_price = bar["low"] if direction == "call" else bar["high"]
        risk_per_share = abs(bar["close"] - stop_price)
        if risk_per_share <= 0:
            return
        target_distance = risk_per_share * self.cfg.risk.reward_risk_ratio
        target_price = bar["close"] + target_distance if direction == "call" else bar["close"] - target_distance

        # 执行开仓
        self._execute_open(
            direction=direction,
            bar=bar,
            signal_type=signal_type,
            key_level=key_level_price,
            stop_price=stop_price,
            target_price=target_price,
        )

    def _detect_bullish_signal(self, bar: Dict, prev: Dict) -> Optional[str]:
        """检测看涨信号，返回信号类型或 None"""
        body = abs(bar["close"] - bar["open"])
        if body <= 0:
            return None

        # 锤子线
        lower_shadow = min(bar["open"], bar["close"]) - bar["low"]
        upper_shadow = bar["high"] - max(bar["open"], bar["close"])
        ratio = self.cfg.candle.hammer_shadow_ratio
        if lower_shadow >= body * ratio and upper_shadow < body * 0.5:
            return "hammer"

        # 看涨吞没
        if self.cfg.candle.engulfing_enabled:
            if (bar["close"] > bar["open"] and prev["close"] < prev["open"]
                    and bar["open"] <= prev["close"] and bar["close"] >= prev["open"]):
                return "engulfing"

        # 连续阳线收盘递升
        n = self.cfg.candle.consecutive_bars
        if len(self.bars) >= n + 1:
            recent = self.bars[-(n + 1):]
            all_bull = all(b["close"] > b["open"] for b in recent[1:])
            rising = all(recent[i]["close"] < recent[i + 1]["close"] for i in range(n))
            if all_bull and rising:
                return f"consecutive_{n}"

        return None

    def _detect_bearish_signal(self, bar: Dict, prev: Dict) -> Optional[str]:
        """检测看跌信号，返回信号类型或 None"""
        body = abs(bar["close"] - bar["open"])
        if body <= 0:
            return None

        # 流星线/上吊线
        lower_shadow = min(bar["open"], bar["close"]) - bar["low"]
        upper_shadow = bar["high"] - max(bar["open"], bar["close"])
        ratio = self.cfg.candle.hammer_shadow_ratio
        if upper_shadow >= body * ratio and lower_shadow < body * 0.5:
            return "shooting_star"

        # 看跌吞没
        if self.cfg.candle.engulfing_enabled:
            if (bar["close"] < bar["open"] and prev["close"] > prev["open"]
                    and bar["open"] >= prev["close"] and bar["close"] <= prev["open"]):
                return "engulfing_bear"

        # 连续阴线收盘递降
        n = self.cfg.candle.consecutive_bars
        if len(self.bars) >= n + 1:
            recent = self.bars[-(n + 1):]
            all_bear = all(b["close"] < b["open"] for b in recent[1:])
            falling = all(recent[i]["close"] > recent[i + 1]["close"] for i in range(n))
            if all_bear and falling:
                return f"consecutive_bear_{n}"

        return None

    def _avg_volume(self, n: int) -> float:
        """最近n根K线平均成交量"""
        if len(self.bars) < n + 1:
            return 0
        vols = [b["volume"] for b in self.bars[-(n + 1):-1]]
        return sum(vols) / len(vols) if vols else 0

    # ------------------------------------------------------------------ #
    #  开仓
    # ------------------------------------------------------------------ #
    def _execute_open(self, direction: str, bar: Dict, signal_type: str,
                      key_level: float, stop_price: float, target_price: float):
        """执行开仓"""
        capital = getattr(self.trader, "actual_capital", 100000)
        risk_pct = self.cfg.risk.risk_per_trade_pct
        risk_amount = capital * risk_pct

        # neutral 时仓位减半
        pos_mult = 0.5 if self.trend_direction == "neutral" else 1.0
        risk_amount *= pos_mult

        if risk_amount <= 0:
            return

        current_price = getattr(self.trader, "current_price", 0)
        if current_price <= 0:
            return

        # 生成期权代码
        offset = self.cfg.risk.__dict__.get("option_offset",
                                             getattr(self.trader, "cfg", {}).get("option_offset", 2.0))
        opt_symbol = self._make_option_symbol(current_price, direction, offset)
        if not opt_symbol:
            return

        # 获取期权价格
        opt_price = self._get_opt_price(opt_symbol)
        if opt_price <= 0:
            opt_price = current_price * 0.02 * 1.08  # 兜底估算

        qty = max(1, int(risk_amount / (opt_price * 100)))
        if qty <= 0:
            return

        # 下单
        try:
            from longbridge.openapi import OrderSide, OrderType, TimeInForceType, OutsideRTH
            resp = self.trader.trade_ctx.submit_order(
                symbol=opt_symbol,
                order_type=OrderType.MO,
                side=OrderSide.Buy,
                submitted_quantity=Decimal(str(qty)),
                time_in_force=TimeInForceType.Day,
                outside_rth=OutsideRTH.AnyTime,
                remark=f"IRON-{direction}",
            )
            order_id = str(resp.order_id)
        except Exception as e:
            self._log(f"下单失败: {e}")
            return

        # 记录持仓
        self.state.position = {
            "symbol": opt_symbol,
            "dir": direction,
            "entry_opt_price": opt_price,
            "entry_stock_price": current_price,
            "entry_bar_low": bar["low"],
            "entry_bar_high": bar["high"],
            "stop_price": stop_price,
            "target_price": target_price,
            "qty": qty,
            "entry_time": time.time(),
            "peak_opt_price": opt_price,
            "signal_type": signal_type,
            "trend_at_entry": self.trend_direction,
            "key_level": key_level,
            "order_id": order_id,
        }

        self._log(
            f"开仓 {direction} {opt_symbol} x{qty} @{opt_price:.2f} "
            f"| 信号={signal_type} 趋势={self.trend_direction} "
            f"| SL=${stop_price:.2f} TP=${target_price:.2f} "
            f"| KL=${key_level:.2f}"
        )

        try:
            self.trader._add_event(
                f"[IRON] 开仓 {direction} {opt_symbol} x{qty} "
                f"@{opt_price:.2f} 信号={signal_type}",
                "iron"
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    #  持仓管理
    # ------------------------------------------------------------------ #
    def _manage_position(self, bar: Dict):
        """持仓管理: 止损/止盈/跟踪"""
        pos = self.state.position
        if not pos:
            return

        current_price = getattr(self.trader, "current_price", 0)
        if current_price <= 0:
            return

        entry_opt = pos.get("entry_opt_price", 0)
        stop_price = pos.get("stop_price", 0)
        target_price = pos.get("target_price", 0)
        direction = pos.get("dir", "call")
        entry_time = pos.get("entry_time", 0)
        elapsed_min = (time.time() - entry_time) / 60 if entry_time > 0 else 0

        # 获取当前期权价格
        opt_price = self._get_opt_price(pos["symbol"])
        if opt_price <= 0:
            return

        # 更新峰值
        if opt_price > pos.get("peak_opt_price", 0):
            pos["peak_opt_price"] = opt_price

        # 止损: 价格跌破/突破信号K线最低/最高价
        should_close = False
        close_reason = ""

        if direction == "call" and current_price < stop_price:
            should_close = True
            close_reason = f"止损(正股${current_price:.2f}<SL${stop_price:.2f})"
        elif direction == "put" and current_price > stop_price:
            should_close = True
            close_reason = f"止损(正股${current_price:.2f}>SL${stop_price:.2f})"

        # 止盈: 期权价格达到目标
        if not should_close and target_price > 0:
            pnl_pct = (opt_price - entry_opt) / entry_opt * 100 if entry_opt > 0 else 0
            risk_per_share = abs(bar["close"] - stop_price)
            if risk_per_share > 0:
                reward_risk = (current_price - bar["close"]) / risk_per_share if direction == "call" \
                    else (bar["close"] - current_price) / risk_per_share
                if reward_risk >= self.cfg.risk.reward_risk_ratio:
                    should_close = True
                    close_reason = f"止盈(盈亏比{reward_risk:.1f}>={self.cfg.risk.reward_risk_ratio})"

        # 跟踪止损: 从峰值回撤超过入场风险的1.5倍
        if not should_close and pos.get("peak_opt_price", 0) > entry_opt:
            peak = pos["peak_opt_price"]
            drawdown = (peak - opt_price) / peak if peak > 0 else 0
            entry_risk = abs(entry_opt - (stop_price * 0.01 * entry_opt / current_price)) / entry_opt if current_price > 0 else 0
            if drawdown > max(0.15, entry_risk * 1.5):
                should_close = True
                close_reason = f"跟踪止损(峰值${peak:.2f}回撤{drawdown*100:.1f}%)"

        # 时间止损: 15:50 ET 强制平仓
        et_min = self._et_min()
        if et_min >= 950:
            should_close = True
            close_reason = "收盘强制平仓"

        if should_close:
            self._execute_close(close_reason, opt_price)

    # ------------------------------------------------------------------ #
    #  平仓
    # ------------------------------------------------------------------ #
    def _execute_close(self, reason: str, opt_price: float):
        """执行平仓"""
        pos = self.state.position
        if not pos:
            return

        symbol = pos["symbol"]
        qty = pos.get("qty", 0)
        entry_price = pos.get("entry_opt_price", 0)
        pnl = (opt_price - entry_price) * qty * 100 if entry_price > 0 else 0
        pnl_pct = (opt_price - entry_price) / entry_price * 100 if entry_price > 0 else 0

        try:
            from longbridge.openapi import OrderSide, OrderType, TimeInForceType, OutsideRTH
            self.trader.trade_ctx.submit_order(
                symbol=symbol,
                order_type=OrderType.MO,
                side=OrderSide.Sell,
                submitted_quantity=Decimal(str(qty)),
                time_in_force=TimeInForceType.Day,
                outside_rth=OutsideRTH.AnyTime,
                remark=f"IRON-close",
            )
        except Exception as e:
            self._log(f"平仓失败: {e}")
            return

        # 记录交易
        trade = {
            "symbol": symbol,
            "dir": pos.get("dir"),
            "entry_price": entry_price,
            "exit_price": opt_price,
            "qty": qty,
            "pnl": pnl,
            "pnl_pct": pnl_pct,
            "reason": reason,
            "signal_type": pos.get("signal_type"),
            "trend_at_entry": pos.get("trend_at_entry"),
            "time": time.time(),
        }
        self.state.record_trade(trade)

        result = "WIN" if pnl > 0 else "LOSE"
        self._log(
            f"平仓 {symbol} {result} {reason} "
            f"| 入${entry_price:.2f}→出${opt_price:.2f} "
            f"| PnL=${pnl:+.2f}({pnl_pct:+.1f}%)"
        )

        try:
            self.trader._add_event(
                f"[IRON] 平仓 {result} {reason} PnL=${pnl:+.2f}({pnl_pct:+.1f}%)",
                "iron"
            )
        except Exception:
            pass

        self.state.position = None

    # ------------------------------------------------------------------ #
    #  辅助
    # ------------------------------------------------------------------ #
    def _make_option_symbol(self, stock_price: float, direction: str, offset: float) -> Optional[str]:
        """生成期权合约代码"""
        try:
            now_et = self._now_et()
            expiry = now_et.strftime("%y%m%d")
            if direction == "call":
                strike = math.floor(stock_price + offset)
            else:
                strike = math.ceil(stock_price - offset)
            suffix = "C" if direction == "call" else "P"
            strike_str = f"{int(strike * 1000):06d}"
            return f"QQQ{expiry}{suffix}{strike_str}.US"
        except Exception:
            return None

    def _get_opt_price(self, symbol: str) -> float:
        """获取期权价格"""
        # 优先从 tick 缓存获取
        try:
            cache = getattr(self.trader, "_tick_price_cache", {})
            if symbol in cache:
                price = cache[symbol].get("price", 0)
                if price > 0:
                    return price
        except Exception:
            pass

        # 主动查询
        try:
            if hasattr(self.trader, "quote_ctx") and self.trader.quote_ctx:
                qt = self.trader.quote_ctx.quote([symbol])
                if qt and hasattr(qt[0], "last_done") and qt[0].last_done > 0:
                    return float(qt[0].last_done)
        except Exception:
            pass

        return 0

    # ------------------------------------------------------------------ #
    #  强制平仓 & 状态持久化
    # ------------------------------------------------------------------ #
    def force_close_all(self, reason: str = "force"):
        """系统关闭时强制平仓"""
        if not self.state.position:
            return
        opt_price = self._get_opt_price(self.state.position["symbol"])
        if opt_price <= 0:
            opt_price = self.state.position.get("entry_opt_price", 0)
        self._execute_close(reason, opt_price)

    def get_state(self) -> dict:
        return self.state.to_dict()

    def restore_state(self, data: dict):
        """从持久化数据恢复"""
        if not data:
            return
        self.state.position = data.get("position")
        self.state.trades_today = data.get("trades_today", [])
        self.state.trade_count = data.get("trade_count", 0)
        self.state.consecutive_losses = data.get("consecutive_losses", 0)
        self.state.daily_pnl = data.get("daily_pnl", 0)
        self.state.pause_until = data.get("pause_until", 0)
        self.state.current_date = data.get("current_date", "")
        if self.state.position:
            self._log(f"恢复持仓: {self.state.position.get('symbol')} {self.state.position.get('dir')}")
