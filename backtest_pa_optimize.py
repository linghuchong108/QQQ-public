# -*- coding: utf-8 -*-
"""PA策略参数优化回测"""
import csv, sys, os, math, json
from datetime import datetime, timedelta
from collections import defaultdict
from typing import Optional, Dict, List

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.pa_strategy.pa_config import PAConfig
from src.pa_strategy.pa_signal import PASignalDetector

class OptionSimulator:
    def __init__(self, risk_free=0.05):
        self.rf = risk_free

    def estimate_price(self, stock_price, strike, cp, time_to_expiry_hours, iv=0.25):
        if stock_price <= 0 or strike <= 0:
            return 0.05
        intrinsic = max(0, stock_price - strike) if cp == 'call' else max(0, strike - stock_price)
        T = max(time_to_expiry_hours, 0.01)
        atm_time = 0.40 * math.sqrt(T) * (stock_price * 0.20 / 100)
        otm_dist = max(0, abs(stock_price - strike)) / stock_price
        time_value = atm_time * math.exp(-otm_dist * 40)
        return max(0.05, intrinsic + time_value)

    def calc_greeks(self, stock_price, strike, cp, time_to_expiry_hours, iv=0.20):
        T = max(time_to_expiry_hours / (252 * 6.5), 0.0001)
        S, K = stock_price, strike
        d1 = (math.log(S / K) + (0.5 * iv**2) * T) / (iv * math.sqrt(T))
        phi = math.exp(-0.5 * d1**2) / math.sqrt(2 * math.pi)
        delta = self._norm_cdf(d1) if cp == 'call' else self._norm_cdf(d1) - 1
        gamma = phi / (S * iv * math.sqrt(T)) if T > 0 else 0
        theta = -(S * phi * iv) / (2 * math.sqrt(T)) / (252 * 6.5) if T > 0 else 0
        return {'delta': delta, 'gamma': gamma, 'theta': theta}

    def _norm_cdf(self, x):
        a1,a2,a3,a4,a5 = 0.254829592,-0.284496736,1.421413741,-1.453152027,1.061405429
        p = 0.3275911
        sign = 1 if x >= 0 else -1
        x = abs(x) / math.sqrt(2)
        t = 1.0 / (1.0 + p * x)
        y = 1.0 - (((((a5*t+a4)*t)+a3)*t+a2)*t+a1)*t*math.exp(-x*x)
        return 0.5 * (1.0 + sign * y)

    def update_price(self, base_price, stock_move, delta, gamma, theta, bars=1):
        return max(0.05, base_price + delta*stock_move + 0.5*gamma*stock_move**2 + theta*bars)

    def pnl_pct(self, entry, exit_price):
        return (exit_price - entry) / entry if entry > 0 else 0


def load_data(csv_path):
    """加载CSV数据（只加载一次）"""
    bars_by_date = defaultdict(list)
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            date_str = row['time'][:10]
            bars_by_date[date_str].append({
                'open': float(row['open']), 'high': float(row['high']),
                'low': float(row['low']), 'close': float(row['close']),
                'volume': float(row['volume']), 'time': row['time'],
            })
    return bars_by_date


