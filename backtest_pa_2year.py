# -*- coding: utf-8 -*-
"""
PA-Strategy v1.1 回测引擎
使用2年QQQ 1分钟K线数据，模拟期权定价进行回测
"""
import csv, sys, os, math, json
from datetime import datetime, timedelta
from collections import defaultdict
from typing import Optional, Dict, List

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.pa_strategy.pa_config import PAConfig
from src.pa_strategy.pa_signal import PASignalDetector

# ────────────────────────────────────────────
# 期权模拟定价器
# ────────────────────────────────────────────
class OptionSimulator:
    """0DTE期权定价模拟器 - Delta-Gamma模型"""

    def __init__(self, risk_free=0.05):
        self.rf = risk_free

    def estimate_price(self, stock_price: float, strike: float,
                       cp: str, time_to_expiry_hours: float,
                       iv_estimate: float = 0.25) -> float:
        """计算期权价格（基础价）"""
        if stock_price <= 0 or strike <= 0:
            return 0.05

        if cp == 'call':
            intrinsic = max(0, stock_price - strike)
        else:
            intrinsic = max(0, strike - stock_price)

        T = max(time_to_expiry_hours, 0.01)

        # ATM时间价值（校准自实际QQQ 0DTE数据）
        atm_time = 0.40 * math.sqrt(T) * (stock_price * 0.20 / 100)

        # OTM衰减
        if cp == 'call':
            otm_dist = max(0, strike - stock_price) / stock_price
        else:
            otm_dist = max(0, stock_price - strike) / stock_price

        time_value = atm_time * math.exp(-otm_dist * 40)
        return max(0.05, intrinsic + time_value)

    def calc_greeks(self, stock_price: float, strike: float,
                    cp: str, time_to_expiry_hours: float,
                    iv: float = 0.20) -> dict:
        """计算Delta和Gamma（简化版）"""
        T = max(time_to_expiry_hours / (252 * 6.5), 0.0001)
        S, K = stock_price, strike

        d1 = (math.log(S / K) + (0.5 * iv**2) * T) / (iv * math.sqrt(T))

        # 标准正态PDF
        phi = math.exp(-0.5 * d1**2) / math.sqrt(2 * math.pi)

        if cp == 'call':
            delta = self._norm_cdf(d1)
        else:
            delta = self._norm_cdf(d1) - 1

        gamma = phi / (S * iv * math.sqrt(T)) if T > 0 else 0
        theta = -(S * phi * iv) / (2 * math.sqrt(T)) / (252 * 6.5) if T > 0 else 0

        return {'delta': delta, 'gamma': gamma, 'theta': theta}

    def _norm_cdf(self, x):
        a1, a2, a3, a4, a5 = 0.254829592, -0.284496736, 1.421413741, -1.453152027, 1.061405429
        p = 0.3275911
        sign = 1 if x >= 0 else -1
        x = abs(x) / math.sqrt(2)
        t = 1.0 / (1.0 + p * x)
        y = 1.0 - (((((a5 * t + a4) * t) + a3) * t + a2) * t + a1) * t * math.exp(-x * x)
        return 0.5 * (1.0 + sign * y)

    def update_price(self, base_price: float, stock_move: float,
                     delta: float, gamma: float, theta: float,
                     bars_elapsed: int = 1) -> float:
        """
        基于Greeks更新期权价格
        stock_price_change: 正股价格变化
        delta: 期权Delta
        gamma: 期权Gamma
        theta: 期权Theta (每分钟)
        """
        # Delta效应 + Gamma效应 + 时间衰减
        delta_effect = delta * stock_move
        gamma_effect = 0.5 * gamma * stock_move**2
        theta_effect = theta * bars_elapsed

        new_price = base_price + delta_effect + gamma_effect + theta_effect
        return max(0.05, new_price)

    def pnl_pct(self, entry: float, exit_price: float) -> float:
        if entry <= 0:
            return 0
        return (exit_price - entry) / entry


