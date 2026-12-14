# -*- coding: utf-8 -*-
"""PA-Strategy v1.1 核心引擎"""
import os
import time
import math
import json
from datetime import datetime, timedelta, time
from typing import Optional, Dict
from decimal import Decimal

from .pa_config import PAConfig
from .pa_state import PAState
from .pa_signal import PASignalDetector
from .pa_risk import PARiskManager

try:
    from zoneinfo import ZoneInfo
    TZ_ET = ZoneInfo("America/New_York")
except Exception:
    import pytz
    TZ_ET = pytz.timezone("US/Eastern")


class PAEngine:
    """PA-Strategy 核心引擎 — 调度信号检测、出场、开仓"""

    def __init__(self, raw_cfg: dict, trader):
        """
        raw_cfg: settings.json 中 pa_strategy 节
        trader:  主策略 QQQLiveTrader 实例（只读访问）
        """
        self.cfg = PAConfig(raw_cfg)
        self.trader = trader
        self.state = PAState(state_dir=trader._app_dir() if hasattr(trader, "_app_dir") else ".")
        self.signal = PASignalDetector(self.cfg)
        self.risk = PARiskManager(self.cfg)

        self._bar_index = 0
        self._last_date = ""

        # v7.2: 每日手续费累计
        self.daily_fee = 0.0

        # ================================================================ #
        #  [P0] PA 引擎淘汰阶段限制
        # ================================================================ #
        self.phase_out_enabled = True
        self.PA_DAILY_MAX_TRADES = 3
        self.PA_MAX_CONTRACTS_PER_TRADE = 50
        self.PA_POSITION_MULTIPLIER = 0.3
        self._phase_out_trade_count = 0
        self._phase_out_trade_date = ""

        # ================================================================ #
        #  v7.4: 日盈利保护 + 反手冷却 + 熔断
        # ================================================================ #
        # Fix#1: 日盈利保护
        self.protect_mode_active = False
        self._last_winning_trade_dir = None

        # Fix#2: 反手冷却
        self._reverse_cooldown_until = 0.0
        self._direction_cooldown_until: Dict[str, float] = {}

        # Fix#6: 连续亏损熔断
        self._breaker_until = 0.0
        self._breaker_triggered = False

        self._log("PA-Strategy v1.3 初始化 (v7.4修复)")

    def _log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[PA] {msg}"
        print(f"  {line}")
        try:
            self.trader.events.append({"time": ts, "msg": line, "tag": "pa"})
        except Exception:
            pass

    def _app_dir(self) -> str:
        if hasattr(self.trader, "_app_dir"):
            return self.trader._app_dir()
        return os.path.dirname(os.path.abspath(__file__))

    # ------------------------------------------------------------------ #
    #  日初重置
    # ------------------------------------------------------------------ #
    def _maybe_reset_daily(self):
        today = datetime.now(TZ_ET).strftime("%Y-%m-%d")
        if today != self._last_date:
            self._last_date = today
            self.state.reset_daily(today)
            self.signal.reset()
            self._bar_index = 0
            self._log(f"日初重置 {today}")

    # ------------------------------------------------------------------ #
    #  时段判断
    # ------------------------------------------------------------------ #
    def _is_0dte_window(self, et_min: int) -> bool:
        return self.cfg.window_0dte_start <= et_min <= self.cfg.window_0dte_end

    def _is_1dte_window(self, et_min: int) -> bool:
        return self.cfg.window_1dte_start <= et_min <= self.cfg.window_1dte_end

    def _can_open_at(self, et_min: int) -> bool:
        return et_min < self.cfg.no_open_after

    def _is_1dte(self, et_min: int) -> bool:
        return self._is_1dte_window(et_min)

    # ------------------------------------------------------------------ #
    #  K线回调
    # ------------------------------------------------------------------ #
    # ------------------------------------------------------------------ #
    #  开盘冻结检查 (Fix#1)
    # ------------------------------------------------------------------ #
    def _is_open_freeze(self) -> bool:
        """检查当前是否处于开盘冻结期"""
        now_et = datetime.now(TZ_ET)
        cur_min = now_et.hour * 60 + now_et.minute
        _freeze_cfg = {}
        try:
            _freeze_cfg = getattr(self.trader, 'cfg', {}).get('alpha_v7', {}).get('freeze_on_open', {})
        except Exception:
            pass
        _enabled = _freeze_cfg.get('enabled', True)
        if not _enabled:
            return False
        _freeze_sec = _freeze_cfg.get('end_seconds', 300)
        _freeze_min = _freeze_sec // 60
        return (9 * 60 + 30) <= cur_min < (9 * 60 + 30 + _freeze_min)

    # ------------------------------------------------------------------ #
    #  v7.2 Fix#1: 追高急涨过滤器
    # ------------------------------------------------------------------ #
    def _check_rapid_move_filter(self, direction: str) -> bool:
        """检查是否在急涨/急跌后追单"""
        if not getattr(self.cfg, 'rapid_move_enabled', True):
            return True
        lookback = getattr(self.cfg, 'rapid_move_lookback_bars', 10)
        threshold = getattr(self.cfg, 'rapid_move_threshold_pct', 0.8)

        if len(self.signal.bars) < lookback:
            return True
        if len(self.signal.bars) < lookback + 1:
            return True

        start_price = self.signal.bars[-(lookback + 1)]['close']
        current_price = self.signal.bars[-1]['close']
        if start_price <= 0:
            return True

        move_pct = (current_price - start_price) / start_price * 100

        if direction == 'call' and move_pct > threshold:
            self._log(f"⛔ 追高急涨过滤器: {lookback}分钟急涨{move_pct:.2f}%，禁止追高CALL")
            return False

        if direction == 'put' and move_pct < -threshold:
            self._log(f"⛔ 追高急涨过滤器: {lookback}分钟急跌{move_pct:.2f}%，禁止追低PUT")
            return False

        return True

    # ------------------------------------------------------------------ #
    #  v7.5 Fix#1: 趋势对齐检查（下跌趋势禁CALL，上涨趋势禁PUT）
    # ------------------------------------------------------------------ #
    def _check_trend_alignment(self, direction: str) -> bool:
        """只允许顺势交易。下跌趋势禁CALL，上涨趋势禁PUT"""
        if not getattr(self.cfg, 'trend_alignment_enabled', True):
            return True
        bars = self.signal.bars
        if len(bars) < 6:
            return True
        closes = [b['close'] for b in bars[-6:-1]]
        if len(closes) < 2:
            return True
        # 趋势方向：比较第1根和最后一根收盘价
        trend = 1 if closes[-1] > closes[0] else -1  # 1=上涨, -1=下跌
        if trend == -1 and direction == 'call':
            self._log("⛔ 趋势对齐: 下跌趋势中禁止CALL")
            return False
        if trend == 1 and direction == 'put':
            self._log("⛔ 趋势对齐: 上涨趋势中禁止PUT")
            return False
        return True

    # ------------------------------------------------------------------ #
    #  v7.2 Fix#2: 方向净敞口限制 (v7.5: 改为实际张数检查)
    # ------------------------------------------------------------------ #
    def _check_direction_exposure(self, new_direction: str, expected_qty: int = 1) -> bool:
        """检查PA引擎方向净敞口是否超限（基于实际张数）"""
        if not getattr(self.cfg, 'dir_exp_enabled', True):
            return True
        max_exp = getattr(self.cfg, 'dir_exp_max_exposure_ratio', 0.65)

        call_contracts = 0
        put_contracts = 0
        for t in self.state.trades_today:
            d = t.get('dir', '')
            q = t.get('qty', 0)
            if d == 'call':
                call_contracts += q
            elif d == 'put':
                put_contracts += q

        total = call_contracts + put_contracts
        if total == 0:
            return True

        if new_direction == 'call':
            new_total = total + expected_qty
            new_call = call_contracts + expected_qty
            if new_call / new_total > max_exp:
                self._log(f"⛔ 方向敞口限制: CALL敞口{new_call/new_total*100:.0f}% > {max_exp*100:.0f}%，拒绝")
                return False
        else:
            new_total = total + expected_qty
            new_put = put_contracts + expected_qty
            if new_put / new_total > max_exp:
                self._log(f"⛔ 方向敞口限制: PUT敞口{new_put/new_total*100:.0f}% > {max_exp*100:.0f}%，拒绝")
                return False

        return True

    # ------------------------------------------------------------------ #
    #  v7.2 Fix#5: 午后仓位衰减
    # ------------------------------------------------------------------ #
    def _get_time_multiplier(self) -> float:
        """根据美东时间返回仓位乘数"""
        if not getattr(self.cfg, 'time_decay_enabled', True):
            return 1.0
        slots = getattr(self.cfg, 'time_decay_slots', [])
        if not slots:
            return 1.0

        now_et = datetime.now(TZ_ET)
        cur_min = now_et.hour * 60 + now_et.minute

        # 按时间区间匹配
        mult = 1.0
        for slot in slots:
            start_str = slot.get('start', '00:00')
            end_str = slot.get('end', '23:59')
            try:
                sh, sm = map(int, start_str.split(':'))
                eh, em = map(int, end_str.split(':'))
                start_m = sh * 60 + sm
                end_m = eh * 60 + em
                if start_m <= cur_min < end_m:
                    mult = slot.get('multiplier', mult)
                    break
            except Exception:
                pass

        return mult

    # ================================================================ #
    #  v7.4 Fix#5: 增强版午后交易限制（替代原 _get_time_multiplier）
    # ================================================================ #
    def _get_afternoon_restriction(self) -> dict:
        """午后交易限制：返回 {pos_multiplier, require_consecutive, score_bonus}"""
        default = {"pos_multiplier": 1.0, "require_consecutive": 0, "score_bonus": 0}
        if not getattr(self.cfg, 'afternoon_restriction_enabled', True):
            return default

        slots = getattr(self.cfg, 'afternoon_restriction_slots', [])
        if not slots:
            return default

        now_et = datetime.now(TZ_ET)
        cur_min = now_et.hour * 60 + now_et.minute

        for slot in slots:
            start_str = slot.get('start', '')
            end_str = slot.get('end', '')
            try:
                sh, sm = map(int, start_str.split(':'))
                eh, em = map(int, end_str.split(':'))
                start_m = sh * 60 + sm
                end_m = eh * 60 + em
                if start_m <= cur_min < end_m:
                    return {
                        "pos_multiplier": slot.get('pos_multiplier', 1.0),
                        "require_consecutive": slot.get('require_consecutive', 0),
                        "score_bonus": slot.get('score_bonus', 0),
                    }
            except Exception:
                pass

        return default

    # ================================================================ #
    #  v7.4 Fix#1: 日盈利目标 + 获利保护机制
    # ================================================================ #
    def _check_profit_protection(self) -> bool:
        """日盈利保护：达到目标后进入保护模式。返回 True=保护模式已激活"""
        if not getattr(self.cfg, 'profit_protect_enabled', True):
            return False

        daily_target = getattr(self.cfg, 'profit_protect_daily_target', 15000)
        if self.state.daily_pnl >= daily_target and not self.protect_mode_active:
            self.protect_mode_active = True
            self._log(f"💰 日盈利达 ${self.state.daily_pnl:.0f} >= ${daily_target}，进入保护模式")
            self._log(f"  保护模式：仓位降至30%，禁止反手，仅允许盈利方向交易")
            return True

        return self.protect_mode_active

    def _check_reverse_trade(self, direction: str) -> bool:
        """保护模式下禁止反手。返回 True=允许交易"""
        if not self.protect_mode_active:
            return True
        if not getattr(self.cfg, 'profit_protect_reverse_trade_block', True):
            return True

        # 获取最近一笔盈利交易的方向
        last_winning_dir = None
        for t in reversed(self.state.trades_today):
            if t.get('pnl', 0) > 0:
                last_winning_dir = t.get('dir', None)
                break

        if last_winning_dir and last_winning_dir != direction:
            self._log(
                f"⛔ 保护模式：禁止反手（盈利方向 {last_winning_dir}，当前方向 {direction}）"
            )
            return False
        return True

    def _check_drawdown_protection(self) -> bool:
        """峰值回撤保护：从日盈利峰值回撤超30%时停止开仓"""
        if not getattr(self.cfg, 'profit_protect_enabled', True):
            return True
        peak = self.state.daily_peak_pnl
        if peak <= 0:
            return True

        drawdown_pct = getattr(self.cfg, 'profit_protect_drawdown_stop_pct', 0.30)
        current = self.state.daily_pnl
        if current <= 0:
            # 已经亏到负数，直接熔断
            self._log(f"⛔ 峰值回撤 100% → 已亏损，停止开新仓")
            return False

        dd = (peak - current) / peak
        if dd > drawdown_pct:
            self._log(f"⛔ 峰值回撤 {dd*100:.0f}% > {drawdown_pct*100:.0f}%，停止开新仓")
            return False

        return True

    # ================================================================ #
    #  v7.4 Fix#2: 方向趋势跟踪 + 反手冷却
    # ================================================================ #
    def _check_reverse_cooldown(self, direction: str) -> bool:
        """反手冷却：亏损后不能立刻反向开仓"""
        if not getattr(self.cfg, 'reverse_cooldown_enabled', True):
            return True

        import time as _time
        now_ts = _time.time()

        # 检查通用反手冷却（上一笔亏损后反向）
        if now_ts < self._reverse_cooldown_until:
            remaining = int(self._reverse_cooldown_until - now_ts)
            self._log(f"⏳ 反手冷却中，剩余 {remaining} 秒")
            return False

        # 检查方向级别冷却（某一方向连续亏损后冷却）
        dir_until = self._direction_cooldown_until.get(direction, 0.0)
        if now_ts < dir_until:
            remaining = int(dir_until - now_ts)
            self._log(f"⏳ {direction.upper()} 方向冷却中，剩余 {remaining} 秒")
            return False

        # 检查最近一笔交易是否亏损且方向相反
        trades = self.state.trades_today
        if len(trades) == 0:
            return True

        last_trade = trades[-1]
        last_dir = last_trade.get('dir', '')
        last_pnl = last_trade.get('pnl', 0)

        # 上一笔亏损且方向相反 → 反手冷却
        if last_pnl < 0 and last_dir and last_dir != direction:
            cooldown = getattr(self.cfg, 'reverse_cooldown_cooldown_seconds', 300)
            self._reverse_cooldown_until = now_ts + cooldown
            self._log(
                f"⏳ 反手冷却 {cooldown}秒（上一笔 {last_dir} 亏损 ${last_pnl:.0f}，"
                f"尝试反向 {direction}）"
            )
            return False

        # 连续N笔同方向亏损 → 该方向冷却
        threshold = getattr(self.cfg, 'reverse_cooldown_consecutive_losses_threshold', 2)
        dir_loss_cooldown = getattr(self.cfg, 'reverse_cooldown_direction_loss_cooldown_seconds', 600)
        recent_same_dir = [t for t in trades[-3:] if t.get('dir') == direction]
        if len(recent_same_dir) >= threshold and all(t.get('pnl', 0) < 0 for t in recent_same_dir[-threshold:]):
            self._direction_cooldown_until[direction] = now_ts + dir_loss_cooldown
            self._log(
                f"⏳ {direction.upper()} 连续 {threshold} 笔亏损，方向冷却 {dir_loss_cooldown}秒"
            )
            return False

        return True

    # ================================================================ #
    #  v7.4 Fix#6: 连续亏损熔断
    # ================================================================ #
    def _check_consecutive_loss_breaker(self) -> bool:
        """连续亏损熔断：3笔连亏熔断15分钟，日亏$5K熔断全天"""
        if not getattr(self.cfg, 'breaker_enabled', True):
            return True

        import time as _time
        now_ts = _time.time()

        # 日内累计亏损熔断
        daily_loss_limit = getattr(self.cfg, 'breaker_daily_loss_limit', 5000)
        if self.state.daily_pnl < -daily_loss_limit:
            if not self._breaker_triggered:
                self._log(f"⛔ 日亏损 ${self.state.daily_pnl:.0f} < -${daily_loss_limit}，全天熔断！")
                self._breaker_triggered = True
            return False

        # 熔断中
        if now_ts < self._breaker_until:
            remaining = int(self._breaker_until - now_ts)
            self._log(f"⏳ 连续亏损熔断中，剩余 {remaining} 秒")
            return False

        # 检查最近交易是否连续亏损
        loss_count = getattr(self.cfg, 'breaker_loss_count', 3)
        breaker_minutes = getattr(self.cfg, 'breaker_breaker_minutes', 15)

        trades = self.state.trades_today
        if len(trades) >= loss_count:
            recent = trades[-loss_count:]
            if all(t.get('pnl', 0) < 0 for t in recent):
                self._breaker_until = now_ts + breaker_minutes * 60
                self._log(
                    f"⛔ 连续 {loss_count} 笔亏损，熔断 {breaker_minutes} 分钟"
                )
                return False

        return True

    # ================================================================ #
    #  v7.4 Fix#7: 每周期权常态化配置
    # ================================================================ #
    def _get_expiry_preference(self) -> dict:
        """到期日偏好：返回周权占比"""
        if not getattr(self.cfg, 'weekly_enabled', True):
            return {"weekly_ratio": 0.0}

        from datetime import datetime as _dt
        weekday = _dt.now().weekday()

        # 周四/周五：周权占比提升至30%（应对0DTE流动性风险）
        if weekday in [3, 4]:  # 周四=3, 周五=4
            ratio = getattr(self.cfg, 'weekly_thursday_friday_ratio', 0.30)
        else:
            ratio = getattr(self.cfg, 'weekly_weekly_ratio', 0.20)

        return {"weekly_ratio": ratio}

    # ------------------------------------------------------------------ #
    #  v7.2 Fix#9: 尾盘熔断 (15:45 ET后)
    # ------------------------------------------------------------------ #
    def _is_tail_session(self) -> bool:
        """检查是否处于尾盘熔断期"""
        if not getattr(self.cfg, 'tail_enabled', True):
            return False
        tail_start = getattr(self.cfg, 'tail_start', '15:45:00')
        now_et = datetime.now(TZ_ET)
        try:
            parts = tail_start.split(':')
            tail_min = int(parts[0]) * 60 + int(parts[1]) if len(parts) >= 2 else 945
            cur_min = now_et.hour * 60 + now_et.minute
            return cur_min >= tail_min
        except Exception:
            return False

    # ------------------------------------------------------------------ #
    #  v7.2 Fix#10: 日手续费熔断
    # ------------------------------------------------------------------ #
    def _check_daily_fee_limit(self, estimated_fee: float) -> bool:
        """检查日手续费是否超限"""
        limit = getattr(self.cfg, 'contract_limit_daily_fee_limit', 2000)
        current_fee = getattr(self.state, 'daily_fee', 0.0)
        if current_fee + estimated_fee > limit:
            self._log(f"⛔ 日手续费熔断: 累计${current_fee:.0f}+{estimated_fee:.0f} > ${limit}，停止开仓")
            return False
        return True

    # ------------------------------------------------------------------ #
    #  v7.2 Fix#8: 订单提交+状态同步
    # ------------------------------------------------------------------ #
    def _submit_order_with_sync(self, symbol: str, side_str: str, qty: int,
                                 remark: str = "PA"):
        """提交订单并同步broker状态，避免cancelled_timeout误判"""
        try:
            from longbridge.openapi import OrderSide, OrderType, TimeInForceType, OutsideRTH

            side = OrderSide.Buy if side_str == "buy" else OrderSide.Sell
            resp = self.trader.trade_ctx.submit_order(
                symbol=symbol,
                order_type=OrderType.MO,
                side=side,
                submitted_quantity=Decimal(str(qty)),
                time_in_force=TimeInForceType.Day,
                outside_rth=OutsideRTH.AnyTime,
                remark=remark,
            )
            order_id = resp.order_id

            # 强制同步broker订单状态
            self._sync_longbridge_orders()
            return order_id
        except Exception as e:
            self._log(f"订单提交失败: {e}")
            return None

    def _sync_longbridge_orders(self):
        """同步Longbridge broker订单状态（v7.5: 增加限速和退避）"""
        import time as _time
        retries = getattr(self.cfg, 'order_max_retries', 12)
        interval = getattr(self.cfg, 'order_retry_interval_seconds', 3)

        # v7.5: API调用前先等待，避免连续调用触发限流
        _time.sleep(0.5)

        for attempt in range(retries):
            try:
                orders = self.trader.trade_ctx.today_orders()
                pending = [o for o in orders if hasattr(o, 'status') and
                          str(o.status) in ('SUBMITTED', 'FILLED_PARTIALLY', 'WAITING_SUBMIT', 'CANCELLED_PARTIALLY')]
                if not pending:
                    break  # 所有订单已终态
                _time.sleep(interval)
            except Exception as e:
                err_str = str(e).lower()
                # v7.5: API限流检测 → 指数退避
                if any(kw in err_str for kw in ('rate', 'limit', '429', 'too many', 'throttl')):
                    backoff = min(interval * (attempt + 2), 30)
                    self._log(f"⏳ API限流，退避{backoff:.0f}s")
                    _time.sleep(backoff)
                else:
                    _time.sleep(interval)

        self._log(f"订单状态同步完成 (尝试{retries}次)")

    def on_candlestick(self, candle: dict, et_min: int = None):
        """
        由主策略 _on_candlestick 末尾调用
        candle: {open, high, low, close, volume, time}
        et_min: 美东当前分钟数（可选，不传则自行计算）
        """
        if not self.cfg.enabled:
            return

        # [Fix#1] 开盘冻结检查 — 禁止冻结期内开仓
        if self._is_open_freeze():
            if not getattr(self, '_freeze_logged', False):
                self._log("🔒 PA引擎：开盘冻结期 (09:30-09:35 ET)，跳过所有开仓")
                self._freeze_logged = True
            return
        self._freeze_logged = False

        # [Fix#9] 尾盘熔断 — 15:45 ET后停止开仓（仍管理持仓）
        if self._is_tail_session():
            if not getattr(self, '_tail_logged', False):
                self._log("⛔ PA引擎：尾盘熔断期 (15:45 ET后)，停止开仓")
                self._tail_logged = True
            # 尾盘不禁止持仓管理
            if self.state.position:
                self._manage_position(candle, et_min)
            return
        self._tail_logged = False

        self._maybe_reset_daily()

        now = datetime.now(TZ_ET)
        if et_min is None:
            et_min = now.hour * 60 + now.minute
        today = now.strftime("%Y-%m-%d")

        # 日期变化重置
        if today != self.state.current_date:
            self.state.reset_daily(today)
            self.signal.reset()
            self._bar_index = 0

        bar = {
            "open": float(candle.get("open", 0)),
            "high": float(candle.get("high", 0)),
            "low": float(candle.get("low", 0)),
            "close": float(candle.get("close", 0)),
            "volume": int(candle.get("volume", 0)),
        }

        self.signal.on_bar(bar, self._bar_index)
        # v7.4: 推送K线给风控模块（ATR计算用）
        self.risk.on_bar(bar)

        # --- 出场管理 ---
        if self.state.position:
            self._manage_position(bar, et_min)

        # --- 信号检测（无持仓时）---
        if not self.state.position and self._can_open_at(et_min):
            self._check_signals(et_min)

        self._bar_index += 1
        self.state.save()

    # ------------------------------------------------------------------ #
    #  定时器
    # ------------------------------------------------------------------ #
    def on_timer(self, et_min: int = None):
        """由主策略 _check_signal_20s 调用"""
        if not self.cfg.enabled:
            return
        if not self.state.position:
            return

        now = datetime.now(TZ_ET)
        if et_min is None:
            et_min = now.hour * 60 + now.minute

        # 获取当前期权价格
        pos = self.state.position
        symbol = pos.get("symbol", "")
        if not symbol:
            return

        opt_price = self._get_opt_price(symbol)
        if opt_price <= 0:
            return

        # 获取正股当前K线（最近一根完成的）
        bar = self._get_last_bar()
        if not bar:
            return

        exit_action = self.risk.evaluate_exits(pos, bar, opt_price, et_min)
        if exit_action:
            self._execute_close(exit_action["reason"], exit_action["price"])

    # ------------------------------------------------------------------ #
    #  信号检测
    # ------------------------------------------------------------------ #
    def _check_signals(self, et_min: int):
        # ================================================================ #
        #  [P0] PA 引擎淘汰限制: 每日开仓次数上限
        # ================================================================ #
        today_str = datetime.now().strftime("%Y-%m-%d")
        if today_str != self._phase_out_trade_date:
            self._phase_out_trade_count = 0
            self._phase_out_trade_date = today_str
        if self.phase_out_enabled and self._phase_out_trade_count >= self.PA_DAILY_MAX_TRADES:
            self._log(f"[P0] 已达日上限({self.PA_DAILY_MAX_TRADES}笔), PA信号跳过")
            return

        is_1dte = self._is_1dte(et_min)
        ok, reason = self.state.can_open_new(self.cfg.risk, is_1dte)
        if not ok:
            return

        # ================================================================ #
        #  v7.4 全局风控检查（在信号检测前运行）
        # ================================================================ #

        # Fix#1: 日盈利保护 — 已达目标则仓位降低、限制反手
        protect_active = self._check_profit_protection()

        # Fix#6: 连续亏损熔断
        if not self._check_consecutive_loss_breaker():
            return

        # Fix#1: 峰值回撤保护
        if not self._check_drawdown_protection():
            return

        # ⭐ 优化#1：加速度引擎 — 优先检测（默认启用）
        accel = self.signal.detect_acceleration_signal()
        if accel:
            dir = accel['direction']
            # Fix#1: 保护模式下禁止反手
            if protect_active and not self._check_reverse_trade(dir):
                return
            # Fix#2: 反手冷却
            if not self._check_reverse_cooldown(dir):
                return
            # [Fix#3] 方向稳定性检查
            _stable, _reason = self.signal.is_direction_stable(dir)
            if not _stable:
                self._log(f"⚠️ PA加速度引擎被拦截: {_reason}")
            elif not self._check_trend_alignment(dir):
                pass
            elif not self._check_rapid_move_filter(dir):
                pass
            else:
                self._log(f"⚡ 加速度引擎触发: {dir} (仓位{accel['position_mult']*100:.0f}%)")
                self._open_position(accel, et_min, protect_active=protect_active)
            return

        # 回退：主信号（确认型，原逻辑）
        sig = self.signal.detect_main_signal(self._bar_index, et_min)
        if sig:
            dir = sig['direction']
            # Fix#1: 保护模式下禁止反手
            if protect_active and not self._check_reverse_trade(dir):
                return
            # Fix#2: 反手冷却
            if not self._check_reverse_cooldown(dir):
                return
            # [Fix#3] 方向稳定性检查
            _stable, _reason = self.signal.is_direction_stable(dir)
            if not _stable:
                self._log(f"⚠️ PA主信号被拦截: {_reason}")
            elif not self._check_trend_alignment(dir):
                pass
            elif not self._check_rapid_move_filter(dir):
                pass
            else:
                self._open_position(sig, et_min, protect_active=protect_active)
            return

        # 辅助信号（反转，每日限1次）
        if self.state.reversal_count_today < self.cfg.risk.get("max_reversal_per_day", 1):
            rev = self.signal.detect_reversal_signal()
            if rev:
                dir = rev['direction']
                # Fix#1: 保护模式下禁止反手
                if protect_active and not self._check_reverse_trade(dir):
                    return
                # Fix#2: 反手冷却
                if not self._check_reverse_cooldown(dir):
                    return
                # [Fix#3] 方向稳定性检查
                _stable, _reason = self.signal.is_direction_stable(dir)
                if not _stable:
                    self._log(f"⚠️ PA反转信号被拦截: {_reason}")
                elif not self._check_trend_alignment(dir):
                    pass
                elif not self._check_rapid_move_filter(dir):
                    pass
                else:
                    self._open_position(rev, et_min, is_reversal=True, protect_active=protect_active)

    # ------------------------------------------------------------------ #
    #  开仓
    # ------------------------------------------------------------------ #
    # ------------------------------------------------------------------ #
    #  入场百分位监控（优化#4）
    # ------------------------------------------------------------------ #
    def _check_entry_percentile(self, entry_price: float, direction: str,
                                lookback: int = 10) -> tuple:
        """
        入场百分位实时监控风控。
        返回 (ok: bool, reduce_factor: float)
          - ok=False 时直接拒绝开仓
          - reduce_factor 为仓位缩减系数
        """
        bars = self.signal.bars[-lookback:]
        if len(bars) < lookback:
            return True, 1.0

        high = max(b["high"] for b in bars)
        low = min(b["low"] for b in bars)
        range_val = high - low
        if range_val <= 0:
            return True, 1.0

        percentile = (entry_price - low) / range_val

        if direction == "call":
            if percentile > 0.80:
                self._log(f"⛔ 入场百分位{percentile*100:.0f}% >80%，拒绝开仓(追高)")
                return False, 0.0
            elif percentile > 0.75:
                self._log(f"⚠️ 入场百分位{percentile*100:.0f}% >75%，仓位减半")
                return True, 0.5
        else:  # put
            if percentile < 0.10:
                self._log(f"⛔ 入场百分位{percentile*100:.0f}% <10%，拒绝开仓(追低)")
                return False, 0.0
            elif percentile < 0.25:
                self._log(f"⚠️ 入场百分位{percentile*100:.0f}% <25%，仓位减半")
                return True, 0.5

        return True, 1.0

    # ------------------------------------------------------------------ #
    #  连胜冷却检查（优化#3）
    # ------------------------------------------------------------------ #
    def _check_win_streak_cooldown(self, direction: str) -> tuple:
        """
        检查同方向连续盈利后的强制冷却。
        返回 (ok: bool, pos_reduce: float)
          - ok=False 表示冷却中
          - pos_reduce 为仓位缩减系数
        """
        import time
        now = time.time()

        # 强制冷却未到期
        if now < self.state.win_streak_cooldown_until:
            remaining = self.state.win_streak_cooldown_until - now
            self._log(f"⏳ 连胜冷却中({direction})，还需{remaining:.0f}s")
            return False, 0.0

        streak = self.state.consecutive_wins_by_dir.get(direction, 0)

        if streak >= 2:
            # 连续2笔同方向盈利 → 第三笔仓位30% + 强制冷却60s
            self._log(f"🔥 同方向连胜{streak}笔({direction})，仓位降至30%，冷却60s")
            self.state.win_streak_cooldown_until = now + 60.0
            return True, 0.30

        # 检查最近3笔同方向中有2笔盈利
        if streak >= 1:
            recent_same_dir = [
                t for t in self.state.trades_today[-5:]
                if t.get("dir") == direction
            ]
            wins = sum(1 for t in recent_same_dir if t.get("pnl", 0) > 0)
            if len(recent_same_dir) >= 2 and wins >= 2:
                self._log(f"⚠️ {direction}方向近期{wins}/{len(recent_same_dir)}笔盈利，仓位降至50%")
                return True, 0.50

        return True, 1.0

    def _open_position(self, sig: Dict, et_min: int, is_reversal: bool = False,
                        protect_active: bool = False):
        direction = sig["direction"]
        is_1dte = self._is_1dte(et_min)
        is_lv = sig.get("low_volume", False)
        # v7.4: sig.position_mult 仅保留信号原始乘数，其余乘数由 PositionCalculator 统一处理
        sig_pos_mult = sig.get("position_mult", 1.0)
        time_stop_mult = sig.get("time_stop_mult", 1.0)

        current_price = getattr(self.trader, "current_price", 0)
        if current_price <= 0:
            return

        # ================================================================ #
        #  v7.2 Fix#2: 方向净敞口限制 (前置守卫，张数未知时粗略检查)
        # ================================================================ #
        if not self._check_direction_exposure(direction, expected_qty=1):
            return False

        # ================================================================ #
        #  入场百分位守卫检查 (仅检查极端拒绝条件)
        # ================================================================ #
        percentile_guard_ok, _ = self._check_entry_percentile(current_price, direction)
        if not percentile_guard_ok:
            return

        # ================================================================ #
        #  连胜冷却守卫检查 (仅检查冷却中)
        # ================================================================ #
        cooldown_guard_ok, _ = self._check_win_streak_cooldown(direction)
        if not cooldown_guard_ok:
            return

        # --- 连胜冷却检查 ---
        cooldown_ok, cooldown_reduce = self._check_win_streak_cooldown(direction)
        if not cooldown_ok:
            return

        # ================================================================ #
        #  v7.4: 固定张数模式 — PositionCalculator
        # ================================================================ #

        # 生成期权代码
        offset = self.cfg.offset_1dte if is_1dte else self.cfg.offset_0dte
        symbol = self._make_option_symbol(current_price, direction, offset, is_1dte)
        if not symbol:
            return

        # 获取期权价格
        opt_price = self._get_opt_price(symbol)
        if opt_price <= 0:
            opt_price = current_price * 0.02 * (1 + self.cfg.ask_markup_0dte)

        # ================================================================ #
        #  v7.2 Fix#4: 最低期权价格过滤
        # ================================================================ #
        min_opt_price = getattr(self.cfg, 'contract_limit_min_option_price', 0.70)
        if opt_price < min_opt_price and opt_price > 0:
            self._log(f"⛔ 期权价${opt_price:.2f} < ${min_opt_price}，拒绝开仓")
            return

        # ================================================================ #
        #  v7.4: PositionCalculator 计算张数
        # ================================================================ #
        half_price_threshold = getattr(self.cfg, 'contract_limit_half_position_price_threshold', 1.00)
        context = {
            'direction': direction,
            'entry_percentile': self._calc_percentile(current_price),
            'signal_pos_mult': sig_pos_mult,
            'daily_pnl': self.state.daily_pnl,
            'daily_peak': self.state.daily_peak_pnl,
            'consecutive_losses': self.state.consecutive_losses,
            'is_pa_engine': True,
            'is_weekly': self._get_expiry_preference()['weekly_ratio'] > 0 and is_1dte,
            'is_right_side': self._is_right_side_confirmed(sig),
            'is_left_side': self._is_left_side_speculative(sig),
            'protect_active': protect_active,
            'low_option_price': opt_price < half_price_threshold and opt_price > 0,
            'bars': self.signal.bars,  # v7.5 Fix#3: 趋势确认仓位保底
        }

        calculator = self._get_position_calculator()
        qty, calc_msg = calculator.calculate(context)

        if qty == 0:
            self._log(f"⛔ 仓位计算拒绝: {calc_msg}")
            return

        # ================================================================ #
        #  v7.5 Fix#2: 方向净敞口重新检查（基于实际张数）
        # ================================================================ #
        if not self._check_direction_exposure(direction, expected_qty=qty):
            self._log(f"⛔ 实际张数{qty}张方向敞口超限，拒绝")
            return

        # 日志输出乘数链
        chain = calculator._last_chain
        chain_str = " ".join(f"{k}={v}" for k, v in chain.items())
        self._log(f"📊 固定张数: base={calculator.base_contracts} | {chain_str}")

        # ================================================================ #
        #  v7.2 Fix#10: 日手续费熔断
        # ================================================================ #
        est_fee = qty * 2 * 1.0  # 估计：每张双边约$1
        if not self._check_daily_fee_limit(est_fee):
            return

        # ================================================================ #
        #  v7.2 Fix#8: 使用带状态同步的订单提交
        # ================================================================ #
        # ================================================================ #
        #  [P0] PA 引擎淘汰限制: 计数
        # ================================================================ #
        self._phase_out_trade_count += 1

        order_id = self._submit_order_with_sync(symbol, "buy", qty, remark="PA")
        if not order_id:
            self._log(f"⛔ 开仓下单失败: {symbol} x{qty}")
            return

        # v7.4: 更新日峰值盈利
        if self.state.daily_pnl > self.state.daily_peak_pnl:
            self.state.daily_peak_pnl = self.state.daily_pnl

        # 更新日手续费
        self.state.daily_fee += est_fee
        self.daily_fee += est_fee

        # 记录持仓
        bar = self.signal.bars[-1] if self.signal.bars else {}

        # 确定入场信号类型
        if sig.get("is_acceleration"):
            entry_signal_type = "acceleration"
        elif sig.get("is_reversal"):
            entry_signal_type = "reversal"
        else:
            entry_signal_type = "main_pullback"

        # 记录入场时的市场结构快照
        entry_signal_detail = {
            "low_volume": is_lv,
            "signal_pos_mult": round(sig_pos_mult, 3),
            "fixed_contracts": qty,
            "multiplier_chain": chain,
            "structure": self.signal.structure,
            "vwap": round(self.signal.levels.vwap, 2),
            "open_price": round(self.signal.levels.open_price, 2),
            "swing_high": round(self.signal.levels.swing_high, 2),
            "swing_low": round(self.signal.levels.swing_low, 2),
            "range_high": round(self.signal.levels.range_high, 2),
            "range_low": round(self.signal.levels.range_low, 2),
            "bar_index": self._bar_index,
        }

        self.state.position = {
            "symbol": symbol,
            "dir": direction,
            "entry_opt_price": opt_price,
            "entry_stock_price": current_price,
            "qty": qty,
            "contracts": qty,
            "entry_time": time.time(),
            "entry_bar_low": bar.get("low", 0),
            "entry_bar_high": bar.get("high", 0),
            "peak_opt_price": opt_price,
            "breakeven_armed": False,
            "trail_armed": False,
            "is_1dte": is_1dte,
            "low_volume": is_lv,
            "is_reversal": is_reversal,
            "order_id": order_id,
            "reason": f"PA-{direction}-{'1DTE' if is_1dte else '0DTE'}",
            "entry_signal_type": entry_signal_type,
            "entry_signal_detail": entry_signal_detail,
        }

        if is_1dte:
            self.state.trades_1dte_count += 1
        else:
            self.state.trades_0dte_count += 1
        if is_reversal:
            self.state.reversal_count_today += 1

        lv_tag = " [LV]" if is_lv else ""
        self._log(f"开仓 {direction} {symbol} x{qty} @{opt_price:.2f} signal={entry_signal_type}{lv_tag}")

        # 通知主策略
        try:
            self.trader._add_event(
                f"[PA] 开仓 {direction} {symbol} x{qty} @{opt_price:.2f} 手续费${est_fee:.0f}",
                "pa"
            )
        except Exception:
            pass
        # v7.5: 飞书推送
        try:
            self.trader._notify_feishu(f"[PA] 开仓 {direction} {symbol} x{qty} @${opt_price:.2f}")
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    #  平仓
    # ------------------------------------------------------------------ #
    def _execute_close(self, reason: str, opt_price: float):
        pos = self.state.position
        if not pos:
            return

        symbol = pos["symbol"]
        qty = pos.get("qty", 0)
        entry_price = pos.get("entry_opt_price", 0)

        order_id = self._submit_order_with_sync(symbol, "sell", qty, remark="PA_close")
        if not order_id:
            self._log(f"⛔ 平仓下单失败: {symbol} x{qty}")
            return

        # 平仓手续费
        close_fee = qty * 1.0
        self.state.daily_fee += close_fee
        self.daily_fee += close_fee

        pnl = (opt_price - entry_price) * qty * 100
        trade_record = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "symbol": symbol,
            "dir": pos.get("dir"),
            "entry_price": entry_price,
            "exit_price": opt_price,
            "qty": qty,
            "pnl": round(pnl, 2),
            "reason": reason,
            "is_1dte": pos.get("is_1dte", False),
            "low_volume": pos.get("low_volume", False),
            "entry_signal_type": pos.get("entry_signal_type", ""),
            "entry_signal_detail": pos.get("entry_signal_detail", {}),
        }
        self.state.record_trade(trade_record)
        self.state.position = None

        self._log(f"平仓 {symbol} @{opt_price:.2f} P&L=${pnl:.0f} | {reason}")

        try:
            self.trader._add_event(
                f"[PA] 平仓 {symbol} P&L=${pnl:.0f} | {reason}",
                "pa"
            )
        except Exception:
            pass
        # v7.5: 飞书推送
        try:
            pnl_str = f"+${pnl:.0f}" if pnl >= 0 else f"-${abs(pnl):.0f}"
            self.trader._notify_feishu(f"[PA] 平仓 {symbol} P&L={pnl_str} | {reason}")
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    #  持仓管理
    # ------------------------------------------------------------------ #
    def _manage_position(self, bar: Dict, et_min: int):
        pos = self.state.position
        symbol = pos.get("symbol", "")
        opt_price = self._get_opt_price(symbol)
        if opt_price <= 0:
            return

        exit_action = self.risk.evaluate_exits(pos, bar, opt_price, et_min)
        if exit_action:
            self._execute_close(exit_action["reason"], exit_action["price"])

    # ------------------------------------------------------------------ #
    #  强制平仓
    # ------------------------------------------------------------------ #
    def force_close_all(self, reason: str = "force"):
        if not self.state.position:
            return
        symbol = self.state.position.get("symbol", "")
        opt_price = self._get_opt_price(symbol)
        self._execute_close(reason, opt_price)

    # ------------------------------------------------------------------ #
    #  工具方法
    # ------------------------------------------------------------------ #
    def _get_opt_price(self, symbol: str) -> float:
        try:
            qt = self.trader.quote_ctx.quote([symbol])
            if qt and len(qt) > 0:
                return float(qt[0].last_done)
        except Exception:
            pass
        return 0.0

    def _get_last_bar(self) -> Optional[Dict]:
        if self.signal.bars:
            return self.signal.bars[-1]
        return None

    def _make_option_symbol(self, stock_price: float, direction: str,
                            offset: float, is_1dte: bool) -> Optional[str]:
        try:
            now_et = datetime.now(TZ_ET)
            if is_1dte:
                expiry = now_et + timedelta(days=1)
                # 跳过周末
                while expiry.weekday() >= 5:
                    expiry += timedelta(days=1)
            else:
                expiry = now_et

            date_str = expiry.strftime("%y%m%d")
            opt_type = "C" if direction == "call" else "P"

            if direction == "call":
                strike = math.ceil(stock_price + offset)   # 向上取整，确保距离≥offset
                if strike <= stock_price:
                    strike = int(stock_price) + 1
            else:
                strike = math.floor(stock_price - offset)  # 向下取整，确保距离≥offset
                if strike >= stock_price:
                    strike = int(stock_price) - 1

            return f"QQQ{date_str}{opt_type}{strike * 1000:06d}.US"
        except Exception:
            return None

    # ------------------------------------------------------------------ #
    #  状态持久化
    # ------------------------------------------------------------------ #
    def get_state(self) -> dict:
        return self.state.to_dict()

    def restore_state(self, data: dict):
        """崩溃恢复"""
        if not data:
            return
        self.state.position = data.get("position")
        self.state.trades_today = data.get("trades_today", [])
        self.state.trades_0dte_count = data.get("trades_0dte_count", 0)
        self.state.trades_1dte_count = data.get("trades_1dte_count", 0)
        self.state.reversal_count_today = data.get("reversal_count_today", 0)
        self.state.consecutive_losses = data.get("consecutive_losses", 0)
        self.state.daily_pnl = data.get("daily_pnl", 0)
        self.state.current_date = data.get("current_date", "")
        self._log(f"状态恢复: 持仓={'有' if self.state.position else '无'}, "
                  f"交易{len(self.state.trades_today)}笔")

    # ================================================================ #
    #  v7.4: PositionCalculator 访问器
    # ================================================================ #
    def _get_position_calculator(self):
        """返回（或惰性创建）PositionCalculator 实例"""
        if not hasattr(self, '_pos_calculator'):
            from datetime import time as _time
            cfg_sizing = getattr(self.cfg, 'position_sizing', {})
            self._pos_calculator = PositionCalculator(cfg_sizing)
        return self._pos_calculator

    # ================================================================ #
    #  v7.4: 辅助方法
    # ================================================================ #
    def _calc_percentile(self, entry_price: float) -> float:
        """计算入场价格在最近 N 根 K 线中的百分位"""
        lookback = 10
        bars = self.signal.bars[-lookback:]
        if len(bars) < lookback:
            return 0.5
        high = max(b["high"] for b in bars)
        low = min(b["low"] for b in bars)
        if high <= low:
            return 0.5
        return (entry_price - low) / (high - low)

    def _is_right_side_confirmed(self, sig: dict) -> bool:
        """判断是否为右侧确认信号（反弹>0.3%+连续均线支撑）"""
        if not sig:
            return False
        if sig.get("is_acceleration"):
            return False
        if len(self.signal.bars) < 3:
            return False
        closes = [b["close"] for b in self.signal.bars[-3:]]
        if sig["direction"] == "call":
            return all(closes[i] > closes[i-1] for i in range(1, 3))
        else:
            return all(closes[i] < closes[i-1] for i in range(1, 3))

    def _is_left_side_speculative(self, sig: dict) -> bool:
        """判断是否为左侧试探信号（距近期低点<0.2%）"""
        if not sig:
            return False
        if sig.get("is_acceleration"):
            return False
        if len(self.signal.bars) < 3:
            return False
        current_price = self.signal.bars[-1]["close"] if self.signal.bars else 0
        recent_lows = [b["low"] for b in self.signal.bars[-5:]]
        min_low = min(recent_lows)
        if min_low <= 0:
            return False
        dist_pct = abs(current_price - min_low) / min_low
        return dist_pct < 0.002

    def _format_mult_chain(self, chain: dict) -> str:
        """格式化乘数链为日志字符串"""
        parts = []
        for k, v in chain.items():
            parts.append(f"{k}={v:.2f}")
        return " ".join(parts)


