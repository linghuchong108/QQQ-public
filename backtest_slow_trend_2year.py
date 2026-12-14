#!/usr/bin/env python3
"""
V5.3.1 慢趋势子系统 - 2年回测
数据: qqq_1m_24_4_26_4_Intraday.csv (2024-04-01 ~ 2026-04-24)
"""
import csv, sys, os, json, time, math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from collections import defaultdict
import numpy as np

sys.path.insert(0, 'D:/qqq-trading-system-main')
from live_trader import QQQLiveTrader

TZ_ET = ZoneInfo("America/New_York")
CSV_PATH = r"D:\qqq_trading_system_v3\backtest_data\qqq_1m_24_4_26_4_Intraday.csv"

# ===== 加载CSV =====
print(f"[DATA] Loading {CSV_PATH}...")
raw_bars = []
with open(CSV_PATH, 'r', encoding='utf-8') as f:
    reader = csv.DictReader(f)
    for row in reader:
        try:
            ts_str = row['time'].strip()
            # Format: "2024-04-01 09:30:00 -0400"
            ts = datetime.strptime(ts_str[:19], '%Y-%m-%d %H:%M:%S')
            # Parse offset
            offset_str = ts_str[20:].strip()
            sign = -1 if offset_str[0] == '-' else 1
            offset_hours = int(offset_str[1:3])
            offset_mins = int(offset_str[3:5])
            tz = timezone(timedelta(hours=sign*offset_hours, minutes=sign*offset_mins))
            ts = ts.replace(tzinfo=tz)
            
            raw_bars.append({
                'time': ts,
                'open': float(row['open']),
                'high': float(row['high']),
                'low': float(row['low']),
                'close': float(row['close']),
                'volume': float(row['volume']),
            })
        except:
            continue

print(f"[DATA] Loaded {len(raw_bars)} bars")
print(f"[DATA] Range: {raw_bars[0]['time'].strftime('%Y-%m-%d')} ~ {raw_bars[-1]['time'].strftime('%Y-%m-%d')}")

# ===== 按交易日分组 =====
trading_days = defaultdict(list)
for bar in raw_bars:
    ts_et = bar['time'].astimezone(TZ_ET)
    date_str = ts_et.strftime('%Y-%m-%d')
    et_hm = ts_et.hour * 60 + ts_et.minute
    # 只取市场时间 9:30-16:00
    if 9*60+30 <= et_hm < 16*60:
        bar['time_et'] = ts_et
        trading_days[date_str].append(bar)

# 过滤掉数据不足的日子
valid_days = {d: bars for d, bars in trading_days.items() if len(bars) >= 100}
print(f"[DATA] Trading days: {len(valid_days)} (from {min(valid_days.keys())} to {max(valid_days.keys())})")

