#!/usr/bin/env python3
"""
V5.3.1 慢趋势子系统 - 6月12日K线回放测试
用真实历史数据验证检测器、信号通道、风控执行
"""
import json, sys, os, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import numpy as np

sys.path.insert(0, 'D:/qqq-trading-system-main')

from live_trader import QQQLiveTrader

TZ_ET = ZoneInfo("America/New_York")
TZ_HKT = timezone(timedelta(hours=8))

# ===== 加载数据 =====
with open('D:/qqq-trading-system-main/data/klines/QQQ_2026-06-12_full.json', 'r') as f:
    raw_data = json.load(f)

# 转换为ET时间并过滤市场时间 (9:30-16:00 ET)
market_bars = []
for d in raw_data:
    ts = datetime.strptime(d['timestamp'], '%Y-%m-%d %H:%M:%S')
    ts_hkt = ts.replace(tzinfo=TZ_HKT)
    ts_et = ts_hkt.astimezone(TZ_ET)
    et_hm = ts_et.hour * 60 + ts_et.minute
    if 9*60+30 <= et_hm < 16*60:
        bar = {
            'time': ts_et,
            'open': d['open'],
            'high': d['high'],
            'low': d['low'],
            'close': d['close'],
            'volume': d['volume'],
            'body_pct': abs(d['close'] - d['open']) / d['open'] * 100 if d['open'] else 0,
            'dir': 1 if d['close'] >= d['open'] else -1,
        }
        market_bars.append(bar)

print(f"[DATA] 加载 {len(market_bars)} 根市场时间K线 (2026-06-12 09:30-16:00 ET)")
print(f"[DATA] 开盘: ${market_bars[0]['open']:.2f} | 收盘: ${market_bars[-1]['close']:.2f}")
print(f"[DATA] 日内最高: ${max(b['high'] for b in market_bars):.2f} | 最低: ${min(b['low'] for b in market_bars):.2f}")

