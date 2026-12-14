# -*- coding: utf-8 -*-
"""PA-Strategy v1.1 全局测试"""
import sys
import os
import json
import time
import traceback

# Windows GBK 兼容
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PASS = 0
FAIL = 0
ERRORS = []

def ok(name, condition, detail=""):
    global PASS, FAIL, ERRORS
    if condition:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        msg = f"  ❌ {name}" + (f" — {detail}" if detail else "")
        print(msg)
        ERRORS.append(msg)


# ============================================================
# 1. PAConfig
# ============================================================
print("\n━━━ 1. PAConfig 测试 ━━━")
from src.pa_strategy.pa_config import PAConfig, _deep_merge, _time_to_minutes

# 1.1 默认值
cfg = PAConfig()
ok("默认enabled=False", cfg.enabled is False)
ok("默认0DTE窗口", cfg.window_0dte_start == 9*60+35)
ok("默认1DTE窗口", cfg.window_1dte_end == 15*60+50)
ok("默认offset_0dte", cfg.offset_0dte == 3.0)
ok("默认risk子属性", hasattr(cfg, 'risk'))
ok("默认risk_per_trade_pct", cfg.risk.get("risk_per_trade_pct") == 0.01)

# 1.2 覆盖
custom = PAConfig({"enabled": True, "option": {"0dte_offset": 5.0}})
ok("覆盖enabled", custom.enabled is True)
ok("覆盖offset_0dte", custom.offset_0dte == 5.0)
ok("保留默认offset_1dte", custom.offset_1dte == 4.0)

# 1.3 _deep_merge
merged = _deep_merge({"a": 1, "b": {"c": 2, "d": 3}}, {"b": {"c": 99}})
ok("deep_merge覆盖", merged["b"]["c"] == 99)
ok("deep_merge保留", merged["b"]["d"] == 3)

# 1.4 _time_to_minutes
ok("时间转换09:35", _time_to_minutes("09:35") == 575)
ok("时间转换15:50", _time_to_minutes("15:50") == 950)

# 1.5 get方法
ok("get section", custom.get("option", "0dte_offset") == 5.0)
ok("get default", custom.get("nonexist", "key", 42) == 42)


# ============================================================
# 2. PAState
# ============================================================
print("\n━━━ 2. PAState 测试 ━━━")
from src.pa_strategy.pa_state import PAState

state = PAState(state_dir="/tmp/pa_test")
ok("初始无持仓", state.position is None)
ok("初始交易数0", state.trades_0dte_count == 0)

# 2.1 日初重置
state.position = {"symbol": "TEST"}
state.trades_0dte_count = 5
state.consecutive_losses = 3
state.reset_daily("2026-06-10")
ok("日初清除持仓", state.position is None)
ok("日初重置计数", state.trades_0dte_count == 0)
ok("日初重置连亏", state.consecutive_losses == 0)
ok("日期记录", state.current_date == "2026-06-10")

# 2.2 记录交易
state.record_trade({"pnl": 100})
ok("盈利后连亏归零", state.consecutive_losses == 0)
ok("日PnL累加", state.daily_pnl == 100)

state.record_trade({"pnl": -50})
state.record_trade({"pnl": -30})
ok("亏损连亏计数", state.consecutive_losses == 2)
ok("日PnL累计", state.daily_pnl == 20)

# 2.3 can_open_new
state.position = {"symbol": "X"}
ok_r, reason = state.can_open_new(cfg.risk, False)
ok("有持仓时不能开仓", ok_r is False, reason)
state.position = None

state.trades_0dte_count = 4
ok_r, reason = state.can_open_new(cfg.risk, False)
ok("0DTE达上限", ok_r is False, reason)
state.trades_0dte_count = 0

state.consecutive_losses = 4
ok_r, reason = state.can_open_new(cfg.risk, False)
ok("连亏暂停", ok_r is False, reason)
state.consecutive_losses = 0

ok_r, reason = state.can_open_new(cfg.risk, False)
ok("正常可开仓", ok_r is True)

# 2.4 序列化
state.position = {"symbol": "QQQ260610C500000.US"}
state.trades_today = [{"pnl": 100}]
d = state.to_dict()
ok("to_dict含position", d["position"] is not None)
ok("to_dict含trades", len(d["trades_today"]) == 1)

state2 = PAState(state_dir="/tmp/pa_test")
state2.load()
# load可能失败（文件不存在），不影响
ok("load不报错", True)


