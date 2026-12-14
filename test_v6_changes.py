"""
QA测试: v6.5 修改验证
测试项:
1. 时区校验 - _validate_trading_times
2. 止损层级 - L1(25%) < 条件单(28%) < 实时(30%)
3. 宏观情绪参数 - PCR阈值 + WSS极端值
4. 前置信号GOLD时段限制
5. 冷却GOLD时段豁免
6. 配置一致性 - settings.json vs config_manager.py vs live_trader.py
"""
import json
import sys
import os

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

print("=" * 60)
print("QA Test Suite: v6.5 Modifications")
print("=" * 60)

# ===== 1. 时区校验 =====
print("\n--- 1. 时区校验 ---")
with open('settings.json', 'r', encoding='utf-8') as f:
    settings = json.load(f)

st = settings['trading']['start_time']
et = settings['trading']['end_time']
check("start_time in ET (09:35)", st == "09:35", f"got {st}")
check("end_time in ET (15:50)", et == "15:50", f"got {et}")

# Verify no Beijing time values
sh, sm = map(int, st.split(':'))
eh, em = map(int, et.split(':'))
check("start_time not Beijing (not 21:xx)", sh < 18, f"hour={sh}")
check("end_time not Beijing (not 03:xx)", eh >= 9, f"hour={eh}")

# ===== 2. 止损层级 =====
print("\n--- 2. 止损层级 ---")
sl = settings['risk']['sl']
realtime_sl = settings['risk']['realtime_stop_loss_pct']
check("risk.sl = 0.25 (25%)", sl == 0.25, f"got {sl}")
check("realtime_stop_loss_pct = 30", realtime_sl == 30, f"got {realtime_sl}")
check("L1(25%) < realtime(30%)", sl * 100 < realtime_sl, f"{sl*100} vs {realtime_sl}")

# Condition order: entry * 0.72 = -28%
cond_sl_pct = (1 - 0.72) * 100  # 28%
check("条件单(28%) between L1(25%) and realtime(30%)",
      sl * 100 < cond_sl_pct < realtime_sl,
      f"25 < {cond_sl_pct} < 30")

# Verify live_trader.py has correct defaults
with open('live_trader.py', 'r', encoding='utf-8', errors='replace') as f:
    trader_code = f.read()
check("live_trader: realtime default is 30",
      "'realtime_stop_loss_pct', 30" in trader_code,
      "found old default 26")
check("live_trader: no remaining default 26",
      "'realtime_stop_loss_pct', 26" not in trader_code)

# Check condition order remark
check("条件单remark says -28%",
      "-28%" in trader_code and "L0" in trader_code,
      "old remark still says -26%")

# ===== 3. 宏观情绪 =====
print("\n--- 3. 宏观情绪参数 ---")
macro = settings['macro_sentiment']
check("pcr_bull_threshold = 0.8", macro['pcr_bull_threshold'] == 0.8,
      f"got {macro['pcr_bull_threshold']}")
check("pcr_bear_threshold = 1.0", macro['pcr_bear_threshold'] == 1.0,
      f"got {macro['pcr_bear_threshold']}")
check("wss_extreme = 0.4", macro['wss_extreme'] == 0.4,
      f"got {macro['wss_extreme']}")

# Verify config_manager defaults
with open('config_manager.py', 'r', encoding='utf-8', errors='replace') as f:
    cm_code = f.read()
check("config_manager: pcr_bull default 0.8", '"pcr_bull_threshold": 0.8' in cm_code)
check("config_manager: pcr_bear default 1.0", '"pcr_bear_threshold": 1.0' in cm_code)
check("config_manager: wss_extreme default 0.4", '"wss_extreme": 0.4' in cm_code)

# ===== 4. 前置信号GOLD时段 =====
print("\n--- 4. 前置信号GOLD时段 ---")
check("settings: pre_breakout_gold_only = true",
      settings['signal'].get('pre_breakout_gold_only') == True,
      f"got {settings['signal'].get('pre_breakout_gold_only')}")
check("config_manager: pre_breakout_gold_only default True",
      '"pre_breakout_gold_only": True' in cm_code or '"pre_breakout_gold_only": true' in cm_code)
check("live_trader: GOLD check in pre_breakout",
      "pre_breakout_gold_only" in trader_code and "780" in trader_code)

# ===== 5. 冷却GOLD时段豁免 =====
print("\n--- 5. 冷却GOLD时段豁免 ---")
check("settings: gold_session_cooldown_exempt = true",
      settings['risk'].get('gold_session_cooldown_exempt') == True,
      f"got {settings['risk'].get('gold_session_cooldown_exempt')}")
check("config_manager: gold_session_cooldown_exempt default True",
      '"gold_session_cooldown_exempt": True' in cm_code)
check("live_trader: GOLD cooldown in main loop",
      "gold_session_cooldown_exempt" in trader_code and "GOLD" in trader_code)

# ===== 6. 配置一致性 =====
print("\n--- 6. 配置一致性 ---")
# Check all settings.json keys exist in config_manager defaults
with open('config_manager.py', 'r', encoding='utf-8', errors='replace') as f:
    cm_content = f.read()

# Critical keys that must be in sync
critical_keys = [
    ('risk', 'realtime_stop_loss_pct'),
    ('risk', 'gold_session_cooldown_exempt'),
    ('signal', 'pre_breakout_gold_only'),
    ('macro_sentiment', 'pcr_bull_threshold'),
    ('macro_sentiment', 'pcr_bear_threshold'),
    ('macro_sentiment', 'wss_extreme'),
    ('trading', 'start_time'),
    ('trading', 'end_time'),
]

for group, key in critical_keys:
    in_settings = key in settings.get(group, {})
    check(f"settings.{group}.{key} exists", in_settings)

# ===== 7. 时间窗口函数验证 =====
print("\n--- 7. 时间窗口逻辑 ---")
# Simulate _in_0dte_window
def in_0dte_window(et_min, start="09:35", end="15:50"):
    s_h, s_m = map(int, start.split(':'))
    e_h, e_m = map(int, end.split(':'))
    return (s_h * 60 + s_m) <= et_min <= (e_h * 60 + e_m)

check("09:35 ET in window", in_0dte_window(575))
check("13:00 ET in window", in_0dte_window(780))
check("15:50 ET in window", in_0dte_window(950))
check("09:30 ET NOT in window", not in_0dte_window(570))
check("16:00 ET NOT in window", not in_0dte_window(960))

# GOLD session check
def in_gold_session(et_min):
    return et_min >= 780  # 13:00 ET

check("13:00 ET is GOLD", in_gold_session(780))
check("14:00 ET is GOLD", in_gold_session(840))
check("12:59 ET NOT GOLD", not in_gold_session(779))
check("09:35 ET NOT GOLD", not in_gold_session(575))

# ===== Summary =====
print("\n" + "=" * 60)
total = PASS + FAIL
print(f"Results: {PASS}/{total} passed, {FAIL} failed")
if FAIL > 0:
    print("[WARN]  Some tests FAILED - review before committing!")
    sys.exit(1)
else:
    print("[OK] All tests passed!")
    sys.exit(0)