def run_backtest(bars_by_date, time_stop, offset, trail_drop, max_dd_stop=4):
    """运行一次回测，返回结果"""
    opt_sim = OptionSimulator()

    pa_config = {
        "enabled": True,
        "trading": {"0dte_window": {"start": "09:35", "end": "13:59"},
                    "1dte_window": {"start": "14:00", "end": "15:50"},
                    "no_open_after": "15:20", "force_close_0dte": "13:59",
                    "force_close_all": "15:50", "opening_extra_bars": 2},
        "option": {"0dte_offset": offset, "1dte_offset": offset + 1,
                   "ask_markup_0dte": 0.15, "ask_markup_1dte": 0.12},
        "signal": {"structure_lookback": 20, "swing_lookback": 2,
                   "confirmation_bars_main": 1, "confirmation_bars_reversal": 1,
                   "safe_distance_pct": 0.0015, "volume_mult_confirm": 1.2,
                   "confirmation_vol_min_ratio": 0.8, "volume_mult_exhaustion": 1.5,
                   "min_amplitude": 0.0008, "opening_extra_confirmation": True,
                   "opening_volume_mult": 1.5, "lunch_extra_confirmation": True,
                   "low_volume_enabled": True, "low_volume_ratio": 0.6,
                   "low_volume_min_body_pct": 0.0018, "low_volume_trend_require": True,
                   "low_volume_keylevel_proximity_penalty": 0.003,
                   "low_volume_extra_confirmation": 2, "low_volume_position_mult": 0.5,
                   "low_volume_time_stop_reduce": 0.7, "max_shadow_to_body_ratio": 1.5,
                   "key_level_shadow_ratio": 0.5, "stall_volume_ratio": 2.5},
        "risk": {"risk_per_trade_pct": 0.01, "max_0dte_trades": 4,
                 "max_1dte_trades": 3, "max_reversal_per_day": 1,
                 "consecutive_loss_reduce": {"count": 2, "risk_to": 0.005},
                 "max_consecutive_loss_stop": max_dd_stop,
                 "time_stop_0dte_main": time_stop, "time_stop_0dte_aux": time_stop + 6,
                 "time_stop_1dte_main": 25, "time_stop_1dte_aux": 35,
                 "trail_activate_0dte": 0.20, "trail_drop_0dte": trail_drop,
                 "trail_activate_1dte": 0.25, "trail_drop_1dte": 0.0020,
                 "breakeven_active_0dte": 0.10, "breakeven_active_1dte": 0.15,
                 "daily_loss_limit_pct": 0.05},
    }

    pa_cfg = PAConfig(pa_config)
    signal = PASignalDetector(pa_cfg)

    trades = []
    position = None
    pos_delta = pos_gamma = pos_theta = pos_current_opt = 0.0
    consecutive_losses = 0

    for date in sorted(bars_by_date.keys()):
        bars = bars_by_date[date]
        signal.reset()
        consecutive_losses = 0

        for bi, bar in enumerate(bars):
            et_min = 9 * 60 + 30 + bi

            if et_min < 9 * 60 + 35:
                signal.on_bar(bar, bi)
                continue
            if et_min > 15 * 60 + 50:
                if position:
                    # 平仓
                    stock_move = bar['close'] - position['entry_stock']
                    exit_opt = opt_sim.update_price(position['entry_opt'], stock_move,
                                                    pos_delta, pos_gamma, pos_theta)
                    pnl_pct = opt_sim.pnl_pct(position['entry_opt'], exit_opt)
                    pnl_usd = (exit_opt - position['entry_opt']) * 100
                    trades.append({'date': date, 'dir': position['dir'], 'pnl_pct': pnl_pct,
                                   'pnl_usd': pnl_usd, 'reason': '日末平仓'})
                    if pnl_usd > 0: consecutive_losses = 0
                    else: consecutive_losses += 1
                    position = None
                continue

            signal.on_bar(bar, bi)

            if position:
                # 持仓管理
                stock_price = bar['close']
                stock_move = stock_price - position['entry_stock']
                pos_current_opt = opt_sim.update_price(position['entry_opt'], stock_move,
                                                       pos_delta, pos_gamma, pos_theta)
                pnl_pct = opt_sim.pnl_pct(position['entry_opt'], pos_current_opt)
                bars_held = bi - position['open_bar']

                # 防线止损
                if position['dir'] == 'call' and stock_price < position['entry_stock'] - 2.0:
                    reason = "防线止损"
                elif position['dir'] == 'put' and stock_price > position['entry_stock'] + 2.0:
                    reason = "防线止损"
                # 保本止损
                elif pnl_pct >= 0.10 and pnl_pct <= 0.005:
                    reason = "保本止损"
                # 跟踪止盈
                elif pnl_pct >= 0.20 and position['peak_opt'] > 0:
                    dd = (position['peak_opt'] - pos_current_opt) / position['peak_opt']
                    if dd >= trail_drop:
                        reason = "跟踪止盈"
                    else:
                        reason = None
                # 时间止损
                elif bars_held >= time_stop and pnl_pct <= 0:
                    reason = f"时间止损({bars_held}min)"
                # 强制平仓
                elif et_min >= pa_cfg.force_close_0dte and et_min < pa_cfg.force_close_all:
                    reason = "0DTE强制平仓"
                elif et_min >= pa_cfg.force_close_all:
                    reason = "收盘强制平仓"
                else:
                    reason = None

                if reason:
                    pnl_usd = (pos_current_opt - position['entry_opt']) * 100
                    trades.append({'date': date, 'dir': position['dir'], 'pnl_pct': pnl_pct,
                                   'pnl_usd': pnl_usd, 'reason': reason})
                    if pnl_usd > 0: consecutive_losses = 0
                    else: consecutive_losses += 1
                    position = None

            if not position and consecutive_losses < max_dd_stop:
                sig = signal.detect_main_signal(bi, et_min)
                if not sig:
                    sig = signal.detect_reversal_signal()
                if sig and et_min < pa_cfg.no_open_after:
                    direction = sig['direction']
                    stock_price = bar['close']
                    strike = math.floor(stock_price + offset) if direction == 'call' else math.ceil(stock_price - offset)
                    opt_price = opt_sim.estimate_price(stock_price, strike, direction, 6.5)
                    if opt_price > 0:
                        qty = max(1, int(1000 / (opt_price * 100)))
                        greeks = opt_sim.calc_greeks(stock_price, strike, direction, 6.5)
                        position = {
                            'dir': direction, 'entry_stock': stock_price,
                            'entry_opt': opt_price, 'strike': strike,
                            'open_bar': bi, 'peak_opt': opt_price,
                        }
                        pos_delta = greeks['delta']
                        pos_gamma = greeks['gamma']
                        pos_theta = greeks['theta']
                        pos_current_opt = opt_price

        # 日末平仓
        if position and bars:
            bar = bars[-1]
            stock_move = bar['close'] - position['entry_stock']
            exit_opt = opt_sim.update_price(position['entry_opt'], stock_move,
                                            pos_delta, pos_gamma, pos_theta)
            pnl_pct = opt_sim.pnl_pct(position['entry_opt'], exit_opt)
            pnl_usd = (exit_opt - position['entry_opt']) * 100
            trades.append({'date': date, 'dir': position['dir'], 'pnl_pct': pnl_pct,
                           'pnl_usd': pnl_usd, 'reason': '日末平仓'})
            position = None

    # 统计
    if not trades:
        return None

    total = len(trades)
    wins = sum(1 for t in trades if t['pnl_usd'] > 0)
    total_pnl = sum(t['pnl_usd'] for t in trades)
    win_pnl = sum(t['pnl_usd'] for t in trades if t['pnl_usd'] > 0)
    loss_pnl = sum(t['pnl_usd'] for t in trades if t['pnl_usd'] < 0)
    profit_factor = abs(win_pnl / loss_pnl) if loss_pnl else float('inf')

    cum = 0; peak = 0; max_dd = 0
    for t in trades:
        cum += t['pnl_usd']
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)

    return {
        'time_stop': time_stop, 'offset': offset, 'trail_drop': trail_drop,
        'trades': total, 'wins': wins, 'win_rate': wins/total*100,
        'total_pnl': total_pnl, 'profit_factor': profit_factor,
        'max_dd': max_dd, 'avg_pnl': total_pnl/total,
    }