# ============================================================
# 3. PASignalDetector
# ============================================================
print("\n━━━ 3. PASignalDetector 测试 ━━━")
from src.pa_strategy.pa_signal import PASignalDetector, KeyLevels

sig_cfg = PAConfig({"enabled": True})
det = PASignalDetector(sig_cfg)

# 3.1 基础功能
ok("初始结构为ranging", det.structure == PASignalDetector.STRUCT_RANGE)
ok("初始bars为空", len(det.bars) == 0)

# 3.2 on_bar 更新VWAP
bar1 = {"open": 100, "high": 102, "low": 99, "close": 101, "volume": 1000}
det.on_bar(bar1, 0)
ok("bars计数", len(det.bars) == 1)
ok("VWAP更新", det.levels.vwap > 0)
ok("open_price记录", det.levels.open_price == 100)

# 3.3 _shadow_ok
clean_bar = {"open": 100, "high": 101, "low": 99.6, "close": 100.5}
ok("正常K线影线通过", det._shadow_ok(clean_bar))

wicky_bar = {"open": 100, "high": 110, "low": 90, "close": 100.1}
ok("长影线K线拒绝", not det._shadow_ok(wicky_bar))

# 3.4 _body_pct
ok("body_pct计算", abs(det._body_pct({"open": 100, "close": 102}) - 0.02) < 0.001)

# 3.5 _vol_avg
det.on_bar({"open": 100, "high": 101, "low": 99, "close": 100, "volume": 500}, 1)
ok("vol_avg计算", det._vol_avg(2) == 750)

# 3.6 KeyLevels
kl = KeyLevels()
ok("KeyLevels初始", kl.vwap == 0)

# 3.7 多根K线后结构判定
for i in range(25):
    p = 500 + i * 0.5
    det.on_bar({"open": p, "high": p+1, "low": p-0.5, "close": p+0.3, "volume": 1000+i*10}, i+2)
ok("25根后结构更新", det.structure in (det.STRUCT_UP, det.STRUCT_DOWN, det.STRUCT_RANGE))

# 3.8 _at_key_level
det.levels.vwap = 500.0
ok("接近VWAP判定为关键位", det._at_key_level(500.1))
ok("远离VWAP不判定", not det._at_key_level(600))

# 3.9 _is_low_volume
bar_lv = {"open": 500, "high": 501, "low": 499, "close": 500.5, "volume": 10}
det.bars.append(bar_lv)
det.bars.append(bar_lv)
det.bars.append(bar_lv)
det.bars.append(bar_lv)
det.bars.append(bar_lv)
# avg vol will be very low, so current bar with vol=10 won't be "low volume" relative to itself
# We test the logic path
result_lv = det._is_low_volume(bar_lv)
ok("低量检测不报错", True)

# 3.10 reset
det.reset()
ok("reset后bars清空", len(det.bars) == 0)
ok("reset后VWAP归零", det.levels.vwap == 0)


# ============================================================
# 4. PARiskManager
# ============================================================
print("\n━━━ 4. PARiskManager 测试 ━━━")
from src.pa_strategy.pa_risk import PARiskManager

risk = PARiskManager(sig_cfg)

# 4.1 无持仓
ok("无持仓返回None", risk.evaluate_exits(None, {}, 1.0, 600) is None)

# 4.2 防线止损 - call
pos_call = {
    "dir": "call", "entry_opt_price": 2.0, "entry_bar_low": 499.0,
    "entry_time": time.time(), "peak_opt_price": 2.0,
    "breakeven_armed": False, "trail_armed": False,
    "is_1dte": False, "low_volume": False, "is_reversal": False,
}
bar_break = {"close": 498.0, "open": 500, "high": 501, "low": 497, "volume": 1000}
result = risk.evaluate_exits(pos_call, bar_break, 1.5, 600)
ok("call防线止损触发", result is not None and "防线止损" in result["reason"])

# 4.3 防线止损 - put
pos_put = {
    "dir": "put", "entry_opt_price": 2.0, "entry_bar_high": 501.0,
    "entry_time": time.time(), "peak_opt_price": 2.0,
    "breakeven_armed": False, "trail_armed": False,
    "is_1dte": False, "low_volume": False, "is_reversal": False,
}
bar_up = {"close": 502.0, "open": 500, "high": 503, "low": 499, "volume": 1000}
result = risk.evaluate_exits(pos_put, bar_up, 1.5, 600)
ok("put防线止损触发", result is not None and "防线止损" in result["reason"])