# ────────────────────────────────────────────
# 回测交易记录
# ────────────────────────────────────────────
class BacktestTrade:
    def __init__(self, date, time, direction, entry_stock, entry_opt,
                 strike, expiry_hours, reason_open, open_bar_index=0):
        self.date = date
        self.time_open = time
        self.time_close = ""
        self.direction = direction
        self.entry_stock = entry_stock
        self.exit_stock = 0.0
        self.entry_opt = entry_opt
        self.exit_opt = 0.0
        self.strike = strike
        self.expiry_hours = expiry_hours
        self.reason_open = reason_open
        self.reason_close = ""
        self.pnl_pct = 0.0
        self.pnl_usd = 0.0
        self.bars_held = 0
        self.peak_opt = entry_opt
        self.open_bar_index = open_bar_index
        self.peak_stock = entry_stock
        self.trough_stock = entry_stock

    def to_dict(self):
        return {
            'date': self.date, 'time_open': self.time_open,
            'time_close': self.time_close, 'dir': self.direction,
            'entry_stock': self.entry_stock, 'exit_stock': self.exit_stock,
            'entry_opt': round(self.entry_opt, 2),
            'exit_opt': round(self.exit_opt, 2),
            'strike': self.strike, 'pnl_pct': round(self.pnl_pct, 2),
            'pnl_usd': round(self.pnl_usd, 0),
            'bars_held': self.bars_held,
            'reason_open': self.reason_open,
            'reason_close': self.reason_close,
        }