# ===== 创建模拟交易器 =====
class BacktestTrader:
    """回测专用交易器（只包含慢趋势相关逻辑）"""
    def __init__(self):
        # 慢趋势状态
        self.slow_trend_active = False
        self.slow_trend_direction = None
        self.slow_trend_activation_time = None
        self.slow_trend_trade_count = 0
        self.slow_trend_consecutive_losses = 0
        self._slow_trend_activation_price = 0
        
        # K线缓冲
        self.one_min_candles = []
        self.close_history = []
        self.volume_history = []
        self.current_price = 0
        self.session_high = 0
        self.session_low = 999999
        
        # RSI状态
        self._rsi_avg_gain = None
        self._rsi_avg_loss = None
        self._rsi_prev_close = None
        self._rsi_initialized = False
        
        # 信号/交易
        self.position = None
        self.daily_signals = 0
        self.trades_today = []
        self.cooldown_remaining = 0
        self.last_loss_dir = None
        self.consecutive_losses = 0
        self.actual_capital = 100000
        
        # 事件日志
        self.events = []
        
        # 配置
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
        self._dynamic_threshold_cfg = {
            'enabled': True,
            'trending': 65,
            'neutral': 75,
            'choppy': 85
        }
        self.cfg = {
            'symbol': 'QQQ.US',
            'rsi_period': 14,
            'tp': 0.30,
            'sl': 0.25,
            'order_pct': 8,
            'contract_multiplier': 100,
            'option_offset': 3.0,
            'min_signal_score': 60,
            'min_signal_score_call': 70,
            'min_signal_score_put': 50,
        }
    
    def _add_event(self, msg, tag='info'):
        self.events.append({'msg': msg, 'tag': tag, 'time': time.time()})
    
    def _execute_trade(self, sig):
        """回测交易执行（模拟）"""
        if self.position:
            return
        
        entry_price = sig['price']
        entry_opt = entry_price * 0.02  # 简化期权定价
        
        self.position = {
            'dir': sig['dir'],
            'entry_price': entry_price,
            'entry_opt_price': entry_opt,
            'entry_time': self.one_min_candles[-1]['time'],
            'entry_bar': len(self.one_min_candles) - 1,
            'entry_bar_low': self.one_min_candles[-1]['low'],
            'entry_bar_high': self.one_min_candles[-1]['high'],
            'contracts': 1,
            'signal_type': sig.get('signal_type', 'breakout'),
            'is_slow_trend': sig.get('is_slow_trend', False),
            'max_pnl_pct': 0,
            'half_closed': False,
            'half_closed_max_pct': 0.0,
            'sl_pct': sig.get('sl_pct', 0.25),
            'tp_partial_pct': sig.get('tp_partial_pct', 1.00),
            'timeout_bars': sig.get('timeout_bars', 10),
            'regime': sig.get('regime', 'neutral'),
            'stock_peak': entry_price,
            'reason': sig.get('reason', ''),
            'score': sig.get('score', 0),
            '_st_breakeven_armed': False,
        }
        self.slow_trend_trade_count += 1
        self.trades_today.append({
            'dir': sig['dir'],
            'entry_time': self.one_min_candles[-1]['time'],
            'entry_price': entry_price,
            'signal_type': sig.get('signal_type', 'breakout'),
            'is_slow_trend': sig.get('is_slow_trend', False),
        })
        print(f"  [TRADE] 开仓: {sig['dir']} @${entry_price:.2f} | slow_trend={sig.get('is_slow_trend', False)}")
    
    def _close_position(self, reason):
        """回测平仓（模拟）"""
        if not self.position:
            return
        pos = self.position
        current_price = self.current_price
        entry_price = pos['entry_price']
        
        # 用正股价格变化估算期权PnL
        if pos['dir'] == 'call':
            stock_change = (current_price - entry_price) / entry_price
        else:
            stock_change = (entry_price - current_price) / entry_price
        
        # 期权杠杆约20-50x
        opt_leverage = 25
        pnl_pct = stock_change * opt_leverage * 100
        
        for t in self.trades_today:
            if t.get('exit_time') is None and t.get('entry_time') == pos['entry_time']:
                t['exit_time'] = self.one_min_candles[-1]['time']
                t['exit_price'] = current_price
                t['pnl_pct'] = pnl_pct
                t['exit_reason'] = reason
                t['win'] = pnl_pct > 0
                break
        
        if pnl_pct < 0 and pos.get('is_slow_trend'):
            self.slow_trend_consecutive_losses += 1
        elif pnl_pct >= 0 and pos.get('is_slow_trend'):
            self.slow_trend_consecutive_losses = 0
        
        icon = "[WIN]" if pnl_pct > 0 else "[LOSS]"
        print(f"  {icon} 平仓: {reason} | PnL={pnl_pct:+.1f}% | 入场${entry_price:.2f}→${current_price:.2f}")
        self.position = None


# ===== 绑定方法 =====
trader = BacktestTrader()
trader._compute_intraday_vwap = lambda: QQQLiveTrader._compute_intraday_vwap(trader)
trader._detect_slow_trend = lambda: QQQLiveTrader._detect_slow_trend(trader)
trader._update_slow_trend_state = lambda: QQQLiveTrader._update_slow_trend_state(trader)
trader._check_slow_breakout = lambda dir, bar: QQQLiveTrader._check_slow_breakout(trader, dir, bar)
trader._calc_rsi = lambda period=14: QQQLiveTrader._calc_rsi(trader, period)

# Mock engine for preloaded filters
class MockEngine:
    vwap = 500.0
    closes = []
    def check_preloaded(self, dir, regime=None):
        return True, {'sma20': {'ok': True}, 'vwap': {'ok': True}, 'sma50': {'ok': True}}, 3
    def get_regime_params(self):
        return {'regime': 'neutral', 'lookback': 3}
trader.engine = MockEngine()

# ===== 回放K线 =====
print("\n" + "="*60)
print("BACKTEST: 2026-06-12 QQQ 慢趋势回放")
print("="*60)

trade_signals = []
slow_trend_events = []