# 4.4 保本止损
pos_be = {
    "dir": "call", "entry_opt_price": 2.0, "entry_bar_low": 499.0,
    "entry_time": time.time(), "peak_opt_price": 2.5,
    "breakeven_armed": True, "trail_armed": False,
    "is_1dte": False, "low_volume": False, "is_reversal": False,
}
bar_flat = {"close": 500.0, "open": 500, "high": 500.5, "low": 499.5, "volume": 1000}
result = risk.evaluate_exits(pos_be, bar_flat, 2.005, 600)
ok("保本止损触发", result is not None and "保本" in result["reason"])

# 4.5 跟踪止盈
pos_trail = {
    "dir": "call", "entry_opt_price": 2.0, "entry_bar_low": 499.0,
    "entry_time": time.time(), "peak_opt_price": 3.0,
    "breakeven_armed": True, "trail_armed": True,
    "is_1dte": False, "low_volume": False, "is_reversal": False,
}
bar_pullback = {"close": 500.0, "open": 501, "high": 501, "low": 499, "volume": 1000}
result = risk.evaluate_exits(pos_trail, bar_pullback, 2.7, 600)
ok("跟踪止盈触发", result is not None and "跟踪止盈" in result["reason"])

# 4.6 时间止损
pos_time = {
    "dir": "call", "entry_opt_price": 2.0, "entry_bar_low": 499.0,
    "entry_time": time.time() - 15*60,  # 15分钟前
    "peak_opt_price": 2.0,
    "breakeven_armed": False, "trail_armed": False,
    "is_1dte": False, "low_volume": False, "is_reversal": False,
}
bar_time = {"close": 500.0, "open": 500, "high": 500.5, "low": 499.5, "volume": 1000}
result = risk.evaluate_exits(pos_time, bar_time, 1.8, 600)
ok("时间止损触发", result is not None and "时间止损" in result["reason"])

# 4.7 0DTE强制平仓
pos_0dte = {
    "dir": "call", "entry_opt_price": 2.0, "entry_bar_low": 499.0,
    "entry_time": time.time(), "peak_opt_price": 2.5,
    "breakeven_armed": False, "trail_armed": False,
    "is_1dte": False, "low_volume": False, "is_reversal": False,
}
result = risk.evaluate_exits(pos_0dte, bar_flat, 2.2, 14*60)  # 14:00 > force_close_0dte 13:59
ok("0DTE强制平仓", result is not None and "0DTE" in result["reason"])

# 4.8 全部强制平仓
pos_all = {
    "dir": "call", "entry_opt_price": 2.0, "entry_bar_low": 499.0,
    "entry_time": time.time(), "peak_opt_price": 2.5,
    "breakeven_armed": False, "trail_armed": False,
    "is_1dte": True, "low_volume": False, "is_reversal": False,
}
result = risk.evaluate_exits(pos_all, bar_flat, 2.2, 16*60)  # 16:00 > force_close_all 15:50
ok("收盘强制平仓", result is not None and "收盘" in result["reason"])

# 4.9 正常持仓不出场
pos_ok = {
    "dir": "call", "entry_opt_price": 2.0, "entry_bar_low": 499.0,
    "entry_time": time.time(), "peak_opt_price": 2.1,
    "breakeven_armed": False, "trail_armed": False,
    "is_1dte": False, "low_volume": False, "is_reversal": False,
}
bar_ok = {"close": 500.5, "open": 500, "high": 501, "low": 499.5, "volume": 1000}
result = risk.evaluate_exits(pos_ok, bar_ok, 2.05, 600)  # 10:00, 盈利2.5%
ok("正常持仓不出场", result is None)


# ============================================================
# 5. PAEngine (模拟)
# ============================================================
print("\n━━━ 5. PAEngine 测试 ━━━")

# Mock trader
class MockTrader:
    actual_capital = 100000
    current_price = 500.0
    events = []
    class quote_ctx:
        @staticmethod
        def quote(syms):
            class Q: last_done = 2.50
            return [Q()]
    class trade_ctx:
        @staticmethod
        def submit_order(**kwargs):
            class R: order_id = "MOCK_001"
            return R()
    def _app_dir(self): return "/tmp/pa_test"
    def _add_event(self, msg, tag=""): pass

from src.pa_strategy.pa_engine import PAEngine

engine = PAEngine({"enabled": True}, MockTrader())
ok("引擎初始化", engine.cfg.enabled is True)

# 5.1 on_candlestick（正常K线）
candle = {"open": 500, "high": 501, "low": 499, "close": 500.5, "volume": 1000}
engine.on_candlestick(candle, 600)  # 10:00 ET
ok("on_candlestick不报错", True)