# ===== 回测交易器 =====
class SlowTrendBacktester:
    def __init__(self):
        self.trades = []
        self.daily_results = []
        self.all_events = []
        
    def run_day(self, date_str, bars):
        """运行单日回测"""
        # 初始化状态
        self.one_min_candles = []
        self.close_history = []
        self.volume_history = []
        self.current_price = 0
        self.session_high = 0
        self.session_low = 999999
        
        self._rsi_avg_gain = None
        self._rsi_avg_loss = None
        self._rsi_prev_close = None
        self._rsi_initialized = False
        
        self.slow_trend_active = False
        self.slow_trend_direction = None
        self.slow_trend_activation_time = None
        self.slow_trend_trade_count = 0
        self.slow_trend_consecutive_losses = 0
        self._slow_trend_activation_price = 0
        
        self._slow_trend_cfg = {
            'enabled': True,
            'detection': {
                'min_consecutive_bars': 3,
                'min_total_move_pct': 0.003,
                'max_total_move_pct': 0.008,
                'max_opposite_bars': 1,
                'vwap_check_enabled': True,
                'max_distance_from_extreme': 0.003,
                'min_active_minutes': 5
            },
            'entry': {
                'consecutive_close_bars': 3,
                'volume_mult': 0.25,
                'max_shadow_to_body_ratio': 3.5,
                'min_body_pct': 0.00005,
                'rsi_limit_long': 80,
                'rsi_limit_short': 20,
                'preloaded_pass_required': 2,
                'bypass_score_check': True
            },
            'risk': {
                'position_mult': 0.5,
                'defense_bar_offset': 2,
                'hard_stop_pct': 0.20,
                'time_stop_minutes': 6,
                'trail_activate_pct': 0.12,
                'breakeven_active_pct': 0.05,
                'max_daily_signals': 3,
                'max_consecutive_losses': 2
            }
        }
        
        self.cfg = {
            'symbol': 'QQQ.US',
            'rsi_period': 14,
            'tp': 0.30,
            'sl': 0.25,
        }
        
        self.position = None
        self.trades_today = []
        self.events = []
        
        # Mock engine
        class MockEngine:
            vwap = 500.0
            closes = []
            def check_preloaded(self, dir, regime=None):
                return True, {'sma20': {'ok': True}, 'vwap': {'ok': True}, 'sma50': {'ok': True}}, 3
        self.engine = MockEngine()
        
        # 绑定方法
        self._compute_intraday_vwap = lambda: QQQLiveTrader._compute_intraday_vwap(self)
        self._detect_slow_trend = lambda: QQQLiveTrader._detect_slow_trend(self)
        self._update_slow_trend_state = lambda: QQQLiveTrader._update_slow_trend_state(self)
        self._calc_rsi = lambda period=14: QQQLiveTrader._calc_rsi(self, period)
        self._add_event = lambda msg, tag='info': self.events.append(msg)
        
        # 回放K线
        for i, bar in enumerate(bars):
            candle = {
                'time': bar['time_et'],
                'open': bar['open'],
                'high': bar['high'],
                'low': bar['low'],
                'close': bar['close'],
                'volume': bar['volume'],
                'body_pct': abs(bar['close'] - bar['open']) / bar['open'] * 100 if bar['open'] else 0,
                'dir': 1 if bar['close'] >= bar['open'] else -1,
            }
            self.one_min_candles.append(candle)
            self.close_history.append(candle['close'])
            self.volume_history.append(candle['volume'])
            self.current_price = candle['close']
            self.session_high = max(self.session_high, candle['high'])
            self.session_low = min(self.session_low, candle['low'])
            
            if len(self.close_history) > 1000:
                self.close_history = self.close_history[-1000:]
                self.volume_history = self.volume_history[-1000:]
            
            vwap, _, _ = self._compute_intraday_vwap()
            self.engine.vwap = vwap
            self.engine.closes = self.close_history.copy()
            self._calc_rsi(14)
            
            # 慢趋势状态更新
            self._update_slow_trend_state()
            
            # 检查慢趋势信号
            if self.slow_trend_active and not self.position:
                direction = 'call' if self.slow_trend_direction == 'up' else 'put'
                self._check_slow_breakout_bt(direction, candle)
            
            # 持仓管理
            if self.position:
                self._manage_position(candle, i)
        
        # 收盘强平
        if self.position:
            self._close_position("收盘强平")
        
        # 记录日结果
        wins = sum(1 for t in self.trades_today if t.get('win'))
        losses = sum(1 for t in self.trades_today if t.get('win') is False)
        total_pnl = sum(t.get('pnl_pct', 0) for t in self.trades_today)
        
        self.daily_results.append({
            'date': date_str,
            'trades': len(self.trades_today),
            'wins': wins,
            'losses': losses,
            'pnl': round(total_pnl, 2),
        })
        self.trades.extend(self.trades_today)
        
        return len(self.trades_today), wins, losses, total_pnl
    
    def _check_slow_breakout_bt(self, direction, bar):
        """简化版慢趋势信号检测"""
        cfg = self._slow_trend_cfg
        entry = cfg.get('entry', {})
        risk = cfg.get('risk', {})
        
        if self.slow_trend_trade_count >= risk.get('max_daily_signals', 3):
            return
        if self.slow_trend_consecutive_losses >= risk.get('max_consecutive_losses', 2):
            return
        
        if direction == 'call' and bar['close'] <= bar['open']:
            return
        if direction == 'put' and bar['close'] >= bar['open']:
            return
        
        consec_bars = entry.get('consecutive_close_bars', 3)
        cs = self.one_min_candles
        if len(cs) < consec_bars:
            return
        recent_closes = [c['close'] for c in cs[-consec_bars:]]
        if direction == 'call':
            if not all(recent_closes[j] > recent_closes[j-1] for j in range(1, len(recent_closes))):
                return
        else:
            if not all(recent_closes[j] < recent_closes[j-1] for j in range(1, len(recent_closes))):
                return
        
        vh = self.volume_history
        vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
        vol_mult = entry.get('volume_mult', 0.25)
        if vol_avg > 0 and bar['volume'] < vol_avg * vol_mult:
            return
        
        body = abs(bar['close'] - bar['open'])
        shadow = abs(bar['high'] - max(bar['open'], bar['close'])) if direction == 'call' else abs(min(bar['open'], bar['close']) - bar['low'])
        max_ratio = entry.get('max_shadow_to_body_ratio', 3.5)
        if body > 0 and shadow > body * max_ratio:
            return
        
        rsi = self._calc_rsi(14)
        if direction == 'call' and rsi > entry.get('rsi_limit_long', 80):
            return
        if direction == 'put' and rsi < entry.get('rsi_limit_short', 20):
            return
        
        # 开仓
        entry_price = bar['close']
        entry_opt = entry_price * 0.02
        
        self.position = {
            'dir': direction,
            'entry_price': entry_price,
            'entry_opt_price': entry_opt,
            'entry_time': bar['time'],
            'entry_bar': len(self.one_min_candles) - 1,
            'contracts': 1,
            'is_slow_trend': True,
            'signal_type': 'slow_breakout',
            'max_pnl_pct': 0,
            '_st_breakeven_armed': False,
            'stock_peak': entry_price,
        }
        self.slow_trend_trade_count += 1
        self.trades_today.append({
            'dir': direction,
            'entry_time': bar['time'],
            'entry_price': entry_price,
            'is_slow_trend': True,
            'signal_type': 'slow_breakout',
        })
    
    def _manage_position(self, bar, bar_idx):
        """持仓管理"""
        pos = self.position
        entry_price = pos['entry_price']
        elapsed = len(self.one_min_candles) - pos['entry_bar']
        
        if pos['dir'] == 'call':
            stock_chg = (bar['close'] - entry_price) / entry_price
            pos['stock_peak'] = max(pos.get('stock_peak', entry_price), bar['close'])
        else:
            stock_chg = (entry_price - bar['close']) / entry_price
            pos['stock_peak'] = min(pos.get('stock_peak', entry_price), bar['close'])
        
        leverage = 25
        pnl_pct = stock_chg * leverage * 100
        pos['max_pnl_pct'] = max(pos.get('max_pnl_pct', 0), pnl_pct)
        
        st_risk = self._slow_trend_cfg.get('risk', {})
        ex = None
        
        # 防线止损
        defense_offset = st_risk.get('defense_bar_offset', 2)
        defense_idx = pos['entry_bar'] + defense_offset
        if defense_idx < len(self.one_min_candles):
            defense_bar = self.one_min_candles[defense_idx]
            if pos['dir'] == 'call' and bar['close'] < defense_bar['low']:
                ex = f"防线止损"
            elif pos['dir'] == 'put' and bar['close'] > defense_bar['high']:
                ex = f"防线止损"
        
        # 保本止损
        st_breakeven = st_risk.get('breakeven_active_pct', 0.05) * 100
        if not ex and pnl_pct >= st_breakeven:
            pos['_st_breakeven_armed'] = True
        if not ex and pos.get('_st_breakeven_armed') and pnl_pct <= 0:
            ex = f"保本止损"
        
        # 硬止损 20%
        if not ex and pnl_pct <= -20:
            ex = f"硬止损"
        
        # 时间止损 6分钟
        if not ex and elapsed >= 6:
            ex = f"时间止损"
        
        # 亏损加速 4min/-3%
        if not ex and elapsed >= 4 and pnl_pct <= -3:
            ex = f"亏损加速"
        
        # 跟踪止盈 +12%启动
        if not ex and pnl_pct >= 12:
            peak = pos.get('max_pnl_pct', 0)
            if peak - pnl_pct >= 15:
                ex = f"跟踪止盈"
        
        if ex:
            self._close_position(ex, pnl_pct)
    
    def _close_position(self, reason, pnl_pct=None):
        """平仓"""
        if not self.position:
            return
        pos = self.position
        
        if pnl_pct is None:
            entry_price = pos['entry_price']
            if pos['dir'] == 'call':
                stock_chg = (self.current_price - entry_price) / entry_price
            else:
                stock_chg = (entry_price - self.current_price) / entry_price
            pnl_pct = stock_chg * 25 * 100
        
        for t in self.trades_today:
            if t.get('exit_time') is None and t.get('entry_time') == pos['entry_time']:
                t['exit_time'] = self.one_min_candles[-1]['time'] if self.one_min_candles else None
                t['exit_price'] = self.current_price
                t['pnl_pct'] = round(pnl_pct, 2)
                t['exit_reason'] = reason
                t['win'] = pnl_pct > 0
                break
        
        if pnl_pct < 0:
            self.slow_trend_consecutive_losses += 1
        else:
            self.slow_trend_consecutive_losses = 0
        
        self.position = None