if __name__ == '__main__':
    csv_path = r"D:\qqq_trading_system_v3\backtest_data\qqq_1m_24_4_26_4_Intraday.csv"

    print("加载数据...")
    bars_by_date = load_data(csv_path)
    print(f"数据加载完成: {len(bars_by_date)} 个交易日")

    results = []
    for time_stop in [10, 15, 20, 30]:
        for offset in [2.0, 3.0, 5.0]:
            for trail_drop in [0.05, 0.08, 0.10]:
                r = run_backtest(bars_by_date, time_stop, offset, trail_drop)
                if r:
                    results.append(r)
                    print(f"  ts={time_stop} off={offset} trail={trail_drop}: "
                          f"trades={r['trades']} wr={r['win_rate']:.0f}% "
                          f"pnl=${r['total_pnl']:+,.0f} pf={r['profit_factor']:.2f} "
                          f"dd=${r['max_dd']:,.0f}")

    # 排序
    results.sort(key=lambda x: x['total_pnl'], reverse=True)

    print(f"\n{'='*70}")
    print(f"  TOP 10 参数组合 (共测试 {len(results)} 组)")
    print(f"{'='*70}")
    print(f"{'TimeStop':>8} {'Offset':>8} {'Trail':>8} {'Trades':>7} {'WR%':>6} {'P&L':>10} {'PF':>6} {'MaxDD':>8}")
    for r in results[:10]:
        print(f"{r['time_stop']:>8} {r['offset']:>8.1f} {r['trail_drop']:>8.2f} "
              f"{r['trades']:>7} {r['win_rate']:>5.1f}% ${r['total_pnl']:>+9,.0f} "
              f"{r['profit_factor']:>5.2f} ${r['max_dd']:>7,.0f}")

    # 保存
    with open(os.path.join(os.path.dirname(__file__), 'backtest_optimization.json'), 'w') as f:
        json.dump(results, f, indent=2)