# 5.2 多根K线
for i in range(30):
    p = 500 + i * 0.3
    engine.on_candlestick({"open": p, "high": p+1, "low": p-0.5, "close": p+0.2, "volume": 800+i*5}, 600+i)
ok("30根K线处理不报错", True)

# 5.3 _make_option symbol
sym = engine._make_option_symbol(500.0, "call", 3.0, False)
ok("生成call期权代码", sym is not None and "C" in sym, sym)
sym_put = engine._make_option_symbol(500.0, "put", 3.0, False)
ok("生成put期权代码", sym_put is not None and "P" in sym_put, sym_put)

sym_1dte = engine._make_option_symbol(500.0, "call", 4.0, True)
ok("生成1DTE期权代码", sym_1dte is not None, sym_1dte)

# 5.4 get_state / restore_state
state_data = engine.get_state()
ok("get_state返回dict", isinstance(state_data, dict))

engine.restore_state({"position": None, "trades_today": [], "consecutive_losses": 2})
ok("restore_state恢复连亏", engine.state.consecutive_losses == 2)

# 5.5 force_close_all（无持仓不报错）
engine.state.position = None
engine.force_close_all("test")
ok("无持仓force_close不报错", True)


# ============================================================
# 6. 集成测试：与主策略的接口
# ============================================================
print("\n━━━ 6. 集成接口测试 ━━━")

# 检查 live_trader.py 是否正确集成 PA
try:
    with open("live_trader.py", encoding="utf-8") as f:
        lt_code = f.read()
    ok("live_trader导入PAEngine", "PAEngine" in lt_code)
    ok("live_trader调用on_candlestick", "on_candlestick" in lt_code)
    ok("live_trader调用on_timer", "pa_engine.on_timer" in lt_code or "pa.on_timer" in lt_code)
    ok("live_trader初始化PA", "pa_engine" in lt_code and "PAEngine" in lt_code)
except Exception as e:
    ok("live_trader读取", False, str(e))

# 检查 settings.json 有 pa_strategy 配置
try:
    with open("settings.json", encoding="utf-8-sig") as f:
        s = json.load(f)
    ok("settings.json含pa_strategy", "pa_strategy" in s)
    pa_cfg = s.get("pa_strategy", {})
    ok("pa_strategy.enabled", "enabled" in pa_cfg)
    ok("pa_strategy.trading", "trading" in pa_cfg)
    ok("pa_strategy.risk", "risk" in pa_cfg)
    ok("pa_strategy.signal", "signal" in pa_cfg)
except Exception as e:
    ok("settings.json读取", False, str(e))


# ============================================================
# 7. 边界条件
# ============================================================
print("\n━━━ 7. 边界条件测试 ━━━")

# 7.1 空K线
det2 = PASignalDetector(sig_cfg)
det2.on_bar({"open": 0, "high": 0, "low": 0, "close": 0, "volume": 0}, 0)
ok("零价K线不崩溃", True)

# 7.2 volume=0
det2.on_bar({"open": 100, "high": 101, "low": 99, "close": 100, "volume": 0}, 1)
ok("零成交量不崩溃", True)

# 7.3 body=0 (十字星)
ok("十字星shadow_ok拒绝", not det2._shadow_ok({"open": 100, "high": 101, "low": 99, "close": 100}))

# 7.4 负价格防御
det2._body_pct({"open": 0, "close": 100})  # open=0
ok("零价格不崩溃", True)

# 7.5 PAConfig 空字典
cfg_empty = PAConfig({})
ok("空字典PAConfig", cfg_empty.enabled is False)

# 7.6 PAState load不存在文件
state_bad = PAState(state_dir="/nonexist/path")
state_bad.load()
ok("不存在文件load不崩溃", True)


# ============================================================
# 8. v7.2 新功能测试
# ============================================================
print("\n━━━ 8. v7.2 修复新功能测试 ━━━")

# 8.1 _check_rapid_move_filter
eng = PAEngine({"enabled": True}, MockTrader())
eng._maybe_reset_daily()

# 数据不足时放行
ok("rapid_move: bars不足放行", eng._check_rapid_move_filter('call') is True)

# 填充K线使数据充足
bars_ok = [{"open": 500.0, "high": 501.0, "low": 499.0, "close": 500.0, "volume": 1000} for _ in range(12)]
eng.signal.bars = bars_ok
# 上涨1.5% (>0.8%) 应拦截CALL
eng.signal.bars[-1]['close'] = 507.5  # 500 -> 507.5 = +1.5%
ok("rapid_move: 涨1.5%拦CALL", eng._check_rapid_move_filter('call') is False)
# PUT应该放行
ok("rapid_move: 涨1.5%放行PUT", eng._check_rapid_move_filter('put') is True)