# ===== 运行回测 =====
bt = SlowTrendBacktester()

print(f"\n{'='*60}")
print(f"SLOW TREND BACKTEST: {len(valid_days)} trading days")
print(f"{'='*60}\n")

total_trades = 0
total_wins = 0
total_losses = 0
total_pnl = 0.0
monthly_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'pnl': 0.0})

for date_str in sorted(valid_days.keys()):
    bars = valid_days[date_str]
    n_trades, wins, losses, pnl = bt.run_day(date_str, bars)
    
    if n_trades > 0:
        month = date_str[:7]
        monthly_stats[month]['trades'] += n_trades
        monthly_stats[month]['wins'] += wins
        monthly_stats[month]['pnl'] += pnl
        
        total_trades += n_trades
        total_wins += wins
        total_losses += losses
        total_pnl += pnl
        
        icon = "+" if pnl > 0 else "-" if pnl < 0 else "="
        print(f"  {date_str} | {n_trades}笔 | {wins}W/{losses}L | PnL: {pnl:+.1f}%")

# ===== 结果汇总 =====
print(f"\n{'='*60}")
print(f"BACKTEST RESULTS")
print(f"{'='*60}")
print(f"回测区间: {min(valid_days.keys())} ~ {max(valid_days.keys())}")
print(f"交易天数: {len([d for d in bt.daily_results if d['trades'] > 0])}/{len(valid_days)}")
print(f"总交易: {total_trades}笔")
print(f"胜率: {total_wins}/{total_trades} ({total_wins/total_trades*100:.1f}%)" if total_trades > 0 else "N/A")
print(f"总PnL: {total_pnl:+.1f}%")
print(f"日均PnL: {total_pnl/len(valid_days):+.2f}%")