# ────────────────────────────────────────────
# 回测引擎
# ────────────────────────────────────────────
class PABacktester:
    def __init__(self, csv_path: str, config: dict = None):
        self.csv_path = csv_path
        self.config = config or {}
        self.opt_sim = OptionSimulator()

        # PA组件
        pa_cfg = PAConfig(config)
        self.signal = PASignalDetector(pa_cfg)
        self.cfg = pa_cfg

        # 交易记录
        self.trades: List[BacktestTrade] = []
        self.position: Optional[BacktestTrade] = None

        # 当前持仓的Greeks
        self.pos_delta = 0.0
        self.pos_gamma = 0.0
        self.pos_theta = 0.0
        self.pos_current_opt = 0.0

        # 统计
        self.daily_pnl = defaultdict(float)
        self.daily_trades = defaultdict(int)
        self.daily_wins = defaultdict(int)
        self.daily_losses = defaultdict(int)

        # 风控
        self.consecutive_losses = 0
        self.daily_pnl_limit = -3000  # 单日最大亏损

    def _get_strike(self, price: float, direction: str) -> float:
        """生成行权价"""
        offset = self.cfg.offset_0dte
        if direction == 'call':
            return math.floor(price + offset)
        else:
            return math.ceil(price - offset)

    def _make_option_price(self, stock_price: float, strike: float,
                           cp: str, bars_to_close: int) -> float:
        """模拟期权价格"""
        remaining_min = max(1, 390 - bars_to_close)
        expiry_hours = remaining_min / 60
        return self.opt_sim.estimate_price(stock_price, strike, cp, expiry_hours, 0.20)

    def _open_position(self, bar: dict, direction: str, bar_index: int,
                       et_min: int, reason: str):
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

        capital = 100000
        risk_pct = self.cfg.risk.get('risk_per_trade_pct', 0.01)
        if self.consecutive_losses >= 2:
            risk_pct = 0.005

        risk_amount = capital * risk_pct
        qty = max(1, int(risk_amount / (opt_price * 100)))

        trade = BacktestTrade(
            date=self._current_date, time=self._bar_time(bar_index),
            direction=direction, entry_stock=stock_price,
            entry_opt=opt_price, strike=strike,
            expiry_hours=6.5, reason_open=reason,
            open_bar_index=bar_index,
        )
        trade.bars_held = 0
        self.position = trade

        # 计算Greeks
        greeks = self.opt_sim.calc_greeks(stock_price, strike, direction, 6.5)
        self.pos_delta = greeks['delta']
        self.pos_gamma = greeks['gamma']
        self.pos_theta = greeks['theta']
        self.pos_current_opt = opt_price

    def _close_position(self, bar: dict, bar_index: int, reason: str):
        """平仓"""
        if not self.position:
            return

        pos = self.position
        stock_price = bar['close']
        pos.exit_stock = stock_price
        pos.bars_held = bar_index - pos.open_bar_index

        # 用Greeks更新最终期权价格
        stock_move = stock_price - pos.entry_stock
        pos.exit_opt = self.opt_sim.update_price(
            pos.entry_opt, stock_move,
            self.pos_delta, self.pos_gamma, self.pos_theta,
            bars_elapsed=1
        )
        pos.time_close = self._bar_time(bar_index)
        pos.reason_close = reason

        # P&L (每合约=100股)
        pos.pnl_pct = self.opt_sim.pnl_pct(pos.entry_opt, pos.exit_opt)
        pos.pnl_usd = (pos.exit_opt - pos.entry_opt) * 100

        # 记录
        self.trades.append(pos)
        date = pos.date
        self.daily_pnl[date] += pos.pnl_usd
        self.daily_trades[date] += 1

        if pos.pnl_usd > 0:
            self.daily_wins[date] += 1
            self.consecutive_losses = 0
        else:
            self.daily_losses[date] += 1
            self.consecutive_losses += 1

        self.position = None

    def _can_open(self, et_min: int) -> bool:
        """能否开仓"""
        if et_min >= self.cfg.no_open_after:
            return False
        if self.consecutive_losses >= self.cfg.risk.get('max_consecutive_loss_stop', 4):
            return False
        return True

    def _manage_position(self, bar: dict, bar_index: int, et_min: int):
        """持仓管理"""
        if not self.position:
            return

        pos = self.position
        stock_price = bar['close']

        # 更新正股峰值/谷值
        if stock_price > pos.peak_stock:
            pos.peak_stock = stock_price
        if stock_price < pos.trough_stock:
            pos.trough_stock = stock_price

        # 用Greeks更新期权价格
        stock_move = stock_price - pos.entry_stock
        self.pos_current_opt = self.opt_sim.update_price(
            pos.entry_opt, stock_move,
            self.pos_delta, self.pos_gamma, self.pos_theta,
            bars_elapsed=1
        )

        opt_price = self.pos_current_opt
        if opt_price > pos.peak_opt:
            pos.peak_opt = opt_price

        pnl_pct = self.opt_sim.pnl_pct(pos.entry_opt, opt_price)
        bars_held = bar_index - pos.open_bar_index

        # 1. 防线止损（正股跌破入场K线低点/高点）
        if pos.direction == 'call' and bar['close'] < pos.entry_stock - 2.0:
            self._close_position(bar, bar_index, f"防线止损(正股{bar['close']:.2f})")
            return
        elif pos.direction == 'put' and bar['close'] > pos.entry_stock + 2.0:
            self._close_position(bar, bar_index, f"防线止损(正股{bar['close']:.2f})")
            return

        # 2. 保本止损
        if pnl_pct >= 0.10 and pnl_pct <= 0.005:
            self._close_position(bar, bar_index, "保本止损")
            return

        # 3. 跟踪止盈（期权价格从峰值回撤）
        if pnl_pct >= 0.20 and pos.peak_opt > 0:
            drawdown = (pos.peak_opt - opt_price) / pos.peak_opt
            if drawdown >= 0.05:
                self._close_position(bar, bar_index, f"跟踪止盈(回撤{drawdown*100:.1f}%)")
                return

        # 4. 时间止损
        time_limit = self.cfg.risk.get('time_stop_0dte_main', 12)
        if bars_held >= time_limit and pnl_pct <= 0:
            self._close_position(bar, bar_index, f"时间止损({bars_held}min)")
            return

        # 5. 0DTE强制平仓 13:59
        if et_min >= self.cfg.force_close_0dte and et_min < self.cfg.force_close_all:
            self._close_position(bar, bar_index, "0DTE强制平仓")
            return

        # 6. 收盘强制平仓 15:50
        if et_min >= self.cfg.force_close_all:
            self._close_position(bar, bar_index, "收盘强制平仓")
            return



    def _current_date(self) -> str:
        return ""

    def _bar_time(self, bar_index: int) -> str:
        """bar index -> ET时间字符串"""
        minutes = 9 * 60 + 30 + bar_index
        h = minutes // 60
        m = minutes % 60
        return f"{h:02d}:{m:02d}"

    def run(self):
        """执行回测"""
        print("加载数据...")
        bars_by_date = defaultdict(list)

        with open(self.csv_path, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                ts = row['time']
                # 解析日期
                date_str = ts[:10]
                bars_by_date[date_str].append({
                    'open': float(row['open']),
                    'high': float(row['high']),
                    'low': float(row['low']),
                    'close': float(row['close']),
                    'volume': float(row['volume']),
                    'time': ts,
                })

        dates = sorted(bars_by_date.keys())
        print(f"数据范围: {dates[0]} ~ {dates[-1]}, 共{len(dates)}个交易日")

        # 逐日回测
        for di, date in enumerate(dates):
            bars = bars_by_date[date]
            self._current_date = date
            self.signal.reset()
            self.consecutive_losses = 0

            # 逐bar
            for bi, bar in enumerate(bars):
                et_min = 9 * 60 + 30 + bi  # 开盘9:30

                # 时段过滤（只交易9:35-15:50）
                if et_min < 9 * 60 + 35:
                    self.signal.on_bar(bar, bi)
                    continue
                if et_min > 15 * 60 + 50:
                    # 强制平仓
                    if self.position:
                        self._close_position(bar, bi, "收盘强制平仓")
                    continue

                # 信号更新
                self.signal.on_bar(bar, bi)

                # 持仓管理
                if self.position:
                    self._manage_position(bar, bi, et_min)

                # 信号检测（无持仓时）
                if not self.position and self._can_open(et_min):
                    sig = self.signal.detect_main_signal(bi, et_min)
                    if sig:
                        self._open_position(bar, sig['direction'], bi, et_min,
                                            f"PA-{sig['direction']}")
                        continue

                    # 反转信号
                    rev = self.signal.detect_reversal_signal()
                    if rev:
                        self._open_position(bar, rev['direction'], bi, et_min,
                                            f"PA-反转-{rev['direction']}")

            # 日末强制平仓
            if self.position and bars:
                self._close_position(bars[-1], len(bars) - 1, "日末平仓")

            if (di + 1) % 50 == 0:
                print(f"  已处理 {di+1}/{len(dates)} 天...")

        print(f"\n回测完成! 共{len(self.trades)}笔交易")

    def report(self) -> str:
        """生成报告"""
        if not self.trades:
            return "无交易记录"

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

        # 累计P&L
        cum = 0
        peak = 0
        max_dd = 0
        for t in self.trades:
            cum += t.pnl_usd
            peak = max(peak, cum)
            dd = peak - cum
            max_dd = max(max_dd, dd)

        # 方向分析
        call_trades = [t for t in self.trades if t.direction == 'call']
        put_trades = [t for t in self.trades if t.direction == 'put']
        call_pnl = sum(t.pnl_usd for t in call_trades)
        put_pnl = sum(t.pnl_usd for t in put_trades)
        call_wr = sum(1 for t in call_trades if t.pnl_usd > 0) / len(call_trades) * 100 if call_trades else 0
        put_wr = sum(1 for t in put_trades if t.pnl_usd > 0) / len(put_trades) * 100 if put_trades else 0

        # 最大连续亏损
        max_consec = 0
        cur_consec = 0
        for t in self.trades:
            if t.pnl_usd < 0:
                cur_consec += 1
                max_consec = max(max_consec, cur_consec)
            else:
                cur_consec = 0

        # 最佳/最差
        best = max(self.trades, key=lambda t: t.pnl_usd)
        worst = min(self.trades, key=lambda t: t.pnl_usd)

        # 日统计
        all_dates = sorted(set(t.date for t in self.trades))
        best_day = max(all_dates, key=lambda d: self.daily_pnl[d]) if all_dates else ""
        worst_day = min(all_dates, key=lambda d: self.daily_pnl[d]) if all_dates else ""

        # 月度统计
        monthly = defaultdict(float)
        for t in self.trades:
            ym = t.date[:7]
            monthly[ym] += t.pnl_usd

        # 平均持仓
        avg_bars = sum(t.bars_held for t in self.trades) / total

        lines = []
        lines.append("=" * 60)
        lines.append("  PA-Strategy v1.1 回测报告")
        lines.append(f"  数据: {self.csv_path}")
        lines.append(f"  周期: {all_dates[0] if all_dates else ''} ~ {all_dates[-1] if all_dates else ''}")
        lines.append("=" * 60)

        lines.append(f"\n📊 核心指标")
        lines.append(f"  交易天数:     {len(all_dates)}")
        lines.append(f"  总交易笔数:   {total}")
        lines.append(f"  累计P&L:      ${total_pnl:,.0f}")
        lines.append(f"  最大回撤:     ${max_dd:,.0f}")
        lines.append(f"  回撤/净值比:  {max_dd/total_pnl*100:.1f}%" if total_pnl > 0 else f"  回撤/净值比:  N/A")

        lines.append(f"\n📈 胜率分析")
        lines.append(f"  总体胜率:     {win_rate:.1f}% ({wins}胜/{losses}负)")
        lines.append(f"  Call胜率:     {call_wr:.1f}% ({sum(1 for t in call_trades if t.pnl_usd > 0)}/{len(call_trades)})")
        lines.append(f"  Put胜率:      {put_wr:.1f}% ({sum(1 for t in put_trades if t.pnl_usd > 0)}/{len(put_trades)})")

        lines.append(f"\n💰 盈亏比")
        lines.append(f"  平均盈利:     +${avg_win:,.0f}")
        lines.append(f"  平均亏损:     -${abs(avg_loss):,.0f}")
        lines.append(f"  盈亏比:       {abs(avg_win/avg_loss):.2f}" if avg_loss != 0 else "  盈亏比:       N/A")
        lines.append(f"  利润因子:     {profit_factor:.2f}")
        lines.append(f"  期望值:       ${total_pnl/total:,.0f}/笔")

        lines.append(f"\n🎯 方向分析")
        lines.append(f"  Call总P&L:    ${call_pnl:,.0f} ({len(call_trades)}笔)")
        lines.append(f"  Put总P&L:     ${put_pnl:,.0f} ({len(put_trades)}笔)")

        lines.append(f"\n📉 风险指标")
        lines.append(f"  最大连续亏损: {max_consec}笔")
        lines.append(f"  最佳单笔:     ${best.pnl_usd:,.0f} ({best.date} {best.direction} {best.pnl_pct:+.1f}%)")
        lines.append(f"  最差单笔:     ${worst.pnl_usd:,.0f} ({worst.date} {worst.direction} {worst.pnl_pct:+.1f}%)")
        lines.append(f"  最佳日:       {best_day} ${self.daily_pnl.get(best_day,0):,.0f}")
        lines.append(f"  最差日:       {worst_day} ${self.daily_pnl.get(worst_day,0):,.0f}")
        lines.append(f"  平均持仓:     {avg_bars:.1f}分钟")

        lines.append(f"\n📅 月度P&L")
        for ym in sorted(monthly.keys()):
            emoji = "🟢" if monthly[ym] > 0 else "🔴"
            lines.append(f"  {emoji} {ym}: ${monthly[ym]:>+12,.0f}")

        lines.append(f"\n📋 年度P&L")
        yearly = defaultdict(float)
        for ym, pnl in monthly.items():
            yearly[ym[:4]] += pnl
        for y in sorted(yearly.keys()):
            emoji = "🟢" if yearly[y] > 0 else "🔴"
            lines.append(f"  {emoji} {y}: ${yearly[y]:>+12,.0f}")

        return "\n".join(lines)


# ────────────────────────────────────────────
# 主程序
# ────────────────────────────────────────────
if __name__ == '__main__':
    csv_path = r"D:\qqq_trading_system_v3\backtest_data\qqq_1m_24_4_26_4_Intraday.csv"

    # PA策略默认配置
    pa_config = {
        "enabled": True,
        "trading": {
            "0dte_window": {"start": "09:35", "end": "13:59"},
            "1dte_window": {"start": "14:00", "end": "15:50"},
            "no_open_after": "15:20",
            "force_close_0dte": "13:59",
            "force_close_all": "15:50",
            "opening_extra_bars": 2,
        },
        "option": {
            "0dte_offset": 3.0,
            "1dte_offset": 4.0,
            "ask_markup_0dte": 0.15,
            "ask_markup_1dte": 0.12,
        },
        "signal": {
            "structure_lookback": 20,
            "swing_lookback": 2,
            "confirmation_bars_main": 1,
            "confirmation_bars_reversal": 1,
            "safe_distance_pct": 0.0015,
            "volume_mult_confirm": 1.2,
            "confirmation_vol_min_ratio": 0.8,
            "volume_mult_exhaustion": 1.5,
            "min_amplitude": 0.0008,
            "opening_extra_confirmation": True,
            "opening_volume_mult": 1.5,
            "lunch_extra_confirmation": True,
            "low_volume_enabled": True,
            "low_volume_ratio": 0.6,
            "low_volume_min_body_pct": 0.0018,
            "low_volume_trend_require": True,
            "low_volume_keylevel_proximity_penalty": 0.003,
            "low_volume_extra_confirmation": 2,
            "low_volume_position_mult": 0.5,
            "low_volume_time_stop_reduce": 0.7,
            "max_shadow_to_body_ratio": 1.5,
            "key_level_shadow_ratio": 0.5,
            "stall_volume_ratio": 2.5,
        },
        "risk": {
            "risk_per_trade_pct": 0.01,
            "max_0dte_trades": 4,
            "max_1dte_trades": 3,
            "max_reversal_per_day": 1,
            "consecutive_loss_reduce": {"count": 2, "risk_to": 0.005},
            "max_consecutive_loss_stop": 4,
            "time_stop_0dte_main": 12,
            "time_stop_0dte_aux": 18,
            "time_stop_1dte_main": 25,
            "time_stop_1dte_aux": 35,
            "trail_activate_0dte": 0.20,
            "trail_drop_0dte": 0.0015,
            "trail_activate_1dte": 0.25,
            "trail_drop_1dte": 0.0020,
            "breakeven_active_0dte": 0.10,
            "breakeven_active_1dte": 0.15,
            "daily_loss_limit_pct": 0.05,
        },
    }

    bt = PABacktester(csv_path, pa_config)
    bt.run()

    report = bt.report()
    print(report)

    # 保存报告
    report_path = os.path.join(os.path.dirname(__file__), 'backtest_pa_2year.txt')
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(report)
    print(f"\n报告已保存: {report_path}")

    # 保存交易明细
    trades_data = [t.to_dict() for t in bt.trades]
    trades_path = os.path.join(os.path.dirname(__file__), 'backtest_pa_trades.json')
    with open(trades_path, 'w', encoding='utf-8') as f:
        json.dump(trades_data, f, indent=2, ensure_ascii=False)
    print(f"交易明细已保存: {trades_path}")