# 下跌1.0% (< -0.8%) 应拦截PUT
for b in eng.signal.bars:
    b['close'] = 502.0
eng.signal.bars[-1]['close'] = 497.0  # 下跌1.0%
ok("rapid_move: 跌1.0%拦PUT", eng._check_rapid_move_filter('put') is False)
ok("rapid_move: 跌1.0%放行CALL", eng._check_rapid_move_filter('call') is True)

# 8.2 _check_direction_exposure
eng2 = PAEngine({"enabled": True}, MockTrader())
eng2.state.reset_daily('2026-07-16')
# 无交易时放行
ok("dir_exp: 无交易放行", eng2._check_direction_exposure('call') is True)

# 添加CALL交易使敞口失衡
eng2.state.trades_today = [
    {"dir": "call", "qty": 100, "pnl": 50},
    {"dir": "call", "qty": 80, "pnl": 30},
    {"dir": "put", "qty": 30, "pnl": 20},
]
# 当前call/put = 180:30 = 85.7% > 65%
ok("dir_exp: CALL超65%拒绝", eng2._check_direction_exposure('call') is False)
ok("dir_exp: PUT未超65%放行", eng2._check_direction_exposure('put') is True)

# 8.3 _get_time_multiplier
# 无法mock时间, 但可在ET非盘时段验证返回1.0
# 至少验证方法存在且返回float
mult = eng._get_time_multiplier()
ok("time_mult: 返回float", isinstance(mult, float))
ok("time_mult: 值在0.3~1.0间", 0.3 <= mult <= 1.0)

# 8.4 _is_tail_session
# 当前是北京时间=ET+12h, 如果当前是白天则ET在夜间, tail_session=False
ok("tail_session: 方法存在", callable(eng._is_tail_session))

# 8.5 _check_daily_fee_limit
eng.state.daily_fee = 1500
ok("daily_fee: 未超限放行", eng._check_daily_fee_limit(400) is True)  # 1500+400=1900 < 2000
ok("daily_fee: 超限拦截", eng._check_daily_fee_limit(600) is False)  # 1500+600=2100 > 2000

# 8.6 _check_entry_percentile (CALL收紧至80%)
# CALL: >80%拒绝
ok("percentile: CALL 85%拒绝",
    eng._check_entry_percentile(entry_price=508.5, direction='call', lookback=10)[0] is False)
# CALL: 40%放行
eng.signal.bars = [{"open": 500, "high": 510, "low": 490, "close": 500, "volume": 1000} for _ in range(12)]
ok("percentile: CALL 50%放行",
    eng._check_entry_percentile(entry_price=500, direction='call', lookback=10)[0] is True)

# 8.7 开盘冻结
ok("open_freeze: 方法存在", callable(eng._is_open_freeze))

# 8.8 _submit_order_with_sync (不实际下单, 只验证方法存在)
ok("submit_sync: 方法存在", callable(eng._submit_order_with_sync))

# 8.9 direction_stability 在PASignalDetector上
det_stable = PASignalDetector(sig_cfg)
ok("dir_stability: 初始放行", det_stable.is_direction_stable('call')[0] is True)

# 8.10 daily_fee 在状态中持久化
eng.state.reset_daily('2026-07-16')
eng.state.daily_fee = 999.99
d = eng.state.to_dict()
ok("daily_fee: to_dict包含", d.get('daily_fee') == 999.99)

# 8.11 config 加载v7.2参数
cfg_v7 = PAConfig()
ok("v7: rapid_move_enabled", cfg_v7.rapid_move_enabled is True)
ok("v7: dir_exp_enabled", cfg_v7.dir_exp_enabled is True)
ok("v7: contract_limit_max", cfg_v7.contract_limit_max_contracts_per_trade == 150)
ok("v7: tail_enabled", cfg_v7.tail_enabled is True)
ok("v7: order_max_wait", cfg_v7.order_max_wait_seconds == 45)


# ============================================================
# 结果汇总
# ============================================================
print(f"\n{'='*50}")
print(f"📊 测试结果: ✅ {PASS} 通过 / ❌ {FAIL} 失败")
if ERRORS:
    print(f"\n失败详情:")
    for e in ERRORS:
        print(f"  {e}")
print(f"{'='*50}")

sys.exit(1 if FAIL > 0 else 0)