print(f"\n--- 月度统计 ---")
for month in sorted(monthly_stats.keys()):
    m = monthly_stats[month]
    wr = m['wins']/m['trades']*100 if m['trades'] > 0 else 0
    print(f"  {month} | {m['trades']:3d}笔 | {m['wins']}W/{m['trades']-m['wins']}L ({wr:.0f}%) | PnL: {m['pnl']:+.1f}%")

# 按平仓原因分类
reason_stats = defaultdict(lambda: {'count': 0, 'pnl': 0.0, 'wins': 0})
for t in bt.trades:
    reason = t.get('exit_reason', 'unknown')
    reason_stats[reason]['count'] += 1
    reason_stats[reason]['pnl'] += t.get('pnl_pct', 0)
    if t.get('win'):
        reason_stats[reason]['wins'] += 1

print(f"\n--- 平仓原因统计 ---")
for reason, stats in sorted(reason_stats.items(), key=lambda x: -x[1]['count']):
    wr = stats['wins']/stats['count']*100 if stats['count'] > 0 else 0
    avg_pnl = stats['pnl']/stats['count'] if stats['count'] > 0 else 0
    print(f"  {reason:12s} | {stats['count']:3d}笔 | {wr:.0f}%胜率 | 均PnL: {avg_pnl:+.1f}% | 总PnL: {stats['pnl']:+.1f}%")

# 最大连续亏损
max_consec_loss = 0
consec = 0
for t in bt.trades:
    if not t.get('win'):
        consec += 1
        max_consec_loss = max(max_consec_loss, consec)
    else:
        consec = 0
print(f"\n最大连续亏损: {max_consec_loss}笔")

# 最大回撤
cumulative = 0
peak = 0
max_dd = 0
for t in bt.trades:
    cumulative += t.get('pnl_pct', 0)
    peak = max(peak, cumulative)
    dd = peak - cumulative
    max_dd = max(max_dd, dd)
print(f"最大回撤: {max_dd:.1f}%")

# 保存结果
result = {
    'backtest_period': f"{min(valid_days.keys())} ~ {max(valid_days.keys())}",
    'total_trading_days': len(valid_days),
    'total_trades': total_trades,
    'wins': total_wins,
    'losses': total_losses,
    'win_rate': round(total_wins/total_trades*100, 1) if total_trades > 0 else 0,
    'total_pnl_pct': round(total_pnl, 2),
    'max_consecutive_losses': max_consec_loss,
    'max_drawdown_pct': round(max_dd, 2),
    'monthly_stats': {k: v for k, v in monthly_stats.items()},
    'trades': bt.trades,
}

out_path = 'D:/qqq-trading-system-main/backtest_slow_trend_2year.json'
with open(out_path, 'w', encoding='utf-8') as f:
    json.dump(result, f, indent=2, ensure_ascii=False, default=str)
print(f"\n[OK] Results saved: {out_path}")