for i, bar in enumerate(market_bars):
    # 更新K线缓冲
    trader.one_min_candles.append(bar)
    trader.close_history.append(bar['close'])
    trader.volume_history.append(bar['volume'])
    trader.current_price = bar['close']
    trader.session_high = max(trader.session_high, bar['high'])
    trader.session_low = min(trader.session_low, bar['low'])
    
    # 限制历史长度
    if len(trader.close_history) > 1000:
        trader.close_history = trader.close_history[-1000:]
        trader.volume_history = trader.volume_history[-1000:]
    
    # 更新VWAP到engine
    vwap, _, _ = trader._compute_intraday_vwap()
    trader.engine.vwap = vwap
    trader.engine.closes = trader.close_history.copy()
    
    # RSI增量更新
    trader._calc_rsi(14)
    
    # 更新慢趋势状态
    prev_active = trader.slow_trend_active
    prev_dir = trader.slow_trend_direction
    trader._update_slow_trend_state()
    
    if trader.slow_trend_active != prev_active or trader.slow_trend_direction != prev_dir:
        et_time = bar['time'].strftime('%H:%M')
        if trader.slow_trend_active:
            slow_trend_events.append(f"ACTIVATE {trader.slow_trend_direction} @${bar['close']:.2f} [{et_time}]")
            print(f"\n  [SLOW-TREND] 激活: {trader.slow_trend_direction} @${bar['close']:.2f} [{et_time}]")
        else:
            slow_trend_events.append(f"DEACTIVATE @${bar['close']:.2f} [{et_time}]")
            print(f"\n  [SLOW-TREND] 退出 @${bar['close']:.2f} [{et_time}]")
    
    # 检查慢趋势信号
    if trader.slow_trend_active and not trader.position:
        direction = 'call' if trader.slow_trend_direction == 'up' else 'put'
        trader._check_slow_breakout(direction, bar)
    
    # 持仓管理（简化版）
    if trader.position:
        pos = trader.position
        elapsed = len(trader.one_min_candles) - pos['entry_bar']
        entry_price = pos['entry_price']
        
        # 更新stock_peak
        if pos['dir'] == 'call':
            pos['stock_peak'] = max(pos.get('stock_peak', entry_price), bar['close'])
        else:
            pos['stock_peak'] = min(pos.get('stock_peak', entry_price), bar['close'])
        
        # 计算模拟PnL
        if pos['dir'] == 'call':
            stock_chg = (bar['close'] - entry_price) / entry_price
        else:
            stock_chg = (entry_price - bar['close']) / entry_price
        pnl_pct = stock_chg * 25 * 100  # 25x leverage
        
        pos['max_pnl_pct'] = max(pos.get('max_pnl_pct', 0), pnl_pct)
        
        st_risk = trader._slow_trend_cfg.get('risk', {})
        ex = None
        
        if pos.get('is_slow_trend'):
            # 防线止损
            defense_offset = st_risk.get('defense_bar_offset', 2)
            defense_idx = pos['entry_bar'] + defense_offset
            if defense_idx < len(trader.one_min_candles):
                defense_bar = trader.one_min_candles[defense_idx]
                if pos['dir'] == 'call' and bar['close'] < defense_bar['low']:
                    ex = f"防线止损(入场+2K线低点${defense_bar['low']:.2f})"
                elif pos['dir'] == 'put' and bar['close'] > defense_bar['high']:
                    ex = f"防线止损(入场+2K线高点${defense_bar['high']:.2f})"
            
            # 保本止损
            st_breakeven = st_risk.get('breakeven_active_pct', 0.05) * 100
            if not ex and pnl_pct >= st_breakeven:
                pos['_st_breakeven_armed'] = True
            if not ex and pos.get('_st_breakeven_armed') and pnl_pct <= 0:
                ex = f"保本止损(曾盈利{st_breakeven:.0f}%,现{pnl_pct:.1f}%)"
            
            # 硬止损 20%
            if not ex and pnl_pct <= -20:
                ex = f"硬止损({pnl_pct:.1f}%≤-20%)"
            
            # 时间止损 6分钟
            if not ex and elapsed >= 6:
                ex = f"时间止损(6min,PnL={pnl_pct:.1f}%)"
            
            # 亏损加速：4分钟亏损超3%
            if not ex and elapsed >= 4 and pnl_pct <= -3:
                ex = f"亏损加速(4min,PnL={pnl_pct:.1f}%)"
            
            # 跟踪止盈 +12%启动, 15%回撤
            if not ex and pnl_pct >= 12:
                peak = pos.get('max_pnl_pct', 0)
                if peak - pnl_pct >= 15:
                    ex = f"跟踪止盈(峰值{peak:.0f}%→{pnl_pct:.1f}%)"
        else:
            # 非慢趋势：通用止损
            if pnl_pct <= -25:
                ex = f"止损({pnl_pct:.1f}%≤-25%)"
            if not ex and elapsed >= 15:
                ex = f"超时(15min)"
        
        if ex:
            trader._close_position(ex)
    
    # 日重置（这里只有一天所以不需要）
    
    # 每30分钟打印状态
    if i > 0 and i % 30 == 0:
        et_time = bar['time'].strftime('%H:%M')
        st_status = f"ST:{trader.slow_trend_direction}" if trader.slow_trend_active else "ST:off"
        pos_status = f"POS:{trader.position['dir']}" if trader.position else "POS:none"
        print(f"  [{et_time}] ${bar['close']:.2f} | {st_status} | {pos_status} | trades={len(trader.trades_today)}")

