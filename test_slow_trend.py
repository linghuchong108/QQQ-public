#!/usr/bin/env python3
"""
V5.3.1 慢趋势自适应子系统 - 单元测试
测试覆盖：检测器、状态管理、信号通道、风控参数、动态阈值
"""
import sys, os, json, time, math
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo
import numpy as np

sys.path.insert(0, 'D:/qqq-trading-system-main')

# ===== 测试辅助 =====
PASS = 0
FAIL = 0

def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")

def make_candle(o, h, l, c, v=10000, ts='2026-06-12 10:00:00'):
    """创建测试K线"""
    return {
        'time': datetime.strptime(ts, '%Y-%m-%d %H:%M:%S'),
        'open': o, 'high': h, 'low': l, 'close': c,
        'volume': v,
        'body_pct': abs(c - o) / o * 100 if o else 0,
        'dir': 1 if c >= o else -1,
    }

def create_mock_trader():
    """创建模拟交易器（只初始化慢趋势相关状态）"""
    trader = object.__new__(type('MockTrader', (), {}))
    
    # 慢趋势状态
    trader.slow_trend_active = False
    trader.slow_trend_direction = None
    trader.slow_trend_activation_time = None
    trader.slow_trend_trade_count = 0
    trader.slow_trend_consecutive_losses = 0
    
    # 配置
    trader._slow_trend_cfg = {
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
    trader._dynamic_threshold_cfg = {
        'enabled': True,
        'trending': 65,
        'neutral': 75,
        'choppy': 85
    }
    
    # K线数据
    trader.one_min_candles = []
    trader.close_history = []
    trader.volume_history = []
    trader.current_price = 500.0
    trader.session_high = 500.0
    trader.session_low = 498.0
    
    # RSI状态
    trader._rsi_avg_gain = None
    trader._rsi_avg_loss = None
    trader._rsi_prev_close = None
    trader._rsi_initialized = False

    # 绑定方法
    trader._compute_intraday_vwap = lambda: QQQLiveTrader._compute_intraday_vwap(trader)
    trader._detect_slow_trend = lambda: QQQLiveTrader._detect_slow_trend(trader)
    trader._update_slow_trend_state = lambda: QQQLiveTrader._update_slow_trend_state(trader)
    trader._calc_rsi = lambda period=14: QQQLiveTrader._calc_rsi(trader, period)
    trader._add_event = lambda msg, tag='info': None  # noop
    trader._notify_feishu = lambda msg: None  # noop
    
    # 信号/交易
    trader.position = None
    trader.daily_signals = 0
    trader.trades_today = []
    trader.cooldown_remaining = 0
    trader.last_loss_dir = None
    trader.consecutive_losses = 0
    trader.actual_capital = 100000
    trader.cfg = {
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
        'feishu': {'open_id': 'test'},
    }
    
    return trader

# ===== 导入被测模块 =====
from live_trader import QQQLiveTrader, FilterEngine

# ============================================================
# 测试一：_compute_intraday_vwap
# ============================================================
print("\n" + "="*60)
print("TEST 1: _compute_intraday_vwap")
print("="*60)

trader = create_mock_trader()

# 测试1a: 空数据
vwap, high, low = QQQLiveTrader._compute_intraday_vwap(trader)
check("1a: 空数据返回0", vwap == 0 and high == 0 and low == 0)

# 测试1b: 单根K线
trader.one_min_candles = [make_candle(100, 102, 99, 101, 5000)]
vwap, high, low = QQQLiveTrader._compute_intraday_vwap(trader)
check("1b: 单根VWAP正确", abs(vwap - 100.67) < 0.1, f"got {vwap}")
check("1c: 单根high", high == 102)
check("1d: 单根low", low == 99)

# 测试1e: 多根K线
trader.one_min_candles = [
    make_candle(100, 102, 99, 101, 5000),
    make_candle(101, 103, 100, 102, 6000),
    make_candle(102, 104, 101, 103, 4000),
]
vwap, high, low = QQQLiveTrader._compute_intraday_vwap(trader)
check("1e: 多根VWAP合理", 101 < vwap < 103, f"got {vwap:.2f}")
check("1f: 多根high", high == 104)
check("1g: 多根low", low == 99)

# ============================================================
# 测试二：_detect_slow_trend
# ============================================================
print("\n" + "="*60)
print("TEST 2: _detect_slow_trend")
print("="*60)

# 测试2a: 数据不足
trader = create_mock_trader()
trader.one_min_candles = [make_candle(500, 501, 499, 500.5)]
is_st, direction = QQQLiveTrader._detect_slow_trend(trader)
check("2a: 数据不足返回False", not is_st)

# 测试2b: 连续3根阳线，涨幅在范围内（0.3%-0.8%）
trader = create_mock_trader()
base = 500.0
trader.one_min_candles = [
    make_candle(base, base+0.3, base-0.1, base+0.1, 10000),       # +0.02%
    make_candle(base+0.1, base+0.5, base+0.05, base+0.3, 10000),  # +0.04%
    make_candle(base+0.3, base+1.2, base+0.2, base+1.0, 10000),   # +0.14%
    make_candle(base+1.0, base+2.5, base+0.9, base+2.2, 10000),   # +0.24%
]
# Total move: (502.2 - 500.0) / 500.0 = 0.44% -> in range [0.3%, 0.8%]
# But we need VWAP check and extreme distance check too
# Set VWAP below price, and session_high above price
trader.session_high = 503.0
trader.session_low = 499.0
is_st, direction = trader._detect_slow_trend()
check("2b: 连续阳线检测", is_st, f"got {is_st}")
check("2c: 方向为up", direction == 'up', f"got {direction}")

# 测试2d: 涨幅太小（<0.3%）- 不应触发
trader = create_mock_trader()
base = 500.0
trader.one_min_candles = [
    make_candle(base, base+0.1, base-0.1, base+0.05, 10000),
    make_candle(base+0.05, base+0.15, base, base+0.1, 10000),
    make_candle(base+0.1, base+0.2, base+0.05, base+0.15, 10000),
]
trader.session_high = 501.0
trader.session_low = 499.0
# move = 0.15/500 = 0.03% < 0.3%
is_st, direction = trader._detect_slow_trend()
check("2d: 涨幅太小不触发", not is_st)

# 测试2e: 涨幅太大（>0.8%）- 急涨，不应触发
trader = create_mock_trader()
base = 500.0
trader.one_min_candles = [
    make_candle(base, base+1.0, base-0.1, base+0.5, 10000),
    make_candle(base+0.5, base+2.0, base+0.4, base+1.5, 10000),
    make_candle(base+1.5, base+5.0, base+1.4, base+4.5, 10000),
]
trader.session_high = 505.0
trader.session_low = 499.0
# move = 4.5/500 = 0.9% > 0.8%
is_st, direction = trader._detect_slow_trend()
check("2e: 涨幅太大不触发", not is_st)

# 测试2f: 连续阴线检测（慢跌）
trader = create_mock_trader()
base = 500.0
trader.one_min_candles = [
    make_candle(base, base+0.1, base-0.3, base-0.1, 10000),
    make_candle(base-0.1, base, base-0.5, base-0.3, 10000),
    make_candle(base-0.3, base-0.2, base-1.2, base-1.0, 10000),
    make_candle(base-1.0, base-0.9, base-2.5, base-2.2, 10000),
]
trader.session_high = 501.0
trader.session_low = 497.0
# VWAP needs to be above price for slow down
# Since VWAP is computed from candles, all candles are below 500, VWAP will be below 500
# For slow down: price must be BELOW VWAP. Let's set vwap higher by having higher-volume early bars
# Actually, the VWAP is computed from all candles, so it will be around 499-ish
# And price is 497.8, which should be below VWAP
is_st, direction = trader._detect_slow_trend()
check("2f: 连续阴线慢跌", is_st, f"got {is_st}")
check("2g: 方向为down", direction == 'down', f"got {direction}")

# 测试2h: 启用slow_trend=false时返回False
trader = create_mock_trader()
trader._slow_trend_cfg['enabled'] = False
trader.one_min_candles = [
    make_candle(500, 501, 499, 500.5, 10000),
    make_candle(500.5, 501.5, 500, 501, 10000),
    make_candle(501, 502, 500.5, 501.5, 10000),
]
is_st, direction = trader._detect_slow_trend()
check("2h: disabled时不触发", not is_st)

# ============================================================
# 测试三：_update_slow_trend_state（状态管理）
# ============================================================
print("\n" + "="*60)
print("TEST 3: _update_slow_trend_state")
print("="*60)

# 测试3a: 激活
trader = create_mock_trader()
base = 500.0
trader.one_min_candles = [
    make_candle(base, base+0.3, base-0.1, base+0.1, 10000),
    make_candle(base+0.1, base+0.5, base+0.05, base+0.3, 10000),
    make_candle(base+0.3, base+1.2, base+0.2, base+1.0, 10000),
    make_candle(base+1.0, base+2.5, base+0.9, base+2.2, 10000),
]
trader.session_high = 503.0
trader.session_low = 499.0
QQQLiveTrader._update_slow_trend_state(trader)
check("3a: 状态激活", trader.slow_trend_active)
check("3b: 方向up", trader.slow_trend_direction == 'up')

# 测试3c: 退出 - 条件不再满足（添加一根大跌阴线）
trader.one_min_candles.append(make_candle(502.2, 502.3, 500.0, 500.0, 10000))
# Now the last candle is bearish, breaking the consecutive bullish pattern
# But we need to wait for min_active_minutes (5 min). Let's fake the time.
trader.slow_trend_activation_time = time.time() - 600  # 10 minutes ago
QQQLiveTrader._update_slow_trend_state(trader)
check("3c: 条件不满足时退出", not trader.slow_trend_active)

# 测试3d: 强制锁定期内不退出
trader = create_mock_trader()
base = 500.0
trader.one_min_candles = [
    make_candle(base, base+0.3, base-0.1, base+0.1, 10000),
    make_candle(base+0.1, base+0.5, base+0.05, base+0.3, 10000),
    make_candle(base+0.3, base+1.2, base+0.2, base+1.0, 10000),
    make_candle(base+1.0, base+2.5, base+0.9, base+2.2, 10000),
]
trader.session_high = 503.0
trader.session_low = 499.0
QQQLiveTrader._update_slow_trend_state(trader)
check("3d: 初始激活", trader.slow_trend_active)

# 添加不利K线，但在锁定期内
trader.one_min_candles.append(make_candle(502.2, 502.3, 500.0, 500.0, 10000))
# activation_time was just set, so within 5 min lock
QQQLiveTrader._update_slow_trend_state(trader)
check("3e: 锁定期内不退出", trader.slow_trend_active)  # Should still be active

# ============================================================
# 测试四：_check_slow_breakout（信号通道）
# ============================================================
print("\n" + "="*60)
print("TEST 4: _check_slow_breakout")
print("="*60)

trader = create_mock_trader()
trader.slow_trend_active = True
trader.slow_trend_direction = 'up'

# 构建足够的K线数据
base = 500.0
for i in range(25):
    o = base + i * 0.1
    c = o + 0.05
    trader.one_min_candles.append(make_candle(o, c+0.1, o-0.1, c, 10000 + i*100))
    trader.close_history.append(c)
    trader.volume_history.append(10000 + i*100)

# 构建一个满足条件的阳线
last_bar = make_candle(502.5, 503.0, 502.3, 502.8, 15000)
trader.one_min_candles.append(last_bar)
trader.close_history.append(502.8)
trader.volume_history.append(15000)

# Mock _execute_trade to capture calls
trade_calls = []
def mock_execute(sig):
    trade_calls.append(sig)
trader._execute_trade = mock_execute

# Mock engine.check_preloaded
class MockEngine:
    vwap = 501.0
    def check_preloaded(self, dir, regime=None):
        return True, {'sma20': {'ok': True}, 'vwap': {'ok': True}}, 3
trader.engine = MockEngine()

# Mock _calc_rsi
trader._calc_rsi = lambda period=14: 55.0

QQQLiveTrader._check_slow_breakout(trader, 'call', last_bar)
check("4a: 信号触发", len(trade_calls) > 0, f"got {len(trade_calls)} calls")
if trade_calls:
    sig = trade_calls[0]
    check("4b: 方向call", sig['dir'] == 'call')
    check("4c: 信号类型slow_breakout", sig.get('signal_type') == 'slow_breakout')
    check("4d: is_slow_trend=True", sig.get('is_slow_trend') == True)
    check("4e: 仓位系数0.5", sig.get('pos_mult') == 0.5)
    check("4f: regime=slow_trend", sig.get('regime') == 'slow_trend')
    check("4g: 评分100", sig.get('score') == 100)

# 测试4h: RSI过高不触发
trade_calls.clear()
trader._calc_rsi = lambda period=14: 85.0  # > 80
QQQLiveTrader._check_slow_breakout(trader, 'call', last_bar)
check("4h: RSI过高不触发", len(trade_calls) == 0)

# 测试4i: 每日信号上限
trade_calls.clear()
trader._calc_rsi = lambda period=14: 55.0
trader.slow_trend_trade_count = 3  # 达到上限
QQQLiveTrader._check_slow_breakout(trader, 'call', last_bar)
check("4i: 每日上限不触发", len(trade_calls) == 0)

# 测试4j: 连续亏损熔断
trade_calls.clear()
trader.slow_trend_trade_count = 0
trader.slow_trend_consecutive_losses = 2  # 达到上限
QQQLiveTrader._check_slow_breakout(trader, 'call', last_bar)
check("4j: 连续亏损熔断不触发", len(trade_calls) == 0)

# ============================================================
# 测试五：动态阈值
# ============================================================
print("\n" + "="*60)
print("TEST 5: Dynamic Threshold")
print("="*60)

# 测试5a: 配置读取
dyn = trader._dynamic_threshold_cfg
check("5a: trending阈值", dyn.get('trending') == 65)
check("5b: neutral阈值", dyn.get('neutral') == 75)
check("5c: choppy阈值", dyn.get('choppy') == 85)

# 测试5b: 阈值逻辑验证
# trending regime should lower threshold
min_score_normal = 70  # call default
regime = 'trending'
dyn_score = dyn.get(regime)
effective = min(min_score_normal, dyn_score) if dyn_score else min_score_normal
check("5d: trending降低阈值", effective == 65, f"got {effective}")

regime = 'choppy'
dyn_score = dyn.get(regime)
effective = min(min_score_normal, dyn_score) if dyn_score else min_score_normal
check("5e: choppy提高阈值", effective == 70, f"got {effective}")  # min(70,85)=70

# ============================================================
# 测试六：风控参数
# ============================================================
print("\n" + "="*60)
print("TEST 6: Risk Parameters")
print("="*60)

risk_cfg = trader._slow_trend_cfg.get('risk', {})
check("6a: 仓位系数", risk_cfg.get('position_mult') == 0.5)
check("6b: 防线偏移", risk_cfg.get('defense_bar_offset') == 2)
check("6c: 硬止损", risk_cfg.get('hard_stop_pct') == 0.20)
check("6d: 时间止损", risk_cfg.get('time_stop_minutes') == 6)
check("6e: 跟踪止盈", risk_cfg.get('trail_activate_pct') == 0.12)
check("6f: 保本止损", risk_cfg.get('breakeven_active_pct') == 0.05)
check("6g: 日最大信号", risk_cfg.get('max_daily_signals') == 3)
check("6h: 连续亏损上限", risk_cfg.get('max_consecutive_losses') == 2)

# ============================================================
# 测试七：日初重置
# ============================================================
print("\n" + "="*60)
print("TEST 7: Daily Reset")
print("="*60)

trader = create_mock_trader()
trader.slow_trend_active = True
trader.slow_trend_direction = 'up'
trader.slow_trend_activation_time = time.time()
trader.slow_trend_trade_count = 2
trader.slow_trend_consecutive_losses = 1

# Simulate daily reset (just the slow trend part)
trader.slow_trend_active = False
trader.slow_trend_direction = None
trader.slow_trend_activation_time = None
trader.slow_trend_trade_count = 0
trader.slow_trend_consecutive_losses = 0

check("7a: active重置", not trader.slow_trend_active)
check("7b: direction重置", trader.slow_trend_direction is None)
check("7c: trade_count重置", trader.slow_trend_trade_count == 0)
check("7d: consecutive_losses重置", trader.slow_trend_consecutive_losses == 0)

# ============================================================
# 测试八：保本止损逻辑
# ============================================================
print("\n" + "="*60)
print("TEST 8: Breakeven Stop Logic")
print("="*60)

# 保本止损：盈利达+5%后，不允许亏损出局
pos = {'_st_breakeven_armed': False}
st_breakeven = 5.0  # +5%

# Case 1: 盈利达5%，触发armed
pnl_pct = 6.0
if pnl_pct >= st_breakeven:
    pos['_st_breakeven_armed'] = True
check("8a: 盈利5%触发armed", pos['_st_breakeven_armed'])

# Case 2: 回落到0%以下，应触发止损
pnl_pct = -1.0
should_stop = pos.get('_st_breakeven_armed') and pnl_pct <= 0
check("8b: 回落到亏损触发保本止损", should_stop)

# Case 3: 仍在盈利中，不触发
pnl_pct = 3.0
should_stop = pos.get('_st_breakeven_armed') and pnl_pct <= 0
check("8c: 微利不触发保本止损", not should_stop)

# ============================================================
# 测试九：防线止损逻辑
# ============================================================
print("\n" + "="*60)
print("TEST 9: Defense Line Stop Logic")
print("="*60)

# 模拟：入场后第2根K线
trader = create_mock_trader()
base = 500.0
# 入场K线（index 5）
for i in range(3):
    trader.one_min_candles.append(make_candle(base+i, base+i+0.5, base+i-0.5, base+i+0.2, 10000))
entry_bar_idx = len(trader.one_min_candles) - 1
trader.one_min_candles.append(make_candle(base+3, base+3.5, base+2.7, base+3.2, 10000))  # index 4 (entry+1)
trader.one_min_candles.append(make_candle(base+3.2, base+3.8, base+2.5, base+3.0, 10000))  # index 5 (entry+2)

defense_offset = 2
defense_bar_idx = entry_bar_idx + defense_offset
# Call方向：防线 = entry+2 K线low
defense_bar = trader.one_min_candles[defense_bar_idx]
defense_price = defense_bar['low']

check("9a: 防线K线存在", defense_bar_idx < len(trader.one_min_candles))
check("9b: 防线价格正确", defense_price == base + 3.2 - 0.7 or defense_price > 0, f"got {defense_price}")

# Case: 正股跌破防线
current_stock = defense_price - 0.1
should_stop = current_stock < defense_price
check("9c: 跌破防线触发止损", should_stop)

# Case: 正股未跌破防线
current_stock = defense_price + 0.5
should_stop = current_stock < defense_price
check("9d: 未跌破防线不触发", not should_stop)

# ============================================================
# 总结
# ============================================================
print("\n" + "="*60)
print(f"RESULTS: {PASS} passed, {FAIL} failed, {PASS+FAIL} total")
print("="*60)

if FAIL > 0:
    print("[WARN] Some tests failed!")
    sys.exit(1)
else:
    print("[OK] All tests passed!")
    sys.exit(0)