# ================================================================ #
#  v7.4: 固定张数模式 — 仓位计算器
# ================================================================ #
class PositionCalculator:
    """
    固定张数仓位计算器（替代原资金百分比模式）

    最终张数 = ROUND(BASE x 方向 x 时间 x 位置 x 信号 x 保护 x 熔断 x PA x 周权)
    取整四舍五入，最小1张，最大150张。
    """

    def __init__(self, config: dict):
        self.base_contracts = int(config.get('base_contracts', 5))
        self.max_contracts = int(config.get('max_contracts', 150))
        self.min_contracts = int(config.get('min_contracts', 1))
        self.daily_limit = int(config.get('daily_open_contracts_limit', 800))
        self._daily_total = 0
        self._daily_total_date = ""
        self._last_chain = {}  # 最近一次计算的乘数链
        self._config = config

    def _reset_daily(self, date_str: str):
        if date_str != self._daily_total_date:
            self._daily_total = 0
            self._daily_total_date = date_str

    def calculate(self, context: dict) -> tuple:
        """
        计算最终张数。

        context:
            direction: 'call' | 'put'
            entry_percentile: float 0-1
            signal_pos_mult: float (来自信号的额外乘数)
            daily_pnl: float
            daily_peak: float
            consecutive_losses: int
            is_pa_engine: bool
            is_weekly: bool
            is_right_side: bool
            is_left_side: bool
            protect_active: bool
            low_option_price: bool

        返回 (contracts: int, msg: str)
        """
        self._last_chain = {}
        chain = self._last_chain

        direction = context.get('direction', 'call')

        # ================================================================ #
        #  1. 基础张数
        # ================================================================ #
        contracts = float(self.base_contracts)
        chain['base'] = self.base_contracts

        # ================================================================ #
        #  2. 方向乘数 (CALL=1.0 / PUT=0.6)
        # ================================================================ #
        dir_mult = 0.6 if direction == 'put' else 1.0
        contracts *= dir_mult
        chain['dir'] = dir_mult

        if contracts < 1:
            return 0, f"方向乘数归零 (dir={dir_mult})"

        # ================================================================ #
        #  3. 时间乘数 (1.0 / 0.75 / 0.5 / 0.3)
        # ================================================================ #
        time_mult = self._get_time_multiplier()
        contracts *= time_mult
        chain['time'] = time_mult

        if contracts < 1:
            return 0, f"时间乘数归零 (time={time_mult})"

        # ================================================================ #
        #  4. 信号仓位乘数 (来自信号检测器的初始乘数)
        # ================================================================ #
        sig_mult = context.get('signal_pos_mult', 1.0)
        contracts *= sig_mult
        chain['sig'] = sig_mult

        # ================================================================ #
        #  5. 位置惩罚乘数 (百分位检查)
        # ================================================================ #
        percentile = context.get('entry_percentile', 0.5)
        pos_penalty = self._get_position_penalty(direction, percentile)
        if pos_penalty == 0.0:
            return 0, f"位置极端: {direction} percentile={percentile*100:.0f}%"
        contracts *= pos_penalty
        chain['pos'] = pos_penalty

        # ================================================================ #
        #  6. 信号质量乘数 (右侧加码/左侧减码)
        # ================================================================ #
        quality_mult = self._get_signal_quality_multiplier(context)
        contracts *= quality_mult
        chain['qual'] = quality_mult

        # ================================================================ #
        #  7. 期权低价减半
        # ================================================================ #
        if context.get('low_option_price', False):
            contracts *= 0.5
            chain['low_opt'] = 0.5

        # ================================================================ #
        #  8. 连败手数缩减
        # ================================================================ #
        consecutive = context.get('consecutive_losses', 0)
        loss_reduce = self._get_loss_reduction(consecutive)
        contracts *= loss_reduce
        chain['loss'] = loss_reduce

        # ================================================================ #
        #  9. 保护模式乘数
        # ================================================================ #
        if context.get('protect_active', False):
            c = self._config.get('multipliers', {}).get('profit_protection', {})
            protect_mult = c.get('protect_multiplier', 0.3)
            contracts *= protect_mult
            chain['protect'] = protect_mult

        # ================================================================ #
        #  10. 亏损熔断乘数
        # ================================================================ #
        daily_pnl = context.get('daily_pnl', 0)
        daily_peak = context.get('daily_peak', 0)
        breaker_mult = self._get_breaker_multiplier(consecutive, daily_pnl, daily_peak)
        if breaker_mult == 0.0:
            return 0, "亏损熔断或峰值回撤超限"
        contracts *= breaker_mult
        chain['breaker'] = breaker_mult

        # ================================================================ #
        #  11. PA限制乘数
        # ================================================================ #
        if context.get('is_pa_engine', False):
            pa_mult = 0.3
            contracts *= pa_mult
            chain['pa'] = pa_mult

        # ================================================================ #
        #  12. 周权替代乘数
        # ================================================================ #
        if context.get('is_weekly', False):
            weekly_mult = 0.7
            contracts *= weekly_mult
            chain['weekly'] = weekly_mult

        # ================================================================ #
        #  13. 取整 + 边界限制
        # ================================================================ #
        final_contracts = int(round(contracts))
        final_contracts = max(self.min_contracts, min(self.max_contracts, final_contracts))
        chain['final'] = final_contracts

        # ================================================================ #
        #  v7.5 Fix#3: 趋势确认仓位保底
        #  连续3根同向K线且最终张数 < base_contracts时，恢复至base_contracts
        # ================================================================ #
        bars = context.get('bars', [])
        trend_confirmed = self._is_trend_confirmed(bars)
        if trend_confirmed and final_contracts < self.base_contracts and final_contracts > 0:
            restore = self.base_contracts
            chain['trend_floor'] = restore
            final_contracts = min(restore, self.max_contracts)

        # ================================================================ #
        #  14. 日总量检查
        # ================================================================ #
        from datetime import datetime as _dt
        today_str = _dt.now().strftime("%Y-%m-%d")
        self._reset_daily(today_str)
        if self._daily_total + final_contracts > self.daily_limit:
            return 0, f"日开仓张数超限: {self._daily_total + final_contracts}/{self.daily_limit}"

        self._daily_total += final_contracts
        chain['daily_total'] = self._daily_total

        return final_contracts, "OK"

    # ------------------------------------------------------------------ #
    #  时间乘数
    # ------------------------------------------------------------------ #
    @staticmethod
    def _get_time_multiplier() -> float:
        """时段衰减：09:30-11:00=1.0, 11:00-12:00=0.75, 12:00-14:00=0.50, 14:00+=0.30"""
        from datetime import datetime as _dt
        from datetime import time as _time_const
        # 使用固定时区 TZ_ET
        from zoneinfo import ZoneInfo
        now_et = _dt.now(ZoneInfo("America/New_York")).time()
        if now_et < _time_const(11, 0):
            return 1.0
        elif now_et < _time_const(12, 0):
            return 0.75
        elif now_et < _time_const(14, 0):
            return 0.50
        else:
            return 0.30

    # ------------------------------------------------------------------ #
    #  位置惩罚乘数
    # ------------------------------------------------------------------ #
    @staticmethod
    def _get_position_penalty(direction: str, percentile: float) -> float:
        """
        百分位惩罚：
        CALL: >90% 拒绝, >80% 0.3
        PUT: <10% 拒绝, <20% 0.3
        """
        if direction == 'call':
            if percentile > 0.90:
                return 0.0
            elif percentile > 0.80:
                return 0.3
        else:  # put
            if percentile < 0.10:
                return 0.0
            elif percentile < 0.20:
                return 0.3
        return 1.0

    # ------------------------------------------------------------------ #
    #  信号质量乘数
    # ------------------------------------------------------------------ #
    @staticmethod
    def _get_signal_quality_multiplier(context: dict) -> float:
        """右侧确认加码1.2，左侧试探减码0.5"""
        if context.get('is_right_side'):
            return 1.2
        elif context.get('is_left_side'):
            return 0.5
        return 1.0

    # ------------------------------------------------------------------ #
    #  连败手数缩减
    # ------------------------------------------------------------------ #
    @staticmethod
    def _get_loss_reduction(consecutive_losses: int) -> float:
        """连败手数缩减：1笔=1.0, 2笔=0.5, 3笔+=0.0"""
        if consecutive_losses >= 3:
            return 0.0
        elif consecutive_losses >= 2:
            return 0.5
        return 1.0

    # ------------------------------------------------------------------ #
    #  盈亏保护熔断
    # ------------------------------------------------------------------ #
    @staticmethod
    def _get_breaker_multiplier(consecutive_losses: int, daily_pnl: float,
                                 daily_peak: float) -> float:
        """
        亏损熔断：
        - 连亏3笔以上 → 0.0
        - 日亏 > 5000 → 0.0
        - 峰值回撤 > 30% → 0.0
        """
        if consecutive_losses >= 3:
            return 0.0
        if daily_pnl < -5000:
            return 0.0
        if daily_peak > 0 and (daily_peak - daily_pnl) / daily_peak > 0.30:
            return 0.0
        return 1.0

    # ------------------------------------------------------------------ #
    #  v7.5 Fix#3: 趋势确认检查（连续3根同向K线）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _is_trend_confirmed(bars: list) -> bool:
        """连续3根K线收盘同向 → 趋势确认"""
        if not bars or len(bars) < 4:
            return False
        closes = [b['close'] for b in bars[-4:-1]]
        if len(closes) < 3:
            return False
        up = all(closes[i + 1] > closes[i] for i in range(len(closes) - 1))
        down = all(closes[i + 1] < closes[i] for i in range(len(closes) - 1))
        return up or down