# 如果回测结束时还有持仓，强制平仓
if trader.position:
    trader._close_position("回测结束强制平仓")

# ===== 结果汇总 =====
print("\n" + "="*60)
print("BACKTEST RESULTS: 2026-06-12")
print("="*60)

trades = trader.trades_today
st_trades = [t for t in trades if t.get('is_slow_trend')]
normal_trades = [t for t in trades if not t.get('is_slow_trend')]

print(f"\n总交易次数: {len(trades)}")
print(f"  慢趋势通道: {len(st_trades)}")
print(f"  常规通道: {len(normal_trades)}")

if st_trades:
    wins = sum(1 for t in st_trades if t.get('win'))
    losses = sum(1 for t in st_trades if t.get('win') is False)
    print(f"\n慢趋势交易明细:")
    for i, t in enumerate(st_trades, 1):
        icon = "[WIN]" if t.get('win') else "[LOSS]" if t.get('win') is False else "[OPEN]"
        entry_t = t['entry_time'].strftime('%H:%M') if isinstance(t['entry_time'], datetime) else str(t['entry_time'])
        exit_t = t.get('exit_time', '')
        if isinstance(exit_t, datetime):
            exit_t = exit_t.strftime('%H:%M')
        pnl = t.get('pnl_pct', 0)
        reason = t.get('exit_reason', '')
        print(f"  {i}. {icon} {t['dir']} | {entry_t}→{exit_t} | ${t['entry_price']:.2f} | PnL={pnl:+.1f}% | {reason}")
    
    print(f"\n  胜率: {wins}/{len(st_trades)} ({wins/len(st_trades)*100:.0f}%)")
    total_pnl = sum(t.get('pnl_pct', 0) for t in st_trades)
    print(f"  总PnL: {total_pnl:+.1f}%")

print(f"\n慢趋势状态事件:")
for ev in slow_trend_events:
    print(f"  {ev}")

if not slow_trend_events:
    print("  (无慢趋势事件)")

# 保存结果
result = {
    'date': '2026-06-12',
    'total_bars': len(market_bars),
    'total_trades': len(trades),
    'slow_trend_trades': len(st_trades),
    'normal_trades': len(normal_trades),
    'slow_trend_events': slow_trend_events,
    'trades': [
        {
            'dir': t.get('dir'),
            'entry_time': str(t.get('entry_time')),
            'entry_price': t.get('entry_price'),
            'exit_time': str(t.get('exit_time')),
            'pnl_pct': round(t.get('pnl_pct', 0), 2),
            'is_slow_trend': t.get('is_slow_trend', False),
            'exit_reason': t.get('exit_reason', ''),
            'win': t.get('win'),
        }
        for t in trades
    ]
}

result_path = 'D:/qqq-trading-main/backtest_slow_trend_0612.json'
os.makedirs(os.path.dirname(result_path), exist_ok=True)
with open(result_path, 'w', encoding='utf-8') as f:
    json.dump(result, f, indent=2, ensure_ascii=False, default=str)
print(f"\n[OK] 回测结果已保存: {result_path}")
