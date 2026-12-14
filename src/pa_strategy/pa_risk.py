# -*- coding: utf-8 -*-
"""PA-Strategy v1.1 出场管理"""
from typing import Optional, Dict, List
from .pa_config import PAConfig


class PARiskManager:
    """六种出场规则评估 + v7.4 ATR动态止损/脉冲止盈"""

    def __init__(self, cfg: PAConfig):
        self.cfg = cfg
        # 优化#2：流动性猎杀豁免状态 {entry_time: sweep_suspend_remaining_bars}
        self._sweep_suspend: Dict = {}
        # v7.4: K线滚动缓冲区（用于ATR计算）
        self._bars: List[Dict] = []

    # ------------------------------------------------------------------ #
    #  v7.4: K线推送（引擎在on_candlestick中调用）
    # ------------------------------------------------------------------ #
    def on_bar(self, bar: Dict):
        """接收K线用于ATR/趋势计算"""
        self._bars.append(bar)
        if len(self._bars) > 60:
            self._bars = self._bars[-60:]

    # ------------------------------------------------------------------ #
    #  v7.4: ATR计算
    # ------------------------------------------------------------------ #
    def _calculate_atr(self, period: int = 10) -> float:
        """计算平均真实波幅（基于正股价格）"""
        if len(self._bars) < period + 1:
            return 0.0
        trs = []
        for i in range(1, period + 1):
            high = self._bars[-i]["high"]
            low = self._bars[-i]["low"]
            prev_close = self._bars[-(i + 1)]["close"]
            tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
            trs.append(tr)
        return sum(trs) / len(trs) if trs else 0.0

    # ------------------------------------------------------------------ #
    #  v7.4: ATR动态止损百分比
    # ------------------------------------------------------------------ #
    def _get_dynamic_stop_loss_pct(self) -> float:
        """根据ATR返回动态止损百分比（不含方向偏好）"""
        if not getattr(self.cfg, 'dynamic_sl_enabled', True):
            return 0.26
        atr = self._calculate_atr(getattr(self.cfg, 'dynamic_sl_atr_lookback', 10))
        if atr <= 0:
            return 0.26
        current_price = self._bars[-1]["close"] if self._bars else 0
        if current_price <= 0:
            return 0.26
        atr_pct = atr / current_price
        if atr_pct > 0.012:
            pct = getattr(self.cfg, 'dynamic_sl_high_vol_stop_pct', 0.35)
        elif atr_pct > 0.008:
            pct = getattr(self.cfg, 'dynamic_sl_mid_high_vol_stop_pct', 0.32)
        elif atr_pct > 0.005:
            pct = getattr(self.cfg, 'dynamic_sl_mid_vol_stop_pct', 0.26)
        else:
            pct = getattr(self.cfg, 'dynamic_sl_low_vol_stop_pct', 0.22)
        min_pct = getattr(self.cfg, 'dynamic_sl_min_stop_pct', 0.20)
        max_pct = getattr(self.cfg, 'dynamic_sl_max_stop_pct', 0.40)
        return max(min_pct, min(max_pct, pct))

    # ------------------------------------------------------------------ #
    #  v7.4: 动态脉冲止盈阈值（方向敏感）
    # ------------------------------------------------------------------ #
    def _get_dynamic_pulse_threshold(self, direction: str) -> float:
        """根据方向和趋势返回动态脉冲止盈阈值"""
        if not getattr(self.cfg, 'dynamic_pulse_enabled', True):
            return 0.30
        if direction == 'put':
            # PUT方向：下跌趋势中放宽至50%避免被踢出头寸
            if self._is_downtrend(3):
                return getattr(self.cfg, 'dynamic_pulse_put_trend_threshold', 0.50)
            # 高波动时放宽至40%
            atr = self._calculate_atr(10)
            current_price = self._bars[-1]["close"] if self._bars else 0
            if atr > 0 and current_price > 0 and (atr / current_price) > 0.008:
                return getattr(self.cfg, 'dynamic_pulse_put_high_vol_threshold', 0.40)
            return getattr(self.cfg, 'dynamic_pulse_put_default_threshold', 0.30)
        else:
            return getattr(self.cfg, 'dynamic_pulse_call_threshold', 0.30)

    # ------------------------------------------------------------------ #
    #  v7.4: 下跌趋势判断（连续N根K线收盘价递减）
    # ------------------------------------------------------------------ #
    def _is_downtrend(self, lookback: int = 3) -> bool:
        """检查是否处于下跌趋势"""
        if len(self._bars) < lookback + 1:
            return False
        closes = [b["close"] for b in self._bars[-(lookback + 1):]]
        return all(closes[i + 1] < closes[i] for i in range(lookback))

    # ------------------------------------------------------------------ #
    #  流动性猎杀检测（优化#2）
    # ------------------------------------------------------------------ #
    def _is_liquidity_sweep(self, bar: Dict, entry_stock_price: float) -> bool:
        """
        检测当前K线是否为流动性猎杀（Liquidity Sweep）。
        逻辑：价格瞬间击穿入场价 -3% 但快速收回，Close 在入场价 -1.5% 以内。

        入参：
            bar: 当前 1 分钟 K 线 {open, high, low, close}
            entry_stock_price: 入场时的正股价格

        返回：
            True = 流动性猎杀，应豁免止损
        """
        if entry_stock_price <= 0:
            return False

        entry = entry_stock_price
        low = bar.get("low", 0)
        close = bar.get("close", 0)

        # 条件：最低价击穿入场价 3% 以上（瞬间深跌）
        sweep_threshold = 0.97  # -3%
        if low < entry * sweep_threshold:
            # 条件：收盘快速收回至入场价 -1.5% 以内
            recovery_threshold = 0.985  # -1.5%
            if close > entry * recovery_threshold:
                return True

        return False

    def evaluate_exits(self, position: Dict, bar: Dict,
                       current_opt_price: float, now_et_minute: int) -> Optional[Dict]:
        """
        评估所有出场条件，返回 None 或
        {"action": "close", "reason": "...", "price": ...}
        """
        if not position:
            return None

        entry_price = position.get("entry_opt_price", 0)
        entry_bar_low = position.get("entry_bar_low", 0)
        entry_bar_high = position.get("entry_bar_high", 0)
        direction = position.get("dir", "")
        is_1dte = position.get("is_1dte", False)
        is_lv = position.get("low_volume", False)
        entry_time = position.get("entry_time", 0)
        peak_price = position.get("peak_opt_price", entry_price)
        breakeven_armed = position.get("breakeven_armed", False)
        trail_armed = position.get("trail_armed", False)

        if entry_price <= 0:
            return None

        pnl_pct = (current_opt_price - entry_price) / entry_price

        # 更新峰值
        if current_opt_price > peak_price:
            position["peak_opt_price"] = current_opt_price
            peak_price = current_opt_price

        risk = self.cfg.risk

        # ============================================================== #
        #  优化#2：流动性猎杀豁免（暂停止损 2 根 K 线）
        # ============================================================== #
        entry_key = str(entry_time) if entry_time > 0 else "default"
        sweep_remaining = self._sweep_suspend.get(entry_key, 0)

        # 检查当前 K 线是否为流动性猎杀
        entry_stock_price = position.get("entry_stock_price", 0)
        if sweep_remaining <= 0 and self._is_liquidity_sweep(bar, entry_stock_price):
            self._sweep_suspend[entry_key] = 2  # 豁免后续 2 根 K 线
            sweep_remaining = 2

        # 如果处于豁免期，跳过防线止损和时间止损（仍允许止盈）
        is_sweep_suspended = sweep_remaining > 0
        if is_sweep_suspended:
            self._sweep_suspend[entry_key] = sweep_remaining - 1

        # 1. 防线止损（豁免期内跳过）
        if not is_sweep_suspended:
            if direction == "call" and entry_bar_low > 0:
                if bar["close"] < entry_bar_low:
                    return {"action": "close",
                            "reason": f"防线止损(多): 收盘{bar['close']:.2f}<入场低点{entry_bar_low:.2f}",
                            "price": current_opt_price}
            if direction == "put" and entry_bar_high > 0:
                if bar["close"] > entry_bar_high:
                    return {"action": "close",
                            "reason": f"防线止损(空): 收盘{bar['close']:.2f}>入场高点{entry_bar_high:.2f}",
                            "price": current_opt_price}

        # ============================================================== #
        #  v7.4 Fix#4: 0DTE ATR动态实时止损
        # ============================================================== #
        if not is_sweep_suspended and not is_1dte:
            stop_loss_pct = self._get_dynamic_stop_loss_pct()
            if pnl_pct <= -stop_loss_pct:
                return {"action": "close",
                        "reason": f"0DTE实时止损({stop_loss_pct*100:.0f}%): 亏{pnl_pct*100:.1f}%",
                        "price": current_opt_price}

        # ============================================================== #
        #  v7.4 Fix#4: 1DTE ATR动态实时止损
        # ============================================================== #
        if not is_sweep_suspended and is_1dte:
            # 1DTE 止损比 0DTE 再放宽 5%
            stop_loss_pct = self._get_dynamic_stop_loss_pct() + 0.05
            if pnl_pct <= -stop_loss_pct:
                return {"action": "close",
                        "reason": f"1DTE实时止损({stop_loss_pct*100:.0f}%): 亏{pnl_pct*100:.1f}%",
                        "price": current_opt_price}

        # ============================================================== #
        #  v7.4 Fix#3: 脉冲止盈（动态阈值，方向敏感）
        # ============================================================== #
        if pnl_pct > 0:
            pulse_threshold = self._get_dynamic_pulse_threshold(direction)
            if pnl_pct >= pulse_threshold:
                return {"action": "close",
                        "reason": f"脉冲止盈({direction}): 盈{pnl_pct*100:.0f}%≥{pulse_threshold*100:.0f}%",
                        "price": current_opt_price}

        # 2. 保本止损
        be_threshold = risk.get("breakeven_active_1dte" if is_1dte else "breakeven_active_0dte", 0.10)
        if pnl_pct >= be_threshold:
            position["breakeven_armed"] = True
            breakeven_armed = True
        if breakeven_armed and pnl_pct <= 0.005:  # 回落到成本+0.5%
            return {"action": "close",
                    "reason": f"保本止损: 盈利回落到{pnl_pct*100:.1f}%",
                    "price": current_opt_price}

        # 3. 跟踪止盈
        trail_activate = risk.get("trail_activate_1dte" if is_1dte else "trail_activate_0dte", 0.20)
        trail_drop = risk.get("trail_drop_1dte" if is_1dte else "trail_drop_0dte", 0.0015)
        if pnl_pct >= trail_activate:
            position["trail_armed"] = True
            trail_armed = True
        if trail_armed and peak_price > 0:
            drawdown = (peak_price - current_opt_price) / peak_price
            if drawdown >= trail_drop:
                return {"action": "close",
                        "reason": f"跟踪止盈: 从峰值回撤{drawdown*100:.1f}%",
                        "price": current_opt_price}

        # ============================================================== #
        #  v7.5 Fix#4: 回撤跟踪止损（峰值获利50%+后回撤30%平仓）
        # ============================================================== #
        trailing_stop_activation = getattr(self.cfg, 'trailing_stop_activation_mult', 1.5)
        trailing_stop_pct = getattr(self.cfg, 'trailing_stop_drawdown_pct', 0.30)
        if peak_price > entry_price * trailing_stop_activation and peak_price > 0:
            drawdown_pct = (peak_price - current_opt_price) / peak_price
            if drawdown_pct >= trailing_stop_pct:
                return {"action": "close",
                        "reason": f"回撤跟踪止损: 峰值回撤{drawdown_pct*100:.0f}%",
                        "price": current_opt_price}

        # 4. 时间止损（豁免期内跳过）
        import time
        elapsed_min = (time.time() - entry_time) / 60 if entry_time > 0 else 0
        if not is_sweep_suspended:
            is_reversal = position.get("is_reversal", False)
            if is_1dte:
                time_limit = risk.get("time_stop_1dte_aux" if is_reversal else "time_stop_1dte_main", 25)
            else:
                time_limit = risk.get("time_stop_0dte_aux" if is_reversal else "time_stop_0dte_main", 12)
            if is_lv:
                time_limit *= self.cfg.low_volume_time_stop_reduce
            if elapsed_min >= time_limit and pnl_pct <= 0:
                return {"action": "close",
                        "reason": f"时间止损: 持仓{elapsed_min:.0f}分钟 亏{pnl_pct*100:.1f}%",
                        "price": current_opt_price}

        # 5. 强制平仓 0DTE
        if not is_1dte and now_et_minute >= self.cfg.force_close_0dte:
            return {"action": "close",
                    "reason": "0DTE强制平仓",
                    "price": current_opt_price}

        # 6. 强制平仓全部
        if now_et_minute >= self.cfg.force_close_all:
            return {"action": "close",
                    "reason": "收盘强制平仓",
                    "price": current_opt_price}

        return None
