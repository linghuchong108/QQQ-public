#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
QQQ 0DTE 双路径突破策略 - 实盘交易系统 v6.2
Classic(LB5/0.8x量/回踩确认) + Accelerated(LB3/1.2x量/近3根回踩) 自动切换
预加载滤镜(SMA20+SMA50+位置+趋势 4取3) + 核心过滤(量能+动量+实体)
按方向冷却 | 衰竭反转独立信号 | engine.status() 实时状态

功能：
1. 实时订阅QQQ 1分钟K线 → 聚合5分钟
2. v6.2 双路径突破信号检测（Classic/Accelerated 自动切换）
3. 自动下单（长桥API）
4. 风控：止损/止盈/跟踪止损/日亏损熔断/最大交易次数
5. 飞书推送交易信号
"""
import os, sys, time, json, signal, math, threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import numpy as np

# Windows 中文编码修复
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

# 时区常量（自动处理夏令时/冬令时）
from zoneinfo import ZoneInfo
TZ_ET = ZoneInfo("America/New_York")    # 美东（自动EDT/EST切换）
TZ_HKT = timezone(timedelta(hours=8))   # 北京/香港时间

# 为兼容 qqq_0dte_signal_generator.py 添加 TZ_ET 常量
# 使用固定偏移（夏令时EDT = UTC-4）
TZ_ET_FIXED = timezone(timedelta(hours=-4))  # 美东时间（EDT，夏令时）

# ===== 每日交易总结推送模块 =====
try:
    import daily_summary
except ImportError:
    print("  [WARN][X] daily_summary.py 模块加载失败，使用内置总结功能")
    daily_summary = None

# V5.2 宏观情绪模块
try:
    from src.premarket_snapshot import (
        load_weight_symbols, load_market_open_snapshot,
        calculate_wss, get_macro_score
    )
except ImportError:
    load_weight_symbols = None
    load_market_open_snapshot = None
    calculate_wss = None
    get_macro_score = None

# ===== Phase 1: 新增模块（旁路增强，不影响现有逻辑）=====
try:
    from src.data import DataFetcher
    _HAS_DATA_FETCHER = True
except ImportError:
    DataFetcher = None
    _HAS_DATA_FETCHER = False

try:
    from src.monitor import LiveMonitor
    _HAS_LIVE_MONITOR = True
except ImportError:
    LiveMonitor = None
    _HAS_LIVE_MONITOR = False

try:
    from src.performance import PerformanceAnalyzer, ReportGenerator
    _HAS_PERF_ANALYZER = True
except ImportError:
    PerformanceAnalyzer = None
    ReportGenerator = None
    _HAS_PERF_ANALYZER = False

try:
    from src.devops import HealthChecker, LogManager
    _HAS_DEVOPS = True
except ImportError:
    HealthChecker = None
    LogManager = None
    _HAS_DEVOPS = False

# Phase 2: 交易执行层
try:
    from src.execution import TradeExecutor, LongBridgeBroker, Order
    _HAS_EXECUTOR = True
except ImportError:
    TradeExecutor = None
    LongBridgeBroker = None
    Order = None
    _HAS_EXECUTOR = False

# Alpha v2: 蓄力-爆发双引擎 (v7.0)
try:
    from src.alpha import CompressionEngine, TriggerDetector, StructureBreakoutEngine
    _HAS_ALPHA_V2 = True
except ImportError:
    CompressionEngine = None
    TriggerDetector = None
    StructureBreakoutEngine = None
    _HAS_ALPHA_V2 = False

# v8.0: 异步SDK调用层（主循环永不阻塞）
from src.execution.sdk_worker import SDKWorker
from src.execution.task_future import TaskFuture, TaskStatus
from src.execution.cache_manager import CacheManager

# stdout兜底（打包后console=False时为None，由入口main_app.py统一处理）
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8', errors='replace')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8', errors='replace')


# ===== 双写日志：控制台 + logs/live_trader_YYYYMMDD.log =====
class _TeeStream:
    """把 print 输出同时写到控制台和每日日志文件（线程安全，按天轮转）"""

    def __init__(self, stream, name='live_trader'):
        self._stream = stream
        self._lock = threading.Lock()
        self._log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
        try:
            os.makedirs(self._log_dir, exist_ok=True)
        except OSError:
            pass
        self._name = name
        self._fh = None
        self._day = None
        self._rotate()

    def _rotate(self):
        day = datetime.now().strftime('%Y%m%d')
        if day != self._day:
            if self._fh:
                try:
                    self._fh.flush()
                    self._fh.close()
                except Exception:
                    pass
            self._day = day
            path = os.path.join(self._log_dir, f'{self._name}_{day}.log')
            try:
                self._fh = open(path, 'a', encoding='utf-8', errors='replace')
            except OSError:
                self._fh = None

    def write(self, data):
        if data:
            with self._lock:
                try:
                    self._rotate()
                    if self._fh:
                        self._fh.write(data)
                        self._fh.flush()
                except Exception:
                    pass
        try:
            return self._stream.write(data)
        except Exception:
            return len(data) if data else 0

    def flush(self):
        with self._lock:
            try:
                if self._fh:
                    self._fh.flush()
            except Exception:
                pass
        try:
            return self._stream.flush()
        except Exception:
            return None

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def isatty(self):
        try:
            return self._stream.isatty()
        except Exception:
            return False

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _install_tee_logging():
    """启用 stdout/stderr 双写（控制台 + logs/live_trader_YYYYMMDD.log）"""
    global sys
    try:
        sys.stdout = _TeeStream(sys.stdout, 'live_trader')
        sys.stderr = _TeeStream(sys.stderr, 'live_trader')
        print('[LOG] stdout/stderr 双写日志已启用 -> logs/live_trader_YYYYMMDD.log')
        return True
    except Exception as e:
        print(f'[WARN][X] 双写日志初始化失败: {e}')
        return False


_install_tee_logging()

ENV_FILE_PATH = "D:/.env"
def _json_default(obj):
    """JSON序列化兜底：处理numpy bool/int/float"""
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return float(obj)
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


# ===== SDK调用超时保护 =====
def _sdk_call_with_timeout(func, *args, timeout=10, default=None, call_name=""):
    """在子线程中执行SDK调用，超时则返回default并打印警告

    解决LongBridge SDK同步阻塞导致系统卡死的问题。
    所有quote_ctx/trade_ctx的调用都应通过此包装器。
    """
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(func, *args)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            try:
                print(f"  [TIME] SDK调用超时({timeout}s): {call_name}")
            except UnicodeEncodeError:
                print(f"  [TIMEOUT] SDK call timed out({timeout}s): {call_name}")
            return default
        except Exception as e:
            try:
                print(f"  [FAIL] SDK调用异常: {call_name} - {e}")
            except UnicodeEncodeError:
                print(f"  [ERROR] SDK call failed: {call_name} - {e}")
            return default


class SDKHealthMonitor:
    """LongBridge SDK连接健康监控

    定期发送轻量级ping检测连接是否正常，
    异常时触发重连或告警。
    """
    def __init__(self, quote_ctx, trade_ctx, check_interval=30):
        self.quote_ctx = quote_ctx
        self.trade_ctx = trade_ctx
        self.check_interval = check_interval
        self.last_ok_time = time.time()
        self.consecutive_failures = 0
        self._running = False
        self._thread = None

    def start(self):
        self._running = True
        import threading
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True, name="SDK-Health")
        self._thread.start()
        print(f"  [X] SDK健康监控已启动 (每{self.check_interval}秒)")

    def stop(self):
        self._running = False

    def _monitor_loop(self):
        while self._running:
            try:
                # 轻量级ping：查询QQQ报价
                result = _sdk_call_with_timeout(
                    self.quote_ctx.quote, ['QQQ.US'],
                    timeout=8, call_name="health_ping"
                )
                if result and len(result) > 0 and hasattr(result[0], 'last_done'):
                    self.last_ok_time = time.time()
                    self.consecutive_failures = 0
                else:
                    self.consecutive_failures += 1
                    print(f"  [WARN][X] SDK健康检查失败 ({self.consecutive_failures}次)")
            except Exception as e:
                self.consecutive_failures += 1
                print(f"  [WARN][X] SDK健康检查异常: {e}")

            # 连续3次失败告警
            if self.consecutive_failures >= 3:
                print(f"  [ALARM] SDK连接可能已断开! 连续{self.consecutive_failures}次检查失败")
                # 尝试重连
                try:
                    print(f"  [LOOP] 尝试重新连接...")
                    self.quote_ctx.disconnect()
                    time.sleep(1)
                    self.quote_ctx.connect()
                    self.consecutive_failures = 0
                    print(f"  [OK] 重连成功")
                except Exception as re:
                    print(f"  [FAIL] 重连失败: {re}")

            time.sleep(self.check_interval)

# ===== 长桥SDK =====
from longbridge.openapi import (
    Config, QuoteContext, TradeContext,
    SubType, Period, AdjustType, TradeSessions,
    OrderSide, OrderType, TimeInForceType, OutsideRTH
)

# ===== Tick订阅回调 =====
_tick_callback_set = False  # 防止重复设置回调

# ===== 配置（v6.3 动态过滤 - 市场状态自适应）=====
# 优先从 settings.json 读取，没有则用硬编码默认值
_DEFAULT_CONFIG = {
    'symbol': 'QQQ.US',
    'sl': 0.25, 'tp': 0.30,
    'lookback': 3, 'lookback_accel': 2,
    'pullback_confirm': False,
    'rsi_period': 14, 'rsi_overbought': 75, 'rsi_oversold': 25,
    'loss_cooldown': 3,
    'tp_partial_pct': 1.00, 'tp_trail_drop': 0.30, 'tp_take_profit_pct': 0.55,
    'stock_trail_pct': 0.003,
    'timeout_stage1_bars': 6, 'timeout_stage1_min': 0.30,
    'timeout_stage2_bars': 12, 'timeout_stage2_min': 0.60,
    'timeout_stage3_bars': 15, 'pre_breakout_timeout_min': 8,
    'option_offset': 3.0, 'order_pct': 8, 'contract_multiplier': 100,
    'pos_pct': 8, 'max_trades': 999, 'daily_limit': 25,
    'start_time': '09:25', 'end_time': '15:50',
    'trail_activate': 0.10, 'trail_drop': 0.05,
    'realtime_stop_loss_pct': 26,    'rapid_tp_pct': 25,  # 实时止损阈值（百分比）
    # L1/L2/L3 方向一致性控制
    'flip_cooldown_seconds': 120,    # L2: 翻转冷却（秒），亏后翻方向需等待
    'flip_strong_confirm': 4,        # L1: 连亏后反向需更强确认（preloaded通过数）
    'dir_loss_pos_decay': 0.5,       # L3: 同方向连亏仓位衰减因子
    'dir_loss_min_mult': 0.2,        # L3: 同方向连亏最低仓位倍数
    'dir_consistency_lookback': 5,   # 方向胜率检查回溯笔数
    'max_gap': 0.0020, 'vol_mult': 0.5, 'min_body': 0.0003,
    'reversal_drop': 0.002, 'reversal_bounce': 0.001,
    'check_interval': 5, 'capital': 100000,
    'min_signal_score': 60,  # 最低信号评分（0-100），低于此分数的信号不执行
    'max_dir_daily_losses': 3,  # 单方向每日最大亏损次数，超过后暂停该方向
    'trend_filter_enabled': True,  # 是否启用趋势方向过滤
    # ===== V5.3 新增开关 =====
    'use_price_action_stop': True,     # P0: 价格行为止损
    'price_action_timeout_min': 5,     # P0: 兜底止损时间(分钟)
    'price_action_floor_pct': -15,     # P0: 兜底止损浮亏阈值(%)
    'price_action_tick_stop_pct': -10, # P0: Tick实时止损阈值(%), 替代原价格行为止损
    'sentiment_filter_enabled': False, # P1-A: 期权情绪过滤器
    'rsi_normal_limit_long': 65,       # P1-B: 正常RSI做多上限
    'rsi_normal_limit_short': 40,      # P1-B: 正常RSI做空下限
    'rsi_strong_limit_long': 75,       # P1-B: 强趋势RSI做多上限
    'rsi_strong_limit_short': 30,      # P1-B: 强趋势RSI做空下限
    'realtime_trigger_enabled': False, # P2: 实时价触发
    'realtime_cooldown_seconds': 30,   # P2: 实时触发冷却(秒)
}

def _load_config():
    """从 settings.json 加载配置，失败回退默认值"""
    try:
        from config_manager import get_flat_config
        cfg = get_flat_config()
        # 补充 pos_pct = order_pct（兼容）
        cfg['pos_pct'] = cfg.get('order_pct', 8)
        return cfg
    except Exception as e:
        print(f"[Config] settings.json 加载失败: {e}, 使用默认配置")
        return dict(_DEFAULT_CONFIG)

CONFIG = _load_config()

# 配置热重载机制
_settings_mtime = [0.0]  # 用列表包裹以便在函数内修改

def _app_dir():
    """获取应用根目录（打包后exe目录 / 开发时脚本目录）"""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def _maybe_reload_config():
    """检查 settings.json 是否更新，如果是则热重载"""
    settings_file = os.path.join(_app_dir(), "settings.json")
    if not os.path.exists(settings_file):
        return False
    try:
        mtime = os.path.getmtime(settings_file)
        if mtime <= _settings_mtime[0]:
            return False
        _settings_mtime[0] = mtime
        new_cfg = _load_config()
        CONFIG.clear()
        CONFIG.update(new_cfg)
        print(f"[X] 配置已热重载 ({datetime.now().strftime('%H:%M:%S')})")
        return True
    except Exception as e:
        print(f"[Config] 热重载失败: {e}")
        return False

def get_option_symbol(stock_price, direction, offset=2.0):
    """
    生成期权合约代码（确保OTM虚值期权）
    stock_price: 正股价格
    direction: 'call' 或 'put'
    offset: 行权价偏移（±$2）
    
    返回: 期权合约代码，如 'QQQ260422C656000.US'
    
    行权价计算逻辑（OTM保证）:
    - Call: strike = floor(stock + offset) → 行权价 ≤ stock+offset，始终 > stock（虚值）
    - Put:  strike = ceil(stock - offset)  → 行权价 ≥ stock-offset，始终 < stock（虚值）
    """
    # 用美东时间计算到期日（0DTE=当天美东日期）
    now_et = datetime.now(TZ_ET)
    
    # 行权价取整到$1（期权只有整数行权价）
    # OTM保证：Call取floor确保strike≤stock+offset且strike>stock
    #          Put取ceil确保strike≥stock-offset且strike<stock
    if direction == 'call':
        strike = math.ceil(stock_price + offset)   # 向上取整，确保距离≥offset
        option_type = 'C'
    else:  # put
        strike = math.floor(stock_price - offset)  # 向下取整，确保距离≥offset
        option_type = 'P'
    
    # 安全边界：确保行权价至少偏离$1（避免ATM）
    if direction == 'call' and strike <= stock_price:
        strike = int(stock_price) + 1
    elif direction == 'put' and strike >= stock_price:
        strike = int(stock_price) - 1
    
    # 到期日格式：YYMMDD（0DTE = 美东当天）
    expiry = now_et.strftime('%y%m%d')
    
    # 长桥格式：QQQ260422C656000.US（行权价×1000，6位，带.US后缀）
    symbol = f"QQQ{expiry}{option_type}{strike * 1000:06d}.US"
    return symbol


def get_option_symbol_1dte(stock_price, direction, offset=3.0):
    """
    生成1DTE期权合约代码（次日到期的OTM虚值期权）
    stock_price: 正股价格
    direction: 'call' 或 'put'
    offset: 行权价偏移（默认$3，比0DTE更宽）
    
    返回: 次日到期的期权合约代码
    """
    now_et = datetime.now(TZ_ET)
    
    # 次日到期（跳过周末）
    next_day = now_et + timedelta(days=1)
    while next_day.weekday() >= 5:  # 5=周六, 6=周日
        next_day += timedelta(days=1)
    
    if direction == 'call':
        strike = math.ceil(stock_price + offset)   # 向上取整，确保距离≥offset
        option_type = 'C'
    else:
        strike = math.floor(stock_price - offset)  # 向下取整，确保距离≥offset
        option_type = 'P'
    
    # 安全边界
    if direction == 'call' and strike <= stock_price:
        strike = int(stock_price) + 1
    elif direction == 'put' and strike >= stock_price:
        strike = int(stock_price) - 1
    
    expiry = next_day.strftime('%y%m%d')
    symbol = f"QQQ{expiry}{option_type}{strike * 1000:06d}.US"
    return symbol


def get_option_dte(opt_symbol):
    """从期权代码解析DTE（到期天数）
    
    格式: QQQ260422C656000.US
    解析: QQQ + YYMMDD + C/P + strike + .US
    
    返回: (dte_days, expiry_date) 或 (-1, None) 如果解析失败
    """
    try:
        sym = opt_symbol.replace('.US', '')
        # QQQ260422C656000 → 日期部分在index 3-8
        date_str = sym[3:9]  # YYMMDD
        year = 2000 + int(date_str[:2])
        month = int(date_str[2:4])
        day = int(date_str[4:6])
        expiry_date = datetime(year, month, day).date()
        today = datetime.now(TZ_ET).date()
        dte = (expiry_date - today).days
        return dte, expiry_date
    except:
        return -1, None


# ===== v6.2 FilterEngine：预计算滤镜状态 =====
class FilterEngine:
    """
    每根K线预计算5个滤镜状态，触发时只查 价格突破+成交量+K线形态。
    Classic/Accelerated 路径自动切换。
    """
    def __init__(self, cfg):
        self.cfg = cfg
        self.closes = []       # 收盘价历史
        self.volumes = []      # 成交量历史
        self.bars = []         # K线数据
        self.session_high = 0
        self.session_low = 999999
        # VWAP（日内成交量加权平均价）
        self.vwap_cum_tp_vol = 0.0   # 累计(典型价×成交量)
        self.vwap_cum_vol = 0        # 累计成交量
        self.vwap = 0.0              # 当前VWAP
        # MACD（12/26/9 EMA）
        self.ema12 = None            # 12周期EMA
        self.ema26 = None            # 26周期EMA
        self.macd_line = 0.0         # DIF = EMA12 - EMA26
        self.signal_line = 0.0       # DEA = 9周期EMA(DIF)
        self.macd_hist = 0.0         # MACD柱 = 2*(DIF-DEA)
        self._macd_bars = 0          # 已处理K线数（用于EMA初始化）
        self._macd_line_history = [] # MACD Line历史（用于Signal Line EMA）
        self.state = {
            'sma20': {'ok': None, 'val': '--', 'detail': '--'},
            'sma50': {'ok': None, 'val': '--', 'detail': '--'},
            'price_pos': {'ok': None, 'val': '--', 'detail': '--'},
            'trend': {'ok': None, 'val': '--', 'detail': '--'},
            'vwap': {'ok': None, 'val': '--', 'detail': '--'},
            'macd': {'ok': None, 'val': '--', 'detail': '--'},
            'gap': {'ok': None, 'val': '--', 'detail': '--'},
            'dir': '', 'price': '--', 'all_ok': False,
        }

    def update(self, bar):
        """每根K线完成后调用，预计算滤镜状态"""
        self.bars.append(bar)
        self.closes.append(bar['close'])
        self.volumes.append(bar['volume'])
        self.session_high = max(self.session_high, bar['high'])
        self.session_low = min(self.session_low, bar['low'])
        # 限制历史长度（VWAP日内累计不受影响）
        if len(self.closes) > 500:
            self.closes = self.closes[-500:]
            self.volumes = self.volumes[-500:]
            self.bars = self.bars[-500:]

        ch = self.closes
        price = bar['close']

        # ===== VWAP（日内成交量加权平均价）=====
        typical_price = (bar['high'] + bar['low'] + bar['close']) / 3.0
        self.vwap_cum_tp_vol += typical_price * bar['volume']
        self.vwap_cum_vol += bar['volume']
        self.vwap = self.vwap_cum_tp_vol / self.vwap_cum_vol if self.vwap_cum_vol > 0 else price

        # ===== MACD（12/26/9 EMA，Wilder平滑）=====
        self._macd_bars += 1
        ema12_mult = 2.0 / (12 + 1)   # ≈0.1538
        ema26_mult = 2.0 / (26 + 1)   # ≈0.0741
        signal_mult = 2.0 / (9 + 1)   # =0.2
        if self.ema12 is None:
            # 初始化：用前12根的简单平均作为EMA12起点
            self.ema12 = np.mean(ch[-12:]) if len(ch) >= 12 else price
            self.ema26 = np.mean(ch[-26:]) if len(ch) >= 26 else price
        else:
            self.ema12 = self.ema12 + ema12_mult * (price - self.ema12)
            self.ema26 = self.ema26 + ema26_mult * (price - self.ema26)
        self.macd_line = self.ema12 - self.ema26
        # Signal line（DEA）— 用MACD Line历史正确计算9周期EMA
        self._macd_line_history.append(self.macd_line)
        if len(self._macd_line_history) > 50:
            self._macd_line_history = self._macd_line_history[-50:]
        if self._macd_bars < 9:
            self.signal_line = np.mean(self._macd_line_history) if self._macd_line_history else self.macd_line
        elif self._macd_bars == 9:
            self.signal_line = np.mean(self._macd_line_history[-9:])
        else:
            self.signal_line = self.signal_line + signal_mult * (self.macd_line - self.signal_line)
        self.macd_hist = 2.0 * (self.macd_line - self.signal_line)  # MACD柱（×2是惯例）

        # SMA20
        sma20 = np.mean(ch[-20:]) if len(ch) >= 20 else None
        sma20_prev = np.mean(ch[-21:-1]) if len(ch) >= 21 else None
        sma20_rising = sma20 > sma20_prev if sma20 is not None and sma20_prev is not None else None

        # SMA50
        sma50 = np.mean(ch[-50:]) if len(ch) >= 50 else None

        # Price position (0-1)
        price_pos = 0.5
        if self.session_high > self.session_low:
            price_pos = (price - self.session_low) / (self.session_high - self.session_low)

        # Trend: last 5 candles
        trend_bull = 0
        trend_bear = 0
        if len(self.bars) >= 5:
            for b in self.bars[-5:]:
                if b['close'] >= b['open']:
                    trend_bull += 1
                else:
                    trend_bear += 1

        # 更新状态（不判断方向，由 check_breakout 传入 dir 判断）
        self.state['sma20'] = {
            'ok': None,  # 需要 dir 才能判断
            'val': f'{sma20:.2f}' if sma20 else '--',
            'detail': f'SMA20={sma20:.2f}' if sma20 else '数据不足',
            'sma20': sma20,
            'rising': sma20_rising,
        }
        self.state['sma50'] = {
            'ok': None,
            'val': f'{sma50:.2f}' if sma50 else '--',
            'detail': f'SMA50={sma50:.2f}' if sma50 else '数据不足',
            'sma50': sma50,
        }
        self.state['price_pos'] = {
            'ok': None,
            'val': f'{price_pos*100:.0f}%',
            'detail': f'当日位置{price_pos*100:.0f}%',
            'pos': price_pos,
        }
        self.state['trend'] = {
            'ok': None,
            'val': f'{trend_bull}阳{trend_bear}阴' if len(self.bars) >= 5 else '--',
            'detail': f'最近5根{trend_bull}阳{trend_bear}阴' if len(self.bars) >= 5 else '数据不足',
            'bull': trend_bull,
            'bear': trend_bear,
        }
        self.state['vwap'] = {
            'ok': None,
            'val': f'${self.vwap:.2f}',
            'detail': f'VWAP=${self.vwap:.2f}',
            'vwap': self.vwap,
        }
        self.state['macd'] = {
            'ok': None,
            'val': f'{self.macd_hist:+.3f}',
            'detail': f'DIF={self.macd_line:+.3f} DEA={self.signal_line:+.3f} MACD={self.macd_hist:+.3f}',
            'macd_hist': self.macd_hist,
            'macd_line': self.macd_line,
            'signal_line': self.signal_line,
        }
        self.state['gap'] = {
            'ok': None,
            'val': '--',
            'detail': '--',
        }

    def calculate_signal_score(self, sig_dir, bar, vol_avg, regime, preloaded_bonus, core_filters, wss=None):
        """
        信号综合评分（0-100）— V5.3 六维去相关体系。

        评分维度 (V5.3 重构):
          1. 趋势综合: 30分 (合并: 预加载+趋势一致性+VWAP+MACD)
          2. 量能强度: 18分 (成交量比率)
          3. 动量确认: 14分 (K线方向+实体大小)
          4. 波动率环境: 15分 (ATR百分位，新增)
          5. 时间因子: 13分 (距开盘/收盘时段质量，新增)
          6. 宏观情绪: 10分 (权重股WSS)

        Args:
            sig_dir: 'call'/'put'
            bar: 当前K线
            vol_avg: 20周期平均成交量
            regime: 市场状态 'trending'/'choppy'/'neutral'
            preloaded_bonus: 预加载滤镜通过数
            core_filters: check_filters 返回的过滤字典
            wss: Weighted Sentiment Score [-1, 1]，None=数据缺失

        Returns:
            (score: int 0-100, breakdown: dict)
        """
        score = 0
        breakdown = {}

        # ===== 维度1: 趋势综合 (30分) - 合并预加载+趋势+VWAP+MACD =====
        trend_composite = 0
        ch = self.closes
        cs = self.bars

        # 1a. 预加载滤镜子项 (满分10分)
        preloaded_sub = min(10, int(preloaded_bonus / 6.0 * 10))
        trend_composite += preloaded_sub

        # 1b. 均线关系子项 (满分8分)
        sma_sub = 0
        if len(ch) >= 20:
            sma20 = np.mean(ch[-20:])
            sma20_prev = np.mean(ch[-21:-1]) if len(ch) >= 21 else sma20
            price = ch[-1]
            if sig_dir == 'call':
                if price > sma20: sma_sub += 4
                if sma20 > sma20_prev: sma_sub += 4
            else:
                if price < sma20: sma_sub += 4
                if sma20 < sma20_prev: sma_sub += 4
        trend_composite += sma_sub

        # 1c. VWAP子项 (满分6分)
        vwap_sub = 0
        if self.vwap > 0 and ch:
            price = ch[-1]
            if sig_dir == 'call' and price > self.vwap:
                vwap_sub = 6
            elif sig_dir == 'put' and price < self.vwap:
                vwap_sub = 6
            else:
                vwap_sub = 2
        trend_composite += vwap_sub

        # 1d. MACD子项 (满分6分)
        macd_sub = 0
        if self._macd_bars >= 9:
            if sig_dir == 'call' and self.macd_hist > 0:
                macd_sub = 6
            elif sig_dir == 'put' and self.macd_hist < 0:
                macd_sub = 6
            else:
                macd_sub = 2
        trend_composite += macd_sub

        trend_composite = min(30, trend_composite)
        score += trend_composite
        breakdown['trend_composite'] = f'{preloaded_sub}+{sma_sub}+{vwap_sub}+{macd_sub}={trend_composite}/30分'

        # ===== 维度2: 量能强度 (18分) =====
        cur_vol = bar['volume'] if bar else 0
        vol_ratio = cur_vol / vol_avg if vol_avg > 0 else 1.0
        vol_score = min(18, int(vol_ratio / 2.0 * 18))
        score += vol_score
        breakdown['volume'] = f'{vol_ratio:.1f}x={vol_score}/18分'

        # ===== 维度3: 动量确认 (14分) =====
        mom_score = 0
        if bar:
            is_bull = bar['close'] >= bar['open']
            if (sig_dir == 'call' and is_bull) or (sig_dir == 'put' and not is_bull):
                mom_score += 8
            body_pct = abs(bar['close'] - bar['open']) / bar['open'] * 100 if bar['open'] else 0
            if body_pct >= 0.1:
                mom_score += 3
            elif body_pct >= 0.05:
                mom_score += 1
            if body_pct >= 0.2:
                mom_score += 3
        score += min(14, mom_score)
        breakdown['momentum'] = f'{mom_score}/14分'

        # ===== 维度4: 波动率环境 (15分) - NEW =====
        vol_env_score = self._calc_volatility_env_score()
        score += vol_env_score
        breakdown['volatility'] = f'{vol_env_score}/15分'

        # ===== 维度5: 时间因子 (13分) - NEW =====
        time_score = self._calc_time_factor_score()
        score += time_score
        breakdown['time'] = f'{time_score}/13分'

        # ===== 维度6: 宏观情绪 (10分) =====
        if get_macro_score is not None:
            macro_raw = get_macro_score(sig_dir, wss)
            macro_score = int(macro_raw * 10)
        else:
            macro_raw = 0.5
            macro_score = 5
        score += macro_score
        if wss is not None:
            breakdown['macro'] = f'WSS={wss:+.2f}→{macro_raw:.1f}={macro_score}分'
        else:
            breakdown['macro'] = f'WSS=N/A(中性)={macro_score}分'

        return score, breakdown

    def _calc_volatility_env_score(self):
        """维度4: 波动率环境评分 (15分)
        使用近20根K线的ATR百分位评估市场活跃度。
        高波动(>80百分位)=高分, 低波动(<20百分位)=低分。
        与趋势无关，独立描述市场"活跃度"。"""
        cs = self.bars
        if len(cs) < 20:
            return 8  # 数据不足时中性偏高
        # 计算近20根K线的True Range
        trs = []
        for i in range(-20, 0):
            bar = cs[i]
            prev_close = cs[i-1]['close'] if i > -20 else bar['open']
            tr = max(
                bar['high'] - bar['low'],
                abs(bar['high'] - prev_close),
                abs(bar['low'] - prev_close)
            )
            trs.append(tr)
        current_atr = np.mean(trs)
        # 用排序估算百分位
        sorted_trs = sorted(trs)
        rank = sum(1 for t in sorted_trs if t <= current_atr)
        pct = rank / len(sorted_trs)  # 0~1
        # 评分: 百分位越高=波动越大=分越高
        if pct >= 0.8:
            return 15  # 高波动环境
        elif pct >= 0.6:
            return 12
        elif pct >= 0.4:
            return 9
        elif pct >= 0.2:
            return 6
        else:
            return 3  # 低波动环境

    def _calc_time_factor_score(self):
        """维度5: 时间因子评分 (13分)
        开盘30分钟和收盘前30分钟给高分，午盘给低分。
        与趋势无关，独立描述时段质量。"""
        now_et = datetime.now(TZ_ET)
        hour, minute = now_et.hour, now_et.minute
        t = hour * 60 + minute  # 分钟数

        # 开盘冲刺 9:30-10:00 (570-600)
        if 570 <= t <= 600:
            return 13
        # 开盘活跃 10:00-10:30 (600-630)
        elif 600 < t <= 630:
            return 11
        # 上午中段 10:30-11:30 (630-690)
        elif 630 < t <= 690:
            return 8
        # 午盘低迷 11:30-13:30 (690-810)
        elif 690 < t <= 810:
            return 4
        # 下午活跃 13:30-15:00 (810-900)
        elif 810 < t <= 900:
            return 10
        # 收盘冲刺 15:00-16:00 (900-960)
        elif 900 < t <= 960:
            return 13
        else:
            return 5  # 盘前/盘后

    def get_session_params(self, et_time_minutes=None):
        """
        V5.3 分时段参数微调
        根据当前ET时段返回调整后的参数。
        HIGH (9:30-10:30): VWAP不检查, 影线放宽3倍, 量能0.7倍
        MID  (11:00-12:00): 默认参数
        GOLD (13:00-15:00): 量能收紧1.2倍
        """
        if et_time_minutes is None:
            now_et = datetime.now(TZ_ET)
            et_time_minutes = now_et.hour * 60 + now_et.minute

        session_cfg = self.cfg.get('session_params', {})

        if 570 <= et_time_minutes < 630:  # 9:30-10:30 HIGH
            cfg = session_cfg.get('high_session', {})
            return {
                'session': 'HIGH',
                'vwap_check': cfg.get('vwap_check', False),
                'shadow_ratio': cfg.get('shadow_ratio', 3.0),
                'vol_mult': self.cfg.get('vol_mult', 0.5) * cfg.get('vol_lower_mult', 0.7),
                'min_body': self.cfg.get('min_body', 0.0003),
            }
        elif 660 <= et_time_minutes < 720:  # 11:00-12:00 MID
            cfg = session_cfg.get('mid_session', {})
            return {
                'session': 'MID',
                'vwap_check': cfg.get('vwap_check', True),
                'shadow_ratio': cfg.get('shadow_ratio', 2.0),
                'vol_mult': self.cfg.get('vol_mult', 0.5) * cfg.get('vol_lower_mult', 1.0),
                'min_body': self.cfg.get('min_body', 0.0003),
            }
        elif 780 <= et_time_minutes < 900:  # 13:00-15:00 GOLD
            cfg = session_cfg.get('gold_session', {})
            return {
                'session': 'GOLD',
                'vwap_check': cfg.get('vwap_check', True),
                'shadow_ratio': cfg.get('shadow_ratio', 2.0),
                'vol_mult': self.cfg.get('vol_mult', 0.5) * cfg.get('vol_lower_mult', 1.2),
                'min_body': self.cfg.get('min_body', 0.0003),
            }
        else:  # 默认
            return {
                'session': 'DEFAULT',
                'vwap_check': True,
                'shadow_ratio': 2.0,
                'vol_mult': self.cfg.get('vol_mult', 0.5),
                'min_body': self.cfg.get('min_body', 0.0003),
            }

    def check_filters(self, dir, entry_price, bar, vol_avg_20):
        """
        核心过滤检查（仅 价格突破+成交量+K线形态）。
        预加载滤镜由 check_preloaded 判断。
        返回 (all_core_ok, filter_dict)
        """
        ch = self.closes
        cs = self.bars

        # 成交量（使用传入的 bar，而非 self.bars[-1]，避免5秒轮询时数据不匹配）
        vol_ok = True
        cur_vol = bar['volume'] if bar else 0
        if vol_avg_20 > 0 and cur_vol < vol_avg_20 * self.cfg['vol_mult']:
            vol_ok = False

        # K线形态：动量 + 实体
        mom_ok = bar['close'] >= bar['open'] if dir == 'call' else bar['close'] <= bar['open']
        cur_body = abs(bar['close'] - bar['open']) / bar['open'] if bar['open'] else 0
        body_ok = cur_body >= self.cfg['min_body']

        core_ok = vol_ok and mom_ok and body_ok

        return core_ok, {
            'volume': {'ok': vol_ok, 'val': f'{cur_vol:,}',
                        'detail': f'{cur_vol:,}>={vol_avg_20*self.cfg["vol_mult"]:,.0f}' if vol_avg_20 else '数据不足'},
            'momentum': {'ok': mom_ok, 'val': '阳' if bar['close'] >= bar['open'] else '阴',
                          'detail': f'{"阳线[X]" if mom_ok else "非阳线[X]"}' if dir == 'call' else f'{"阴线[X]" if mom_ok else "非阴线[X]"}'},
            'body': {'ok': body_ok, 'val': f'{cur_body*100:.3f}%',
                      'detail': f'{cur_body*100:.3f}%{"≥" if body_ok else "<"}{self.cfg["min_body"]*100:.2f}%'},
        }

    def check_preloaded(self, dir, regime=None):
        """
        检查预加载滤镜（SMA20, SMA50, price_pos, trend, VWAP, MACD）。
        需要传入方向 dir='call'/'put' 才能判断。
        regime='trending'时MACD降级为加分项（急涨初期MACD可能还没翻正）。
        返回 (all_ok, filter_dict, bonus_count)
        """
        ch = self.closes
        cs = self.bars
        price = ch[-1] if ch else 0

        # SMA20
        sma20 = np.mean(ch[-20:]) if len(ch) >= 20 else None
        sma20_prev = np.mean(ch[-21:-1]) if len(ch) >= 21 else None
        sma20_rising = sma20 > sma20_prev if sma20 is not None and sma20_prev is not None else True
        sma20_ok = True
        if sma20 is not None:
            if dir == 'call' and (price < sma20 or not sma20_rising):
                sma20_ok = False
            if dir == 'put' and (price > sma20 or sma20_rising):
                sma20_ok = False

        # SMA50
        sma50 = np.mean(ch[-50:]) if len(ch) >= 50 else None
        sma50_ok = True
        if sma50 is not None:
            if dir == 'call' and price < sma50:
                sma50_ok = False
            if dir == 'put' and price > sma50:
                sma50_ok = False

        # Price position (动态阈值 based on regime)
        price_pos = 0.5
        if self.session_high > self.session_low:
            price_pos = (price - self.session_low) / (self.session_high - self.session_low)
        pos_ok = True
        pp_cfg = self.cfg.get('price_position', {})
        max_long = pp_cfg.get(regime or 'choppy', {}).get('max_long', 0.85)
        min_short = pp_cfg.get(regime or 'choppy', {}).get('min_short', 0.15)
        if dir == 'call':
            if price_pos > max_long:
                pos_ok = False
        if dir == 'put':
            if price_pos < min_short:
                pos_ok = False

        # Trend
        trend_ok = True
        bull = bear = 0
        if len(cs) >= 5:
            for b in cs[-5:]:
                if b['close'] >= b['open']:
                    bull += 1
                else:
                    bear += 1
            if dir == 'call' and bull < 3:
                trend_ok = False
            if dir == 'put' and bear < 3:
                trend_ok = False

        # VWAP（日内成交量加权平均价）
        # 做多要求价格 > VWAP（多头趋势），做空要求价格 < VWAP（空头趋势）
        vwap_ok = True
        if self.vwap > 0:
            if dir == 'call' and price < self.vwap:
                vwap_ok = False
            if dir == 'put' and price > self.vwap:
                vwap_ok = False

        # MACD（动量方向过滤）
        # 做多要求MACD柱 > 0（动量向上），做空要求MACD柱 < 0（动量向下）
        # trending regime：MACD降级为加分项（急涨初期MACD可能还没翻正）
        macd_ok = True
        if self._macd_bars >= 9:  # 至少9根K线后MACD才有效（Signal Line用9周期EMA）
            if dir == 'call' and self.macd_hist <= 0:
                macd_ok = False
            if dir == 'put' and self.macd_hist >= 0:
                macd_ok = False

        # trending时MACD不计入bonus（降级为可选）
        if regime == 'trending':
            bonus_passed = sum([sma20_ok, sma50_ok, pos_ok, trend_ok, vwap_ok])  # 5项取4
            all_ok = bonus_passed >= 4  # 5个中至少过4个（MACD可选）
        else:
            bonus_passed = sum([sma20_ok, sma50_ok, pos_ok, trend_ok, vwap_ok, macd_ok])
            all_ok = bonus_passed >= 4  # 6个中至少过4个

        return all_ok, {
            'sma20': {'ok': sma20_ok, 'val': f'{sma20:.2f}' if sma20 else '--',
                       'detail': f'SMA20={sma20:.2f} {"↑" if sma20_rising else "↓"}' if sma20 else '数据不足'},
            'sma50': {'ok': sma50_ok, 'val': f'{sma50:.2f}' if sma50 else '--',
                       'detail': f'SMA50={sma50:.2f}' if sma50 else '数据不足'},
            'price_pos': {'ok': pos_ok, 'val': f'{price_pos*100:.0f}%',
                          'detail': f'当日位置{price_pos*100:.0f}%(上限{max_long*100:.0f}%/{regime or "choppy"})'},
            'trend': {'ok': trend_ok, 'val': f'{bull}阳{bear}阴' if len(cs) >= 5 else '--',
                       'detail': f'最近5根{bull}阳{bear}阴' if len(cs) >= 5 else '数据不足'},
            'vwap': {'ok': vwap_ok, 'val': f'${self.vwap:.2f}',
                      'detail': f'价格{"above" if price > self.vwap else "below"} VWAP${self.vwap:.2f}'},
            'macd': {'ok': macd_ok, 'val': f'{self.macd_hist:+.3f}',
                      'detail': f'MACD柱={self.macd_hist:+.3f} {"↑" if self.macd_hist > 0 else "↓"}'},
        }, bonus_passed

    def check_breakout_signal(self, entry_price, bar, sig_dir,
                              rsi_ob=75, rsi_os=25,
                              max_gap_mult=1.0, vol_mult=None,
                              min_body=None, preloaded_pass=None,
                              pullback=False):
        """
        公共突破信号检测方法（0DTE/1DTE 共用）。
        执行完整的四层过滤：
          1. RSI过滤
          2. 突破+动量+量能+实体 核心过滤
          3. 预加载滤镜（SMA20/50/VWAP/MACD）
          4. 回踩确认（可选）
        
        Args:
            entry_price: 当前价格
            bar: K线数据 {'open','high','low','close','volume'}
            sig_dir: 预设突破方向 'call'/'put'（由外部突破检测确定）
            rsi_ob/rsi_os: RSI超买/超卖阈值
            max_gap_mult: Gap阈值倍数（基于regime）
            vol_mult: 量能倍数覆盖（None=用regime值）
            min_body: 最小实体覆盖（None=用regime值）
            preloaded_pass: 预加载通过数覆盖（None=用regime值）
            pullback: 是否启用回踩确认
        
        返回: (signal_dir, detail_dict)  signal_dir=None表示未通过
        """
        import numpy as np
        from live_trader import _calc_rsi as _  # 不导入，直接用self
        # 实际上RSI需要外部传入，这里只做核心过滤
        # RSI由调用方在外部检查
        
        ch = self.closes
        cs = self.bars
        if len(cs) < 2 or len(ch) < 2:
            return None, {'reason': '数据不足'}

        # 量能参数
        if vol_mult is None:
            vol_mult = self.cfg.get('vol_mult', 0.5)
        if min_body is None:
            min_body = self.cfg.get('min_body', 0.0003)
        if preloaded_pass is None:
            preloaded_pass = 4

        # 成交量确认
        vol_avg = np.mean(self.volumes[-20:]) if len(self.volumes) >= 20 else 0
        cur_vol = bar['volume']
        vol_ok = cur_vol >= vol_avg * vol_mult if vol_avg > 0 else True

        # 动量确认
        mom_ok = (bar['close'] >= bar['open']) if sig_dir == 'call' else (bar['close'] <= bar['open'])

        # 实体确认
        cur_body = abs(bar['close'] - bar['open']) / bar['open'] if bar['open'] else 0
        body_ok = cur_body >= min_body

        # 价格位置过滤（动态阈值 based on regime）
        pos_ok = True
        if self.session_high > self.session_low:
            price_pos = (entry_price - self.session_low) / (self.session_high - self.session_low)
            regime = self.state.get('regime', 'neutral')
            pp_cfg = self.cfg.get('price_position', {})
            if sig_dir == 'call':
                max_long = pp_cfg.get(regime, {}).get('max_long', 0.85)
                if price_pos > max_long:
                    pos_ok = False
            if sig_dir == 'put':
                min_short = pp_cfg.get(regime, {}).get('min_short', 0.15)
                if price_pos < min_short:
                    pos_ok = False

        # 核心过滤汇总
        if not (vol_ok and mom_ok and body_ok and pos_ok):
            return None, {
                'reason': '核心过滤未通过',
                'vol_ok': vol_ok, 'mom_ok': mom_ok, 'body_ok': body_ok, 'pos_ok': pos_ok,
            }

        # 预加载滤镜
        regime = self.state.get('regime', 'neutral')
        pre_ok, pre_filters, bonus_count = self.check_preloaded(sig_dir, regime=regime)
        if bonus_count < preloaded_pass:
            fails = [k for k, v in pre_filters.items() if not v.get('ok')]
            return None, {
                'reason': f'预加载不足({bonus_count}/{preloaded_pass})',
                'pre_bonus': bonus_count, 'pre_required': preloaded_pass, 'fails': fails,
            }

        # 回踩确认
        if pullback and len(cs) >= 3:
            prev = cs[-2]
            if sig_dir == 'call' and prev['close'] > prev['open']:
                # 趋势市+连续3根阳线可豁免
                recent_3 = cs[-3:]
                consecutive_bull = sum(1 for b in recent_3 if b['close'] >= b['open'])
                if consecutive_bull < 3:
                    return None, {'reason': '回踩确认未通过(前一根阳线)'}
            elif sig_dir == 'put' and prev['close'] < prev['open']:
                recent_3 = cs[-3:]
                consecutive_bear = sum(1 for b in recent_3 if b['close'] <= b['open'])
                if consecutive_bear < 3:
                    return None, {'reason': '回踩确认未通过(前一根阴线)'}

        # 全部通过
        gap_pct = 0
        if len(ch) >= 2:
            prev_close = ch[-2]
            if prev_close > 0:
                if sig_dir == 'call':
                    upper = max(c['high'] for c in cs[-4:-1]) if len(cs) >= 4 else entry_price
                    gap_pct = (entry_price - upper) / upper
                else:
                    lower = min(c['low'] for c in cs[-4:-1]) if len(cs) >= 4 else entry_price
                    gap_pct = (lower - entry_price) / lower

        detail = {
            'vol_ok': vol_ok, 'mom_ok': mom_ok, 'body_ok': body_ok, 'pos_ok': pos_ok,
            'pre_bonus': bonus_count, 'pre_required': preloaded_pass,
            'vwap_ok': pre_filters.get('vwap', {}).get('ok'),
            'macd_ok': pre_filters.get('macd', {}).get('ok'),
            'vol_val': f'{cur_vol:,}', 'vol_avg': f'{vol_avg*vol_mult:,.0f}' if vol_avg else 'N/A',
            'body_val': f'{cur_body*100:.3f}%', 'gap_pct': gap_pct,
            'filters': pre_filters,
        }
        return sig_dir, detail

    def reset_day(self):
        """日初重置"""
        self.closes = []
        self.volumes = []
        self.bars = []
        self.session_high = 0
        self.session_low = 999999
        # VWAP 日初重置
        self.vwap_cum_tp_vol = 0.0
        self.vwap_cum_vol = 0
        self.vwap = 0.0
        # MACD 日初重置
        self.ema12 = None
        self.ema26 = None
        self.macd_line = 0.0
        self.signal_line = 0.0
        self.macd_hist = 0.0
        self._macd_bars = 0
        self._macd_line_history = []

    def is_strong_trend(self, direction):
        """
        V5.3 P1-B: 强趋势判断
        条件（满足2/3即可）：
          1. MACD柱连续3根放大
          2. 价格与5EMA乖离率持续扩大
          3. 价格在VWAP同侧且偏离 > 0.3%
        Returns:
            (bool, str): (是否强趋势, 描述)
        """
        if len(self.closes) < 10 or self._macd_bars < 5:
            return False, '数据不足'

        score = 0
        reasons = []

        # 1. MACD柱连续3根放大
        if len(self._macd_line_history) >= 4:
            hist = []
            for i in range(-3, 0):
                ml = self._macd_line_history[i]
                sl = self.signal_line  # 近似
                h = ml - sl
                hist.append(abs(h))
            if len(hist) >= 3 and hist[-1] > hist[-2] > hist[-3]:
                score += 1
                reasons.append('MACD柱放大')

        # 2. 价格与5EMA乖离率持续扩大
        if len(self.closes) >= 5:
            ema5 = sum(self.closes[-5:]) / 5
            dev_now = abs(self.closes[-1] - ema5) / ema5 if ema5 > 0 else 0
            dev_prev = abs(self.closes[-3] - ema5) / ema5 if ema5 > 0 else 0
            if dev_now > dev_prev * 1.2:  # 乖离扩大20%以上
                score += 1
                reasons.append(f'5EMA乖离扩大({dev_now*100:.2f}%)')

        # 3. 价格在VWAP同侧且偏离 > 0.3%
        if self.vwap > 0:
            vwap_dist = (self.closes[-1] - self.vwap) / self.vwap
            if direction == 'call' and vwap_dist > 0.003:
                score += 1
                reasons.append(f'VWAP上方{vwap_dist*100:.2f}%')
            elif direction == 'put' and vwap_dist < -0.003:
                score += 1
                reasons.append(f'VWAP下方{abs(vwap_dist)*100:.2f}%')

        is_strong = score >= 2
        detail = f'强趋势({score}/3): {" | ".join(reasons)}' if is_strong else f'非强趋势({score}/3)'
        return is_strong, detail

    def detect_regime(self):
        """
        检测市场状态：trending(趋势) / neutral(中性) / choppy(震荡)
        基于最近20根K线的波动幅度和方向一致性
        返回: ('trending'|'neutral'|'choppy', detail_str)
        
        Enhanced: 加入ATR波动率和趋势强度检测
        """
        if len(self.bars) < 20:
            return 'neutral', '数据不足'

        recent = self.bars[-20:]

        # 1. 波动幅度：当前5根 vs 前15根平均
        recent_range = np.mean([b['high'] - b['low'] for b in recent[-5:]])
        older_range = np.mean([b['high'] - b['low'] for b in recent[:-5]])
        range_ratio = recent_range / older_range if older_range > 0 else 1.0

        # 2. 方向一致性：最近20根中同向比例
        bull = sum(1 for b in recent if b['close'] >= b['open'])
        bear = 20 - bull
        consistency = max(bull, bear) / 20.0

        # 3. 趋势强度：用简化ADX（价格连续创新高/低的次数）
        highs = [b['high'] for b in recent]
        lows = [b['low'] for b in recent]
        new_highs = sum(1 for i in range(1, len(highs)) if highs[i] >= max(highs[:i]))
        new_lows = sum(1 for i in range(1, len(lows)) if lows[i] <= min(lows[:i]))
        trend_strength = (new_highs + new_lows) / 19.0  # 归一化到0-1

        # 4. ATR波动率（新增）
        atr = np.mean([b['high'] - b['low'] for b in recent[-10:]])  # 10根ATR
        atr_pct = atr / self.closes[-1] if self.closes[-1] > 0 else 0

        # 5. 价格位置：当前价格在20根范围中的位置
        all_highs = max(b['high'] for b in recent)
        all_lows = min(b['low'] for b in recent)
        price_range = all_highs - all_lows
        mid_price = self.closes[-1]
        price_pos = (mid_price - all_lows) / price_range if price_range > 0 else 0.5

        # Enhanced: 市场状态评分系统
        # trending: 高趋势强度 + 高方向一致性 + 波动放大
        # choppy: 低趋势强度 + 低方向一致性 + 波动收敛
        # neutral: 混合状态
        
        trending_score = trend_strength * 0.4 + consistency * 0.3 + (1 if range_ratio > 1 else 0) * 0.3
        choppy_score = (1 - trend_strength) * 0.4 + (1 - consistency) * 0.3 + (1 if range_ratio < 1 else 0) * 0.3
        
        # ATR波动率辅助判断
        if atr_pct > 0.003:  # >0.3%平均波动
            trending_score += 0.1
            choppy_score -= 0.1
        elif atr_pct < 0.0015:  # <0.15%平均波动
            choppy_score += 0.15
            trending_score -= 0.15

        # 综合判断
        detail = f'波动比{range_ratio:.2f} 方向{consistency:.0%} 趋势{trend_strength:.0%} ATR{atr_pct*100:.2f}%'

        if trending_score > choppy_score + 0.2:
            return 'trending', detail
        elif choppy_score > trending_score + 0.2:
            return 'choppy', detail
        else:
            return 'neutral', detail

    def get_regime_params(self):
        """
        根据市场状态返回动态参数
        趋势市：顺势入场，让利润跑
        震荡市：极速入场，快进快出，抓每次反弹
        中性：标准参数
        """
        regime, detail = self.detect_regime()

        if regime == 'trending':
            return {
                'regime': 'trending',
                'detail': detail,
                'lookback': 3,           # 3分钟确认突破（等趋势确认）
                'pullback': True,        # 需要回踩确认（等回调入场更安全）
                'vol_mult': 0.5,         # 量能放宽（趋势中量能不重要）
                'min_body': 0.0002,      # 实体放宽（趋势中大K线少）
                'preloaded_pass': 3,     # 6取3（SMA20/SMA50/位置/趋势/VWAP/MACD）
                'gap_mult': 1.5,         # 跳空容忍度放大50%
                'tp_partial_pct': 1.00,  # 盈利100%平仓一半（让利润跑）
                'sl_pct': 0.25,          # 止损25%（容忍波动）
                'timeout_bars': self.cfg.get('timeout_stage3_bars', 10),
                'pos_mult': 0.7,         # 追涨仓位70%（动量直入风险控制）
            }
        elif regime == 'choppy':
            return {
                'regime': 'choppy',
                'detail': detail,
                'lookback': 2,           # 2分钟极速入场（抓每次反弹）
                'pullback': False,       # 不需要回踩（突破即入场）
                'vol_mult': 0.5,         # 量能更放宽（震荡中量能波动大）
                'min_body': 0.0001,      # 实体更放宽（震荡中小K线多）
                'preloaded_pass': 2,     # 6取2（震荡市放宽，只要方向对）
                'gap_mult': 2.0,         # 跳空容忍度放大100%
                'tp_partial_pct': 0.50,  # 盈利50%就平（快进快出不贪）
                'sl_pct': 0.30,          # 止损30%（容忍震荡幅度）
                'timeout_bars': self.cfg.get('timeout_stage3_bars', 10),
                'pos_mult': 0.8,         # 仓位80%（choppy方向对时收益可观）
            }
        else:  # neutral
            return {
                'regime': 'neutral',
                'detail': detail,
                'lookback': 3,           # 3分钟确认
                'pullback': False,       # 不需要回踩
                'vol_mult': 0.5,         # 标准量能
                'min_body': 0.0003,      # 标准实体
                'preloaded_pass': 3,     # 6取3（标准要求）
                'gap_mult': 1.0,         # 标准跳空
                'tp_partial_pct': 0.80,  # 盈利80%平仓一半
                'sl_pct': 0.25,          # 止损25%
                'timeout_bars': self.cfg.get('timeout_stage3_bars', 10),
                'pos_mult': 0.4,         # 仓位40%（neutral表现最差，降低风险敞口）
            }

    def status(self):
        """返回当前滤镜状态（供Web读取）"""
        return dict(self.state)

# ===== 1DTE 模块 =====
try:
    from src.signals.generator_1dte import OneDTESignalGenerator
except ImportError:
    print("  [WARN][X] OneDTESignalGenerator 加载失败")
    OneDTESignalGenerator = None

try:
    from src.risk.position_1dte import OneDTEPositionManager
except ImportError:
    print("  [WARN][X] OneDTEPositionManager 加载失败")
    OneDTEPositionManager = None


# ===== v6.4 MicroRegimeDetector：5分钟微状态 =====
class MicroRegimeDetector:
    """
    5分钟微状态检测器，快速响应市场波动和方向变化。
    基于最近5根已完成1分钟K线计算：
    - 价格斜率（方向强度）
    - 波动率冲击（当前5根ATR vs 前15根ATR）
    - 成交量冲击（当前5根均量 vs 前20根均量）
    """
    def __init__(self, cfg):
        self.cfg = cfg
        self.slope_threshold = cfg.get('micro_regime_slope_threshold', 0.0001)
        self.vol_shock = cfg.get('micro_regime_vol_shock', 1.2)
        self.vol_surge = cfg.get('micro_regime_vol_surge', 1.3)
        self.vol_contraction = cfg.get('micro_regime_vol_contraction', 0.8)
        # Modification 5: 中期趋势确认（15根K线）
        self.mid_term_bars = cfg.get('micro_regime_mid_term_bars', 15)
        self.mid_term_slope = cfg.get('micro_regime_mid_term_slope', 0.0005)
        self._atr_cache = []  # 缓存每根K线的TR值
        self._vol_cache = []  # 缓存成交量
        self.regime = 'micro_neutral'
        self.detail = ''
        self._bars_since_start = 0
        # V5.3 P2: 滞后机制
        self._last_regime_change_time = 0  # 上次状态切换时间戳
        self._trending_score = 0.0  # 趋势综合得分 (0~1)

    def update(self, bars, closes):
        """每根K线回调时计算微状态"""
        self._bars_since_start += 1
        if len(bars) < 5 or len(closes) < 5:
            self.regime = 'micro_neutral'
            self.detail = '数据不足'
            return

        # 开盘后5分钟（9:35 ET）才启用微状态，避免开盘噪声
        # 通过最后一根K线的时间戳判断
        last_bar = bars[-1] if bars else None
        if last_bar and 'time' in last_bar:
            ts = last_bar['time']
            if hasattr(ts, 'astimezone'):
                et = ts.astimezone(TZ_ET) if ts.tzinfo else ts.replace(tzinfo=TZ_ET)
                if et.hour == 9 and et.minute < 35:
                    self.regime = 'micro_neutral'
                    self.detail = f'预热中(9:{et.minute:02d} < 9:35)'
                    return
        elif self._bars_since_start < 5:
            # 兜底：无时间戳时用bar计数
            self.regime = 'micro_neutral'
            self.detail = f'预热中({self._bars_since_start}/5)'
            return

        recent_5 = bars[-5:]
        recent_closes = closes[-5:]

        # 1. 价格斜率：(最新收盘 - 5根前收盘) / 5
        slope = (recent_closes[-1] - recent_closes[0]) / 5.0 if recent_closes[0] > 0 else 0
        slope_norm = slope / recent_closes[0] if recent_closes[0] > 0 else 0  # 归一化

        # 2. 波动率冲击：当前5根ATR / 前15根ATR
        recent_tr = [b['high'] - b['low'] for b in recent_5]
        atr_recent = np.mean(recent_tr)
        # 缓存TR
        self._atr_cache.append(atr_recent)
        if len(self._atr_cache) > 100:
            self._atr_cache = self._atr_cache[-100:]

        atr_older = np.mean(self._atr_cache[-15:]) if len(self._atr_cache) >= 15 else atr_recent
        vol_shock_ratio = atr_recent / atr_older if atr_older > 0 else 1.0

        # 3. 成交量冲击：当前5根均量 / 前20根均量
        vol_recent = np.mean([b['volume'] for b in recent_5])
        self._vol_cache.append(vol_recent)
        if len(self._vol_cache) > 100:
            self._vol_cache = self._vol_cache[-100:]
        vol_older = np.mean(self._vol_cache[-20:]) if len(self._vol_cache) >= 20 else vol_recent
        vol_surge_ratio = vol_recent / vol_older if vol_older > 0 else 1.0

        # 计算趋势综合得分 (0~1)
        slope_score = min(1.0, abs(slope_norm) / (self.slope_threshold * 3)) if self.slope_threshold > 0 else 0
        shock_score = min(1.0, vol_shock_ratio / (self.vol_shock * 1.5)) if self.vol_shock > 0 else 0
        surge_score = min(1.0, vol_surge_ratio / (self.vol_surge * 1.5)) if self.vol_surge > 0 else 0
        self._trending_score = (slope_score * 0.4 + shock_score * 0.3 + surge_score * 0.3)

        # V5.3 P2: 滞后决策逻辑
        now_ts = time.time()
        cooldown_sec = 180  # 3分钟冷却
        time_since_change = now_ts - self._last_regime_change_time

        # Modification 5: 中期趋势确认 — 15根K线斜率覆盖
        mid_term_forced = False
        if len(closes) >= self.mid_term_bars:
            mid_closes = closes[-self.mid_term_bars:]
            mid_slope = (mid_closes[-1] - mid_closes[0]) / self.mid_term_bars if mid_closes[0] > 0 else 0
            mid_slope_norm = mid_slope / mid_closes[0] if mid_closes[0] > 0 else 0
            if abs(mid_slope_norm) > self.mid_term_slope:
                mid_dir = 'up' if mid_slope_norm > 0 else 'down'
                # 强制覆盖为trending，跳过滞后逻辑
                if self.regime != 'micro_trending':
                    self.regime = 'micro_trending'
                    self._last_regime_change_time = now_ts
                self.detail = f'[中期强制] trending {mid_dir} slope={mid_slope_norm:.5f}(>{self.mid_term_slope})'
                return

        if self.regime == 'micro_choppy':
            # 从choppy切换到trending: 需要高门槛 (>0.7)
            if self._trending_score > 0.7 and time_since_change > cooldown_sec:
                self.regime = 'micro_trending'
                self._last_regime_change_time = now_ts
                self.detail = f'[切换] trending score={self._trending_score:.2f} > 0.7'
            else:
                self.detail = f'choppy trending={self._trending_score:.2f}(<0.7)'
        elif self.regime == 'micro_trending':
            # 从trending切换到choppy: 需要低门槛 (<0.3)
            if self._trending_score < 0.3 and time_since_change > cooldown_sec:
                self.regime = 'micro_choppy'
                self._last_regime_change_time = now_ts
                self.detail = f'[切换] choppy trending={self._trending_score:.2f} < 0.3'
            else:
                self.detail = f'trending trending={self._trending_score:.2f}(>0.3)'
        else:
            # micro_neutral: 首次判断或无明确状态
            if self._trending_score > 0.7:
                self.regime = 'micro_trending'
                self._last_regime_change_time = now_ts
                self.detail = f'[初始] trending score={self._trending_score:.2f}'
            elif self._trending_score < 0.3:
                self.regime = 'micro_choppy'
                self._last_regime_change_time = now_ts
                self.detail = f'[初始] choppy score={self._trending_score:.2f}'
            else:
                self.regime = 'micro_neutral'
                self.detail = f'neutral score={self._trending_score:.2f}'

    def get_regime(self):
        """返回当前微状态"""
        return self.regime, self.detail

    def reset(self):
        """日初重置"""
        self._atr_cache = []
        self._vol_cache = []
        self.regime = 'micro_neutral'
        self.detail = ''
        self._bars_since_start = 0


class QQQLiveTrader:
    def __init__(self, config=None):
        self.cfg = config or CONFIG
        self._start_time = time.time()  # v5.2: 启动时间戳（用于uptime计算）
        self._warmup_complete = False  # [V10.4 PATCH C] 预热标记
        self.running = False
        self.position = None
        self.trades_today = []
        self.daily_pnl = 0
        self.kline_buffer = []       # 1分钟K线缓冲
        self.one_min_candles = []    # 1分钟K线（直接用于信号检测）
        self.current_date = None
        self.daily_signals = 0       # 今日已触发信号数

        # 技术指标
        self.close_history = []      # 收盘价历史（计算SMA）
        self.volume_history = []     # 成交量历史（计算均量）
        self.consecutive_losses = 0  # 连续亏损次数
        self.cooldown_remaining = 0  # 冷却剩余次数
        self.last_loss_dir = None    # 最近一次亏损的方向（'call'或'put'），冷却期间允许反向
        self.current_price = 0       # 当前正股价格
        self.actual_capital = self.cfg['capital']  # 实际资金（_execute_trade中更新）

        # [v7.4] 固定张数模式状态
        self._daily_open_contracts = 0       # 日累计开仓张数
        self._breaker_until = None           # 熔断到期时间
        self._breaker_active = False         # 熔断激活
        # API限频保护
        self._last_sync_orders_time = 0      # 上次同步订单时间戳
        self._sync_orders_interval = 30      # 同步最小间隔(秒)

        # 初始化其他变量
        self._init_vars()

        # v6.2 FilterEngine
        self.engine = FilterEngine(self.cfg)

        # v6.4 MicroRegimeDetector
        self.micro_regime = MicroRegimeDetector(self.cfg)

        # Alpha v2: 蓄力-爆发双引擎 (v7.0)
        alpha_cfg = self.cfg.get('alpha_v2', {})
        self._alpha_v2_enabled = alpha_cfg.get('enable_two_stage_entry', False)
        self._alpha_fallback = alpha_cfg.get('fallback_mode', 'legacy')
        self._compression_engine = None
        self._trigger_detector = None
        self._lead_score = 0.0
        self._lead_score_breakdown = {}
        self._setup_armed = False
        self._last_setup_eval_time = 0
        self._missed_opportunity_count = 0
        self._missed_details = []
        if _HAS_ALPHA_V2 and self._alpha_v2_enabled:
            try:
                self._compression_engine = CompressionEngine(
                    contraction_threshold=alpha_cfg.get('compression_threshold', 75.0)
                )
                self._trigger_detector = TriggerDetector(
                    acceleration_window=alpha_cfg.get('trigger_acceleration_window', 3),
                    volume_burst_mult=alpha_cfg.get('trigger_volume_burst_mult', 3.0),
                    cooldown_seconds=alpha_cfg.get('trigger_cooldown_seconds', 30),
                )
                self._log(f"[Alpha v2] 双引擎已初始化 compression_threshold={alpha_cfg.get('compression_threshold',75)} lead_score_min={alpha_cfg.get('lead_score_min',70)} fallback={self._alpha_fallback}")
            except Exception as e:
                self._log(f"[Alpha v2] 初始化失败: {e}")

        # [PATCH V10.1] Module 4: 结构突破引擎
        self._structure_engine = None
        self._structure_engine_enabled = alpha_cfg.get('enable_structure_engine', True)
        if _HAS_ALPHA_V2 and self._structure_engine_enabled:
            try:
                self._structure_engine = StructureBreakoutEngine()
                self._log(f"[PATCH V10.1] 结构突破引擎已初始化")
            except Exception as e:
                self._log(f"[PATCH V10.1] 结构突破引擎初始化失败: {e}")

        # [PATCH V10.1] V10.1 模块开关
        self._enable_strike_filter = alpha_cfg.get('enable_strike_filter', True)
        self._enable_momentum_exhaustion = alpha_cfg.get('enable_momentum_exhaustion', True)
        self._enable_trend_bias_filter = alpha_cfg.get('enable_trend_bias_filter', True)

        # PA-Strategy v1.1 子策略
        self.pa_engine = None
        self._init_pa_engine()
        self.iron_engine = None
        self._init_iron_engine()

        # v6.4 1DTE子系统
        self.one_dte_sig = OneDTESignalGenerator(self.cfg) if OneDTESignalGenerator else None
        self.one_dte_mgr = OneDTEPositionManager(self.cfg) if OneDTEPositionManager else None
        self.one_dte_position = None  # 1DTE持仓状态

        # 初始化长桥连接（延迟到 start() 执行，防 __init__ 阻塞整个线程）
        self._lb_broker = None
        self.quote_ctx = None
        self.trade_ctx = None

        # v8.0: 异步SDK调用层（核心重构 - 主循环永不阻塞）
        self._sdk_worker = SDKWorker(max_workers=4)
        self._pending_orders: dict = {}       # {task_id: {task, signal_data, symbol, status}}
        self._pending_close: dict = {}         # {task_id: {reason, position}}
        self._pending_quote_signals: dict = {}  # {symbol: signal_data} 等待报价的信号
        self._quote_cache = CacheManager(ttl_seconds=2.0)
        self._quote_tasks: dict = {}            # {symbol: task_id} 防重复请求
        self._position_sync_task_id = None
        self._last_position_sync_time = 0.0
        self._order_status_tasks: dict = {}     # {order_id: task_id}

        # Phase 2: 更新 LongBridge broker 上下文
        if self._lb_broker and self.quote_ctx and self.trade_ctx:
            try:
                self._lb_broker.update_context(self.quote_ctx, self.trade_ctx)
                self._lb_broker.connected = True
            except Exception:
                pass

        # v6.4 前置信号状态变量
        self.pre_breakout_count = 0        # 今日前置信号触发次数
        self.pre_breakout_position = None   # 前置信号持仓（独立管理）
        self.scale_in_done = False           # 今日是否已加仓
        self._last_tick_prices = []          # 最近tick价格缓存（用于动量判断）

        # V5.3.1 慢趋势自适应子系统
        self.slow_trend_active = False
        self.slow_trend_direction = None        # 'up' / 'down' / None
        self.slow_trend_activation_time = None   # 激活时间戳
        self.slow_trend_trade_count = 0          # 今日慢趋势交易次数
        self.slow_trend_consecutive_losses = 0   # 慢趋势连续亏损次数
        self._slow_trend_activation_price = 0    # 激活时的价格（用于方向偏差退出）
        self._slow_trend_cfg = self.cfg.get('signal', {}).get('slow_trend', {})
        self._dynamic_threshold_cfg = self.cfg.get('signal', {}).get('dynamic_threshold', {})

        # V5.2 宏观情绪状态
        self.wss = None                      # Weighted Sentiment Score [-1, 1]
        self._macro_snapshot = None          # 开盘快照原始数据
        self._macro_cfg = self.cfg.get('macro_sentiment', {})  # 宏观情绪配置

        # ===== Phase 1: 新增模块初始化（旁路增强） =====
        # 数据采集器
        self._data_fetcher = None
        if _HAS_DATA_FETCHER:
            try:
                self._data_fetcher = DataFetcher()
                self._log("[Phase1] DataFetcher 已初始化")
            except Exception as e:
                self._log(f"[Phase1] DataFetcher 初始化失败: {e}")

        # 实时监控
        self._live_monitor = None
        if _HAS_LIVE_MONITOR:
            try:
                self._live_monitor = LiveMonitor({
                    'initial_capital': self.cfg.get('capital', 100000),
                    'eval_interval_seconds': 30,
                })
                self._log("[Phase1] LiveMonitor 已初始化")
            except Exception as e:
                self._log(f"[Phase1] LiveMonitor 初始化失败: {e}")

        # 绩效分析
        self._perf_analyzer = None
        self._report_gen = None
        if _HAS_PERF_ANALYZER:
            try:
                self._perf_analyzer = PerformanceAnalyzer(
                    initial_capital=self.cfg.get('capital', 100000)
                )
                self._report_gen = ReportGenerator(self._perf_analyzer)
                self._log("[Phase1] PerformanceAnalyzer 已初始化")
            except Exception as e:
                self._log(f"[Phase1] PerformanceAnalyzer 初始化失败: {e}")

        # 健康检查
        self._health_checker = None
        if _HAS_DEVOPS:
            try:
                self._health_checker = HealthChecker()
                self._log("[Phase1] HealthChecker 已初始化")
            except Exception as e:
                self._log(f"[Phase1] HealthChecker 初始化失败: {e}")

        # Phase 2: 交易执行器
        self._executor = None
        self._lb_broker = None
        if _HAS_EXECUTOR:
            try:
                self._lb_broker = LongBridgeBroker()
                self._executor = TradeExecutor({
                    'order_timeout_seconds': 300,
                })
                self._executor._brokers['longbridge'] = self._lb_broker
                self._executor._active_broker = self._lb_broker
                self._log("[Phase2] TradeExecutor 已初始化")
            except Exception as e:
                self._log(f"[Phase2] TradeExecutor 初始化失败: {e}")

        # V5.3 P1-A: 期权情绪过滤器
        self._sentiment_reader = None
        self._sentiment_thresholds = None
        if self.cfg.get('sentiment_filter_enabled', False):
            try:
                from sentiment_reader import SentimentReader
                self._sentiment_reader = SentimentReader()
                self._sentiment_reader.load()
                self._sentiment_thresholds = self._sentiment_reader.get_threshold_adjustments()
                print(f"  [OK] 期权情绪: {self._sentiment_thresholds['description']} (CALL>={self._sentiment_thresholds['long_threshold']}, PUT>={self._sentiment_thresholds['short_threshold']})")
            except Exception as e:
                print(f"  [WARN] 情绪过滤器加载失败: {e}")

    def _calc_rsi(self, period=14):
        """计算RSI指标（增量Wilder平滑法）
        
        维护增量状态：_rsi_avg_gain / _rsi_avg_loss / _rsi_prev_close
        每根K线只需 O(1) 更新，不再遍历整个历史。
        """
        ch = self.close_history
        if len(ch) < period + 1:
            return 50  # 数据不足返回中性值

        current_close = ch[-1]

        # 首次初始化：用前 period+1 个数据点计算初始 avg_gain/avg_loss
        if not self._rsi_initialized or self._rsi_avg_gain is None:
            deltas = [ch[i] - ch[i-1] for i in range(1, min(period + 1, len(ch)))]
            gains = [max(d, 0) for d in deltas]
            losses = [max(-d, 0) for d in deltas]
            self._rsi_avg_gain = sum(gains) / period if gains else 0
            self._rsi_avg_loss = sum(losses) / period if losses else 0
            self._rsi_prev_close = ch[min(period, len(ch) - 1)]
            self._rsi_initialized = True
        else:
            # 增量更新：用上一根收盘价计算变化量
            delta = current_close - self._rsi_prev_close
            gain = max(delta, 0)
            loss = max(-delta, 0)
            # Wilder 平滑：(prev * (period-1) + current) / period
            self._rsi_avg_gain = (self._rsi_avg_gain * (period - 1) + gain) / period
            self._rsi_avg_loss = (self._rsi_avg_loss * (period - 1) + loss) / period

        self._rsi_prev_close = current_close

        if self._rsi_avg_loss == 0:
            return 100
        rs = self._rsi_avg_gain / self._rsi_avg_loss
        return 100 - (100 / (1 + rs))

    def _init_pa_engine(self):
        """初始化 PA-Strategy 子策略引擎"""
        try:
            from src.pa_strategy import PAEngine
            pa_raw = self.cfg.get('pa_strategy', {})
            if pa_raw.get('enabled', False):
                self.pa_engine = PAEngine(pa_raw, self)
                self._log(f"[PA] PA-Strategy v1.1 已启用")
            else:
                self._log(f"[PA] PA-Strategy 未启用 (pa_strategy.enabled=false)")
        except Exception as e:
            self._log(f"[PA] PA-Strategy 加载失败: {e}")
            self.pa_engine = None

    def _init_iron_engine(self):
        """Initialize TrendIronRule sub-strategy engine"""
        try:
            from src.trend_iron_rule import IronEngine
            iron_raw = self.cfg.get('trend_iron_rule', {})
            if iron_raw.get('enabled', False):
                self.iron_engine = IronEngine(iron_raw, self)
                self._log('[IRON] TrendIronRule engine started')
            else:
                self._log('[IRON] TrendIronRule not enabled')
        except Exception as e:
            self._log(f'[IRON] TrendIronRule init failed: {e}')
            self.iron_engine = None


    def _init_vars(self):
        """初始化实例变量（在_init_api之后调用）"""
        # 衰竭反转追踪
        self.session_high = 0        # 当日最高价
        self.session_low = 999999    # 当日最低价
        self.reversal_fired = False  # 今日是否已触发过反转信号

        # CSV文件路径（与脚本同目录）
        script_dir = str(_app_dir())
        self.csv_path = os.path.join(script_dir, 'today.csv')
        self.csv_initialized = False
        self._last_position_verify = 0  # 上次持仓验证时间戳

        # 共享状态文件（供trader_web.py读取）
        self.state_path = os.path.join(script_dir, 'state.json')

        # 信号过滤状态（实时同步给Web）
        self.filter_status = {
            'sma20': {'ok': None, 'val': '--', 'detail': '--'},
            'sma50': {'ok': None, 'val': '--', 'detail': '--'},
            'volume': {'ok': None, 'val': '--', 'detail': '--'},
            'momentum': {'ok': None, 'val': '--', 'detail': '--'},
            'body': {'ok': None, 'val': '--', 'detail': '--'},
            'price_pos': {'ok': None, 'val': '--', 'detail': '--'},
            'trend': {'ok': None, 'val': '--', 'detail': '--'},
            'vwap': {'ok': None, 'val': '--', 'detail': '--'},
            'macd': {'ok': None, 'val': '--', 'detail': '--'},
            'dir': '', 'mode': '', 'price': '--', 'all_ok': False,
        }
        self.current_signal = None
        self._missing_position_count = 0  # 长桥持仓未找到计数器（连续3次才清空）
        self._lb_pos_cache = 0            # 长桥持仓缓存
        self._lb_pos_cache_time = 0       # 缓存时间戳
        # V5.3 深度优化: 三级RLock锁机制
        self._signal_lock = threading.RLock()   # L1: 信号锁（保护信号检测入口）
        self._trade_lock = threading.RLock()    # L2: 交易锁（保护开仓/平仓互斥）
        self._state_lock = threading.RLock()    # L3: 状态锁（保护状态文件写入）
        self._trading_lock = False              # 保留旧标记（兼容）

        # 实时事件日志（供仪表盘读取）
        self.events = []  # [{'time': 'HH:MM:SS', 'msg': '...', 'tag': 'info/signal/trade/error'}]

        # ===== Tick实时价格缓存（用于PnL监控）=====
        self._tick_price_cache = {}  # {opt_symbol: {'price': float, 'time': timestamp}}
        self._tick_price_lock = False  # 防止重复订阅
        self._pnl_stop_loss_fired = False  # 0DTE实时止损防重复触发
        self._1dte_pnl_stop_loss_fired = False  # 1DTE实时止损防重复触发
        self._consecutive_bad_ticks = 0   # v8.0.1: 坏tick连续计数（二次确认机制）

        # v9.0: 动态利润保护 + 超紧初始止损
        self._entry_time = None              # 开仓时间戳
        self._peak_pnl_pct = 0.0             # 历史最大盈利（小数，如0.30=30%）
        self._peak_pnl_timestamp = None      # 峰值达到时间
        self._profit_surge_armed = False     # 是否激活利润激增保护
        self._early_stop_triggered = False   # 早期硬止损已触发（防重复）

        # [DIAG OPT] 快速止盈增强: P&L历史记录(用于脉冲止盈的1分钟增量检测)
        self._pnl_history = []  # [(timestamp, pnl_pct), ...] 每5秒记录一次

        # ===== L1/L2/L3 方向一致性控制 =====
        self._recent_trades_dir = []      # 最近N笔交易方向 ['call','put','call',...]

        # V5.3 P2: 实时触发冷却
        self._last_rt_signal_time = {}  # {direction: timestamp} 同方向30秒冷却

        # ===== RSI 增量计算状态 =====
        self._rsi_avg_gain = None         # Wilder平滑平均涨幅
        self._rsi_avg_loss = None         # Wilder平滑平均跌幅
        self._rsi_prev_close = None       # 上一根K线收盘价
        self._rsi_initialized = False     # RSI是否已完成初始计算
        self._recent_trades_pnl = []      # 最近N笔交易盈亏 [100, -200, ...]
        self._last_trade_close_time = 0   # 上笔平仓时间戳（用于L2翻转冷却）
        self._last_trade_dir = None       # 上笔交易方向 'call'/'put'
        self._consecutive_dir_losses = 0  # 同方向连续亏损次数
        self.daily_total_fee = 0.0  # [fee-opt] 日手续费累计
        self._daily_dir_losses = {'call': 0, 'put': 0}  # 今日各方向亏损次数
        self._closing_lock = False  # 平仓防重入锁
        # [DIAG OPT] Modification 2: 当前趋势方向（用于逆势持仓强制平仓）
        self.current_trend = None  # 'up' / 'down' / None

        # ===== [SYM-LOCK] 行权价连亏止损锁定 =====
        self._symbol_loss_count = {}        # {opt_symbol: consecutive_losses}
        self._symbol_lock_until = {}        # {opt_symbol: datetime}
        self._symbol_lock_duration = 30     # 锁定分钟数

    def _add_event(self, msg, tag='info'):
        """添加实时事件（写入state.json供仪表盘显示，同时打印到控制台）"""
        ts = datetime.now().strftime('%H:%M:%S')
        self.events.append({'time': ts, 'msg': msg, 'tag': str(tag) if not isinstance(tag, str) else tag})
        if len(self.events) > 100:
            self.events = self.events[-100:]
        # 同时打印到控制台（带tag前缀）
        if isinstance(tag, str):
            tag_prefix = {'signal': '[信号]', 'trade': '[交易]', 'error': '[错误]', 'engine': '[引擎]', 'info': '[信息]'}.get(tag, '[信息]')
        else:
            tag_prefix = '[信息]'
        print(f"{tag_prefix} {msg}")

    def _log(self, msg):
        """简单日志打印"""
        print(msg)

    def _record_trade_result(self, direction, pnl_usd):
        """记录交易结果（用于L1/L2/L3方向一致性控制）"""
        self._recent_trades_dir.append(direction)
        self._recent_trades_pnl.append(pnl_usd)
        # 只保留最近10笔
        if len(self._recent_trades_dir) > 10:
            self._recent_trades_dir = self._recent_trades_dir[-10:]
            self._recent_trades_pnl = self._recent_trades_pnl[-10:]
        # 更新方向连续亏损计数
        if pnl_usd < 0:
            if self._last_trade_dir == direction:
                self._consecutive_dir_losses += 1
            else:
                self._consecutive_dir_losses = 1
            self._daily_dir_losses[direction] = self._daily_dir_losses.get(direction, 0) + 1
        else:
            self._consecutive_dir_losses = 0
        self._last_trade_dir = direction
        self._last_trade_close_time = time.time()

    def _check_direction_consistency(self, sig_dir):
        """
        L1/L2/L3 方向一致性控制。
        返回: (allowed: bool, reason: str, pos_mult: float)
          - allowed: 是否允许开仓
          - reason: 拒绝原因（allowed=False时）
          - pos_mult: 仓位倍数（allowed=True时，0.0~1.0）
        """
        if not self._recent_trades_dir:
            return True, '', 1.0  # 无历史记录，正常开仓

        last_dir = self._last_trade_dir
        last_pnl = self._recent_trades_pnl[-1] if self._recent_trades_pnl else 0
        n_recent = len(self._recent_trades_dir)

        # ===== L2: 翻转冷却 =====
        # 如果上一笔交易方向与当前信号方向相反，且上一笔亏损，强制冷却
        if last_dir and last_dir != sig_dir and last_pnl < 0:
            flip_cooldown = self.cfg.get('flip_cooldown_seconds', 120)  # 默认2分钟
            elapsed = time.time() - self._last_trade_close_time
            if elapsed < flip_cooldown:
                remaining = flip_cooldown - elapsed
                return False, f'翻转冷却(亏{last_dir}后开{sig_dir}，需等{remaining:.0f}s)', 0

        # ===== L1: 方向偏好（连续亏损后反向需要更强确认）=====
        if self._consecutive_dir_losses >= 2 and sig_dir != last_dir:
            # 连续亏2笔同方向后，反向信号需要preloaded全部通过（而不是放宽）
            # 提高preloaded_pass要求
            pass_count = self.cfg.get('flip_strong_confirm', 4)  # 默认需要4/6通过
            # 这个检查在_check_breakout中通过提高preloaded_pass实现
            # 这里只返回一个标记，让_check_breakout使用更高的阈值
            return True, '', 0.6  # 仓位降到60%

        # ===== L3: 同方向连续亏损 → 递减仓位 =====
        if sig_dir == last_dir and self._consecutive_dir_losses >= 1:
            # 同方向连亏：每亏一笔，仓位减半，最低20%
            decay = self.cfg.get('dir_loss_pos_decay', 0.5)
            min_mult = self.cfg.get('dir_loss_min_mult', 0.2)
            pos_mult = max(min_mult, decay ** self._consecutive_dir_losses)
            return True, '', pos_mult

        # ===== 检查最近N笔同方向的胜率 =====
        lookback_n = self.cfg.get('dir_consistency_lookback', 5)
        recent_n = self._recent_trades_dir[-lookback_n:]
        recent_pnl_n = self._recent_trades_pnl[-lookback_n:]
        same_dir_trades = [(d, p) for d, p in zip(recent_n, recent_pnl_n) if d == sig_dir]
        if len(same_dir_trades) >= 3:
            same_dir_wins = sum(1 for _, p in same_dir_trades if p > 0)
            same_dir_wr = same_dir_wins / len(same_dir_trades)
            if same_dir_wr < 0.2:  # 同方向胜率 < 20%
                return False, f'{sig_dir}方向近期胜率过低({same_dir_wr:.0%}/{len(same_dir_trades)}笔)', 0

        return True, '', 1.0

    def _write_csv(self, candle):
        """写入K线数据到today.csv（供cron监控读取）"""
        try:
            if not self.csv_initialized:
                # 新的一天，写表头
                with open(self.csv_path, 'w', newline='', encoding='utf-8') as f:
                    f.write('timestamp,open,high,low,close,volume,turnover\n')
                self.csv_initialized = True
            # 追加K线数据
            with open(self.csv_path, 'a', newline='', encoding='utf-8') as f:
                ts = candle['time'].strftime('%Y-%m-%d %H:%M:%S')
                f.write(f"{ts},{candle['open']},{candle['high']},{candle['low']},"
                        f"{candle['close']},{candle['volume']},{candle.get('turnover', 0)}\n")
        except Exception as e:
            print(f"  [WARN][X] CSV写入失败: {e}")

    def _save_state(self):
        """保存状态到state.json（L3状态锁保护）"""
        if not self._state_lock.acquire(timeout=0.1):
            return
        try:
            self._save_state_inner()
        finally:
            self._state_lock.release()

    def _save_state_inner(self):
        """保存状态（内部实现）"""
        try:
            import json
            now_ts = time.time()
            uptime = now_ts - self._start_time if hasattr(self, '_start_time') and self._start_time else 0
            state = {
                'connected': True,
                'running': self.running,
                'current_price': self.current_price,
                'position': None,
                'trades_today': [],
                'daily_pnl': self.daily_pnl,
                'filter_status': self.filter_status,
                'current_signal': self.current_signal,
                'session_high': self.session_high,
                'session_low': self.session_low if self.session_low < 999999 else 0,
                'candle_count': len(self.one_min_candles),
                'updated': datetime.now().strftime('%H:%M:%S'),
                'events': self.events[-30:],
                'micro_regime': micro_reg if 'micro_reg' in dir() else 'micro_neutral',
                'pre_breakout_count': self.pre_breakout_count,
                'has_pre_breakout_pos': self.pre_breakout_position is not None,
                # V5.2 宏观情绪
                'wss': round(self.wss, 3) if self.wss is not None else None,
                'macro_enabled': self._macro_cfg.get('enabled', False),
                # v5.2 监控字段
                'heartbeat': now_ts,
                'heartbeat_dt': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'uptime_seconds': round(uptime),
                'threads': self.get_thread_status(),
            }
            if self.position:
                # v6.4.1: 完整序列化所有字段，防止进程重启后丢失关键数据
                pos = self.position
                state['position'] = {
                    'dir': pos.get('dir', ''),
                    'entry_price': pos.get('entry_price', 0),
                    'opt_symbol': pos.get('opt_symbol', ''),
                    'entry_opt_price': pos.get('entry_opt_price'),
                    'qty': pos.get('qty', pos.get('contracts', 0) * self.cfg.get('contract_multiplier', 100)),
                    'contracts': pos.get('contracts', 0),
                    'reason': pos.get('reason', ''),
                    'stock_peak': pos.get('stock_peak', 0),
                    'half_closed': pos.get('half_closed', False),
                    'half_closed_max_pct': pos.get('half_closed_max_pct', 0.0),
                    'max_pnl_pct': pos.get('max_pnl_pct', 0),
                    'sl_pct': pos.get('sl_pct', self.cfg.get('sl', 0.25)),
                    'tp_pct': pos.get('tp_pct', self.cfg.get('tp', 0.3)),
                    'tp_partial_pct': pos.get('tp_partial_pct', 1.00),
                    'timeout_bars': pos.get('timeout_bars', 10),
                    'regime': pos.get('regime', 'neutral'),
                    'stop_status': pos.get('stop_status', 'active'),
                    'order_status': pos.get('order_status', 'filled'),
                    'signal_type': pos.get('signal_type', 'breakout'),
                    'score': pos.get('score', 0),
                    'is_slow_trend': pos.get('is_slow_trend', False),
                    'order_id': pos.get('order_id', ''),
                    'entry_bar': pos.get('entry_bar', 0),
                    'entry_bar_low': pos.get('entry_bar_low', 0),
                    'entry_bar_high': pos.get('entry_bar_high', 0),
                    'peak_opt_pnl': pos.get('peak_opt_pnl', 0),
                    'scale_in_done': pos.get('scale_in_done', self.scale_in_done),
                }
                # 序列化 datetime 字段
                entry_time = pos.get('entry_time')
                if isinstance(entry_time, datetime):
                    state['position']['entry_time'] = entry_time.strftime('%Y-%m-%d %H:%M:%S')
            for t in self.trades_today:
                state['trades_today'].append({
                    'time': t.get('time', ''),
                    'dir': t.get('dir', ''),
                    'entry_price': t.get('entry_price', 0),
                    'exit_price': t.get('exit_opt_price') or t.get('exit_price', 0),
                    'contracts': t.get('contracts', 0),
                    'pnl_pct': t.get('pnl_pct', 0),
                    'pnl_usd': t.get('pnl_usd', 0),
                    'reason': t.get('reason', ''),
                    'exit_reason': t.get('exit_reason', ''),
                    'result': t.get('result', '') or ('win' if t.get('pnl_pct', 0) > 0 else 'lose' if t.get('pnl_pct', 0) < 0 else ''),
                    'opt_symbol': t.get('opt_symbol', ''),
                })
            tmp_path = self.state_path + '.tmp'
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(state, f, ensure_ascii=False, indent=2, default=_json_default)
            try:
                os.replace(tmp_path, self.state_path)  # 原子替换
            except OSError:
                # Windows 兼容: 目标文件可能被锁定，先删除再重命名
                try:
                    if os.path.exists(self.state_path):
                        os.remove(self.state_path)
                    os.rename(tmp_path, self.state_path)
                except OSError as rename_err:
                    print(f"  [WARN][X] 状态保存失败: {rename_err}")

            # [FIX 2026-08-07] 保存成功后同步备份 state.json.bak，防止误删后无法恢复
            try:
                import shutil
                if os.path.exists(self.state_path):
                    shutil.copy2(self.state_path, self.state_path + '.bak')
            except Exception as _bak_save_err:
                print(f"  [WARN][X] state.json 备份写入失败: {_bak_save_err}")

            # PA-Strategy 状态持久化
            if self.pa_engine:
                try:
                    pa_state_path = os.path.join(os.path.dirname(self.state_path), 'pa_state.json')
                    pa_data = self.pa_engine.get_state()
                    with open(pa_state_path, 'w', encoding='utf-8') as f:
                        json.dump(pa_data, f, ensure_ascii=False, indent=2, default=_json_default)
                except Exception as e:
                    print(f"  [PA] 状态保存失败: {e}")

            # Phase 1: 监控数据写入 state.json
            if self._live_monitor:
                try:
                    pnl_snap = self._live_monitor.pnl.get_snapshot()
                    greek_exp = self._live_monitor.greeks.compute_exposure()
                    alert_stats = self._live_monitor.alerts.get_alert_stats()
                    state['monitor'] = {
                        'total_pnl': pnl_snap.total_pnl,
                        'realized_pnl': pnl_snap.realized_pnl,
                        'unrealized_pnl': pnl_snap.unrealized_pnl,
                        'daily_pnl_pct': pnl_snap.daily_pnl_pct,
                        'max_drawdown': pnl_snap.max_drawdown,
                        'current_drawdown': pnl_snap.current_drawdown,
                        # Phase 3: Greek 敞口
                        'greek_exposure': {
                            'delta_usd': greek_exp.delta_exposure_usd,
                            'gamma_usd': greek_exp.gamma_exposure_usd,
                            'theta_daily': greek_exp.theta_decay_daily,
                            'vega': greek_exp.net_vega,
                            'vega_concentration': greek_exp.vega_concentration,
                        },
                        # Phase 3: 告警统计
                        'alert_stats': alert_stats,
                    }
                except Exception:
                    pass
            # Phase 1: 健康检查数据
            if self._health_checker:
                try:
                    import asyncio as _aio
                    _loop = _aio.new_event_loop()
                    health = _loop.run_until_complete(self._health_checker.run_all_checks())
                    _loop.close()
                    state['health'] = health.to_dict()
                except Exception:
                    pass
        except Exception as e:
            print(f"  [WARN][X] 状态保存失败: {e}")

    import os

    # 【全局统一配置】写死 .env 文件的绝对路径
    ENV_FILE_PATH = 'D:/.env'

    def _init_api(self):
        """初始化长桥API - 支持WSL和Windows"""
        self.quote_ctx = None
        self.trade_ctx = None
        try:
            # 统一从全局指定的路径读取
            if os.path.exists(ENV_FILE_PATH):
                with open(ENV_FILE_PATH, encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if line and '=' in line and not line.startswith('#'):
                            k, v = line.split('=', 1)
                            v = v.strip('"').strip("'")
                            if 'LONGPORT' in k or 'MINIMAX' in k:
                                os.environ[k] = v
                print(f"Loaded env from: {ENV_FILE_PATH}")
            else:
                print(f"[WARN][X] 未找到指定的配置文件: {ENV_FILE_PATH}")

            self.config = Config.from_apikey_env()
            print(self.config)
            self.quote_ctx = QuoteContext(self.config)
            self.trade_ctx = TradeContext(self.config)
            print("[OK] 长桥API连接成功")
            self._add_event("长桥API连接成功", "engine")
        except Exception as e:
            print(f"[FAIL] 长桥API连接失败: {e}")
            self._add_event(f"API连接失败: {e}", "error")
            import traceback
            traceback.print_exc()

    def _preload_history(self):
        """启动时预加载今日全部K线，并回放信号检测"""
        try:
            from longbridge.openapi import AdjustType
            count = 500  # 足够覆盖全天（09:30-15:50 ≈ 375根）
            print(f"[INBOX] 加载今日K线（最多{count}根）...", end=" ")
            candles = self.quote_ctx.candlesticks(
                self.cfg['symbol'], Period.Min_1, count,
                AdjustType.NoAdjust, TradeSessions.All
            )
            if not candles:
                print("无数据")
                return

            # 过滤出今天的K线（用美东时间判断交易日，c.timestamp是UTC需转ET）
            today_str = datetime.now(TZ_ET).strftime('%Y-%m-%d')
            today_candles = []
            for c in candles:
                # 将UTC时间戳转为美东时间再比较日期
                if hasattr(c.timestamp, 'astimezone'):
                    c_et = c.timestamp.astimezone(TZ_ET).strftime('%Y-%m-%d')
                else:
                    c_et = str(c.timestamp)[:10]  # fallback
                if c_et == today_str:
                    today_candles.append(c)

            if not today_candles:
                # 如果过滤后没有，用最后50根
                today_candles = candles[-50:]
                print(f"今日无数据，加载最近{len(today_candles)}根")
            else:
                print(f"今日{len(today_candles)}根")

            # 填充数据
            for c in today_candles:
                bar = {
                    'time': c.timestamp,
                    'open': float(c.open),
                    'high': float(c.high),
                    'low': float(c.low),
                    'close': float(c.close),
                    'volume': int(c.volume),
                }
                self.kline_buffer.append(bar)
                self.one_min_candles.append(bar)
                self.close_history.append(bar['close'])
                self.volume_history.append(bar['volume'])
                self.session_high = max(self.session_high, bar['high'])
                self.session_low = min(self.session_low, bar['low'])
                # v6.2 同步填充 FilterEngine
                bar_with_dir = dict(bar)
                bar_with_dir['body_pct'] = abs(bar['close'] - bar['open']) / bar['open'] * 100 if bar['open'] else 0
                bar_with_dir['dir'] = 1 if bar['close'] >= bar['open'] else -1
                self.engine.update(bar_with_dir)
                self._write_csv(bar)

            self.current_price = float(today_candles[-1].close)
            self.current_date = datetime.now(TZ_ET).strftime('%Y-%m-%d')

            sma = np.mean(self.close_history[-20:]) if len(self.close_history) >= 20 else 0
            vol_avg = np.mean(self.volume_history[-20:]) if len(self.volume_history) >= 20 else 0
            print(f"  [STAT] 价格${self.current_price:.2f} | SMA20:{sma:.2f} | 均量:{vol_avg:,.0f}")

            # ===== 检查长桥现有持仓，避免重复下单 =====
            print(f"  [X] 检查长桥持仓...")
            try:
                stock_positions = self.trade_ctx.stock_positions()
                has_position = False
                if stock_positions and hasattr(stock_positions, 'channels'):
                    for channel in stock_positions.channels:
                        if hasattr(channel, 'positions'):
                            for pos in channel.positions:
                                if hasattr(pos, 'symbol') and 'QQQ' in str(pos.symbol) and 'US' in str(pos.symbol):
                                    qty = int(getattr(pos, 'quantity', 0) or 0)
                                    if qty > 0:
                                        # 检查DTE：恢复0DTE+1DTE期权
                                        sym_str = str(pos.symbol)
                                        dte, exp_date = get_option_dte(sym_str)
                                        if dte < 0:
                                            print(f"  [WARN][X] 无法解析DTE: {sym_str}，跳过")
                                            continue
                                        has_position = True
                                        print(f"  [WARN][X] 发现长桥0DTE持仓: {pos.symbol} x {qty}张")
                                        # 获取期权当前价格（修复：不用cost_price，用实时quote）
                                        opt_cost = float(getattr(pos, 'cost_price', 0) or 0)
                                        # v6.5.1: 信任broker cost_price，只在明显不合理时修正
                                        if opt_cost > 200:
                                            try:
                                                opt_q = self.quote_ctx.quote([str(pos.symbol)])
                                                if opt_q and hasattr(opt_q[0], 'last_done') and opt_q[0].last_done > 0:
                                                    current_opt_price = float(opt_q[0].last_done)
                                                    if 0 < current_opt_price <= 200:
                                                        opt_cost = current_opt_price
                                                        print(f"  [STAT] 期权入场价修正: cost=${getattr(pos, 'cost_price', 0)}超出范围，用当前价${current_opt_price:.2f}")
                                            except:
                                                pass
                                        elif opt_cost < 0.01:
                                            opt_cost = 1.0
                                        # v6.5 fix: 最终防线 - QQQ期权价格不应超过$200
                                        if opt_cost > 200:
                                            print(f"  [FIX] 入场价${opt_cost:.2f}不合理(可能是正股价)，强制修正")
                                            opt_cost = 1.0
                                        self.position = {
                                            'order_id': 'restored',
                                            'dir': 'call' if 'C' in str(pos.symbol) else 'put',
                                            'entry_price': float(getattr(pos, 'cost_price', 0) or 0),
                                            'opt_symbol': str(pos.symbol),
                                            'entry_opt_price': opt_cost,
                                            'sl_pct': self.cfg['sl'],
                                            'tp_pct': self.cfg['tp'],
                                            'contracts': qty,
                                            'quantity': qty * self.cfg['contract_multiplier'],
                                            'entry_time': datetime.now(),
                                            'entry_bar': len(self.one_min_candles),
                                            'reason': '重启恢复持仓',
                                            'max_pnl_pct': 0,
                                            'peak_tick_price': 0,
                                            'half_closed': False,
                                            'half_closed_max_pct': 0.0,
                                            'order_status': 'restored',
                                        }
                                        print(f"  [OK] 已恢复内部持仓状态 (期权成本: ${opt_cost:.2f})")
                                        # 恢复后订阅期权tick
                                        self._subscribe_option_ticks()
                                        break
                        if has_position:
                            break
            except Exception as e:
                print(f"  [WARN][X] 检查持仓失败: {e}")

            # ===== 回放信号检测（仅在无持仓时）=====
            if len(self.one_min_candles) >= self.cfg['lookback'] + 1:
                last_bar = {
                    'time': today_candles[-1].timestamp,
                    'open': float(today_candles[-1].open),
                    'high': float(today_candles[-1].high),
                    'low': float(today_candles[-1].low),
                    'close': float(today_candles[-1].close),
                    'volume': int(today_candles[-1].volume),
                }
                # 用最后一根K线的时间算美东分钟数
                ts = today_candles[-1].timestamp
                if hasattr(ts, 'astimezone'):
                    et = ts.astimezone(TZ_ET)
                else:
                    et = datetime.now().astimezone(TZ_ET)
                cur_min = et.hour * 60 + et.minute
                print(f"  [X] 回放信号检测（美东{et.strftime('%H:%M')}）...")
                
                # 只在无持仓时检测信号，有持仓则跳过
                if not self.position:
                    self._check_breakout(last_bar, cur_min)
                    if not self.position:
                        self._check_reversal(last_bar, cur_min)
                else:
                    print(f"  [X] 已有持仓，跳过信号检测")
                
                print(f"  [OK] 回放完成 | 过滤状态已更新")
            else:
                print(f"  [X] K线不足{self.cfg['lookback']+1}根，跳过回放")

        except Exception as e:
            print(f"[WARN][X] 预加载失败: {e}（不影响正常运行）")

    def _startup_position_sync(self):
        """启动时强制仓位同步（以broker为准）

        流程：
        1. 查询broker所有QQQ期权持仓
        2. 与内部self.position对比
        3. 数量不一致 → 以broker为准同步
        4. broker有但内部无 → 恢复持仓
        5. 内部有但broker无 → 连续验证后清除
        """
        try:
            stock_positions = self.trade_ctx.stock_positions()
            if not stock_positions or not hasattr(stock_positions, 'channels'):
                print("  [WARN][X] 启动同步: 无法查询broker持仓")
                return

            broker_positions = {}  # symbol -> {qty, cost, dte}
            for channel in stock_positions.channels:
                if not hasattr(channel, 'positions'):
                    continue
                for pos in channel.positions:
                    symbol = str(getattr(pos, 'symbol', ''))
                    qty = int(getattr(pos, 'quantity', 0) or 0)
                    cost = float(getattr(pos, 'cost_price', 0) or 0)
                    if qty <= 0:
                        continue
                    if 'QQQ' not in symbol or '.US' not in symbol:
                        continue
                    if 'C' not in symbol and 'P' not in symbol:
                        continue
                    dte, exp_date = get_option_dte(symbol)
                    if dte < 0:
                        continue  # 跳过已过期
                    # v6.5 fix: 验证cost_price合理性（长桥偶发返回正股价而非期权成本价）
                    if cost > 200:
                        try:
                            _q = self.quote_ctx.quote([symbol])
                            if _q and hasattr(_q[0], 'last_done') and _q[0].last_done > 0:
                                _cur = float(_q[0].last_done)
                                if _cur > 0 and cost > _cur * 2:
                                    print(f"  [FIX] broker成本${cost:.2f}异常(可能是正股价)，改用当前价${_cur:.2f}")
                                    cost = _cur
                        except Exception:
                            pass
                    broker_positions[symbol] = {'qty': qty, 'cost': cost, 'dte': dte}

            if not broker_positions:
                if self.position:
                    # 内部有持仓但broker无 → 需要验证（可能是网络延迟）
                    print(f"  [WARN][X] 启动同步: 内部有持仓 {self.position['opt_symbol']} 但broker无持仓")
                    print(f"  [X] 将在运行时通过 _sync_verify_position 持续验证")
                else:
                    print(f"  [OK] 启动同步: 无持仓")
                return

            print(f"  [STAT] 启动同步: broker有 {len(broker_positions)} 个期权持仓")
            for sym, info in broker_positions.items():
                print(f"    - {sym}: {info['qty']}张, 成本${info['cost']:.2f}, DTE={info['dte']}")

            if not self.position:
                # 内部无持仓，从broker恢复第一个（系统只支持单持仓）
                # 优先恢复DTE最小的（最紧迫的）
                sorted_syms = sorted(broker_positions.keys(), key=lambda s: broker_positions[s]['dte'])
                sym = sorted_syms[0]
                info = broker_positions[sym]

                # 获取当前期权报价
                has_quote = False
                try:
                    opt_quotes = self.quote_ctx.quote([sym])
                    if opt_quotes and hasattr(opt_quotes[0], 'last_done') and opt_quotes[0].last_done > 0:
                        current_price = float(opt_quotes[0].last_done)
                        has_quote = True
                    else:
                        current_price = info['cost'] if info['cost'] > 0 else 1.0
                except:
                    current_price = info['cost'] if info['cost'] > 0 else 1.0

                cost = info['cost'] if info['cost'] > 0 else current_price
                # v6.5.1: 不再用 quote API 对比修正入场价（API可能返回正股价而非期权价）
                # 只在明显不合理时修正：超出 QQQ 期权合理范围 ($0.01 ~ $200)
                if cost > 200:
                    print(f"  [STAT] 启动同步入场价修正: broker成本${cost:.2f}超出期权合理范围")
                    cost = current_price if 0 < current_price <= 200 else 1.0
                elif cost < 0.01:
                    cost = current_price if current_price > 0 else 1.0
                pnl_pct = (current_price - cost) / cost * 100 if cost > 0 else 0

                self.position = {
                    'order_id': 'startup_sync',
                    'dir': 'call' if 'C' in sym else 'put',
                    'entry_price': cost,
                    'opt_symbol': sym,
                    'entry_opt_price': cost,
                    'sl_pct': self.cfg['sl'],
                    'tp_pct': self.cfg['tp'],
                    'contracts': info['qty'],
                    'quantity': info['qty'] * self.cfg['contract_multiplier'],
                    'entry_time': datetime.now(),
                    'entry_bar': len(self.one_min_candles),
                    'reason': f'启动同步(DTE={info["dte"]})',
                    'max_pnl_pct': pnl_pct,
                    'half_closed': False,
                    'half_closed_max_pct': 0.0,
                    'order_status': 'synced',
                    'tp_partial_pct': 1.00,
                    'timeout_bars': 10,
                    'regime': 'neutral',
                    'stock_peak': cost,
                    'peak_opt_pnl': 0,
                    'signal_type': 'startup_sync',
                    'score': 0,
                    'peak_tick_price': current_price,
                }
                self._save_state()
                self._subscribe_option_ticks()
                print(f"  [OK] 已恢复持仓: {sym} x{info['qty']}张, 成本${cost:.2f}, 盈亏{pnl_pct:+.1f}%")
                # 飞书通知：恢复持仓
                try:
                    self._notify_feishu(
                        f"[RESTORE] 恢复持仓: {'做多' if 'C' in sym else '做空'} {sym}\n"
                        f"张数: {info['qty']}张\n"
                        f"成本: ${cost:.2f}\n"
                        f"当前盈亏: {pnl_pct:+.1f}%\n"
                        f"原因: 启动同步(DTE={info['dte']})"
                    )
                except Exception as notify_e:
                    pass

                # 如果broker有多个持仓，提示剩余的
                if len(sorted_syms) > 1:
                    remaining = sorted_syms[1:]
                    print(f"  [WARN][X] broker还有 {len(remaining)} 个持仓未恢复: {', '.join(remaining)}")
            else:
                # 内部有持仓，检查是否一致
                internal_sym = self.position['opt_symbol']
                internal_qty = self.position['contracts']

                if internal_sym in broker_positions:
                    broker_qty = broker_positions[internal_sym]['qty']
                    if broker_qty != internal_qty:
                        print(f"  [WARN][X] 数量不一致! 内部:{internal_qty}张, broker:{broker_qty}张 → 以broker为准")
                        self.position['contracts'] = broker_qty
                        self.position['quantity'] = broker_qty * self.cfg['contract_multiplier']
                        self._save_state()
                        print(f"  [OK] 已同步为 {broker_qty} 张")
                    else:
                        print(f"  [OK] 持仓一致: {internal_sym} x{internal_qty}张")
                else:
                    # 内部持仓的合约不在broker中
                    print(f"  [WARN][X] 内部持仓 {internal_sym} 不在broker中!")
                    # 检查broker是否有其他QQQ期权
                    if broker_positions:
                        alt_sym = sorted_syms[0] if (sorted_syms := sorted(broker_positions.keys(), key=lambda s: broker_positions[s]['dte'])) else None
                        if alt_sym:
                            info = broker_positions[alt_sym]
                            print(f"  [LOOP] 切换到broker实际持仓: {alt_sym} x{info['qty']}张")
                            try:
                                opt_quotes = self.quote_ctx.quote([alt_sym])
                                current_price = float(opt_quotes[0].last_done) if opt_quotes and opt_quotes[0].last_done > 0 else info['cost']
                            except:
                                current_price = info['cost'] if info['cost'] > 0 else 1.0
                            cost = info['cost'] if info['cost'] > 0 else current_price
                            pnl_pct = (current_price - cost) / cost * 100 if cost > 0 else 0
                            self.position = {
                                'order_id': 'startup_sync',
                                'dir': 'call' if 'C' in alt_sym else 'put',
                                'entry_price': cost,
                                'opt_symbol': alt_sym,
                                'entry_opt_price': cost,
                                'sl_pct': self.cfg['sl'],
                                'tp_pct': self.cfg['tp'],
                                'contracts': info['qty'],
                                'quantity': info['qty'] * self.cfg['contract_multiplier'],
                                'entry_time': datetime.now(),
                                'entry_bar': len(self.one_min_candles),
                                'reason': f'启动同步-修正(DTE={info["dte"]})',
                                'max_pnl_pct': pnl_pct,
                                'half_closed': False,
                                'half_closed_max_pct': 0.0,
                                'order_status': 'synced',
                                'tp_partial_pct': 1.00,
                                'timeout_bars': 10,
                                'regime': 'neutral',
                                'stock_peak': cost,
                                'peak_opt_pnl': 0,
                                'signal_type': 'startup_sync',
                                'score': 0,
                                'peak_tick_price': cost,
                            }
                            self._save_state()
                            self._subscribe_option_ticks()
                            print(f"  [OK] 已切换持仓: {alt_sym} x{info['qty']}张, 成本${cost:.2f}, 盈亏{pnl_pct:+.1f}%")
                    else:
                        print(f"  [FAIL] broker无持仓，清除内部持仓")
                        self.position = None
                        self._save_state()

        except Exception as e:
            print(f"  [WARN][X] 启动仓位同步失败: {e}")
            import traceback
            traceback.print_exc()

        # 恢复峰值数据（max_pnl_pct, stock_peak）从state.json
        self._restore_peak_from_state()

        # PA-Strategy 状态恢复
        if self.pa_engine:
            try:
                import json
                pa_state_path = os.path.join(os.path.dirname(self.state_path), 'pa_state.json')
                if os.path.exists(pa_state_path):
                    with open(pa_state_path, encoding='utf-8') as f:
                        pa_data = json.load(f)
                    self.pa_engine.restore_state(pa_data)
            except Exception as e:
                print(f"  [PA] state restore failed: {e}")

            # TrendIronRule state restore
            if self.iron_engine:
                try:
                    iron_state_path = os.path.join(os.path.dirname(self.state_path), 'iron_state.json')
                    if os.path.exists(iron_state_path):
                        with open(iron_state_path, encoding='utf-8') as f:
                            iron_data = json.load(f)
                        self.iron_engine.restore_state(iron_data)
                except Exception as e:
                    print(f"  [IRON] state restore failed: {e}")

    def _periodic_position_sync(self):
        """每5秒同步持仓（以broker为准）"""
        try:
            stock_positions = _sdk_call_with_timeout(
                self.trade_ctx.stock_positions, timeout=10,
                call_name="periodic_pos_sync"
            )
            if not stock_positions or not hasattr(stock_positions, 'channels'):
                return

            broker_positions = {}
            for channel in stock_positions.channels:
                if not hasattr(channel, 'positions'):
                    continue
                for pos in channel.positions:
                    symbol = str(getattr(pos, 'symbol', ''))
                    qty = int(getattr(pos, 'quantity', 0) or 0)
                    cost = float(getattr(pos, 'cost_price', 0) or 0)
                    if qty <= 0:
                        continue
                    if 'QQQ' not in symbol or '.US' not in symbol:
                        continue
                    if 'C' not in symbol and 'P' not in symbol:
                        continue
                    dte, _ = get_option_dte(symbol)
                    if dte < 0:
                        continue
                    # v6.5 fix: 验证cost_price合理性
                    if cost > 200:
                        try:
                            _q = self.quote_ctx.quote([symbol])
                            if _q and hasattr(_q[0], 'last_done') and _q[0].last_done > 0:
                                _cur = float(_q[0].last_done)
                                if _cur > 0 and cost > _cur * 2:
                                    print(f"  [FIX] broker成本${cost:.2f}异常(可能是正股价)，改用当前价${_cur:.2f}")
                                    cost = _cur
                        except Exception:
                            pass
                    broker_positions[symbol] = {'qty': qty, 'cost': cost, 'dte': dte}

            if not broker_positions:
                if self.position:
                    # broker无持仓但内部有 → 可能已平仓，清除内部状态
                    print(f"  [SYNC] broker无持仓，清除内部: {self.position['opt_symbol']}")
                    self.position = None
                    self._pnl_stop_loss_fired = False
                    self._save_state()
                return

            if not self.position:
                # 内部无持仓，broker有 → 恢复
                sorted_syms = sorted(broker_positions.keys(), key=lambda s: broker_positions[s]['dte'])
                sym = sorted_syms[0]
                info = broker_positions[sym]
                cost = info['cost'] if info['cost'] > 0 else 1.0
                try:
                    opt_quotes = self.quote_ctx.quote([sym])
                    if opt_quotes and hasattr(opt_quotes[0], 'last_done') and opt_quotes[0].last_done > 0:
                        current_price = float(opt_quotes[0].last_done)
                    else:
                        current_price = cost
                except:
                    current_price = cost
                # v6.5.1: 信任broker cost_price，只在明显不合理时修正
                if cost > 200:
                    print(f"  [SYNC] 入场价修正: broker成本${cost:.2f}超出期权合理范围")
                    cost = current_price if 0 < current_price <= 200 else 1.0
                elif cost < 0.01:
                    cost = current_price if current_price > 0 else 1.0
                pnl_pct = (current_price - cost) / cost * 100 if cost > 0 else 0
                self.position = {
                    'order_id': 'periodic_sync',
                    'dir': 'call' if 'C' in sym else 'put',
                    'entry_price': cost,
                    'opt_symbol': sym,
                    'entry_opt_price': cost,
                    'sl_pct': self.cfg['sl'],
                    'tp_pct': self.cfg['tp'],
                    'contracts': info['qty'],
                    'quantity': info['qty'] * self.cfg['contract_multiplier'],
                    'entry_time': datetime.now(),
                    'entry_bar': len(self.one_min_candles),
                    'reason': f'5s同步恢复(DTE={info["dte"]})',
                    'max_pnl_pct': max(pnl_pct, 0),
                    'half_closed': False,
                    'half_closed_max_pct': 0.0,
                    'order_status': 'synced',
                    'tp_partial_pct': 1.00,
                    'timeout_bars': 10,
                    'regime': 'neutral',
                    'stock_peak': cost,
                    'peak_opt_pnl': 0,
                    'signal_type': 'periodic_sync',
                    'score': 0,
                    'peak_tick_price': current_price,
                }
                self._save_state()
                self._subscribe_option_ticks()
                print(f"  [SYNC] 恢复持仓: {sym} x{info['qty']}张, 成本${cost:.2f}, 盈亏{pnl_pct:+.1f}%")
            else:
                # 内部有持仓，检查broker是否一致
                internal_sym = self.position['opt_symbol']
                if internal_sym in broker_positions:
                    broker_qty = broker_positions[internal_sym]['qty']
                    if broker_qty != self.position['contracts']:
                        print(f"  [SYNC] 数量修正: {self.position['contracts']}张 -> {broker_qty}张")
                        self.position['contracts'] = broker_qty
                        self.position['quantity'] = broker_qty * self.cfg['contract_multiplier']
                        self._save_state()
                else:
                    # 内部持仓的合约不在broker中 → 已被平仓
                    print(f"  [SYNC] 合约 {internal_sym} 已不在broker，清除内部持仓")
                    self.position = None
                    self._pnl_stop_loss_fired = False
                    self._save_state()
                    # 检查broker是否有其他QQQ期权
                    if broker_positions:
                        alt_sym = sorted(broker_positions.keys(), key=lambda s: broker_positions[s]['dte'])[0]
                        info = broker_positions[alt_sym]
                        cost = info['cost'] if info['cost'] > 0 else 1.0
                        try:
                            alt_quotes = self.quote_ctx.quote([alt_sym])
                            if alt_quotes and hasattr(alt_quotes[0], 'last_done') and alt_quotes[0].last_done > 0:
                                alt_price = float(alt_quotes[0].last_done)
                            else:
                                alt_price = cost
                        except:
                            alt_price = cost
                        # v6.5.1: 信任broker cost_price
                        if cost > 200:
                            print(f"  [SYNC] 切换入场价修正: broker成本${cost:.2f}超出期权合理范围")
                            cost = alt_price if 0 < alt_price <= 200 else 1.0
                        elif cost < 0.01:
                            cost = alt_price if alt_price > 0 else 1.0
                        self.position = {
                            'order_id': 'periodic_sync',
                            'dir': 'call' if 'C' in alt_sym else 'put',
                            'entry_price': cost,
                            'opt_symbol': alt_sym,
                            'entry_opt_price': cost,
                            'sl_pct': self.cfg['sl'],
                            'tp_pct': self.cfg['tp'],
                            'contracts': info['qty'],
                            'quantity': info['qty'] * self.cfg['contract_multiplier'],
                            'entry_time': datetime.now(),
                            'entry_bar': len(self.one_min_candles),
                            'reason': f'5s同步切换(DTE={info["dte"]})',
                            'max_pnl_pct': 0,
                            'half_closed': False,
                            'half_closed_max_pct': 0.0,
                            'order_status': 'synced',
                            'tp_partial_pct': 1.00,
                            'timeout_bars': 10,
                            'regime': 'neutral',
                            'stock_peak': cost,
                            'peak_opt_pnl': 0,
                            'signal_type': 'periodic_sync',
                            'score': 0,
                            'peak_tick_price': cost,
                        }
                        self._save_state()
                        self._subscribe_option_ticks()
                        print(f"  [SYNC] 切换持仓: {alt_sym} x{info['qty']}张, 成本${cost:.2f}")
        except Exception as e:
            pass  # 同步异常不影响主逻辑

    def _restore_peak_from_state(self):
        """从state.json恢复持仓关键数据

        系统重启后内存中的持仓数据会丢失，此方法在启动时调用，
        恢复上次保存的峰值、入场价等关键字段。
        v6.4.1: 增加 entry_opt_price 恢复，防止 P&L 计算错误。
        [FIX 2026-08-07] 增加 state.json 被误删后的自动备份恢复。
        """
        # [FIX 2026-08-07] watchdog 曾误删 state.json，若缺失则从备份恢复
        if not os.path.exists(self.state_path):
            bak_path = self.state_path + '.bak'
            if os.path.exists(bak_path):
                try:
                    import shutil
                    shutil.copy2(bak_path, self.state_path)
                    print(f"  [UP] state.json 被删除，已从备份恢复: {os.path.basename(bak_path)}")
                except Exception as _bak_err:
                    print(f"  [WARN][X] state.json 备份恢复失败: {_bak_err}")
            else:
                print("  [WARN][X] state.json 不存在且无备份，使用默认状态（乘数链保持默认 1.0）")
        if not self.position:
            return
        try:
            if not os.path.exists(self.state_path):
                return
            with open(self.state_path, 'r', encoding='utf-8-sig') as f:
                state = json.load(f)
            saved_pos = state.get('position')
            if not saved_pos:
                return

            # 只恢复同一合约的数据
            if saved_pos.get('opt_symbol') != self.position.get('opt_symbol'):
                return

            # 恢复 entry_opt_price（最关键的字段）
            saved_entry_opt = saved_pos.get('entry_opt_price')
            if saved_entry_opt and saved_entry_opt > 0:
                if not self.position.get('entry_opt_price') or self.position['entry_opt_price'] <= 0:
                    # 验证恢复的价格是否合理（与当前价对比）
                    try:
                        cur_quotes = self.quote_ctx.quote([self.position['opt_symbol']])
                        cur_price = float(cur_quotes[0].last_done) if cur_quotes and cur_quotes[0].last_done > 0 else 0
                    except:
                        cur_price = 0
                    if cur_price > 0 and (saved_entry_opt > cur_price * 3 or saved_entry_opt < cur_price * 0.1):
                        print(f"  [WARN] 恢复入场价跳过: ${saved_entry_opt:.2f} 不合理 (当前价${cur_price:.2f})")
                    else:
                        self.position['entry_opt_price'] = saved_entry_opt
                        print(f"  [UP] 恢复期权入场价: ${saved_entry_opt:.2f}")

            saved_peak = saved_pos.get('max_pnl_pct', 0)
            saved_stock_peak = saved_pos.get('stock_peak', 0)
            saved_half_closed = saved_pos.get('half_closed', False)
            saved_half_max = saved_pos.get('half_closed_max_pct', 0.0)

            if saved_peak > 0:
                self.position['max_pnl_pct'] = saved_peak
                print(f"  [UP] 恢复峰值PnL: {saved_peak:+.1f}%")
            if saved_stock_peak > 0:
                self.position['stock_peak'] = saved_stock_peak
                print(f"  [UP] 恢复正股峰值: ${saved_stock_peak:.2f}")
            if saved_half_closed:
                self.position['half_closed'] = True
                print(f"  [UP] 恢复半仓状态: 已半仓")
            if saved_half_max > 0:
                self.position['half_closed_max_pct'] = saved_half_max
        except Exception as e:
            print(f"  [WARN][X] 恢复峰值数据失败: {e}")

    # ===== 从qqq-v5-live移植：API重连 + 看门狗 + 线程管理 + 条件单 =====

    def _check_api_alive(self) -> bool:
        """检查API连接是否存活"""
        if not self.quote_ctx:
            return False
        try:
            quotes = _sdk_call_with_timeout(
                self.quote_ctx.quote, [self.cfg['symbol']],
                timeout=8, call_name="api_alive_check"
            )
            return quotes is not None and len(quotes) > 0
        except Exception:
            return False

    def _reconnect_api(self, max_retries: int = 10) -> bool:
        """API断线重连（指数退避）"""
        for attempt in range(max_retries):
            if not self.running:
                return False
            wait = min(2 ** attempt, 60)
            try:
                print(f"  [!] API重连中... 尝试{attempt+1}/{max_retries}，等待{wait}秒")
            except UnicodeEncodeError:
                print(f"  [RECONNECT] attempt {attempt+1}/{max_retries}, wait {wait}s")
            self._add_event(f"API重连尝试 {attempt+1}/{max_retries}", "engine")
            time.sleep(wait)
            try:
                self.quote_ctx = None
                self.trade_ctx = None
                self._init_api()
                if self.quote_ctx:
                    self._resubscribe()
                    try:
                        print("  [OK] API重连成功")
                    except UnicodeEncodeError:
                        print("  [OK] API reconnected")
                    self._add_event("API重连成功", "engine")
                    # Phase 2: 重连后更新 broker 上下文
                    if self._lb_broker:
                        try:
                            self._lb_broker.update_context(self.quote_ctx, self.trade_ctx)
                            self._lb_broker.connected = True
                        except Exception:
                            pass
                    return True
            except Exception as e:
                try:
                    print(f"  [X] 重连失败: {e}")
                except UnicodeEncodeError:
                    print(f"  [FAIL] Reconnect failed: {e}")
        return False

    def _resubscribe(self) -> None:
        """重新订阅K线推送 + 期权tick"""
        try:
            self.quote_ctx.subscribe_candlesticks(
                self.cfg['symbol'], Period.Min_1, TradeSessions.All
            )
            self.quote_ctx.set_on_candlestick(self._on_candlestick)
            self._subscribe_option_ticks()
            print(f"  [OK] 重新订阅 {self.cfg['symbol']} K线 + tick")
        except Exception as e:
            print(f"  [X] 重新订阅失败: {e}")

    def _write_crash_state(self, error_msg: str) -> None:
        """崩溃时写入状态文件"""
        try:
            crash_state = {
                'running': False,
                'connected': False,
                'heartbeat': time.time(),
                'updated': datetime.now(TZ_ET).strftime('%H:%M:%S'),
                'crash': error_msg,
                'crash_time': datetime.now(TZ_ET).strftime('%Y-%m-%d %H:%M:%S'),
                'position': None,
            }
            tmp_path = self.state_path + '.tmp'
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(crash_state, f, ensure_ascii=False)
            try:
                os.replace(tmp_path, self.state_path)
            except OSError:
                try:
                    if os.path.exists(self.state_path):
                        os.remove(self.state_path)
                    os.rename(tmp_path, self.state_path)
                except OSError:
                    pass
        except:
            pass

    def _check_threads(self) -> None:
        """检查所有守护线程是否存活，死亡则自动重启"""
        if not hasattr(self, '_threads'):
            return
        for name, info in list(self._threads.items()):
            thread = info['thread']
            if not thread.is_alive():
                try:
                    print(f"  [!] 线程 {name} 已死亡，尝试重启...")
                except UnicodeEncodeError:
                    print(f"  [!] Thread {name} died, restarting...")
                self._add_event(f"线程 {name} 已死亡，重启中", "error")
                self._restart_thread(name, info)
            else:
                info['last_alive'] = time.time()

    def _restart_thread(self, name: str, info: dict) -> None:
        """重启指定线程"""
        MAX_RESTARTS = 5
        if info['restarts'] >= MAX_RESTARTS:
            try:
                print(f"  [X] 线程 {name} 重启已达{MAX_RESTARTS}次上限")
            except UnicodeEncodeError:
                print(f"  [X] Thread {name} max restarts reached")
            return
        try:
            target_map = {
                'StateWriter': self._state_writer_loop,
                'PnL-Monitor': self._realtime_pnl_monitor,
                'SDK-Health': lambda: SDKHealthMonitor(self.quote_ctx, self.trade_ctx, 30)._monitor_loop(),
            }
            target = target_map.get(name)
            if not target:
                return
            import threading
            new_thread = threading.Thread(target=target, daemon=True, name=name)
            new_thread.start()
            info['thread'] = new_thread
            info['last_alive'] = time.time()
            info['restarts'] += 1
            print(f"  [OK] 线程 {name} 已重启 (第{info['restarts']}次)")
        except Exception as e:
            print(f"  [X] 线程 {name} 重启失败: {e}")

    def get_thread_status(self) -> dict:
        """获取线程状态（供state.json和health端点使用）"""
        if not hasattr(self, '_threads'):
            return {}
        result = {}
        for name, info in self._threads.items():
            thread = info['thread']
            result[name] = {
                'alive': thread.is_alive(),
                'last_alive': info['last_alive'],
                'restarts': info['restarts'],
                'age_seconds': round(time.time() - info['last_alive'], 1),
            }
        return result

    def _state_writer_loop(self) -> None:
        """状态文件写入循环（每5秒）"""
        while self.running:
            try:
                self._save_state()
            except Exception as e:
                print(f"  [!] 状态保存失败: {e}")
            time.sleep(5)

    def _watchdog_thread(self) -> None:
        """独立看门狗：检测主线程卡死 + 平仓锁超时 + 健康检查"""
        # Phase 4: 健康检查计数器
        _health_check_counter = 0
        while self.running:
            try:
                time.sleep(15)
                now = time.time()

                # Phase 4: 每60秒执行一次健康检查（15s * 4）
                _health_check_counter += 1
                if self._health_checker and _health_check_counter >= 4:
                    _health_check_counter = 0
                    try:
                        import asyncio as _aio
                        _loop = _aio.new_event_loop()
                        health = _loop.run_until_complete(self._health_checker.run_all_checks())
                        _loop.close()
                        if not health.overall_healthy:
                            unhealthy = [c.name for c in health.checks if not c.healthy]
                            self._add_event(f"[Health] 不健康检查项: {', '.join(unhealthy)}", 'warn')
                            # 尝试重启不健康的组件
                            for c in health.checks:
                                if not c.healthy and 'api' in c.name.lower():
                                    if not self._check_api_alive():
                                        self._add_event("[Health] API 断开，触发重连", 'error')
                                        self._reconnect_api()
                    except Exception:
                        pass

                # v8.0: 检测主线程卡死（心跳超过90秒未更新，主循环每5秒更新一次）
                last_heartbeat = getattr(self, '_last_main_loop_heartbeat', 0)
                if last_heartbeat > 0 and now - last_heartbeat > 90:
                    try:
                        print(f"  [WATCHDOG] 主线程卡死 {now - last_heartbeat:.0f}秒！")
                    except UnicodeEncodeError:
                        print(f"  [WATCHDOG] Main thread stuck {now - last_heartbeat:.0f}s!")
                    # 二次确认：再检查一次最近的心跳，防止主线程刚刚恢复
                    if self.position:
                        recent_hb = getattr(self, '_last_main_loop_heartbeat', 0)
                        if recent_hb > last_heartbeat and now - recent_hb < 10:
                            try:
                                print(f"  [WATCHDOG] 主线程已恢复(心跳{(now-recent_hb):.0f}s前)，跳过平仓")
                            except UnicodeEncodeError:
                                pass
                            continue
                    if self.position:
                        opt_sym = self.position.get('opt_symbol', '?')
                        contracts = self.position.get('contracts', 0)
                        try:
                            print(f"  [WATCHDOG] 主线程卡死，触发平仓: {opt_sym}")
                        except UnicodeEncodeError:
                            print(f"  [WATCHDOG] Main thread stuck, closing: {opt_sym}")
                        try:
                            # 非交易时间禁止看门狗强制平仓
                            if not self._is_market_hours():
                                print(f"  [WATCHDOG] 非交易时间，跳过强制平仓")
                            # Bug fix: 检查 _closing_lock，避免与 _close_position 同时执行
                            elif self._closing_lock:
                                print(f"  [WATCHDOG] 平仓锁已占用，跳过（_close_position 正在执行）")
                            elif contracts > 0 and self.trade_ctx:
                                # Bug fix: 调用 _close_position 而非直接下单，避免重复卖出
                                import threading
                                threading.Thread(
                                    target=self._close_position,
                                    args=("看门狗-主线程卡死",),
                                    daemon=True
                                ).start()
                        except Exception as e:
                            print(f"  [WATCHDOG] 平仓触发失败: {e}")
                # 2. 平仓锁超时重置（120秒）- 防止锁永久卡死
                # Bug fix: 延长到120秒，给 _close_position 足够时间完成
                last_close = getattr(self, '_last_close_attempt', 0)
                if hasattr(self, '_closing_lock') and self._closing_lock:
                    if last_close > 0 and now - last_close > 120:
                        print(f"  [WATCHDOG] 平仓锁超时120秒，强制重置 _closing_lock")
                        self._closing_lock = False
            except Exception:
                pass

    def _submit_condition_orders(self, opt_symbol: str, contracts: int, entry_price: float) -> None:
        """提交条件单（止损-26% / 止盈+45%）"""
        if not self.trade_ctx or not self.position:
            return
        sl_trigger = round(entry_price * 0.72, 2)  # V5.3: -28%止损（最后防线）
        tp_trigger = round(entry_price * 1.45, 2)
        try:
            resp = self.trade_ctx.submit_order(
                symbol=opt_symbol, order_type=OrderType.MIT,
                side=OrderSide.Sell, submitted_quantity=Decimal(str(contracts)),
                trigger_price=sl_trigger, time_in_force=TimeInForceType.Day,
                remark=f"V5止损-26% | ${entry_price:.2f}",
            )
            if resp and hasattr(resp, 'order_id'):
                self.position['stop_loss_order_id'] = str(resp.order_id)
                print(f"  [^] 止损条件单: ${sl_trigger:.2f}")
        except Exception as e:
            print(f"  [!] 止损条件单失败: {e}")
        try:
            resp = self.trade_ctx.submit_order(
                symbol=opt_symbol, order_type=OrderType.MIT,
                side=OrderSide.Sell, submitted_quantity=Decimal(str(contracts)),
                trigger_price=tp_trigger, time_in_force=TimeInForceType.Day,
                remark=f"V5止盈+45% | ${entry_price:.2f}",
            )
            if resp and hasattr(resp, 'order_id'):
                self.position['take_profit_order_id'] = str(resp.order_id)
                print(f"  [^] 止盈条件单: ${tp_trigger:.2f}")
        except Exception as e:
            print(f"  [!] 止盈条件单失败: {e}")

    def _cancel_condition_orders(self) -> None:
        """撤销未触发的条件单"""
        if not self.trade_ctx or not self.position:
            return
        for key in ('stop_loss_order_id', 'take_profit_order_id'):
            oid = self.position.get(key)
            if oid:
                try:
                    self.trade_ctx.cancel_order(oid)
                except:
                    pass  # 可能已触发
        if self.position:
            self.position['stop_loss_order_id'] = None
            self.position['take_profit_order_id'] = None

    def _check_condition_orders_filled(self) -> str | None:
        """检查条件单是否已触发"""
        if not self.trade_ctx or not self.position:
            return None
        sl_id = self.position.get('stop_loss_order_id')
        tp_id = self.position.get('take_profit_order_id')
        if not sl_id and not tp_id:
            return None
        try:
            orders = _sdk_call_with_timeout(
                self.trade_ctx.today_orders, timeout=10,
                call_name="check_condition_orders"
            )
            if not orders:
                return None
            order_map = {}
            for o in (orders if isinstance(orders, list) else []):
                oid = str(getattr(o, 'order_id', ''))
                status = str(getattr(o, 'status', ''))
                order_map[oid] = status
            for oid, label in [(sl_id, '止损条件单'), (tp_id, '止盈条件单')]:
                if oid:
                    status = order_map.get(oid, '')
                    if status in ('Filled', 'Dealt', 'Done'):
                        return f"{label}触发 ({status})"
        except Exception:
            pass
        return None

    def _record_condition_close(self, reason: str) -> None:
        """记录条件单触发的平仓（broker自动执行，无需再下单）"""
        if not self.position:
            return
        pos = self.position
        entry_opt = pos.get('entry_opt_price', 0)
        # 用当前价估算PnL（条件单已由broker执行，这里只是记录）
        current_opt = self._get_tick_price(pos['opt_symbol']) or entry_opt
        pnl_pct = (current_opt - entry_opt) / entry_opt * 100 if entry_opt > 0 else 0
        pnl_usd = pos.get('contracts', 0) * 100 * (current_opt - entry_opt)
        self.daily_pnl += pnl_usd
        # 记录到trades_today
        for t in self.trades_today:
            if t.get('opt_symbol') == pos['opt_symbol'] and t.get('exit_opt_price') is None:
                t.update({
                    'win': pnl_pct > 0,
                    'exit_opt_price': current_opt,
                    'exit_time': datetime.now(),
                    'pnl_pct': pnl_pct,
                    'pnl_usd': pnl_usd,
                    'exit_reason': reason,
                })
                break
        self._add_event(f"条件单平仓: {reason} | PnL: {pnl_pct:+.1f}%", "trade")
        self._cancel_condition_orders()
        self.position = None
        # v9.0: 清理动态利润保护状态
        self._entry_time = None
        self._peak_pnl_pct = 0.0
        self._peak_pnl_timestamp = None
        self._profit_surge_armed = False
        self._early_stop_triggered = False
        self._tick_price_lock = False
        self._save_state()

    def start(self):
        """启动交易系统"""
        self.running = True
        print(f"[START] QQQ 0DTE+1DTE v6.4 前置信号策略启动")
        print(f"[STAT] 市场状态自适应: 趋势(顺势)/中性(标准)/震荡(快进快出)")
        print(f"[FAST] 前置突破信号: {'开启' if self.cfg.get('pre_breakout_enabled') else '关闭'} | 微状态: {'开启' if self.cfg.get('micro_regime_enabled') else '关闭'}")
        print(f"[LOOP] 增强反转: {'开启' if self.cfg.get('reversal_enhanced_enabled') else '关闭'} | 分批加仓: {'开启' if self.cfg.get('scale_in_enabled') else '关闭'}")
        print(f"[STAT] 1DTE子系统: {'开启' if self.one_dte_sig and self.one_dte_mgr else '关闭'} (13:30-15:40 ET)")
        print(f"[PnL] 资金: 实时查询 | 下单: {self.cfg['order_pct']}%资金/笔 (动态)")
        print(f"[UP] 标的: {self.cfg['symbol']}")
        print(f"[TIME] 交易窗口: {self.cfg['start_time']}-{self.cfg['end_time']} (美东)")
        print(f"[LOOP] 交易次数: 不限制 | 日亏损熔断: {self.cfg['daily_limit']}%")
        print(f"[DOWN] 止损: 正股不利波动(优先) + 期权止损(兜底)")
        print(f"[SHIELD] 超时: 动态(趋势15min/中性10min/震荡5min)")
        print(f"[X] 过滤: 量能+动量+实体(动态) + 预加载4取N(动态) + 微状态协同")
        print(f"[LOOP] 冷却: 增强冷却({self.cfg.get('loss_cooldown_enhanced', 3)}次) | 衰竭反转: 增强版")
        print("=" * 60)

        # Phase 4: 审计日志 - 系统启动
        self._phase4_audit('system_start', f"v6.4 capital={self.cfg['capital']} symbol={self.cfg['symbol']}")

        # 提前写入一次state，避免初始化阻塞时Web面板无数据显示
        # 此时self._start_time已设置，uptime从当前开始计算
        try:
            self._save_state()
        except Exception:
            pass

        # 延迟初始化长桥API（从 __init__ 移到此处，防SDK阻塞主线程启动）
        if not self.quote_ctx:
            try:
                self._init_api()
            except Exception as e:
                print(f"[FAIL] 长桥API初始化失败: {e}")
                import os as _os
                _os._exit(1)

        # 检查API连接
        if not self.quote_ctx:
            print("[FAIL] 无法启动: 长桥API未连接")
            import os as _os
            _os._exit(1)

        # 预加载历史K线（解决重启后数据不足问题）
        self._preload_history()

        # 订阅1分钟K线
        print("  [DEBUG-1] 开始订阅K线...")
        self.quote_ctx.subscribe_candlesticks(
            self.cfg['symbol'], Period.Min_1, TradeSessions.All
        )
        print("  [DEBUG-2] K线订阅完成，设置回调...")
        self.quote_ctx.set_on_candlestick(self._on_candlestick)
        print("  [DEBUG-3] K线回调OK，订阅期权tick...")
        self._subscribe_option_ticks()
        print("  [DEBUG-4] 期权tick OK，订阅正股tick...")

        # V5.3 P2: 订阅正股tick（用于实时突破触发）
        if self.cfg.get('realtime_trigger_enabled', False):
            try:
                self.quote_ctx.subscribe([self.cfg['symbol']], [SubType.Quote])
                print(f"  [FAST] 已订阅正股tick（实时突破触发）")
            except Exception as e:
                print(f"  [WARN] 订阅正股tick失败: {e}")

        print("[X] 已订阅QQQ 1分钟K线推送")
        print("[UP] 已订阅期权tick推送（实时PnL监控）")
        print("[X] 每5秒检测一次信号...")

        # 主循环 - 每5秒检测一次
        last_order_sync = 0

        # [WARN][X] 启动时先保存昨天未写入的记录（进程被kill -9不会调stop()）
        try:
            self._save_pending_records()
        except Exception as e:
            print(f"[WARN][X] 保存历史记录失败: {e}")

        # 启动立即同步一次长桥订单（覆盖为今天的）
        try:
            self._sync_longbridge_orders()
            print(f"[OUTBOX] 启动同步长桥订单完成")
        except Exception as e:
            print(f"[WARN][X] 启动同步订单失败: {e}")

        # 启动强制仓位同步（以broker为准，支持0DTE+1DTE）
        # 用线程+超时防止SDK调用阻塞主循环启动
        def _sync_wrapper():
            try:
                self._startup_position_sync()
            except Exception as e:
                print(f"[WARN][X] 启动仓位同步失败: {e}")
        sync_thread = threading.Thread(target=_sync_wrapper, daemon=True)
        sync_thread.start()
        sync_thread.join(timeout=15)
        if sync_thread.is_alive():
            print(f"[WARN][X] 仓位同步超时(15s)，将在后台继续，主循环先行启动")

        # 启动实时P&L监控线程（每秒检查，26%硬止损安全网）
        pnl_monitor_thread = threading.Thread(
            target=self._realtime_pnl_monitor,
            daemon=True,
            name="PnL-Monitor"
        )
        pnl_monitor_thread.start()
        print(f"[SHIELD][X] 实时止损监控已启动 (阈值: -{self.cfg.get('realtime_stop_loss_pct', 26)}%)")

        # V5.2 启动宏观情绪数据获取线程
        if self._macro_cfg.get('enabled', False) and load_market_open_snapshot:
            macro_thread = threading.Thread(
                target=self._load_wss_background,
                daemon=True,
                name="WSS-Loader"
            )
            macro_thread.start()
            print(f"[STAT] 宏观情绪指标已启用 (权重{self._macro_cfg.get('weight', 0.10)*100:.0f}%)")
        else:
            print(f"[STAT] 宏观情绪指标: 未启用")

        # 启动SDK连接健康监控
        try:
            self._sdk_health = SDKHealthMonitor(self.quote_ctx, self.trade_ctx, check_interval=30)
            self._sdk_health.start()
        except Exception as e:
            print(f"[WARN][X] SDK健康监控启动失败: {e}")

        # 启动看门狗线程
        import threading as _th
        # Bug fix: _closing_lock 已在 __init__ 中初始化（L1501），此处不再重复初始化 _closing_flag
        self._last_close_attempt = 0
        self._last_main_loop_heartbeat = time.time()

        # 线程注册表（用于健康检查+自动重启）
        self._threads = {}

        # 启动状态写入线程（每5秒）
        sw_thread = _th.Thread(target=self._state_writer_loop, daemon=True, name="StateWriter")
        sw_thread.start()
        self._threads['StateWriter'] = {'thread': sw_thread, 'last_alive': time.time(), 'restarts': 0}

        # 启动看门狗线程
        wd_thread = _th.Thread(target=self._watchdog_thread, daemon=True, name="Watchdog")
        wd_thread.start()
        self._threads['Watchdog'] = {'thread': wd_thread, 'last_alive': time.time(), 'restarts': 0}

        # 注册PnL监控线程（已在前面启动）
        self._threads['PnL-Monitor'] = {'thread': pnl_monitor_thread, 'last_alive': time.time(), 'restarts': 0}

        try:
            while self.running:
                # 更新心跳（看门狗用）
                self._last_main_loop_heartbeat = time.time()

                # 配置热重载（检测 settings.json 变化）
                _maybe_reload_config()
                # 每5秒检测一次信号
                self._check_signal_20s()
                self._check_position()

                # 每15秒检查线程健康
                now = time.time()
                if not hasattr(self, '_last_thread_check'):
                    self._last_thread_check = 0
                if now - self._last_thread_check >= 15:
                    self._last_thread_check = now
                    self._check_threads()

                # 每30秒检查API存活
                if not hasattr(self, '_last_api_check'):
                    self._last_api_check = 0
                if now - self._last_api_check >= 30:
                    self._last_api_check = now
                    if not self._check_api_alive():
                        print("  [!] API连接断开，尝试重连...")
                        self._reconnect_api()

                # 每60秒同步一次长桥订单到文件
                if now - last_order_sync >= 60:
                    last_order_sync = now
                    self._sync_longbridge_orders()

                # 每5秒同步一次持仓（以broker为准）
                if not hasattr(self, '_last_pos_sync'):
                    self._last_pos_sync = 0
                if now - self._last_pos_sync >= 60:
                    self._last_pos_sync = now
                    try:
                        self._periodic_position_sync()
                    except Exception as e:
                        print(f"  [WARN] 持仓同步异常: {e}")

                # Phase 4: 每小时清理缓存和日志
                if not hasattr(self, '_last_cache_cleanup'):
                    self._last_cache_cleanup = now
                if now - self._last_cache_cleanup >= 3600:
                    self._last_cache_cleanup = now
                    self._phase1_cleanup_cache()
                    if _HAS_DEVOPS:
                        try:
                            log_mgr = LogManager(log_dir=os.path.join(_app_dir(), 'logs'), keep_days=30)
                            log_mgr.rotate_logs()
                        except Exception:
                            pass

                time.sleep(self.cfg['check_interval'])  # 5秒检测一次
        except KeyboardInterrupt:
            self.stop()

    def stop(self):
        """停止交易系统"""
        self.running = False
        print("\n[X] 交易系统停止")
        # PA-Strategy 强制平仓
        if self.pa_engine:
            try:
                self.pa_engine.force_close_all('system_shutdown')
            except Exception as e:
                print(f"  [PA] 强制平仓失败: {e}")
            if self.iron_engine:
                try:
                    self.iron_engine.force_close_all('system_shutdown')
                except Exception as e:
                    print(f"  [IRON] 强制平仓失败: {e}")
        self._print_summary()
        self._save_daily_records()
        self._save_klines_to_file()
        # Phase 1: 生成日终报告
        if self._report_gen:
            try:
                report = self._phase1_generate_daily_report()
                report_path = os.path.join(_app_dir(), 'reports')
                os.makedirs(report_path, exist_ok=True)
                today = datetime.now().strftime('%Y-%m-%d')
                with open(os.path.join(report_path, f'daily_report_{today}.md'), 'w', encoding='utf-8') as f:
                    f.write(report)
                print(f"  [Phase1] 日终报告已保存")
            except Exception as e:
                print(f"  [Phase1] 日终报告生成失败: {e}")
        # Phase 1: 清理缓存
        self._phase1_cleanup_cache()

        # Phase 4: 日志轮转和备份
        if _HAS_DEVOPS:
            try:
                log_mgr = LogManager(log_dir=os.path.join(_app_dir(), 'logs'), keep_days=30)
                log_mgr.rotate_logs()
                log_mgr.cleanup_expired()
                log_mgr.audit_log('system_stop', '交易系统正常停止')
                print(f"  [Phase4] 日志轮转完成")
            except Exception as e:
                print(f"  [Phase4] 日志轮转失败: {e}")
            try:
                from src.devops import BackupManager
                backup_mgr = BackupManager(backup_dir=os.path.join(_app_dir(), 'backups'))
                targets = [
                    os.path.join(_app_dir(), 'state.json'),
                    os.path.join(_app_dir(), 'pa_state.json'),
                    os.path.join(_app_dir(), 'settings.json'),
                    os.path.join(_app_dir(), 'memory'),
                ]
                existing_targets = [t for t in targets if os.path.exists(t)]
                if existing_targets:
                    backup_mgr.backup_daily(existing_targets, compression=True)
                backup_mgr.cleanup_expired()
                print(f"  [Phase4] 每日备份完成")
            except Exception as e:
                print(f"  [Phase4] 备份失败: {e}")

        # 发送每日总结到飞书
        self._send_daily_summary()

    def _save_klines_to_file(self):
        """保存当日K线数据到文件（盘后复盘用）"""
        try:
            klines = self.kline_buffer or self.one_min_candles
            today = datetime.now(TZ_ET).strftime('%Y-%m-%d')
            kline_dir = os.path.join(_app_dir(), 'data', 'klines')
            os.makedirs(kline_dir, exist_ok=True)

            # 1. 从内存保存（JSON格式）
            if klines:
                path = os.path.join(kline_dir, f'QQQ_{today}.json')
                data = []
                for bar in klines:
                    if isinstance(bar.get('time'), datetime):
                        time_str = bar['time'].strftime('%Y-%m-%d %H:%M:%S')
                    else:
                        time_str = str(bar.get('time', ''))
                    data.append({
                        'time': time_str,
                        'open': round(bar.get('open', 0), 4),
                        'high': round(bar.get('high', 0), 4),
                        'low': round(bar.get('low', 0), 4),
                        'close': round(bar.get('close', 0), 4),
                        'volume': bar.get('volume', 0),
                        'turnover': round(bar.get('turnover', 0), 2),
                    })
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=1)
                print(f"  [SAVE] K线已保存: {path} ({len(data)}根)")

            # 2. 同时保存 today.csv 的副本（按日期归档）
            csv_src = os.path.join(_app_dir(), 'today.csv')
            if os.path.exists(csv_src):
                csv_dst = os.path.join(kline_dir, f'QQQ_{today}.csv')
                import shutil
                shutil.copy2(csv_src, csv_dst)
                print(f"  [SAVE] CSV已归档: {csv_dst}")
        except Exception as e:
            print(f"  [WARN] K线保存失败: {e}")

    def _subscribe_option_ticks(self):
        """订阅当前持仓期权合约的tick数据（用于实时PnL监控）"""
        if self._tick_price_lock:
            return
        self._tick_price_lock = True

        try:
            # 如果有0DTE持仓，订阅该期权合约
            if self.position and self.position.get('opt_symbol'):
                opt_symbol = self.position['opt_symbol']
                if opt_symbol not in self._tick_price_cache or self._tick_price_cache[opt_symbol].get('price', 0) <= 0:
                    self.quote_ctx.subscribe(
                        [opt_symbol],
                        [SubType.Quote]
                    )
                    self.quote_ctx.set_on_quote(self._on_tick)
                    self._tick_price_cache[opt_symbol] = {'price': 0, 'time': 0}
                    print(f"  [X] 已订阅0DTE期权tick: {opt_symbol}")

            # 如果有1DTE持仓，也订阅该期权合约
            if self.one_dte_position and self.one_dte_position.get('opt_symbol'):
                opt_symbol_1dte = self.one_dte_position['opt_symbol']
                if opt_symbol_1dte not in self._tick_price_cache or self._tick_price_cache[opt_symbol_1dte].get('price', 0) <= 0:
                    self.quote_ctx.subscribe(
                        [opt_symbol_1dte],
                        [SubType.Quote]
                    )
                    self.quote_ctx.set_on_quote(self._on_tick)
                    self._tick_price_cache[opt_symbol_1dte] = {'price': 0, 'time': 0}
                    print(f"  [X] 已订阅1DTE期权tick: {opt_symbol_1dte}")
            # 如果没有持仓，尝试订阅当前市场最活跃的近月合约
            # （通过正股价格推算当前最可能的期权合约）
            elif not self.position:
                try:
                    stock_quotes = _sdk_call_with_timeout(
                        self.quote_ctx.quote, [self.cfg['symbol']],
                        timeout=8, call_name="subscribe_option_ticks_quote"
                    )
                    if stock_quotes and hasattr(stock_quotes[0], 'last_done'):
                        current_stock = float(stock_quotes[0].last_done)
                        # 获取当前最可能的期权合约（找到一个就停）
                        _subscribed = False
                        for offset in self.cfg.get('option_offset_range', [0.5, 1.0, 1.5, 2.0]):
                            if _subscribed:
                                break
                            for direction in ['call', 'put']:
                                opt_sym = get_option_symbol(current_stock, direction, offset)
                                try:
                                    opt_q = self.quote_ctx.quote([opt_sym])
                                    if opt_q and hasattr(opt_q[0], 'last_done') and opt_q[0].last_done > 0:
                                        # 订阅这个合约的tick
                                        self.quote_ctx.subscribe(
                                            [opt_sym],
                                            [SubType.Quote]
                                        )
                                        self.quote_ctx.set_on_quote(self._on_tick)
                                        self._tick_price_cache[opt_sym] = {'price': float(opt_q[0].last_done), 'time': time.time()}
                                        print(f"  [X] 已订阅期权tick: {opt_sym} @ ${opt_q[0].last_done:.2f}")
                                        _subscribed = True
                                        break
                                except:
                                    continue
                except Exception as e_inner:
                    print(f"  [WARN][X] 订阅期权报价失败: {e_inner}")
                    pass
        except Exception as e:
            print(f"  [WARN][X] 订阅期权tick失败: {e}")
            self._tick_price_lock = False  # 失败时允许重试


    def _on_tick(self, symbol, tick):
        """Tick回调 - 更新实时期权价格（用于PnL监控）+ 实时止损（0DTE + 1DTE）"""
        try:
            # 从tick中提取最新价格
            last_price = None
            if hasattr(tick, 'tick') and hasattr(tick.tick, 'last_done'):
                last_price = float(tick.tick.last_done)
            elif hasattr(tick, 'last_done'):
                last_price = float(tick.last_done)

            if not last_price or last_price <= 0:
                return

            # ===== 脏tick过滤 v8.0.1 修复 =====
            # 必须在缓存更新前过滤，防止监控线程读到脏数据
            prev_tick = self._tick_price_cache.get(symbol)
            is_dirty = False
            # 检查0DTE持仓
            if self.position and symbol == self.position.get('opt_symbol'):
                entry_chk = self.position.get('entry_opt_price', 0)
                if entry_chk and entry_chk > 0:
                    drop_from_entry = (entry_chk - last_price) / entry_chk
                    # 规则A: 相对入场跌幅>30% + 相对前tick偏离>40% → 脏tick
                    if drop_from_entry > 0.30:
                        if prev_tick and prev_tick.get('price', 0) > 0:
                            prev_price = prev_tick['price']
                            deviation = abs(last_price - prev_price) / prev_price
                            if deviation > 0.40:
                                print(f"  [FILTER] 脏tick已忽略(0DTE): {symbol} ${last_price:.2f}"
                                      f"(入场${entry_chk:.2f}, 跌幅{drop_from_entry*100:.1f}%,"
                                      f"前tick${prev_price:.2f}, 偏离{deviation*100:.1f}%)")
                                is_dirty = True
                        # 规则B: 相对入场跌幅>60% + 无前tick参照 → 脏tick（保留旧逻辑）
                        elif drop_from_entry > 0.60 and last_price < entry_chk * 0.30:
                            print(f"  [FILTER] 脏tick已忽略(0DTE): {symbol} ${last_price:.2f}"
                                  f"(入场${entry_chk:.2f}, 跌幅{drop_from_entry*100:.1f}%, 无前tick参照)")
                            is_dirty = True
                    # v10.8 规则C: 绝对价>50(疑似正股价混入) 或 相对入场涨幅>200%+前tick偏离>100% → 脏tick（防暴涨污染峰值）
                    if not is_dirty and last_price > 50:
                        print(f"  [FILTER] 脏tick已忽略(0DTE绝对价异常): {symbol} ${last_price:.2f} (>50 疑似正股价)")
                        is_dirty = True
                    if not is_dirty and (last_price - entry_chk) / entry_chk > 2.0:
                        if prev_tick and prev_tick.get('price', 0) > 0:
                            prev_price = prev_tick['price']
                            deviation = abs(last_price - prev_price) / prev_price
                            if deviation > 1.0:
                                print(f"  [FILTER] 脏tick已忽略(0DTE暴涨): {symbol} ${last_price:.2f}"
                                      f"(入场${entry_chk:.2f}, 涨幅{(last_price-entry_chk)/entry_chk*100:.0f}%,"
                                      f"前tick${prev_price:.2f}, 偏离{deviation*100:.0f}%)")
                                is_dirty = True
            # 检查1DTE持仓
            if not is_dirty and self.one_dte_position and symbol == self.one_dte_position.get('opt_symbol'):
                entry_chk_1dte = self.one_dte_position.get('entry_opt_price', 0)
                if entry_chk_1dte and entry_chk_1dte > 0:
                    drop_1dte = (entry_chk_1dte - last_price) / entry_chk_1dte
                    # 规则A: 相对入场跌幅>30% + 相对前tick偏离>40% → 脏tick
                    if drop_1dte > 0.30:
                        if prev_tick and prev_tick.get('price', 0) > 0:
                            prev_price = prev_tick['price']
                            deviation = abs(last_price - prev_price) / prev_price
                            if deviation > 0.40:
                                print(f"  [FILTER] 脏tick已忽略(1DTE): {symbol} ${last_price:.2f}"
                                      f"(入场${entry_chk_1dte:.2f}, 跌幅{drop_1dte*100:.1f}%,"
                                      f"前tick${prev_price:.2f}, 偏离{deviation*100:.1f}%)")
                                is_dirty = True
                        # 规则B: 保留旧逻辑
                        elif drop_1dte > 0.60 and last_price < entry_chk_1dte * 0.30:
                            print(f"  [FILTER] 脏tick已忽略(1DTE): {symbol} ${last_price:.2f}"
                                  f"(入场${entry_chk_1dte:.2f}, 跌幅{drop_1dte*100:.1f}%, 无前tick参照)")
                            is_dirty = True
                    # v10.8 规则C: 绝对价>50(疑似正股价混入) 或 相对入场涨幅>200%+前tick偏离>100% → 脏tick（防暴涨污染峰值）
                    if not is_dirty and last_price > 50:
                        print(f"  [FILTER] 脏tick已忽略(1DTE绝对价异常): {symbol} ${last_price:.2f} (>50 疑似正股价)")
                        is_dirty = True
                    if not is_dirty and (last_price - entry_chk_1dte) / entry_chk_1dte > 2.0:
                        if prev_tick and prev_tick.get('price', 0) > 0:
                            prev_price = prev_tick['price']
                            deviation = abs(last_price - prev_price) / prev_price
                            if deviation > 1.0:
                                print(f"  [FILTER] 脏tick已忽略(1DTE暴涨): {symbol} ${last_price:.2f}"
                                      f"(入场${entry_chk_1dte:.2f}, 涨幅{(last_price-entry_chk_1dte)/entry_chk_1dte*100:.0f}%,"
                                      f"前tick${prev_price:.2f}, 偏离{deviation*100:.0f}%)")
                                is_dirty = True
            if is_dirty:
                return

            # 更新tick缓存（过滤通过后才更新，防止监控线程读到脏数据）
            self._tick_price_cache[symbol] = {
                'price': last_price,
                'time': time.time()
            }

            # ===== 0DTE 实时止损 =====
            if self.position:
                opt_symbol = self.position.get('opt_symbol')
                if symbol == opt_symbol:
                    self.position['last_tick_price'] = last_price
                    if not self._pnl_stop_loss_fired:
                        entry_opt = self.position.get('entry_opt_price', 0)
                        if entry_opt and entry_opt > 0:
                            # v6.5 fix: 防止正股价误作期权入场价触发止损
                            if entry_opt > 200:
                                print(f"  [FIX] entry_opt_price=${entry_opt:.2f}异常(可能是正股价)，跳过止损计算")
                                entry_opt = 0
                        if entry_opt and entry_opt > 0:
                            pnl_pct = (last_price - entry_opt) / entry_opt * 100
                            stop_loss_pct = self.cfg.get('realtime_stop_loss_pct', 26)
                            if pnl_pct <= -stop_loss_pct:
                                # v8.0.1: 二次确认 - 需要连续2个坏tick才触发止损
                                if not hasattr(self, '_consecutive_bad_ticks'):
                                    self._consecutive_bad_ticks = 0
                                self._consecutive_bad_ticks += 1
                                if self._consecutive_bad_ticks < 2:
                                    print(f"  [TICK] 止损警告 #{self._consecutive_bad_ticks}: {pnl_pct:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                          f"${entry_opt:.2f}→${last_price:.2f} | 等待二次确认...")
                                else:
                                    self._pnl_stop_loss_fired = True
                                    self._consecutive_bad_ticks = 0
                                    print(f"  [ALARM] [0DTE实时止损] tick二次确认触发! {pnl_pct:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                          f"入场${entry_opt:.2f} → 当前${last_price:.2f}")
                                    self._add_event(
                                        f"[ALARM] [0DTE实时止损] 二次确认 {pnl_pct:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                        f"${entry_opt:.2f}→${last_price:.2f}", "trade")
                                    import threading
                                    threading.Thread(
                                        target=self._close_position,
                                        args=(f"实时止损({pnl_pct:.1f}%≤-{stop_loss_pct:.0f}%)",),
                                        daemon=True
                                    ).start()
                            else:
                                # 好tick：重置坏tick计数器
                                if hasattr(self, '_consecutive_bad_ticks'):
                                    self._consecutive_bad_ticks = 0

                    # ===== 0DTE 回撤止损（峰值回撤30%触发） =====
                    # 用入场后最高tick价格计算回撤，不用max_pnl_pct（可能被旧持仓污染）
                    if not self._pnl_stop_loss_fired:
                        entry_opt = self.position.get('entry_opt_price', 0)
                        if entry_opt and entry_opt > 0:
                            # 更新入场后最高价
                            peak = self.position.get('peak_tick_price', 0)
                            if last_price > peak:
                                self.position['peak_tick_price'] = last_price
                                peak = last_price
                            # 只有盈利超过10%才启用回撤止损
                            if peak > entry_opt * 1.10:
                                drawdown_from_peak = (peak - last_price) / peak
                                if drawdown_from_peak >= 0.30:
                                    self._pnl_stop_loss_fired = True
                                    pnl_now = (last_price - entry_opt) / entry_opt * 100
                                    pnl_peak = (peak - entry_opt) / entry_opt * 100
                                    dd_reason = f"峰值回撤(${peak:.2f}→${last_price:.2f}, {pnl_peak:+.1f}%→{pnl_now:+.1f}%, 回撤{drawdown_from_peak*100:.0f}%)"
                                    print(f"  [ALARM] [0DTE回撤止损] tick触发! {dd_reason}")
                                    self._add_event(f"[ALARM] [0DTE回撤止损] {dd_reason}", "trade")
                                    import threading
                                    threading.Thread(
                                        target=self._close_position,
                                        args=(dd_reason,),
                                        daemon=True
                                    ).start()

            # ===== 1DTE 实时止损 =====
            if self.one_dte_position:
                opt_symbol_1dte = self.one_dte_position.get('opt_symbol')
                if symbol == opt_symbol_1dte:
                    self.one_dte_position['last_tick_price'] = last_price
                    if not self._1dte_pnl_stop_loss_fired:
                        entry_opt_1dte = self.one_dte_position.get('entry_opt_price', 0)
                        if entry_opt_1dte and entry_opt_1dte > 0:
                            pnl_pct_1dte = (last_price - entry_opt_1dte) / entry_opt_1dte * 100
                            stop_loss_pct_1dte = self.cfg.get('realtime_stop_loss_pct', 26)
                            if pnl_pct_1dte <= -stop_loss_pct_1dte:
                                # 原子检查+设置，防止与监控线程竞态
                                if self._trade_lock.acquire(timeout=0.01):
                                    try:
                                        if self._1dte_pnl_stop_loss_fired:
                                            return
                                        self._1dte_pnl_stop_loss_fired = True
                                    finally:
                                        self._trade_lock.release()
                                else:
                                    return
                                print(f"  [ALARM] [1DTE实时止损] tick触发! {pnl_pct_1dte:.1f}% ≤ -{stop_loss_pct_1dte:.0f}% | "
                                      f"入场${entry_opt_1dte:.2f} → 当前${last_price:.2f}")
                                self._add_event(
                                    f"[ALARM] [1DTE实时止损] {pnl_pct_1dte:.1f}% ≤ -{stop_loss_pct_1dte:.0f}% | "
                                    f"${entry_opt_1dte:.2f}→${last_price:.2f}", "trade")
                                import threading
                                threading.Thread(
                                    target=self._close_1dte_position,
                                    args=(f"1DTE实时止损({pnl_pct_1dte:.1f}%≤-{stop_loss_pct_1dte:.0f}%)", last_price),
                                    daemon=True
                                ).start()

            # ===== V5.3 P2: 实时价触发突破信号 =====
            # 只用正股tick触发，不用期权tick
            if symbol == self.cfg.get('symbol', 'QQQ.US') and not self.position:
                self._detect_realtime_breakout(last_price)

            # v6.4 维护正股tick价格缓存（用于前置信号动量判断）
            if symbol == self.cfg.get('symbol', 'QQQ.US'):
                stock_price = last_price or 0
                if stock_price > 0:
                    self._last_tick_prices.append(stock_price)
                    if len(self._last_tick_prices) > 20:
                        self._last_tick_prices = self._last_tick_prices[-20:]
                    self.current_price = stock_price
        except Exception as e:
            pass  # Tick回调需要快速返回，静默忽略异常

    def _get_tick_price(self, opt_symbol):
        """获取缓存的tick价格，如果没有或过期则返回None

        过期检查: 如果最后tick超过3秒前的陈旧价格，返回None
        让调用方回退到quote API获取最新价，避免tick断流后止损/止盈失效。
        """
        cache = self._tick_price_cache.get(opt_symbol, {})
        price = cache.get('price', 0)
        tick_time = cache.get('time', 0)
        # 如果缓存价格有效（非0），且不超过3秒，返回它
        if price and price > 0 and time.time() - tick_time <= 3:
            return price
        return None

    def _get_option_bid_ask(self, opt_symbol):
        """获取期权bid/ask价格，返回 (bid, ask, mid, spread_pct)"""
        try:
            opt_q = _sdk_call_with_timeout(
                self.quote_ctx.quote, [opt_symbol],
                timeout=5, call_name=f"bid_ask_{opt_symbol}"
            )
            if opt_q and len(opt_q) > 0:
                bid = float(getattr(opt_q[0], 'bid', 0) or 0)
                ask = float(getattr(opt_q[0], 'ask', 0) or 0)
                last = float(getattr(opt_q[0], 'last_done', 0) or 0)
                # 如果bid/ask有效
                if bid > 0 and ask > 0:
                    mid = (bid + ask) / 2
                    spread_pct = (ask - bid) / mid * 100 if mid > 0 else 0
                    return bid, ask, mid, spread_pct
                # 只有last_done，用它作为mid
                if last > 0:
                    return last, last, last, 0.0
        except:
            pass
        return 0, 0, 0, 0.0

    def _realtime_pnl_monitor(self):
        """实时P&L监控线程 - 每秒检查一次，26%硬止损安全网（0DTE + 1DTE）"""
        print("  [X] 实时P&L监控线程启动 (1秒间隔, 0DTE+1DTE)")
        # Phase 1: 监控评估计数器（每30秒评估一次）
        _monitor_eval_counter = 0
        while self.running:
            try:
                # Phase 1: 通知 LiveMonitor 价格更新
                if self._live_monitor and self.position:
                    opt_sym = self.position.get('opt_symbol', '')
                    if opt_sym and opt_sym in self._tick_price_cache:
                        price_data = self._tick_price_cache[opt_sym]
                        if isinstance(price_data, dict) and price_data.get('price', 0) > 0:
                            self._live_monitor.on_price_update(opt_sym, price_data['price'])

                    # Phase 3: 更新 Greek 敞口（每30秒）
                    if self._live_monitor and hasattr(self, '_greek_update_counter'):
                        self._greek_update_counter += 1
                    else:
                        self._greek_update_counter = 0
                    if self._greek_update_counter >= 30:
                        self._greek_update_counter = 0
                        self._phase3_update_greeks()

                # Phase 1: 每30秒执行一次监控评估
                _monitor_eval_counter += 1
                if self._live_monitor and _monitor_eval_counter >= 30:
                    _monitor_eval_counter = 0
                    try:
                        import asyncio
                        loop = asyncio.new_event_loop()
                        result = loop.run_until_complete(self._live_monitor.evaluate())
                        loop.close()
                        if result and result.get('alerts'):
                            for alert in result['alerts']:
                                self._add_event(f"[Monitor] {alert.get('title', '')}: {alert.get('message', '')}", 'warn')
                    except Exception as me:
                        pass  # 监控评估异常不影响主逻辑

                stop_loss_pct = self.cfg.get('realtime_stop_loss_pct', 26)

                # ===== 0DTE 实时止损 =====
                # v8.0.1: 监控线程脏tick阈值也降低到30%
                if self.position and not self._pnl_stop_loss_fired:
                    opt_symbol = self.position.get('opt_symbol')
                    entry_opt = self.position.get('entry_opt_price', 0)
                    # v6.5 fix: 防止正股价误作期权入场价触发止损
                    if entry_opt and entry_opt > 200:
                        print(f"  [FIX] 监控线程: entry_opt_price=${entry_opt:.2f}异常，跳过")
                        entry_opt = 0
                    if opt_symbol and entry_opt and entry_opt > 0:
                        opt_price = self._get_tick_price(opt_symbol)
                        if opt_price is None:
                            # v10.7: 回退quote时优先用bid/ask mid，避免陈旧last_done误触发
                            opt_quotes = _sdk_call_with_timeout(
                                self.quote_ctx.quote, [opt_symbol],
                                timeout=5, call_name=f"pnl_monitor_quote_{opt_symbol}"
                            )
                            if opt_quotes and hasattr(opt_quotes[0], 'last_done') and opt_quotes[0].last_done > 0:
                                _q = opt_quotes[0]
                                _q_bid = float(getattr(_q, 'bid', 0) or 0)
                                _q_ask = float(getattr(_q, 'ask', 0) or 0)
                                if _q_bid > 0 and _q_ask > 0:
                                    opt_price = (_q_bid + _q_ask) / 2
                                else:
                                    opt_price = float(_q.last_done)
                        if opt_price and opt_price > 0:
                            # v8.0.1: 脏tick过滤 — 修复：便宜期权不再被相对跌幅误杀
                            # 旧逻辑：_mon_drop > 30% → 拦截（导致入场<$1.5的期权永远无法触发止损）
                            # 新逻辑：绝对价格变化 < $0.01 才算脏数据
                            _price_drop = entry_opt - opt_price
                            # 修复2：仅价格下跌且变化<1分才算脏数据（上涨=利润不过滤）
                            _is_dirty_tick = 0 < _price_drop < 0.01  # price下跌但不到1分
                            if _is_dirty_tick:
                                print(f"  [FILTER] 监控线程脏tick: {opt_symbol} ${entry_opt:.2f}→${opt_price:.2f}"
                                      f"下跌{_price_drop*100:.0f}分<1分")
                                continue
                            # v10.7: 相对跌幅>30%时对齐tick回调：前tick偏离>40%→脏；无前tick且跌幅>60%→脏
                            _drop_ratio = _price_drop / entry_opt if entry_opt > 0 else 0
                            if _drop_ratio > 0.30:
                                _prev = self._tick_price_cache.get(opt_symbol, {})
                                _prev_price = _prev.get('price', 0) if isinstance(_prev, dict) else 0
                                if _prev_price > 0:
                                    _deviation = abs(opt_price - _prev_price) / _prev_price
                                    if _deviation > 0.40:
                                        print(f"  [FILTER] 监控线程脏tick: {opt_symbol} ${entry_opt:.2f}→${opt_price:.2f}"
                                              f"(跌幅{_drop_ratio*100:.1f}%, 前tick${_prev_price:.2f}, 偏离{_deviation*100:.1f}%)")
                                        continue
                                elif _drop_ratio > 0.60 and opt_price < entry_opt * 0.30:
                                    print(f"  [FILTER] 监控线程脏tick(无前tick参照): {opt_symbol} ${entry_opt:.2f}→${opt_price:.2f}"
                                          f"跌幅{_drop_ratio*100:.1f}%")
                                    continue
                            # 额外安全：入场>=$3时相对跌幅>80%也过滤（极高概率脏数据）
                            if entry_opt >= 3.0 and _drop_ratio > 0.80:
                                print(f"  [FILTER] 高入场价脏tick: {opt_symbol} ${entry_opt:.2f}→${opt_price:.2f}"
                                      f"跌幅{_drop_ratio*100:.0f}%")
                                continue
                            pnl_pct = (opt_price - entry_opt) / entry_opt * 100
                            if pnl_pct <= -stop_loss_pct:
                                # v10.7: 连续2次坏tick确认（对齐tick回调的_consecutive_bad_ticks）
                                _mon_bad = self.position.get('_mon_bad_ticks', 0) + 1
                                self.position['_mon_bad_ticks'] = _mon_bad
                                if _mon_bad < 2:
                                    print(f"  [TICK] 监控线程止损警告 #{_mon_bad}: {pnl_pct:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                          f"${entry_opt:.2f}→${opt_price:.2f} | 等待二次确认...")
                                else:
                                    # v10.7: 触发前用quote API二次验证（防止tick缓存/陈旧价格误触发）
                                    verified = self._verify_pnl_with_quote(self.position, entry_opt)
                                    if verified is not None and verified > -stop_loss_pct:
                                        print(f"  [WARN][X] 监控线程止损二次验证失败: tick={pnl_pct:.1f}% quote={verified:.1f}%, 跳过")
                                        self.position['_mon_bad_ticks'] = 0
                                    else:
                                        # Bug fix: 原子检查+设置，防止与tick回调竞态
                                        if self._trade_lock.acquire(timeout=0.01):
                                            try:
                                                if self._pnl_stop_loss_fired:
                                                    continue  # 另一个线程已触发
                                                self._pnl_stop_loss_fired = True
                                            finally:
                                                self._trade_lock.release()
                                        else:
                                            continue
                                        self.position['_mon_bad_ticks'] = 0
                                        print(f"  [ALARM] [0DTE实时止损] 监控线程触发! {pnl_pct:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                              f"入场${entry_opt:.2f} → 当前${opt_price:.2f}")
                                        self._add_event(
                                            f"[ALARM] [0DTE实时止损] 监控线程 {pnl_pct:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                            f"${entry_opt:.2f}→${opt_price:.2f}", "trade")
                                        self._close_position(
                                            f"0DTE实时止损({pnl_pct:.1f}%≤-{stop_loss_pct:.0f}%)")
                            else:
                                # 好tick: 重置坏tick计数器
                                self.position['_mon_bad_ticks'] = 0

                        # ===== 0DTE 回撤止损（监控线程） =====
                        if not self._pnl_stop_loss_fired:
                            peak = self.position.get('peak_tick_price', 0)
                            if peak > 0 and peak > entry_opt * 1.10:
                                drawdown_from_peak = (peak - opt_price) / peak
                                if drawdown_from_peak >= 0.30:
                                    if self._trade_lock.acquire(timeout=0.01):
                                        try:
                                            if self._pnl_stop_loss_fired:
                                                continue
                                            self._pnl_stop_loss_fired = True
                                        finally:
                                            self._trade_lock.release()
                                    else:
                                        continue
                                    pnl_now = (opt_price - entry_opt) / entry_opt * 100
                                    pnl_peak = (peak - entry_opt) / entry_opt * 100
                                    dd_reason = f"峰值回撤(${peak:.2f}→${opt_price:.2f}, {pnl_peak:+.1f}%→{pnl_now:+.1f}%, 回撤{drawdown_from_peak*100:.0f}%)"
                                    print(f"  [ALARM] [0DTE回撤止损] 监控线程触发! {dd_reason}")
                                    self._add_event(f"[ALARM] [0DTE回撤止损] 监控线程 {dd_reason}", "trade")
                                    self._close_position(dd_reason)

                # ===== 1DTE 实时止损 =====
                if self.one_dte_position and not self._1dte_pnl_stop_loss_fired:
                    opt_symbol_1dte = self.one_dte_position.get('opt_symbol')
                    entry_opt_1dte = self.one_dte_position.get('entry_opt_price', 0)
                    if opt_symbol_1dte and entry_opt_1dte and entry_opt_1dte > 0:
                        opt_price_1dte = self._get_tick_price(opt_symbol_1dte)
                        if opt_price_1dte is None:
                            # v10.7: 回退quote时优先用bid/ask mid，避免陈旧last_done误触发
                            opt_quotes_1dte = _sdk_call_with_timeout(
                                self.quote_ctx.quote, [opt_symbol_1dte],
                                timeout=5, call_name=f"pnl_monitor_1dte_{opt_symbol_1dte}"
                            )
                            if opt_quotes_1dte and hasattr(opt_quotes_1dte[0], 'last_done') and opt_quotes_1dte[0].last_done > 0:
                                _q_1dte = opt_quotes_1dte[0]
                                _q_1dte_bid = float(getattr(_q_1dte, 'bid', 0) or 0)
                                _q_1dte_ask = float(getattr(_q_1dte, 'ask', 0) or 0)
                                if _q_1dte_bid > 0 and _q_1dte_ask > 0:
                                    opt_price_1dte = (_q_1dte_bid + _q_1dte_ask) / 2
                                else:
                                    opt_price_1dte = float(_q_1dte.last_done)
                        if opt_price_1dte and opt_price_1dte > 0:
                            # 脏tick过滤（1DTE同修复：下跌且变化<1分=脏数据）
                            _price_drop_1dte = entry_opt_1dte - opt_price_1dte
                            if 0 < _price_drop_1dte < 0.01:
                                print(f"  [FILTER] 1DTE监控线程脏tick: {opt_symbol_1dte} ${entry_opt_1dte:.2f}→${opt_price_1dte:.2f}")
                                continue
                            # v10.7: 相对跌幅>30%时对齐tick回调：前tick偏离>40%→脏；无前tick且跌幅>60%→脏
                            _drop_ratio_1dte = _price_drop_1dte / entry_opt_1dte if entry_opt_1dte > 0 else 0
                            if _drop_ratio_1dte > 0.30:
                                _prev_1dte = self._tick_price_cache.get(opt_symbol_1dte, {})
                                _prev_price_1dte = _prev_1dte.get('price', 0) if isinstance(_prev_1dte, dict) else 0
                                if _prev_price_1dte > 0:
                                    _deviation_1dte = abs(opt_price_1dte - _prev_price_1dte) / _prev_price_1dte
                                    if _deviation_1dte > 0.40:
                                        print(f"  [FILTER] 1DTE监控线程脏tick: {opt_symbol_1dte} ${entry_opt_1dte:.2f}→${opt_price_1dte:.2f}"
                                              f"(跌幅{_drop_ratio_1dte*100:.1f}%, 前tick${_prev_price_1dte:.2f}, 偏离{_deviation_1dte*100:.1f}%)")
                                        continue
                                elif _drop_ratio_1dte > 0.60 and opt_price_1dte < entry_opt_1dte * 0.30:
                                    print(f"  [FILTER] 1DTE监控线程脏tick(无前tick参照): {opt_symbol_1dte} ${entry_opt_1dte:.2f}→${opt_price_1dte:.2f}"
                                          f"跌幅{_drop_ratio_1dte*100:.1f}%")
                                    continue
                            # 额外安全：入场>=$3时相对跌幅>80%也过滤（极高概率脏数据）
                            if entry_opt_1dte >= 3.0 and _drop_ratio_1dte > 0.80:
                                print(f"  [FILTER] 1DTE高入场价脏tick: {opt_symbol_1dte} ${entry_opt_1dte:.2f}→${opt_price_1dte:.2f}"
                                      f"跌幅{_drop_ratio_1dte*100:.0f}%")
                                continue
                            pnl_pct_1dte = (opt_price_1dte - entry_opt_1dte) / entry_opt_1dte * 100
                            if pnl_pct_1dte <= -stop_loss_pct:
                                # v10.7: 连续2次坏tick确认 + quote二次验证，防止陈旧价格误触发
                                _mon_bad_1dte = self.one_dte_position.get('_mon_bad_ticks', 0) + 1
                                self.one_dte_position['_mon_bad_ticks'] = _mon_bad_1dte
                                if _mon_bad_1dte < 2:
                                    print(f"  [TICK] 1DTE监控线程止损警告 #{_mon_bad_1dte}: {pnl_pct_1dte:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                          f"${entry_opt_1dte:.2f}→${opt_price_1dte:.2f} | 等待二次确认...")
                                else:
                                    # v10.7: 触发前用quote API二次验证
                                    verified_1dte = self._verify_pnl_with_quote(self.one_dte_position, entry_opt_1dte)
                                    if verified_1dte is not None and verified_1dte > -stop_loss_pct:
                                        print(f"  [WARN][X] 1DTE监控线程止损二次验证失败: tick={pnl_pct_1dte:.1f}% quote={verified_1dte:.1f}%, 跳过")
                                        self.one_dte_position['_mon_bad_ticks'] = 0
                                    else:
                                        # 原子检查+设置，防止与tick回调竞态
                                        if self._trade_lock.acquire(timeout=0.01):
                                            try:
                                                if self._1dte_pnl_stop_loss_fired:
                                                    continue
                                                self._1dte_pnl_stop_loss_fired = True
                                            finally:
                                                self._trade_lock.release()
                                        else:
                                            continue
                                        self.one_dte_position['_mon_bad_ticks'] = 0
                                        print(f"  [ALARM] [1DTE实时止损] 监控线程触发! {pnl_pct_1dte:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                              f"入场${entry_opt_1dte:.2f} → 当前${opt_price_1dte:.2f}")
                                        self._add_event(
                                            f"[ALARM] [1DTE实时止损] 监控线程 {pnl_pct_1dte:.1f}% ≤ -{stop_loss_pct:.0f}% | "
                                            f"${entry_opt_1dte:.2f}→${opt_price_1dte:.2f}", "trade")
                                        self._close_1dte_position(
                                            f"1DTE实时止损({pnl_pct_1dte:.1f}%≤-{stop_loss_pct:.0f}%)", opt_price_1dte)
                            else:
                                # 好tick: 重置坏tick计数器
                                self.one_dte_position['_mon_bad_ticks'] = 0
            except Exception as e:
                pass  # 监控线程不抛异常
            time.sleep(1)  # 每秒检查一次

    def _on_candlestick(self, symbol, candle):
        """K线回调 - 核心策略逻辑"""
        # PushCandlestick 结构: candle.candlestick.open/high/low/close/volume
        cs = candle.candlestick
        
        # 只处理已完成的K线（跳过进行中的实时更新）
        if not candle.is_confirmed:
            return

        if not self.running:
            return

        now = datetime.now()

        # 日初重置（检测新交易日，用美东时间）
        today_str = now.astimezone(TZ_ET).strftime('%Y-%m-%d')
        if self.current_date != today_str:
            if self.current_date is not None:
                print(f"\n[X] 新交易日: {today_str} | 重置日内状态")
            self.current_date = today_str
            self.session_high = 0
            self.session_low = 999999
            self.reversal_fired = False
            self.daily_signals = 0
            self.trades_today = []
            self.daily_pnl = 0
            self.position = None
            self.consecutive_losses = 0  # 新交易日重置亏损计数
            self.cooldown_remaining = 0  # 新交易日重置冷却
            self.last_loss_dir = None    # 新交易日重置亏损方向
            self.engine.reset_day()  # v6.2 重置 FilterEngine
            self.micro_regime.reset()  # v6.4 重置微状态
            self._daily_open_contracts = 0  # [v7.4] 重置日开仓张数
            self._breaker_until = None         # [v7.4] 重置熔断
            self._breaker_active = False       # [v7.4] 重置熔断标志
            self.pre_breakout_count = 0  # v6.4 重置前置信号计数
            self.pre_breakout_position = None  # v6.4 重置前置信号持仓
            self.scale_in_done = False  # v6.4 重置加仓标记
            # [SYM-LOCK] 新交易日重置行权价锁定状态
            self._symbol_loss_count.clear()
            self._symbol_lock_until.clear()
            # [Alpha v2] 重置双引擎状态
            if self._compression_engine:
                self._compression_engine.reset()
            if self._trigger_detector:
                self._trigger_detector.reset()
            # [PATCH V10.1] 结构突破引擎日初重置
            if self._structure_engine:
                self._structure_engine.reset()
            self._lead_score = 0.0
            self._lead_score_breakdown = {}
            self._setup_armed = False
            self._missed_opportunity_count = 0
            self._missed_details = []
            self._pnl_stop_loss_fired = False  # 重置实时止损标记
            self._1dte_pnl_stop_loss_fired = False  # 重置1DTE实时止损标记
            # L1/L2/L3 方向一致性日初重置
            self._recent_trades_dir = []
            self._recent_trades_pnl = []
            self._last_trade_close_time = 0
            self._last_trade_dir = None
            self._consecutive_dir_losses = 0
            self._daily_dir_losses = {'call': 0, 'put': 0}  # 重置每日方向亏损计数
            self.daily_total_fee = 0.0  # [fee-opt] 重置日手续费
            self._broker_dir_synced = False  # 重置broker对账同步标记
            self.wss = None  # V5.2 重置宏观情绪
            self._macro_snapshot = None
            # RSI 增量状态重置
            self._rsi_avg_gain = None
            self._rsi_avg_loss = None
            self._rsi_prev_close = None
            self._rsi_initialized = False
            # 1DTE 日初重置
            if self.one_dte_sig:
                self.one_dte_sig.reset()
            self.one_dte_position = None
            # V5.3.1 慢趋势日初重置
            self.slow_trend_active = False
            self.slow_trend_direction = None
            self.slow_trend_activation_time = None
            self.slow_trend_trade_count = 0
            self.slow_trend_consecutive_losses = 0
            self._slow_trend_activation_price = 0
            # 只在非预加载情况下清空K线数据
            if not self.one_min_candles:
                self.kline_buffer = []
                self.close_history = []
                self.volume_history = []
            self.csv_initialized = False

        # 解析1分钟K线
        bar = {
            'time': now,
            'open': float(cs.open),
            'high': float(cs.high),
            'low': float(cs.low),
            'close': float(cs.close),
            'volume': int(cs.volume),
            'turnover': float(cs.turnover),
        }

        # 更新当日高低点
        self.session_high = max(self.session_high, bar['high'])
        self.session_low = min(self.session_low, bar['low'])

        self.kline_buffer.append(bar)

        # ===== 直接存储1分钟K线用于信号检测 =====
        one_min = {
            'time': bar['time'],
            'open': bar['open'],
            'high': bar['high'],
            'low': bar['low'],
            'close': bar['close'],
            'volume': bar['volume'],
        }
        one_min['body_pct'] = abs(one_min['close'] - one_min['open']) / one_min['open'] * 100
        one_min['dir'] = 1 if one_min['close'] >= one_min['open'] else -1

        # [V10.4 PATCH C] 预热期逻辑（09:25-09:30 ET，不触发任何信号）
        et_now_warm = datetime.now(TZ_ET)
        cur_et_min_warm = et_now_warm.hour * 60 + et_now_warm.minute
        warmup_end = 9 * 60 + 30  # 09:30 ET
        if not hasattr(self, '_warmup_complete'):
            self._warmup_complete = False
        if not self._warmup_complete:
            if cur_et_min_warm < warmup_end:
                # 预热模式：只缓存K线，不触发任何信号
                self.one_min_candles.append(one_min)
                self._write_csv(one_min)
                self.current_price = one_min['close']
                self.close_history.append(one_min['close'])
                self.volume_history.append(one_min['volume'])
                self.engine.update(one_min)
                if len(self.close_history) > 1000:
                    self.close_history = self.close_history[-1000:]
                    self.volume_history = self.volume_history[-1000:]
                print(f"  [WARMUP] {now.strftime('%H:%M')} O:{one_min['open']:.2f} H:{one_min['high']:.2f} "
                      f"L:{one_min['low']:.2f} C:{one_min['close']:.2f} Vol:{one_min['volume']:,} | 跳过信号")
                return
            else:
                self._warmup_complete = True
                print(f"  [V10.4] 预热完成，{len(self.one_min_candles)}根K线就绪，信号检测已激活")

        self.one_min_candles.append(one_min)

        # 写入today.csv（供cron监控读取）
        self._write_csv(one_min)
        self.current_price = one_min['close']

        # 更新指标历史
        self.close_history.append(one_min['close'])
        self.volume_history.append(one_min['volume'])
        if len(self.close_history) > 1000:
            self.close_history = self.close_history[-1000:]
            self.volume_history = self.volume_history[-1000:]

        # v6.3 FilterEngine 预计算 + regime信息
        self.engine.update(one_min)
        # v6.4 更新微状态
        if self.cfg.get('micro_regime_enabled', True):
            self.micro_regime.update(self.engine.bars, self.engine.closes)
        # v6.3: 用当前K线更新滤镜状态（含方向判断）
        self._update_filters_current(one_min)
        # 添加regime信息到filter_status
        regime_params = self.engine.get_regime_params()
        self.filter_status['mode'] = f"{regime_params['regime']}({regime_params['lookback']}根)"
        self.filter_status['regime_detail'] = regime_params['detail']
        # v6.4 添加微状态信息
        micro_reg, micro_detail = self.micro_regime.get_regime()
        self.filter_status['micro_regime'] = micro_reg
        self.filter_status['micro_regime_detail'] = micro_detail
        self.filter_status['pre_breakout_count'] = self.pre_breakout_count
        self._save_state()

        # V5.3.1: 慢趋势检测（早于所有信号检测）
        self._update_slow_trend_state()

        # 打印1分钟K线
        d = "[GREEN]" if one_min['dir'] > 0 else "[RED]"
        sma = np.mean(self.close_history[-20:]) if len(self.close_history) >= 20 else 0
        sma_str = f" SMA20:{sma:.2f}" if sma > 0 else ""
        print(f"  {d} 1min {now.strftime('%H:%M')} "
              f"O:{one_min['open']:.2f} H:{one_min['high']:.2f} "
              f"L:{one_min['low']:.2f} C:{one_min['close']:.2f} "
              f"Vol:{one_min['volume']:,}{sma_str}")

        # ===== 每根1分钟K线都检测信号 =====
        if len(self.one_min_candles) >= self.cfg['lookback'] + 1:
            # 时间转换：长桥返回HKT(UTC+8)，需转美东(UTC-4夏令时)
            et_now = now.astimezone(TZ_ET)
            cur_min_et = et_now.hour * 60 + et_now.minute

            # 直接用1分钟K线检测
            self._check_breakout(one_min, cur_min_et)

            # v6.4 增强版衰竭反转（优先尝试）
            if not self.position:
                enhanced_fired = self._check_reversal_enhanced(one_min, cur_min_et)
                # 原版衰竭反转（增强版未触发时回退）
                if not enhanced_fired and not self.position:
                    self._check_reversal(one_min, cur_min_et)

            # P0: 趋势衰竭检测（新增）
            if not self.position:
                self._check_exhaustion(one_min, cur_min_et)

            # 1DTE 信号检测（13:30 ET 后启用）
            if self.one_dte_sig and self.one_dte_mgr:
                self._check_1dte_signal(one_min)

            # PA-Strategy v1.1 子策略
            if self.pa_engine:
                self.pa_engine.on_candlestick(one_min, cur_min_et)
            if self.iron_engine:
                self.iron_engine.on_candlestick(one_min, cur_min_et)

            # [Alpha v2] 每根已确认K线后评估Setup（压缩引擎更新）
            if self._alpha_v2_enabled and not self.position:
                self._evaluate_setup(one_min)

    def _update_heartbeat(self):
        """v8.0: 更新主循环心跳时间戳"""
        self._last_main_loop_heartbeat = time.time()

    def _check_signal_20s(self):
        """每5秒主动检测信号（v8.0: 永不阻塞）"""
        self._update_heartbeat()  # v8.0: 开始更新心跳

        if not self.running:
            return

        # v8.0: 处理异步任务（订单状态、报价结果）
        self._process_pending_orders()
        self._process_quote_results()

        if self.position:
            self._update_heartbeat()  # v8.0: 结束更新
            return

        # 双重检查：查长桥实际持仓
        try:
            if self._check_longbridge_position() > 0:
                self._update_heartbeat()
                return
        except:
            self._update_heartbeat()
            return
        # v6.3: 取消每日交易次数限制

        now = datetime.now()

        # 时间转换：HKT → ET
        et_now = now.astimezone(TZ_ET)
        cur_min_et = et_now.hour * 60 + et_now.minute

        # 检查时间窗口
        if not self._in_0dte_window(cur_min_et):
            self._update_heartbeat()
            return

        # v8.0: 获取当前正股价格（优先缓存/内存，避免阻塞SDK）
        current_price = self.current_price  # 来自_on_tick实时更新
        if current_price <= 0:
            # 兜底：使用tick缓存
            stock_tick = self._tick_price_cache.get(self.cfg.get('symbol', 'QQQ.US'), {})
            current_price = stock_tick.get('price', 0)
        if current_price <= 0:
            # 无可用价格，延迟到下次
            self._update_heartbeat()
            return

        # 构建模拟K线（用于信号检测）
        if len(self.one_min_candles) < 2:
            return

        # 用最近两根K线构建信号检测数据
        prev_bar = self.one_min_candles[-1]
        fake_bar = {
            'time': now,
            'open': prev_bar['close'],  # 开盘=前一收盘
            'high': max(prev_bar['high'], current_price),
            'low': min(prev_bar['low'], current_price),
            'close': current_price,
            'volume': prev_bar['volume'],
            'dir': 1 if current_price >= prev_bar['close'] else -1,
            'body_pct': abs(current_price - prev_bar['close']) / prev_bar['close'] * 100,
        }

        # 更新当日高低点
        self.session_high = max(self.session_high, current_price)
        self.session_low = min(self.session_low, current_price)

        # v6.2 同步 FilterEngine（用于5秒轮询的滤镜状态）
        self.engine.session_high = self.session_high
        self.engine.session_low = self.session_low
        # 注意：不调用 engine.update(fake_bar)，避免假K线污染SMA/趋势计算

        # [FAIL] 信号检测已移至 _on_candlestick（只用真实K线，避免假K线伪造突破）
        # _check_breakout / _check_reversal / _check_reversal_enhanced 不在此调用

        # ===== [V10.6 PATCH] [ALPHA-v7] Market open freeze (09:30-09:35 ET) =====
        # Configurable freeze window: blocks all entry signals during volatile open
        _freeze_sec = self.cfg.get('freeze_on_open', {}).get('end_seconds', 300)
        _sess_start = 9 * 60 + 30
        _freeze_min = _freeze_sec // 60  # e.g. 300s → 5min
        if _sess_start <= cur_min_et < _sess_start + _freeze_min:
            if not getattr(self, '_freeze_logged', False):
                _freeze_end_et = cur_min_et + _freeze_min
                _h, _m = (_sess_start + _freeze_min) // 60, (_sess_start + _freeze_min) % 60
                print(f"  [ALPHA-v7] 🔒 开盘冻结期 (09:30-{_h:02d}:{_m:02d} ET)：禁止所有开仓")
                self._freeze_logged = True
            self._update_heartbeat()
            return
        self._freeze_logged = False
        # ===== [ALPHA-v7] 脉冲止盈冷却 + 顶部反转PUT + 暴力反转CALL =====
        _av7_cfg = self.cfg.get("alpha_v7", {})

        # --- 脉冲止盈冷却: 最近盈利>30%后5min内禁止同方向 ---
        _pc_cfg = _av7_cfg.get("pulse_cooldown", {})
        if _pc_cfg.get("enabled", True):
            _pc_sec = _pc_cfg.get("cooldown_seconds", 300)
            _pc_thr = _pc_cfg.get("profit_threshold_pct", 30.0)
            _last_close = getattr(self, "_last_trade_close_time", 0)
            _last_dir = getattr(self, "_last_trade_dir", None)
            _last_pnl = getattr(self, "_last_trade_close_pnl_pct", 0.0)
            if _last_close > 0 and _last_dir is not None:
                _elapsed = time.time() - _last_close
                if _elapsed < _pc_sec and _last_pnl > _pc_thr:
                    _cd_remaining = int(_pc_sec - _elapsed)
                    print(f"  [ALPHA-v7] 🔄 脉冲冷却({_last_dir}): 上笔盈利{_last_pnl:.0f}%, 还需{cd_remaining}s")
                    self._update_heartbeat()
                    return

        # --- 顶部反转PUT: 百分位>85% + 长上影/连续2阴 ---
        _tr_cfg = _av7_cfg.get("top_reversal_put", {})
        if _tr_cfg.get("enabled", True) and not self.position and len(self.one_min_candles) >= 3:
            _tr_last = self.one_min_candles[-1]
            _tr_prev = self.one_min_candles[-2]
            _dly_range = self.session_high - self.session_low if self.session_high > self.session_low else 1.0
            _dly_pct = (current_price - self.session_low) / _dly_range * 100.0
            if _dly_pct > _tr_cfg.get("percentile_threshold", 85.0):
                # 长上影: 上影线 > 实体*2
                _upper_shadow = _tr_last["high"] - max(_tr_last["open"], _tr_last["close"])
                _body = abs(_tr_last["close"] - _tr_last["open"])
                _has_long_upper = _body > 0 and _upper_shadow > _body * 2
                _two_bear = _tr_last["close"] < _tr_last["open"] and _tr_prev["close"] < _tr_prev["open"]
                if _has_long_upper or _two_bear:
                    _tr_offset = _tr_cfg.get("strike_offset", 1.5)
                    _tr_mult = _tr_cfg.get("position_multiplier", 0.4)
                    _tr_sig = {
                        "dir": "put",
                        "signal_type": "top_reversal",
                        "price": current_price,
                        "pos_mult": _tr_mult,
                        "reason": "顶部反转PUT: 百分位>{:.0f}% + {}".format(_dly_pct, "长上影" if _has_long_upper else "连续2阴"),
                        "entry_signal": {
                            "primary_type": "top_reversal",
                            "trigger_reason": "长上影" if _has_long_upper else "连续2阴",
                            "entry_percentile": round(_dly_pct, 1),
                        },
                    }
                    self._execute_trade(_tr_sig)
                    self._update_heartbeat()
                    return

        # --- 暴力反转CALL: 跌幅>0.5% + 收盘在最低10% + 下一根收复50% ---
        _vr_cfg = _av7_cfg.get("violent_reversal", {})
        if _vr_cfg.get("enabled", True) and not self.position and len(self.one_min_candles) >= 3:
            _vr_last = self.one_min_candles[-1]
            _vr_prev = self.one_min_candles[-2]
            _drop_thr = _vr_cfg.get("drop_threshold_pct", 0.5)
            _body_pct = abs(_vr_prev["close"] - _vr_prev["open"]) / _vr_prev["open"] * 100.0 if _vr_prev["open"] > 0 else 0
            _prev_drop = _body_pct > _drop_thr and _vr_prev["close"] < _vr_prev["open"]
            _close_in_low10 = _vr_prev["close"] <= _vr_prev["low"] + (_vr_prev["high"] - _vr_prev["low"]) * 0.1
            if _prev_drop and _close_in_low10:
                # 检查当前K线是否收复50%失地
                _recovery_50 = _vr_prev["open"] - (_vr_prev["open"] - _vr_prev["close"]) * 0.5
                if _vr_last["close"] > _recovery_50:
                    _vr_mult = _vr_cfg.get("position_multiplier", 0.6)
                    _vr_sig = {
                        "dir": "call",
                        "signal_type": "violent_reversal",
                        "price": current_price,
                        "pos_mult": _vr_mult,
                        "reason": "暴力反转头: 前K跌{:.1f}% + 收复50%".format(_body_pct),
                        "entry_signal": {
                            "primary_type": "violent_reversal",
                            "trigger_reason": "巨阴线反转",
                            "entry_percentile": round((current_price - self.session_low) / max(_dly_range, 0.01) * 100.0, 1),
                        },
                    }
                    self._execute_trade(_vr_sig)
                    self._update_heartbeat()
                    return

        # v6.4 前置实时突破信号检测（基于tick价格，非假K线）
        if not self.position and self.cfg.get('pre_breakout_enabled', True):
            self.detect_pre_breakout(current_price, cur_min_et)

        # [PATCH V10.1] Module 4: 高优先级结构突破检测（逆势做多专用通道）
        if not self.position and self._structure_engine:
            is_setup, entry, sl, conf = self._structure_engine.detect_bullish_breakout(self.one_min_candles)
            if is_setup and conf >= 75:
                self._add_event('STRUCTURE_BREAKOUT_CALL entry=%.2f conf=%d' % (entry, conf), 'signal')
                print(f"  [PATCH V10.1][X] 结构突破做多! entry=${entry:.2f} sl=${sl:.2f} conf={conf}")
                structure_sig = {
                    'dir': 'call',
                    'signal_type': 'structure_breakout',
                    'confidence': conf,
                    'stop_loss_pct': 0.015,
                    'take_profit_pct': 0.04,
                    'price': entry,
                    'sl': sl,
                    'tp': entry * 1.04,
                    'pos_mult': 0.8,
                    'regime': 'neutral',
                    'reason': f'结构突破做多@{entry:.2f}(conf={conf})'
                }
                # Module 4 信号跳过 WSS/Trend 检查，直接执行
                self._execute_trade(structure_sig)
                self._update_heartbeat()
                return

        # [Alpha v2] 蓄力-爆发双引擎触发检测
        if not self.position and self._alpha_v2_enabled and self._alpha_fallback != 'legacy':
            alpha_sig = self._check_trigger(current_price, cur_min_et)
            if alpha_sig:
                self._execute_trade(alpha_sig)
                return  # 触发后跳过后续检查

        # v6.4 分批加仓检查
        if self.position and not self.scale_in_done and self.cfg.get('scale_in_enabled', True):
            self._check_scale_in(current_price)

        # 1DTE 持仓监控
        if self.one_dte_position:
            self._check_1dte_position(current_price)

        # PA-Strategy v1.1 定时检查
        if self.pa_engine:
            self.pa_engine.on_timer(cur_min_et)

        self._update_heartbeat()  # v8.0: 结束更新（保证间隔 <= 5秒）

    def _update_filters_current(self, bar):
        """用当前K线更新过滤器状态并保存（供Web实时显示）"""
        entry_price = bar['close']
        ref_dir = 'call' if bar['close'] >= bar['open'] else 'put'
        vh = self.volume_history
        vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
        core_ok, core_filters = self.engine.check_filters(ref_dir, entry_price, bar, vol_avg)
        # v6.3: 包含regime信息
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']
        pre_ok, pre_filters, _ = self.engine.check_preloaded(ref_dir, regime=regime)
        lb = regime_params['lookback']
        self.filter_status.update({
            'sma20': pre_filters.get('sma20', self.filter_status.get('sma20', {})),
            'sma50': pre_filters.get('sma50', self.filter_status.get('sma50', {})),
            'volume': core_filters.get('volume', self.filter_status.get('volume', {})),
            'momentum': core_filters.get('momentum', self.filter_status.get('momentum', {})),
            'body': core_filters.get('body', self.filter_status.get('body', {})),
            'price_pos': pre_filters.get('price_pos', self.filter_status.get('price_pos', {})),
            'trend': pre_filters.get('trend', self.filter_status.get('trend', {})),
            'vwap': pre_filters.get('vwap', self.filter_status.get('vwap', {})),
            'macd': pre_filters.get('macd', self.filter_status.get('macd', {})),
            'dir': '做多' if ref_dir == 'call' else '做空',
            'mode': f'{regime}({lb}根)',
            'regime_detail': regime_params['detail'],
            'price': f'${entry_price:.2f}',
            'all_ok': pre_ok and core_ok,
        })
        self._save_state()

    # ===== V5.3.1 慢趋势自适应子系统 =====

    def _compute_intraday_vwap(self):
        """计算日内VWAP及日内高低点"""
        total_pv = 0.0
        total_vol = 0.0
        intraday_high = 0.0
        intraday_low = float('inf')
        for c in self.one_min_candles:
            typical = (c['high'] + c['low'] + c['close']) / 3
            total_pv += typical * c['volume']
            total_vol += c['volume']
            intraday_high = max(intraday_high, c['high'])
            intraday_low = min(intraday_low, c['low'])
        vwap = total_pv / total_vol if total_vol > 0 else 0
        return vwap, intraday_high, intraday_low if intraday_low != float('inf') else 0

    def _detect_slow_trend(self):
        """检测慢涨/慢跌行情，返回 (is_slow_trend: bool, direction: str | None)"""
        cfg = self._slow_trend_cfg
        if not cfg.get('enabled', False):
            return False, None

        det = cfg.get('detection', {})
        min_bars = det.get('min_consecutive_bars', 3)
        cs = self.one_min_candles
        if len(cs) < min_bars + 1:
            return False, None

        lookback = max(min_bars, 10)
        recent = cs[-lookback:]
        vwap, intraday_high, intraday_low = self._compute_intraday_vwap()
        current_price = cs[-1]['close']

        def _check_direction(direction):
            """检查指定方向的慢趋势"""
            if direction == 'up':
                is_pos = lambda c: c['close'] >= c['open']
            else:
                is_pos = lambda c: c['close'] < c['open']

            consecutive = 0
            for c in reversed(recent):
                if is_pos(c):
                    consecutive += 1
                else:
                    break
            if consecutive < min_bars:
                if consecutive < min_bars:
                    # v6.4.2: 记录检测失败原因
                    if hasattr(self, '_slow_trend_debug') and self._slow_trend_debug:
                        print(f'  [SLOW] 检测失败({direction}): 连续{consecutive}根 < 要求{min_bars}根')
                    return False

            opposite_count = sum(1 for c in recent[-consecutive:] if not is_pos(c))
            max_opp = det.get('max_opposite_bars', 1)
            if opposite_count > max_opp:
                return False

            if direction == 'up':
                move_pct = (current_price - recent[-consecutive]['open']) / recent[-consecutive]['open']
            else:
                move_pct = (recent[-consecutive]['open'] - current_price) / recent[-consecutive]['open']
            min_move = det.get('min_total_move_pct', 0.003)
            max_move = det.get('max_total_move_pct', 0.008)
            if move_pct < min_move or move_pct > max_move:
                return False

            if det.get('vwap_check_enabled', True) and vwap > 0:
                if direction == 'up' and current_price < vwap:
                    # v6.4.2: VWAP初破豁免 - 价格刚从VWAP下方突破并站稳2根K线
                    if len(recent) >= 3:
                        prev2_vwap_ok = all(c['close'] >= vwap for c in recent[-2:])
                        prev3_below = recent[-3]['close'] < vwap if len(recent) >= 3 else False
                        if prev2_vwap_ok and prev3_below:
                            pass  # VWAP初破豁免
                        else:
                            return False
                    else:
                        return False
                if direction == 'down' and current_price > vwap:
                    # v6.4.2: VWAP初破豁免 - 价格刚从VWAP上方跌破并站稳2根K线
                    if len(recent) >= 3:
                        prev2_vwap_ok = all(c['close'] <= vwap for c in recent[-2:])
                        prev3_above = recent[-3]['close'] > vwap if len(recent) >= 3 else False
                        if prev2_vwap_ok and prev3_above:
                            pass  # VWAP初破豁免
                        else:
                            return False
                    else:
                        return False

            max_dist = det.get('max_distance_from_extreme', 0.003)
            if direction == 'up' and intraday_high > 0:
                dist = (intraday_high - current_price) / intraday_high
                if dist > max_dist:
                    return False
            if direction == 'down' and intraday_low > 0:
                dist = (current_price - intraday_low) / intraday_low
                if dist > max_dist:
                    return False

            return True

        if _check_direction('up'):
            return True, 'up'
        if _check_direction('down'):
            return True, 'down'
        return False, None

    def _update_slow_trend_state(self):
        """更新慢趋势状态（激活/退出），在每根K线收盘后调用"""
        cfg = self._slow_trend_cfg
        if not cfg.get('enabled', False):
            return
        det = cfg.get('detection', {})
        is_st, direction = self._detect_slow_trend()
        now = time.time()

        if self.slow_trend_active:
            if now - self.slow_trend_activation_time < det.get('min_active_minutes', 5) * 60:
                return

            cs = self.one_min_candles

            # P0: 累计方向偏差退出（价格反向运动超过阈值）
            if hasattr(self, '_slow_trend_activation_price') and self._slow_trend_activation_price > 0:
                act_price = self._slow_trend_activation_price
                current_price = cs[-1]['close'] if cs else 0
                max_dev = det.get('max_total_move_pct', 0.008)  # 用同一阈值
                if current_price > 0 and act_price > 0:
                    if self.slow_trend_direction == 'up':
                        deviation = (act_price - current_price) / act_price
                    else:
                        deviation = (current_price - act_price) / act_price
                    if deviation > max_dev:
                        self.slow_trend_active = False
                        self.slow_trend_direction = None
                        print(f"  [SLOW] 慢趋势退出: 累计方向偏差{deviation*100:.2f}%>{max_dev*100:.1f}% (激活价${act_price:.2f}→当前${current_price:.2f})")
                        return

            if len(cs) >= 2:
                last2 = cs[-2:]
                vwap, _, _ = self._compute_intraday_vwap()
                if self.slow_trend_direction == 'up':
                    if (last2[0]['close'] < last2[0]['open'] and last2[1]['close'] < last2[1]['open']
                            and vwap > 0 and last2[1]['close'] < vwap):
                        self.slow_trend_active = False
                        self.slow_trend_direction = None
                        print(f"  [SLOW] 慢趋势退出: 连续2根阴线跌破VWAP")
                        return
                elif self.slow_trend_direction == 'down':
                    if (last2[0]['close'] > last2[0]['open'] and last2[1]['close'] > last2[1]['open']
                            and vwap > 0 and last2[1]['close'] > vwap):
                        self.slow_trend_active = False
                        self.slow_trend_direction = None
                        print(f"  [SLOW] 慢趋势退出: 连续2根阳线突破VWAP")
                        return

            if not is_st or direction != self.slow_trend_direction:
                self.slow_trend_active = False
                self.slow_trend_direction = None
                print(f"  [SLOW] 慢趋势退出: 条件不再满足")
        else:
            if is_st and direction:
                # P1: 开盘冷却期 — 09:35 ET 后才允许激活
                cs_local = self.one_min_candles
                if cs_local:
                    last_time = cs_local[-1].get('time')
                    if last_time and hasattr(last_time, 'astimezone'):
                        from zoneinfo import ZoneInfo
                        et_time = last_time.astimezone(ZoneInfo("America/New_York"))
                        et_hm = et_time.hour * 60 + et_time.minute
                        if et_hm < 9 * 60 + 35:
                            return  # 开盘前5分钟不激活

                self.slow_trend_active = True
                self.slow_trend_direction = direction
                self.slow_trend_activation_time = now
                self._slow_trend_activation_price = cs_local[-1]['close'] if cs_local else 0
                print(f"  [SLOW] 慢趋势激活: {direction} @${self._slow_trend_activation_price:.2f}")
                # v6.4.2: 慢趋势激活时强制设置 regime=trending
                if hasattr(self, 'filter_status') and isinstance(self.filter_status, dict):
                    self.filter_status['micro_regime'] = 'micro_trending'
                    self.filter_status['micro_regime_detail'] = f'slow_trend {direction}'

    def _check_slow_breakout(self, direction, bar):
        """慢趋势专用信号通道（简化入场条件）"""
        cfg = self._slow_trend_cfg
        entry = cfg.get('entry', {})
        risk = cfg.get('risk', {})

        if self.slow_trend_trade_count >= risk.get('max_daily_signals', 3):
            return
        if self.slow_trend_consecutive_losses >= risk.get('max_consecutive_losses', 2):
            return

        if direction == 'call':
            if bar['close'] <= bar['open']:
                return
        else:
            if bar['close'] >= bar['open']:
                return

        consec_bars = entry.get('consecutive_close_bars', 3)
        cs = self.one_min_candles
        if len(cs) < consec_bars:
            return
        recent_closes = [c['close'] for c in cs[-consec_bars:]]
        if direction == 'call':
            if not all(recent_closes[i] > recent_closes[i-1] for i in range(1, len(recent_closes))):
                return
        else:
            if not all(recent_closes[i] < recent_closes[i-1] for i in range(1, len(recent_closes))):
                return

        vh = self.volume_history
        vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
        vol_mult = entry.get('volume_mult', 0.25)
        # v6.4.2: 单根K线量能检查 + 累计量能确认（3根总和 > 均量*0.5）
        if vol_avg > 0:
            single_ok = bar['volume'] >= vol_avg * vol_mult
            if not single_ok:
                # 累计量能确认：最近3根K线总成交量
                cs_recent = self.one_min_candles[-3:] if len(self.one_min_candles) >= 3 else self.one_min_candles
                cum_vol = sum(c['volume'] for c in cs_recent)
                cum_ok = cum_vol >= vol_avg * 0.5
                if not cum_ok:
                    return

        body = abs(bar['close'] - bar['open'])
        shadow = abs(bar['high'] - max(bar['open'], bar['close'])) if direction == 'call' else abs(min(bar['open'], bar['close']) - bar['low'])
        max_ratio = entry.get('max_shadow_to_body_ratio', 3.5)
        if body > 0 and shadow > body * max_ratio:
            return

        min_body_pct = entry.get('min_body_pct', 0.00005)
        body_pct = body / bar['open'] if bar['open'] else 0
        if body_pct < min_body_pct:
            return

        rsi = self._calc_rsi(self.cfg.get('rsi_period', 14))
        if direction == 'call' and rsi > entry.get('rsi_limit_long', 80):
            return
        if direction == 'put' and rsi < entry.get('rsi_limit_short', 20):
            return

        pre_ok, pre_filters, bonus_count = self.engine.check_preloaded(direction, regime='neutral')
        preloaded_pass = entry.get('preloaded_pass_required', 2)
        vwap_pass = pre_filters.get('vwap', {}).get('ok', False)
        sma20_pass = pre_filters.get('sma20', {}).get('ok', False)
        # v6.4.2: 慢趋势放宽过滤器 - 只需VWAP或SMA20其一通过即可（不依赖bonus_count）
        if not vwap_pass and not sma20_pass and bonus_count < preloaded_pass:
            return
        pos_mult = risk.get('position_mult', 0.5)
        sig = {
            'dir': direction,
            'reason': f'slow_breakout({self.slow_trend_direction})@{bar["close"]:.2f}',
            'price': bar['close'],
            'sl': bar['close'] * (1 - 0.003) if direction == 'call' else bar['close'] * (1 + 0.003),
            'tp': bar['close'] * (1 + self.cfg.get('tp', 0.30)) if direction == 'call' else bar['close'] * (1 - self.cfg.get('tp', 0.30)),
            'sl_pct': 0.003,
            'tp_partial_pct': 0.80,
            'timeout_bars': risk.get('time_stop_minutes', 6),
            'pos_mult': pos_mult,
            'regime': 'slow_trend',
            'signal_type': 'slow_breakout',
            'is_slow_trend': True,
            'score': 100,
        }

        print(f"  [SLOW] 慢趋势{direction}信号@${bar['close']:.2f} | RSI={rsi:.1f} | 量={bar['volume']:,}")
        self._add_event(f"[SLOW] 慢趋势{direction}@${bar['close']:.2f} | RSI={rsi:.1f} | O={bar['open']:.2f} H={bar['high']:.2f} L={bar['low']:.2f} C={bar['close']:.2f} V={bar['volume']:,}", "signal")
        self._execute_trade(sig)

    def _check_breakout(self, bar, cur_min):
        """v6.3 动态过滤突破信号（根据市场状态自适应）"""
        # V5.3 L1: 信号锁（防止并发信号检测）
        if not self._signal_lock.acquire(timeout=0.001):
            return
        try:
            return self._check_breakout_inner(bar, cur_min)
        finally:
            self._signal_lock.release()

    def _check_breakout_inner(self, bar, cur_min):
        """突破信号检测（内部实现，受信号锁保护）"""
        # 时间窗口
        if not self._in_0dte_window(cur_min):
            return
        # 主策略独立运行：只在有非pre_breakout持仓时阻塞
        if self.position and self.position.get('signal_type') != 'pre_breakout':
            return
        # 双重检查：查长桥实际持仓
        try:
            if self._check_longbridge_position() > 0:
                return
        except:
            return

        # ===== V5.3.1 慢趋势分支 =====
        if self.slow_trend_active:
            if self.slow_trend_direction == 'up':
                return self._check_slow_breakout('call', bar)
            elif self.slow_trend_direction == 'down':
                return self._check_slow_breakout('put', bar)

        # v6.3: 取消每日交易次数限制
        if self.daily_pnl <= -self.actual_capital * self.cfg['daily_limit'] / 100:
            self._update_filters_current(bar)
            return
        # RSI过滤 (V5.3 P1-B: 强趋势时放宽限制)
        rsi = self._calc_rsi(self.cfg['rsi_period'])
        rsi_ob = self.cfg['rsi_overbought']  # 默认75
        rsi_os = self.cfg['rsi_oversold']     # 默认25
        # 强趋势时放宽RSI限制
        if self.cfg.get('rsi_relax_enabled', True):
            strong_up, _ = self.engine.is_strong_trend('call')
            strong_dn, _ = self.engine.is_strong_trend('put')
            if strong_up:
                rsi_ob = self.cfg.get('rsi_strong_limit_long', 75)  # 强趋势做多: 75
            if strong_dn:
                rsi_os = self.cfg.get('rsi_strong_limit_short', 30)  # 强趋势做空: 30
        if rsi > rsi_ob:
            self._update_filters_current(bar)
            return
        if rsi < rsi_os:
            self._update_filters_current(bar)
            return

        # ===== P0: 时段风控（高风险时段提高门槛）=====
        et_hour = cur_min.hour
        et_min = cur_min.minute
        # 开盘前15分钟（9:30-9:45）：波动大，信号不可靠
        if et_hour == 9 and et_min < 45:
            # 开盘时段需要更强的确认
            if len(self.one_min_candles) >= 3:
                recent_3 = self.one_min_candles[-3:]
                if sig_dir == 'call':
                    # 做多需要连续3根阳线
                    if not all(c['close'] >= c['open'] for c in recent_3):
                        return
                else:
                    # 做空需要连续3根阴线
                    if not all(c['close'] <= c['open'] for c in recent_3):
                        return

        # ===== v6.3 市场状态检测 =====
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']

        cs = self.one_min_candles
        # 动态lookback：趋势市3根，震荡市2根，中性3根
        lb = regime_params['lookback']
        if len(cs) < lb + 1:
            self._update_filters_current(bar)
            return

        entry_price = bar['close']

        # ===== v6.3 动态突破检测 =====
        # 只用一个lookback（动态），不再双路径
        upper = max(c['high'] for c in cs[-lb-1:-1])
        lower = min(c['low'] for c in cs[-lb-1:-1])

        # 突破检测
        gap_up = (entry_price - upper) / upper if upper > 0 else 999
        gap_dn = (lower - entry_price) / lower if lower > 0 else 999
        max_gap = self.cfg['max_gap'] * regime_params['gap_mult']

        sig_dir = None
        if entry_price > upper and gap_up < max_gap:
            sig_dir = 'call'
        elif entry_price < lower and gap_dn < max_gap:
            sig_dir = 'put'

        if not sig_dir:
            return

        # ===== [PATCH V10.1] Module 3: 动能衰竭检测（防止地板追空 704.9）=====
        if self._enable_momentum_exhaustion and sig_dir == 'put' and not self._check_momentum_exhaustion():
            print(f"  [PATCH V10.1][X] 动能衰竭拒绝做空: 底部结构衰竭信号")
            self._add_event('REJECTED_MOMENTUM_EXHAUSTION_put', 'signal')
            return

        # ===== P0: 动量衰竭检测（防止追高）=====
        # 检查最近3根K线的动量是否递减
        if len(cs) >= 4:
            recent = cs[-4:]  # 最近4根K线
            if sig_dir == 'call':
                # 做多：检查高点是否递减（动量衰竭）
                highs = [c['high'] for c in recent]
                # 如果最近2根高点 < 前2根高点，说明动量衰竭
                if len(highs) >= 4:
                    recent_high_avg = np.mean(highs[-2:])
                    prev_high_avg = np.mean(highs[:2])
                    if recent_high_avg < prev_high_avg * 0.999:  # 高点下降0.1%以上
                        print(f"  [WARN][X] 动量衰竭拒绝做多: 近高点${recent_high_avg:.2f} < 前高点${prev_high_avg:.2f}")
                        return
                # 检查是否连续长上影线（拒绝信号）
                upper_wicks = []
                for c in recent[-3:]:
                    body_top = max(c['open'], c['close'])
                    wick = (c['high'] - body_top) / body_top * 100 if body_top > 0 else 0
                    upper_wicks.append(wick)
                if sum(1 for w in upper_wicks if w > 0.05) >= 2:  # 2根有长上影
                    print(f"  [WARN][X] 长上影线拒绝做多: {upper_wicks}")
                    return
            else:  # put
                # 做空：检查低点是否递增（动量衰竭）
                lows = [c['low'] for c in recent]
                if len(lows) >= 4:
                    recent_low_avg = np.mean(lows[-2:])
                    prev_low_avg = np.mean(lows[:2])
                    if recent_low_avg > prev_low_avg * 1.001:  # 低点上升0.1%以上
                        print(f"  [WARN][X] 动量衰竭拒绝做空: 近低点${recent_low_avg:.2f} > 前低点${prev_low_avg:.2f}")
                        return
                # 检查是否连续长下影线
                lower_wicks = []
                for c in recent[-3:]:
                    body_bottom = min(c['open'], c['close'])
                    wick = (body_bottom - c['low']) / body_bottom * 100 if body_bottom > 0 else 0
                    lower_wicks.append(wick)
                if sum(1 for w in lower_wicks if w > 0.05) >= 2:
                    print(f"  [WARN][X] 长下影线拒绝做空: {lower_wicks}")
                    return

        # ===== P0: 量价背离检测 =====
        # 价格创新高但量能萎缩，说明突破可能失败
        if len(cs) >= 5:
            if sig_dir == 'call':
                # 检查价格是否接近今日高点
                price_near_high = (entry_price - self.session_low) / (self.session_high - self.session_low) > 0.8
                if price_near_high and len(vh) >= 5:
                    recent_vol = np.mean(vh[-3:])
                    prev_vol = np.mean(vh[-6:-3]) if len(vh) >= 6 else recent_vol
                    if recent_vol < prev_vol * 0.8:  # 量能萎缩20%以上
                        print(f"  [WARN][X] 量价背离拒绝做多: 价格高位但量能萎缩{recent_vol:.0f}<{prev_vol:.0f}")
                        return
            else:  # put
                price_near_low = (self.session_high - entry_price) / (self.session_high - self.session_low) > 0.8
                if price_near_low and len(vh) >= 5:
                    recent_vol = np.mean(vh[-3:])
                    prev_vol = np.mean(vh[-6:-3]) if len(vh) >= 6 else recent_vol
                    if recent_vol < prev_vol * 0.8:
                        print(f"  [WARN][X] 量价背离拒绝做空: 价格低位但量能萎缩{recent_vol:.0f}<{prev_vol:.0f}")
                        return

        # ===== 动量确认：当前K线同向 =====
        mom_ok = (bar['close'] >= bar['open']) if sig_dir == 'call' else (bar['close'] <= bar['open'])
        if not mom_ok:
            return

        # ===== 量能确认（动态阈值）=====
        vh = self.volume_history
        vol_avg = np.mean(vh[-20:]) if len(vh) >= 20 else 0
        cur_vol = bar['volume']
        vol_ok = cur_vol >= vol_avg * regime_params['vol_mult'] if vol_avg > 0 else True
        if not vol_ok:
            return

        # ===== 实体确认（动态阈值）====
        cur_body = abs(bar['close'] - bar['open']) / bar['open'] if bar['open'] else 0
        body_ok = cur_body >= regime_params['min_body']
        if not body_ok:
            return

        # ===== P0: VWAP偏离度过滤（防止追高/追低）=====
        # 价格远离VWAP时，突破更容易失败
        if self.engine.vwap > 0:
            vwap_dev = abs(entry_price - self.engine.vwap) / self.engine.vwap
            max_vwap_dev = self.cfg.get('max_vwap_deviation', 0.003)  # 默认0.3%
            if vwap_dev > max_vwap_dev:
                if sig_dir == 'call' and entry_price > self.engine.vwap:
                    print(f"  [WARN][X] VWAP偏离拒绝做多: 价格${entry_price:.2f} > VWAP${self.engine.vwap:.2f}，偏离{vwap_dev*100:.2f}%")
                    return
                elif sig_dir == 'put' and entry_price < self.engine.vwap:
                    print(f"  [WARN][X] VWAP偏离拒绝做空: 价格${entry_price:.2f} < VWAP${self.engine.vwap:.2f}，偏离{vwap_dev*100:.2f}%")
                    return

        # ===== 价格位置过滤：动态阈值 based on regime =====
        if self.session_high > self.session_low:
            price_pos = (entry_price - self.session_low) / (self.session_high - self.session_low)
            regime = regime_params['regime']
            pp_cfg = self.cfg.get('price_position', {})
            if sig_dir == 'call':
                max_long = pp_cfg.get(regime, {}).get('max_long', 0.85)
                if price_pos > max_long:
                    print(f"  [X] 做多拒绝: 价格${entry_price:.2f}在今日高位({price_pos:.0%})，超过{regime}允许上限({max_long:.0%})")
                    return
            if sig_dir == 'put':
                min_short = pp_cfg.get(regime, {}).get('min_short', 0.15)
                if price_pos < min_short:
                    print(f"  [X] 做空拒绝: 价格${entry_price:.2f}在今日低位({price_pos:.0%})，低于{regime}允许下限({min_short:.0%})")
                    return

        # ===== 回踩确认（趋势市+动量豁免）=====
        if regime_params['pullback']:
            # 动量豁免：连续3根同向K线 → 跳过回踩，直接追入
            recent_3 = cs[-3:] if len(cs) >= 3 else cs
            if sig_dir == 'call':
                consecutive_bull = sum(1 for b in recent_3 if b['close'] >= b['open'])
                if consecutive_bull >= 3:
                    print(f"  [FAST] 动量直入: 连续{consecutive_bull}根阳线，跳过回踩")
                else:
                    prev = cs[-2] if len(cs) >= 2 else None
                    if prev:
                        # [Alpha v2] 使用 Type A/B/C 分类替换旧逻辑
                        if self._alpha_v2_enabled and self._alpha_fallback != 'legacy':
                            pullback_type = self._classify_pullback(
                                bar, prev, sig_dir,
                                vwap=self.engine.vwap,
                                breakout_price=entry_price
                            )
                            if pullback_type == 'C':
                                return  # 衰竭回踩，拒绝入场
                            # Type A / B 允许通过
                        else:
                            # Legacy逻辑：做多要求前1根必须是阴线
                            if prev['close'] > prev['open']:
                                print(f"  [X] 做多回踩拒绝: 前一根是阳线(${prev['close']:.2f}>${prev['open']:.2f})，需要阴线回调")
                                return
            elif sig_dir == 'put':
                consecutive_bear = sum(1 for b in recent_3 if b['close'] <= b['open'])
                if consecutive_bear >= 3:
                    print(f"  [FAST] 动量直入: 连续{consecutive_bear}根阴线，跳过回踩")
                else:
                    prev = cs[-2] if len(cs) >= 2 else None
                    if prev:
                        if self._alpha_v2_enabled and self._alpha_fallback != 'legacy':
                            pullback_type = self._classify_pullback(
                                bar, prev, sig_dir,
                                vwap=self.engine.vwap,
                                breakout_price=entry_price
                            )
                            if pullback_type == 'C':
                                return  # 衰竭回踩，拒绝入场
                        else:
                            # Legacy逻辑：做空要求前1根必须是阳线
                            if prev['close'] < prev['open']:
                                print(f"  [X] 做空回踩拒绝: 前一根是阴线(${prev['close']:.2f}<${prev['open']:.2f})，需要阳线回调")
                                return

        # ===== 预加载滤镜（动态阈值）=====
        pre_ok, pre_filters, bonus_count = self.engine.check_preloaded(sig_dir, regime=regime)
        preloaded_pass = regime_params['preloaded_pass']
        if bonus_count < preloaded_pass:
            fails = [k for k, v in pre_filters.items() if not v.get('ok')]
            # 打印详细的预加载滤镜日志
            print(f"  [X] {sig_dir}(regime={regime}) 预加载滤镜不足({bonus_count}/{preloaded_pass}): {', '.join(fails)}")
            print(f"  [LIST] 滤镜详情:")
            print(f"    SMA20: {'[X]' if pre_filters.get('sma20', {}).get('ok') else '[X]'} {pre_filters.get('sma20', {}).get('detail', '')}")
            print(f"    SMA50: {'[X]' if pre_filters.get('sma50', {}).get('ok') else '[X]'} {pre_filters.get('sma50', {}).get('detail', '')}")
            print(f"    价格位置: {'[X]' if pre_filters.get('price_pos', {}).get('ok') else '[X]'} {pre_filters.get('price_pos', {}).get('detail', '')}")
            print(f"    趋势: {'[X]' if pre_filters.get('trend', {}).get('ok') else '[X]'} {pre_filters.get('trend', {}).get('detail', '')}")
            print(f"    VWAP: {'[X]' if pre_filters.get('vwap', {}).get('ok') else '[X]'} {pre_filters.get('vwap', {}).get('detail', '')}")
            print(f"    MACD: {'[X]' if pre_filters.get('macd', {}).get('ok') else '[X]'} {pre_filters.get('macd', {}).get('detail', '')}")
            return

        # ===== 核心过滤状态（供Web显示）=====
        core_ok, core_filters = self.engine.check_filters(sig_dir, entry_price, bar, vol_avg)
        
        # 打印详细的过滤日志
        print(f"  [TARGET] {sig_dir}信号检测通过!")
        print(f"    突破: {'[X]' if entry_price > upper else '[X]'} @ {upper:.2f} (gap: {gap_up*100:.2f}%)")
        print(f"    动量: {'[X]' if mom_ok else '[X]'} ({'阳' if bar['close'] >= bar['open'] else '阴'})")
        print(f"    量能: {'[X]' if vol_ok else '[X]'} ({bar['volume']:,} >= {vol_avg * regime_params['vol_mult']:,.0f})")
        print(f"    实体: {'[X]' if body_ok else '[X]'} ({cur_body*100:.3f}% >= {regime_params['min_body']*100:.2f}%)")
        
        direction = '做多' if sig_dir == 'call' else '做空'
        mode_tag = f'{regime}({lb}根)'
        self.filter_status = {
            'sma20': pre_filters.get('sma20', {}),
            'sma50': pre_filters.get('sma50', {}),
            'volume': core_filters.get('volume', {}),
            'momentum': core_filters.get('momentum', {}),
            'body': core_filters.get('body', {}),
            'price_pos': pre_filters.get('price_pos', {}),
            'trend': pre_filters.get('trend', {}),
            'vwap': pre_filters.get('vwap', {}),
            'macd': pre_filters.get('macd', {}),
            'dir': direction,
            'mode': mode_tag,
            'regime_detail': regime_params['detail'],
            'price': f'${entry_price:.2f}',
            'all_ok': True,
            'wss': round(self.wss, 3) if self.wss is not None else None,
            'macro_enabled': self._macro_cfg.get('enabled', False),
        }

        # ===== 冷却检查 =====
        if self.cooldown_remaining > 0 and self.last_loss_dir is not None:
            self.cooldown_remaining -= 1  # 任何信号都递减冷却（防止无限卡住）
            if sig_dir == self.last_loss_dir:
                print(f"  [X] 冷却中({self.last_loss_dir}方向)，跳过有效信号，剩余{self.cooldown_remaining}次")
                return
            else:
                print(f"  [X] 冷却中但方向相反({sig_dir}≠{self.last_loss_dir})，允许交易，冷却剩余{self.cooldown_remaining}次")

        # ===== [DIAG OPT] Modification 2: 趋势方向识别 + 逆势持仓强制平仓 =====
        if self.cfg.get('trend_force_close_enabled', True):
            new_trend = self._determine_trend_direction()
            if new_trend != self.current_trend and new_trend is not None:
                # 趋势发生变化，检查并平仓逆势持仓
                if self.position:
                    pos_dir = self.position.get('dir', '')
                    if (new_trend == 'up' and pos_dir == 'put') or (new_trend == 'down' and pos_dir == 'call'):
                        print(f"  [TARGET] 趋势强制平仓: 趋势变化为{new_trend}，平仓逆势持仓{pos_dir}")
                        self._close_position("trend_contra_close")
                        return
                # 更新趋势状态
                self.current_trend = new_trend

        # ===== 趋势方向过滤器 =====
        if self.cfg.get('trend_filter_enabled', True):
            ch = self.engine.closes
            if len(ch) >= 20:
                sma20 = np.mean(ch[-20:])
                sma20_prev = np.mean(ch[-21:-1]) if len(ch) >= 21 else sma20
                ema_rising = sma20 > sma20_prev
                # 上升趋势中降低PUT权重（不完全禁止，通过评分惩罚）
                if sig_dir == 'put' and ema_rising:
                    # 检查趋势强度：连续3根K线在SMA20上方 = 强上升趋势
                    above_sma20 = sum(1 for c in ch[-3:] if c > sma20) if len(ch) >= 3 else 0
                    if above_sma20 >= 3:
                        print(f"  [WARN][X] 趋势过滤: 强上升趋势中PUT信号降权 (SMA20↑, 价格连续{above_sma20}根在上方)")
                        # 不完全禁止，但降低pos_mult
                        dir_pos_mult = max(0.3, dir_pos_mult * 0.5)
                elif sig_dir == 'call' and not ema_rising:
                    below_sma20 = sum(1 for c in ch[-3:] if c < sma20) if len(ch) >= 3 else 0
                    if below_sma20 >= 3:
                        print(f"  [WARN][X] 趋势过滤: 强下降趋势中CALL信号降权 (SMA20↓, 价格连续{below_sma20}根在下方)")
                        dir_pos_mult = max(0.3, dir_pos_mult * 0.5)

        # ===== 单方向每日亏损上限 =====
        max_dir_losses = self.cfg.get('max_dir_daily_losses', 3)
        dir_losses_today = self._daily_dir_losses.get(sig_dir, 0)
        if dir_losses_today >= max_dir_losses:
            print(f"  [X] {sig_dir}方向今日已亏损{dir_losses_today}次(上限{max_dir_losses})，暂停该方向")
            self._add_event(f"[X] {sig_dir}方向暂停: 今日已亏{dir_losses_today}次", "signal")
            return

        # ===== L1/L2/L3 方向一致性控制 =====
        dir_allowed, dir_reason, dir_pos_mult_l = self._check_direction_consistency(sig_dir)
        if not dir_allowed:
            print(f"  [X] 方向一致性拒绝: {dir_reason}")
            self._add_event(f"[X] {sig_dir}拒绝: {dir_reason}", "signal")
            return
        dir_pos_mult = dir_pos_mult * dir_pos_mult_l  # 合并趋势降权和L3降权
        # L1: 连续亏损后反向信号，提高preloaded要求
        if dir_pos_mult < 1.0 and sig_dir != self._last_trade_dir and self._consecutive_dir_losses >= 2:
            higher_pass = self.cfg.get('flip_strong_confirm', 4)
            if bonus_count < higher_pass:
                print(f"  [X] L1反向强化确认不足({bonus_count}/{higher_pass})，连续亏{self._consecutive_dir_losses}笔{self._last_trade_dir}后开{sig_dir}")
                return

        # ===== 构建信号（使用regime动态参数）=====
        gap_pct = gap_up if sig_dir == 'call' else gap_dn
        sl_pct = regime_params['sl_pct']
        tp_partial = regime_params['tp_partial_pct']
        sig = {
            'dir': sig_dir,
            'reason': f'{regime}突破{(upper if sig_dir=="call" else lower):.2f}{direction}(跳空{gap_pct*100:.2f}%,LB{lb})',
            'price': entry_price,
            'sl': entry_price * (1 - sl_pct) if sig_dir == 'call' else entry_price * (1 + sl_pct),
            'tp': entry_price * (1 + self.cfg['tp']) if sig_dir == 'call' else entry_price * (1 - self.cfg['tp']),
            'sl_pct': sl_pct,
            'tp_partial_pct': tp_partial,
            'timeout_bars': regime_params['timeout_bars'],
            'pos_mult': regime_params['pos_mult'] * dir_pos_mult,
            'regime': regime,
        }

        self._save_state()

        # 打印过滤日志
        vol_t = core_filters['volume']['detail']
        mom_v = core_filters['momentum']['val']
        body_v = core_filters['body']['val']
        vwap_v = '[X]' if pre_filters.get('vwap', {}).get('ok') else '[X]'
        macd_v = '[X]' if pre_filters.get('macd', {}).get('ok') else '[X]'
        filters_str = (
            f"regime={regime} | "
            f"LB{lb} | "
            f"量能({vol_t}) | "
            f"动量({mom_v}) | "
            f"实体({body_v}) | "
            f"VWAP({vwap_v}) | "
            f"MACD({macd_v}) | "
            f"滤镜({bonus_count}/{preloaded_pass})"
        )
        print(f"  [TARGET] {direction}[{regime}]突破@${entry_price:.2f} | {filters_str}")
        print(f"  [OK] {direction}信号四层过滤全部通过!")
        print(f"    第一层(预加载): {bonus_count}/{preloaded_pass} 过滤通过")
        print(f"    第二层(突破): {sig_dir}突破@${entry_price:.2f} (跳空{gap_pct*100:.2f}%)")
        print(f"    第三层(动量): {'[X]' if mom_ok else '[X]'} {mom_v}")
        print(f"    第四层(核心): 量能{vol_t} | 实体{body_v}")

        # ===== 执行交易 =====
        filters_passed = [f"regime={regime}", f"LB{lb}", f"量能[X]", f"动量[X]", f"实体[X]", f"滤镜{bonus_count}/{preloaded_pass}"]
        sig['reason'] += f" [{', '.join(filters_passed)}]"
        
        # 打印四层过滤总结
        print(f"  [STAT] 四层过滤总结:")
        print(f"    1[X]⃣ 预加载滤镜: {bonus_count}/{preloaded_pass} 通过")
        print(f"    2[X]⃣ 突破检测: {sig_dir}突破@${entry_price:.2f}")
        print(f"    3[X]⃣ 动量确认: {'[X]' if mom_ok else '[X]'}")
        print(f"    4[X]⃣ 核心过滤: 量能[X] 动量[X] 实体[X]")
        print(f"  [TARGET] {direction}信号生成!")

        # ===== 信号评分 =====
        sig_score, score_breakdown = self.engine.calculate_signal_score(
            sig_dir, bar, vol_avg, regime, bonus_count, core_filters, wss=self.wss
        )
        # 方向差异化阈值：PUT降低(宏观看空时更容易触发)，CALL提高(需更强确认)
        # V5.3 P1-A: 期权情绪调整阈值
        if self._sentiment_thresholds and self.cfg.get('sentiment_filter_enabled', False):
            if sig_dir == 'put':
                min_score = self._sentiment_thresholds['short_threshold']
            else:
                min_score = self._sentiment_thresholds['long_threshold']
        else:
            if sig_dir == 'put':
                min_score = self.cfg.get('min_signal_score_put', self.cfg.get('min_signal_score', 60))
            else:
                min_score = self.cfg.get('min_signal_score_call', self.cfg.get('min_signal_score', 60))
        # V5.3.1: 动态评分阈值（基于市场状态）
        dyn_cfg = self._dynamic_threshold_cfg
        if dyn_cfg.get('enabled', False):
            regime_for_score = regime if 'regime' in dir() else self.engine.get_regime_params()['regime']
            dyn_score = dyn_cfg.get(regime_for_score)
            if dyn_score is not None:
                min_score = min(min_score, dyn_score)
        sig['score'] = sig_score
        sig['score_breakdown'] = score_breakdown
        sig['min_score'] = min_score
        print(f"  [STAT] 信号评分: {sig_score}/100 (阈值{min_score}, {sig_dir}) | {score_breakdown}")

        # ===== [PATCH V10.1] Module 5: 方向偏见自适应过滤器 =====
        if self._enable_trend_bias_filter:
            filtered_score = self._apply_trend_bias_filter(sig_dir, sig_score)
        else:
            filtered_score = sig_score
        if filtered_score == 0:
            print(f"  [PATCH V10.1][X] 方向偏见过滤拒绝: {sig_dir} (原始score={sig_score})")
            self._add_event(f"[X] {sig_dir}方向过滤拒绝 | {bar_summary}", "signal")
            return
        sig_score = filtered_score
        sig['score'] = filtered_score

        # K线数据摘要（用于日志显示）
        bar_summary = f"O={bar['open']:.2f} H={bar['high']:.2f} L={bar['low']:.2f} C={bar['close']:.2f} V={bar['volume']:,}"

        if sig_score < min_score:
            print(f"  [X] 评分不足({sig_score}<{min_score})，拒绝{sig_dir}信号")
            self._add_event(f"[X] {sig_dir}评分{sig_score}<{min_score} | {bar_summary}", "signal")
            return

        self.daily_signals += 1
        self._add_event(f"[TARGET] {direction}@${entry_price:.2f} | 评分{sig_score}/100 | {bar_summary} | {filters_str}", "signal")

        # 主策略独立运行：如果有前置持仓，先平掉再开新仓
        if self.position and self.position.get('signal_type') == 'pre_breakout':
            print(f"  [SWITCH] 主突破信号覆盖前置持仓，先平前置仓位")
            self._add_event(f"[SWITCH] 主突破覆盖前置持仓", "trade")
            try:
                self._close_position("主突破覆盖前置持仓")
            except Exception as e:
                print(f"  [WARN] 平前置持仓失败: {e}")
                return
            # 等待平仓完成
            time.sleep(0.5)

        self._execute_trade(sig)

    def _determine_trend_direction(self):
        """判断当前整体趋势方向

        基于SMA20方向和价格相对SMA20位置的加权判断。
        返回: 'up' (上涨趋势), 'down' (下跌趋势), None (趋势不明确)
        """
        ch = self.engine.closes
        if len(ch) < 20:
            return None

        sma20 = np.mean(ch[-20:])
        sma20_prev = np.mean(ch[-21:-1]) if len(ch) >= 21 else sma20
        ema_rising = sma20 > sma20_prev

        # 价格相对SMA20位置
        price = ch[-1]
        above_sma20 = price > sma20

        # 连续K线一致性检查
        above_count = sum(1 for c in ch[-5:] if c > sma20) if len(ch) >= 5 else 0
        below_count = sum(1 for c in ch[-5:] if c < sma20) if len(ch) >= 5 else 0

        # VWAP辅助判断
        vwap_above = False
        if self.engine.vwap > 0:
            vwap_above = price > self.engine.vwap

        # 综合评分判断
        up_score = 0
        down_score = 0

        # 1. SMA20方向（权重高）
        if ema_rising:
            up_score += 2
        else:
            down_score += 2

        # 2. 价格位置
        if above_sma20:
            up_score += 1
        else:
            down_score += 1

        # 3. 连续K线一致性
        if above_count >= 4:
            up_score += 2
        elif above_count >= 2:
            up_score += 1
        if below_count >= 4:
            down_score += 2
        elif below_count >= 2:
            down_score += 1

        # 4. VWAP相对位置
        if vwap_above:
            up_score += 1
        else:
            down_score += 1

        threshold = 3  # 至少3分才算明确趋势
        if up_score >= threshold and up_score > down_score:
            return 'up'
        elif down_score >= threshold and down_score > up_score:
            return 'down'
        return None

    def _check_reversal(self, bar, cur_min_et):
        """衰竭反转（受信号锁保护）"""
        if not self._signal_lock.acquire(timeout=0.001):
            return
        try:
            return self._check_reversal_inner(bar, cur_min_et)
        finally:
            self._signal_lock.release()

    def _check_reversal_inner(self, bar, cur_min_et):
        """衰竭反转信号检测（内部实现） - 抓超跌反弹/超涨回调"""
        # 时间窗口
        if not self._in_0dte_window(cur_min_et):
            return
        if self.position:
            return
        # 双重检查：查长桥实际持仓
        try:
            if self._check_longbridge_position() > 0:
                return
        except:
            return
        # v6.3: 取消每日交易次数限制
        if self.daily_pnl <= -self.actual_capital * self.cfg['daily_limit'] / 100:
            return
        if self.reversal_fired:  # 每天只抓一次反转
            return

        cs = self.one_min_candles
        if len(cs) < 3:
            return

        ch = self.close_history  # 收盘价历史（用于反转评分的SMA20检查）
        prev = cs[-2] if len(cs) >= 2 else cs[-1]  # 前一根K线（用于确认反弹，不是当前K线）
        entry = bar['close']

        # ===== 超跌反弹（做多） =====
        if self.session_high > 0:
            drop_from_high = (self.session_high - entry) / self.session_high
            if drop_from_high >= self.cfg['reversal_drop']:
                # 确认反弹：前一根K线收阳 + 实体足够大（用cs[-2]不是bar）
                bounce_body = abs(prev['close'] - prev['open']) / prev['open'] if prev['open'] else 0
                if prev['close'] >= prev['open'] and bounce_body >= self.cfg['reversal_bounce']:
                    # SMA20不限制（反转策略逆势入场）
                    # 量能不限制（地量反弹也是信号）
                    sig = {
                        'dir': 'call',
                        'reason': f'超跌反弹|从{self.session_high:.2f}跌{drop_from_high*100:.1f}%',
                        'price': entry,
                        'sl': entry * (1 - self.cfg['sl']),
                        'tp': entry * (1 + self.cfg['tp']),
                    }
                    # 亏损冷却：任何信号都递减，同向才跳过
                    if self.cooldown_remaining > 0:
                        self.cooldown_remaining -= 1
                        if self.last_loss_dir == 'call':
                            print(f"  [X] 冷却中(call方向)，剩余{self.cooldown_remaining}次，跳过同向信号")
                            return
                    # L1/L2/L3 方向一致性控制
                    dir_allowed, dir_reason, dir_pos_mult = self._check_direction_consistency('call')
                    if not dir_allowed:
                        print(f"  [X] 反转方向一致性拒绝: {dir_reason}")
                        return
                    # 反转信号评分（简化版）
                    rev_score = 50  # 基础分
                    rev_score += min(20, int(drop_from_high / self.cfg['reversal_drop'] * 10))  # 跌幅越大分越高
                    rev_score += min(15, int(bounce_body / self.cfg['reversal_bounce'] * 8))  # 反弹实体
                    if len(ch) >= 20 and ch[-1] < np.mean(ch[-20:]):
                        rev_score += 10  # 价格在SMA20下方（超跌更充分）
                    rev_score += min(5, dir_pos_mult * 5)  # 方向一致性加分
                    sig['score'] = rev_score
                    sig['score_breakdown'] = {
                        'drop': f'{drop_from_high*100:.1f}%={min(20, int(drop_from_high / self.cfg["reversal_drop"] * 10))}/20分',
                        'bounce': f'{bounce_body:.4f}={min(15, int(bounce_body / self.cfg["reversal_bounce"] * 8))}/15分',
                        'sma20': f'{"是" if len(ch) >= 20 and ch[-1] < np.mean(ch[-20:]) else "否"}={10 if len(ch) >= 20 and ch[-1] < np.mean(ch[-20:]) else 0}/10分',
                        'dir': f'{dir_pos_mult:.1f}={min(5, dir_pos_mult * 5)}/5分',
                    }
                    min_score = self.cfg.get('min_signal_score_call', self.cfg.get('min_signal_score', 60))
                    sig['min_score'] = min_score
                    print(f"  [STAT] 反转评分: {rev_score}/100 (阈值{min_score}, call)")
                    if rev_score < min_score:
                        print(f"  [X] 评分不足({rev_score}<{min_score})，拒绝反转call信号")
                        return
                    self.reversal_fired = True
                    self.daily_signals += 1
                    print(f"  [LOOP] 衰竭反转做多! 从高点跌{drop_from_high*100:.1f}%")
                    print(f"  [STAT] 四层过滤总结 (衰竭反转策略):")
                    print(f"    1[X]⃣ 超跌幅度: {drop_from_high*100:.1f}% (≥{self.cfg['reversal_drop']*100:.1f}%)")
                    print(f"    2[X]⃣ 反弹确认: 前一根阳线 [X]")
                    print(f"    3[X]⃣ 实体大小: {bounce_body*100:.3f}% (≥{self.cfg['reversal_bounce']*100:.2f}%)")
                    print(f"    4[X]⃣ 策略类型: 衰竭反转 (逆势入场)")
                    print(f"  [TARGET] 衰竭反转信号生成! 评分{rev_score}")
                    self._add_event(f"[LOOP] 衰竭反转做多! 跌{drop_from_high*100:.1f}% | 评分{rev_score} | O={bar['open']:.2f} H={bar['high']:.2f} L={bar['low']:.2f} C={bar['close']:.2f} V={bar['volume']:,}", "signal")
                    sig['pos_mult'] = dir_pos_mult
                    self._execute_trade(sig)
                    return

        # ===== 超涨回调（做空） =====
        if self.session_low < 999999:
            rise_from_low = (entry - self.session_low) / self.session_low
            if rise_from_low >= self.cfg['reversal_drop']:
                # 确认回调：前一根K线收阴 + 实体足够大（用cs[-2]不是bar）
                drop_body = abs(prev['close'] - prev['open']) / prev['open'] if prev['open'] else 0
                if prev['close'] <= prev['open'] and drop_body >= self.cfg['reversal_bounce']:
                    sig = {
                        'dir': 'put',
                        'reason': f'超涨回调|从{self.session_low:.2f}涨{rise_from_low*100:.1f}%',
                        'price': entry,
                        'sl': entry * (1 + self.cfg['sl']),
                        'tp': entry * (1 - self.cfg['tp']),
                    }
                    # 亏损冷却：任何信号都递减，同向才跳过
                    if self.cooldown_remaining > 0:
                        self.cooldown_remaining -= 1
                        if self.last_loss_dir == 'put':
                            print(f"  [X] 冷却中(put方向)，剩余{self.cooldown_remaining}次，跳过同向信号")
                            return
                    # L1/L2/L3 方向一致性控制
                    dir_allowed, dir_reason, dir_pos_mult = self._check_direction_consistency('put')
                    if not dir_allowed:
                        print(f"  [X] 反转方向一致性拒绝: {dir_reason}")
                        return
                    # 反转信号评分（简化版）
                    rev_score = 50  # 基础分
                    rev_score += min(20, int(rise_from_low / self.cfg['reversal_drop'] * 10))  # 涨幅越大分越高
                    rev_score += min(15, int(drop_body / self.cfg['reversal_bounce'] * 8))  # 回调实体
                    if len(ch) >= 20 and ch[-1] > np.mean(ch[-20:]):
                        rev_score += 10  # 价格在SMA20上方（超涨更充分）
                    rev_score += min(5, dir_pos_mult * 5)  # 方向一致性加分
                    sig['score'] = rev_score
                    sig['score_breakdown'] = {
                        'rise': f'{rise_from_low*100:.1f}%={min(20, int(rise_from_low / self.cfg["reversal_drop"] * 10))}/20分',
                        'drop': f'{drop_body:.4f}={min(15, int(drop_body / self.cfg["reversal_bounce"] * 8))}/15分',
                        'sma20': f'{"是" if len(ch) >= 20 and ch[-1] > np.mean(ch[-20:]) else "否"}={10 if len(ch) >= 20 and ch[-1] > np.mean(ch[-20:]) else 0}/10分',
                        'dir': f'{dir_pos_mult:.1f}={min(5, dir_pos_mult * 5)}/5分',
                    }
                    min_score = self.cfg.get('min_signal_score_put', self.cfg.get('min_signal_score', 60))
                    sig['min_score'] = min_score
                    print(f"  [STAT] 反转评分: {rev_score}/100 (阈值{min_score}, put)")
                    if rev_score < min_score:
                        print(f"  [X] 评分不足({rev_score}<{min_score})，拒绝反转put信号")
                        return
                    self.reversal_fired = True
                    self.daily_signals += 1
                    print(f"  [LOOP] 衰竭反转做空! 从低点涨{rise_from_low*100:.1f}%")
                    print(f"  [STAT] 四层过滤总结 (衰竭反转策略):")
                    print(f"    1[X]⃣ 超涨幅度: {rise_from_low*100:.1f}% (≥{self.cfg['reversal_drop']*100:.1f}%)")
                    print(f"    2[X]⃣ 回调确认: 前一根阴线 [X]")
                    print(f"    3[X]⃣ 实体大小: {drop_body*100:.3f}% (≥{self.cfg['reversal_bounce']*100:.2f}%)")
                    print(f"    4[X]⃣ 策略类型: 衰竭反转 (逆势入场)")
                    print(f"  [TARGET] 衰竭反转信号生成! 评分{rev_score}")
                    self._add_event(f"[LOOP] 衰竭反转做空! 涨{rise_from_low*100:.1f}% | 评分{rev_score} | O={bar['open']:.2f} H={bar['high']:.2f} L={bar['low']:.2f} C={bar['close']:.2f} V={bar['volume']:,}", "signal")
                    sig['pos_mult'] = dir_pos_mult
                    self._execute_trade(sig)

    # ===== Alpha v2: 蓄力-爆发双引擎 (v7.0) =====

    def _classify_pullback(self, bar: dict, prev_bar: dict, sig_dir: str,
                            vwap: float, breakout_price: float) -> str:
        """
        分类回踩类型 — 替代原有的简单"前一根必须阴/阳线"逻辑。

        Type A (健康回踩): 缩量回踩VWAP或前一根突破K线的50%分位。
        Type B (猎杀止损): 价格瞬间击穿前低但收盘价收回至前高50%以上。
        Type C (衰竭回踩): 放量且长下影线(Hammer) → 立即拒绝入场。

        Returns: 'A' | 'B' | 'C' (Type C → 调用者应直接 return None)
        """
        body = abs(bar['close'] - bar['open'])
        total_range = bar['high'] - bar['low']
        if total_range <= 0 or body <= 0:
            return 'C'  # 无效K线，拒绝

        # 影线检测
        if sig_dir == 'call':
            lower_wick = min(bar['open'], bar['close']) - bar['low']
            is_hammer = lower_wick > body * 2.0 and bar['close'] > bar['open']
            vol_ratio = bar.get('volume', 0) / (sum(b.get('volume', 0) for b in [prev_bar]) / max(1, 1)) if 'volume' in bar else 1.0
        else:  # put
            upper_wick = bar['high'] - max(bar['open'], bar['close'])
            is_hammer = upper_wick > body * 2.0 and bar['close'] < bar['open']
            vol_ratio = bar.get('volume', 0) / (sum(b.get('volume', 0) for b in [prev_bar]) / max(1, 1)) if 'volume' in bar else 1.0

        # 用最近20根K线的均量做参考
        vh = self.volume_history
        vol_avg_20 = np.mean(vh[-20:]) if len(vh) >= 20 else bar.get('volume', 1)
        vol_vs_avg = bar.get('volume', 0) / vol_avg_20 if vol_avg_20 > 0 else 1.0

        # === Type C: 衰竭回踩 — 放量 + 长影线 ===
        if is_hammer and vol_vs_avg > 1.3:
            print(f"  [PULLBACK] Type C(衰竭): {'Hammer放量' if sig_dir == 'call' else 'Shooting Star放量'} vol={vol_vs_avg:.1f}x → 拒绝入场")
            return 'C'

        if vol_vs_avg > 1.5:
            # 放量非Hammer也危险
            print(f"  [PULLBACK] Type C(衰竭): 放量非标准回踩 vol={vol_vs_avg:.1f}x → 拒绝入场")
            return 'C'

        # === Type B: 猎杀止损 ===
        if sig_dir == 'call':
            # 做多回踩：前一根瞬间跌穿支撑但收回
            prev_low = prev_bar.get('low', 0)
            prev_high = prev_bar.get('high', 0)
            if prev_low > 0 and bar['low'] < prev_low:
                # 瞬间击穿前低
                recovery = (bar['close'] - prev_low) / (prev_high - prev_low) if prev_high > prev_low else 0
                if recovery > 0.5:
                    print(f"  [PULLBACK] Type B(猎杀止损): CALL方向 击穿前低${prev_low:.2f}收回至{recovery*100:.0f}%分位 → ✅入场")
                    return 'B'
        else:  # put
            prev_low = prev_bar.get('low', 0)
            prev_high = prev_bar.get('high', 0)
            if prev_high > 0 and bar['high'] > prev_high:
                recovery = (prev_high - bar['close']) / (prev_high - prev_low) if prev_high > prev_low else 0
                if recovery > 0.5:
                    print(f"  [PULLBACK] Type B(猎杀止损): PUT方向 击穿前高${prev_high:.2f}收回至{recovery*100:.0f}%分位 → ✅入场")
                    return 'B'

        # === Type A: 健康回踩 — 缩量回踩关键位 ===
        is_low_volume = vol_vs_avg < 0.7

        if sig_dir == 'call':
            # 做多回踩：阴线 + 缩量 + 接近VWAP或前K线50%分位
            is_pullback_candle = bar['close'] < bar['open']  # 阴线回踩
            if prev_bar and breakout_price > 0 and prev_bar.get('high', 0) > prev_bar.get('low', 0):
                fifty_pct = (prev_bar['high'] + prev_bar['low']) / 2
                near_fifty = abs(bar['close'] - fifty_pct) / fifty_pct < 0.002
            else:
                near_fifty = False

            near_vwap = vwap > 0 and abs(bar['close'] - vwap) / vwap < 0.002

            if is_pullback_candle and (near_vwap or near_fifty) and is_low_volume:
                print(f"  [PULLBACK] Type A(健康): 缩量阴线回踩{'VWAP' if near_vwap else '50%分位'} vol={vol_vs_avg:.1f}x → ✅入场")
                return 'A'
            elif is_pullback_candle and is_low_volume:
                print(f"  [PULLBACK] Type A(健康): 缩量阴线回踩 vol={vol_vs_avg:.1f}x → ✅入场")
                return 'A'
        else:  # put
            is_pullback_candle = bar['close'] > bar['open']  # 阳线回踩
            if prev_bar and breakout_price > 0 and prev_bar.get('high', 0) > prev_bar.get('low', 0):
                fifty_pct = (prev_bar['high'] + prev_bar['low']) / 2
                near_fifty = abs(bar['close'] - fifty_pct) / fifty_pct < 0.002
            else:
                near_fifty = False

            near_vwap = vwap > 0 and abs(bar['close'] - vwap) / vwap < 0.002

            if is_pullback_candle and (near_vwap or near_fifty) and is_low_volume:
                print(f"  [PULLBACK] Type A(健康): 缩量阳线回踩{'VWAP' if near_vwap else '50%分位'} vol={vol_vs_avg:.1f}x → ✅入场")
                return 'A'
            elif is_pullback_candle and is_low_volume:
                print(f"  [PULLBACK] Type A(健康): 缩量阳线回踩 vol={vol_vs_avg:.1f}x → ✅入场")
                return 'A'

        # 默认：未分类的回踩（既非健康也非猎杀，但也不是衰竭）
        # 保留原有逻辑的兼容性
        return 'A'  # 默认允许（非C类型）

    def _evaluate_setup(self, bar: dict = None) -> float:
        """
        计算 Lead_Score（领先评分）— 在信号触发前每5秒评估一次。

        权重分配:
          - Compression_Score (压缩): 40%
          - VWAP_Distance (VWAP接近度): 20%
          - Micro_Acceleration (微观加速度): 20%
          - Liquidity_Position (日内区间位置): 20%

        Returns:
            Lead_Score: 0-100，>70 才允许 Trigger 执行
        """
        if not self._alpha_v2_enabled:
            return 0.0

        score = 0.0
        self._lead_score_breakdown = {}

        # ===== 维度1: Compression_Score (40%) =====
        comp_score = 0.0
        if self._compression_engine and len(self.one_min_candles) >= 15:
            result = self._compression_engine.evaluate(
                bars=self.one_min_candles[-20:],
                closes=self.close_history[-20:] if len(self.close_history) >= 20 else None,
                sma20=np.mean(self.close_history[-20:]) if len(self.close_history) >= 20 else None,
            )
            comp_score = result.score
            self._setup_armed = result.armed
            self._lead_score_breakdown['compression'] = f'{comp_score:.0f}/100 ({"ARMED" if result.armed else "IDLE"})'
        else:
            self._setup_armed = False
            self._lead_score_breakdown['compression'] = '0/100 (数据不足)'

        score += comp_score * 0.40

        # ===== 维度2: VWAP_Distance (20%) =====
        vwap_score = 0.0
        if self.engine.vwap > 0 and self.current_price > 0:
            vwap_dev = abs(self.current_price - self.engine.vwap) / self.engine.vwap
            if vwap_dev <= 0.001:   # ±0.1% 以内满分
                vwap_score = 100.0
            elif vwap_dev <= 0.002:  # ±0.2% 以内80分
                vwap_score = 80.0
            elif vwap_dev <= 0.003:  # ±0.3% 以内50分
                vwap_score = 50.0
            elif vwap_dev <= 0.005:  # ±0.5% 以内20分
                vwap_score = 20.0
            else:
                vwap_score = 0.0
            self._lead_score_breakdown['vwap'] = f'${self.current_price:.2f} vs VWAP${self.engine.vwap:.2f} dev={vwap_dev*100:.2f}% → {vwap_score:.0f}/100'
        else:
            self._lead_score_breakdown['vwap'] = '0/100 (无VWAP)'

        score += vwap_score * 0.20

        # ===== 维度3: Micro_Acceleration (20%) =====
        accel_score = 0.0
        cs = self.one_min_candles
        if len(cs) >= 5:
            # 用5秒窗口的斜率变化近似加速度
            # 取最近3个5秒窗口（用K线模拟）
            recent_3 = cs[-3:]
            slopes = []
            for i in range(1, len(recent_3)):
                if recent_3[i-1]['close'] > 0:
                    s = (recent_3[i]['close'] - recent_3[i-1]['close']) / recent_3[i-1]['close']
                    slopes.append(s)
            if len(slopes) >= 2:
                # 斜率递增 = 正加速度
                slope_increasing = all(slopes[i] > slopes[i-1] for i in range(1, len(slopes)))
                if slope_increasing:
                    accel_score = 80.0
                elif slopes[-1] > 0:
                    accel_score = 40.0
                else:
                    accel_score = 10.0
            self._lead_score_breakdown['acceleration'] = f'slopes={[f"{s*100:.3f}%" for s in slopes]} → {accel_score:.0f}/100'
        else:
            self._lead_score_breakdown['acceleration'] = '0/100 (数据不足)'

        score += accel_score * 0.20

        # ===== 维度4: Liquidity_Position (20%) =====
        liquidity_score = 0.0
        if self.session_high > self.session_low and self.current_price > 0:
            price_pos = (self.current_price - self.session_low) / (self.session_high - self.session_low)
            # 理想位置：0.15-0.85（不在极端位置）
            if 0.15 <= price_pos <= 0.85:
                liquidity_score = 100.0
            elif 0.10 <= price_pos <= 0.90:
                liquidity_score = 70.0
            elif 0.05 <= price_pos <= 0.95:
                liquidity_score = 40.0
            else:
                liquidity_score = 10.0
            self._lead_score_breakdown['liquidity'] = f'pos={price_pos*100:.0f}% → {liquidity_score:.0f}/100'
        else:
            self._lead_score_breakdown['liquidity'] = '0/100 (区间未建立)'

        score += liquidity_score * 0.20

        self._lead_score = score
        self._last_setup_eval_time = time.time()

        return score

    def _check_trigger(self, current_price: float, cur_min_et: int) -> dict:
        """
        Alpha v2 触发检查 — 替代 _detect_realtime_breakout。

        基于 Tick 加速度 + Lead_Score 验证，实现真正的 Setup→Trigger 双引擎。

        Returns:
            触发信号 dict，或 None（未触发）
        """
        if not self._alpha_v2_enabled:
            return None
        if self.position or self.pre_breakout_position:
            return None
        if not self._in_0dte_window(cur_min_et):
            return None
        if self.daily_pnl <= -self.actual_capital * self.cfg['daily_limit'] / 100:
            return None

        # 日次数限制
        max_daily = self.cfg.get('pre_breakout_max_daily', 10)
        if self.pre_breakout_count >= max_daily:
            return None

        alpha_cfg = self.cfg.get('alpha_v2', {})
        lead_min = alpha_cfg.get('lead_score_min', 70.0)

        # Step 1: 评估 Setup（每5秒一次）
        now_ts = time.time()
        if now_ts - self._last_setup_eval_time >= 5.0:
            self._evaluate_setup()

        # Step 2: 检查 Trigger（加速度检测）
        if self._trigger_detector:
            trigger = self._trigger_detector.evaluate(current_price, now_ts)
            if not trigger.active:
                # 记录最近的tick（即使未触发也要喂给detector）
                if hasattr(self, '_last_tick_prices'):
                    self._last_tick_prices.append(current_price)
                    if len(self._last_tick_prices) > 20:
                        self._last_tick_prices = self._last_tick_prices[-20:]
                return None

            # Step 3: 验证 Lead_Score
            if self._lead_score < lead_min:
                print(f"  [Alpha v2] Trigger激活但Lead_Score不足({self._lead_score:.0f}<{lead_min}): {trigger.detail}")
                # 记录错失机会
                self._missed_opportunity_count += 1
                self._missed_details.append({
                    'time': datetime.now().strftime('%H:%M:%S'),
                    'direction': trigger.direction,
                    'price': current_price,
                    'lead_score': round(self._lead_score, 1),
                    'trigger_conf': round(trigger.confidence, 2),
                    'reason': f'Lead_Score={self._lead_score:.0f}<{lead_min}',
                })
                if len(self._missed_details) > 50:
                    self._missed_details = self._missed_details[-50:]
                return None

            # Step 4: 构建信号
            sig_dir = trigger.direction
            if not sig_dir:
                return None

            # 防追高：入场百分位检查
            max_ep = alpha_cfg.get('max_entry_percentile', 85.0)
            if self.session_high > self.session_low and current_price > 0:
                ep = (current_price - self.session_low) / (self.session_high - self.session_low) * 100
                if ep > max_ep:
                    print(f"  [Alpha v2] 防追高拒绝: ep={ep:.0f}% > {max_ep:.0f}%")
                    return None

            direction = '做多' if sig_dir == 'call' else '做空'
            alpha_pos_mult = alpha_cfg.get('alpha_position_mult', 0.5)

            self.pre_breakout_count += 1
            print(f"  [Alpha v2] {direction}触发! price=${current_price:.2f} conf={trigger.confidence:.2f} Lead={self._lead_score:.0f} | {self._lead_score_breakdown}")
            self._add_event(f"[Alpha v2] {direction}触发@${current_price:.2f} conf={trigger.confidence:.2f}", "signal")

            return {
                'dir': sig_dir,
                'reason': f'[Alpha v2]蓄力爆发@{current_price:.2f}(Lead={self._lead_score:.0f})',
                'price': current_price,
                'sl': current_price * (1 - 0.25) if sig_dir == 'call' else current_price * (1 + 0.25),
                'tp': current_price * (1 + 0.30) if sig_dir == 'call' else current_price * (1 - 0.30),
                'sl_pct': 0.25,
                'tp_partial_pct': self.cfg.get('pre_breakout_tp_activate', 0.30),
                'timeout_bars': self.cfg.get('pre_breakout_timeout_min', 8),
                'pos_mult': alpha_pos_mult,
                'regime': 'alpha_v2',
                'signal_type': 'alpha_v2_breakout',
                'score': int(self._lead_score),
                'score_breakdown': self._lead_score_breakdown,
            }

        return None

    def _in_0dte_window(self, et_time_minutes):
        """
        检查是否在0DTE交易窗口内。
        settings.json 的 start_time/end_time 已经是美东时间(ET)。
        """
        # 直接解析 ET 时间
        s_h, s_m = map(int, self.cfg['start_time'].split(':'))
        e_h, e_m = map(int, self.cfg['end_time'].split(':'))
        s_et = s_h * 60 + s_m  # 09:35 ET = 575
        e_et = e_h * 60 + e_m  # 15:50 ET = 950
        return s_et <= et_time_minutes <= e_et

    # ===== v6.4 前置实时突破信号 =====
    def detect_pre_breakout(self, last_price, cur_min_et):
        """前置实时突破（受信号锁保护）"""
        if not self._signal_lock.acquire(timeout=0.001):
            return
        try:
            return self._detect_pre_breakout_inner(last_price, cur_min_et)
        finally:
            self._signal_lock.release()

    def _detect_pre_breakout_inner(self, last_price, cur_min_et):
        """
        前置实时突破信号检测（内部实现）。
        使用Tick缓存的最新价格，当价格突破近期已完成K线的高低点时，
        立即评估入场，无需等待当前K线收盘。
        signal.type = 'pre_breakout'，与原'breakout'区分。
        """
        # 时间窗口
        if not self._in_0dte_window(cur_min_et):
            return
        if self.position or self.pre_breakout_position:
            return
        # 日次数限制
        max_daily = self.cfg.get('pre_breakout_max_daily', 10)
        if self.pre_breakout_count >= max_daily:
            return
        # 双重检查：查长桥实际持仓
        try:
            if self._check_longbridge_position() > 0:
                return
        except:
            return
        # 日亏损熔断
        if self.daily_pnl <= -self.actual_capital * self.cfg['daily_limit'] / 100:
            return
        # 冷却检查
        if self.cooldown_remaining > 0 and self.last_loss_dir is not None:
            self.cooldown_remaining -= 1
            # 前置信号在冷却期间完全禁止（更保守）
            return

        cs = self.one_min_candles
        if len(cs) < 4:
            return

        # 动态lookback
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']
        micro_reg, micro_detail = self.micro_regime.get_regime()
        if micro_reg == 'micro_trending':
            lb = self.cfg.get('pre_breakout_lookback_trending', 2)
        else:
            lb = self.cfg.get('pre_breakout_lookback_default', 3)

        if len(cs) < lb + 1:
            return

        # 计算已完成K线的高低点
        upper = max(c['high'] for c in cs[-lb-1:-1])
        lower = min(c['low'] for c in cs[-lb-1:-1])

        # 实时价格突破检测
        sig_dir = None
        max_gap = self.cfg.get('pre_breakout_max_gap', 0.002)
        if last_price > upper:
            gap = (last_price - upper) / upper if upper > 0 else 999
            if gap < max_gap:
                sig_dir = 'call'
        elif last_price < lower:
            gap = (lower - last_price) / lower if lower > 0 else 999
            if gap < max_gap:
                sig_dir = 'put'

        if not sig_dir:
            return

        # === [V10.4 PATCH A+B] 废弃价格百分位+WSS硬封锁，改用VWAP偏离度+PA分歧减仓 ===
        # ⚠️ vwap存在self.engine.vwap上（FilterEngine），不是self.vwap
        _vwap = self.engine.vwap if hasattr(self.engine, 'vwap') else 0
        # 价格位置检查替换为VWAP偏离度检查
        vwap_deviation = 0.0
        if _vwap > 0:
            vwap_deviation = abs(last_price - _vwap) / _vwap
            max_dev = self.cfg.get('max_vwap_deviation', 0.005)
            if vwap_deviation > max_dev:
                print(f"  [V10.4][X] 预信号{sig_dir.upper()}拒绝: VWAP偏离{vwap_deviation:.3%}>{max_dev:.1%}")
                return

        # VWAP方向过滤（不做逆势突破）
        if sig_dir == 'call' and _vwap > 0 and last_price < _vwap:
            print(f"  [V10.4][X] 预信号CALL拒绝: ${last_price:.2f}<VWAP${_vwap:.2f}(逆势)")
            return
        if sig_dir == 'put' and _vwap > 0 and last_price > _vwap:
            print(f"  [V10.4][X] 预信号PUT拒绝: ${last_price:.2f}>VWAP${_vwap:.2f}(逆势)")
            return

        # === [V10.5 PATCH] 结构破坏熔断（最高优先级，置于WSS判断之前）===
        _pos_mult_override = None
        _skip_wss = False
        # 检测：Higher Low + 站上VWAP + 震荡上行 → 判定下跌结构已被破坏
        if self._check_structure_broken():
            if sig_dir == 'put':
                print(f"  [V10.5][X] PUT冻结: 下跌结构已破坏(HL+vwap+grind), 禁止做空")
                self._add_event('PUT_FROZEN_BY_STRUCTURE_BREAK', {'price': last_price})
                return
            elif sig_dir == 'call':
                # 结构已变→强推CALL通过，半仓
                _pos_mult_override = 0.5
                print(f"  [V10.5][!] 结构破坏覆盖: 半仓试多CALL @${last_price:.2f}")
                self._add_event('STRUCTURE_BREAK_FORCE_CALL', {'price': last_price})
                # 跳过后续WSS检查，直接去轻量过滤
                _skip_wss = True

        # === [V10.4 PATCH A] WSS分歧减仓（仅在结构破坏未触发时生效）===
        if not _skip_wss:
            wss = getattr(self, 'wss', None)
            _conflict_wss = False
            if wss is not None:
                if sig_dir == 'call' and wss < -0.3:
                    if len(cs) >= 2:
                        c1 = cs[-2]
                        c2 = cs[-1]
                        pa_strong = (c1['close'] > c1['open'] and
                                     (c1['close']-c1['open'])/c1['open'] > 0.0015 and
                                     c2['close'] > c2['open'] and
                                     (c2['close']-c2['open'])/c2['open'] > 0.0015)
                        if pa_strong:
                            vol_avg = np.mean(self.volume_history[-20:]) if len(self.volume_history) >= 20 else 0
                            if vol_avg > 0 and c2['volume'] > vol_avg * 1.2:
                                _pos_mult_override = 0.5
                                _conflict_wss = True
                                print(f"  [V10.4][✓] PA覆盖WSS: WSS={wss:.2f}但连续阳线+放量, 允许半仓开仓")
                                self._add_event('WSS_OVERRIDE_BY_PA', {'wss': wss})

                    if not _conflict_wss and wss < -0.5:
                        _pos_mult_override = 0.3
                        print(f"  [V10.4][!] WSS分歧: WSS={wss:.2f}极度看空, 仓位压至30%")

                if sig_dir == 'put' and wss > 0.5:
                    if not _conflict_wss:
                        _pos_mult_override = 0.3
                        print(f"  [V10.4][!] WSS分歧: WSS={wss:.2f}极度看涨, 仓位压至30%")

            if _pos_mult_override is not None:
                self._add_event('WSS_CONFLICT_REDUCE_POS', {'wss': wss, 'mult': _pos_mult_override})

        # 轻量过滤1：动量方向（最近3个tick中值 vs 前3个tick中值）
        if len(self._last_tick_prices) >= 6:
            recent_median = np.median(self._last_tick_prices[-3:])
            older_median = np.median(self._last_tick_prices[-6:-3])
            if sig_dir == 'call' and recent_median <= older_median:
                return
            if sig_dir == 'put' and recent_median >= older_median:
                return

        # 轻量过滤2：RSI极值保护
        rsi = self._calc_rsi(self.cfg['rsi_period'])
        rsi_ob = self.cfg.get('pre_breakout_rsi_ob', 80)
        rsi_os = self.cfg.get('pre_breakout_rsi_os', 20)
        if sig_dir == 'call' and rsi > rsi_ob:
            return
        if sig_dir == 'put' and rsi < rsi_os:
            return

        # 轻量过滤3：成交量爆发（当前K线估计量 > 10根均量 × vol_mult）
        vol_mult = self.cfg.get('pre_breakout_vol_mult', 0.8)
        vh = self.volume_history
        vol_avg = np.mean(vh[-10:]) if len(vh) >= 10 else 0
        # 用最近一根已完成K线的成交量作为估计
        cur_vol = cs[-1]['volume'] if cs else 0
        if vol_avg > 0 and cur_vol < vol_avg * vol_mult:
            return

        # 通过所有过滤 → 生成前置信号
        self.pre_breakout_count += 1
        direction = '做多' if sig_dir == 'call' else '做空'
        _lc = cs[-1] if cs else {}
        _bar_info = f"O={_lc.get('open',0):.2f} H={_lc.get('high',0):.2f} L={_lc.get('low',0):.2f} C={_lc.get('close',0):.2f} V={_lc.get('volume',0):,}" if _lc else ""
        print(f"  [FAST] [预信号] {direction}前置突破@${last_price:.2f} | LB{lb} | RSI{rsi:.0f} | 微状态{micro_reg}")
        self._add_event(f"[FAST] [预信号] {direction}@${last_price:.2f} | {_bar_info}", "signal")

        # 计算基础仓位倍数（含WSS分歧减仓覆盖）
        base_pos_mult = regime_params['pos_mult'] * self.cfg.get('pre_breakout_pos_mult', 0.5)
        if _pos_mult_override is not None:
            final_pos_mult = base_pos_mult * _pos_mult_override
            reason_suffix = f'[WSS分歧x{_pos_mult_override}]'
        else:
            final_pos_mult = base_pos_mult
            reason_suffix = ''

        # 构建信号（使用前置信号专用参数）
        sig = {
            'dir': sig_dir,
            'reason': f'[预信号]实时突破@{last_price:.2f}(LB{lb},{micro_reg}){reason_suffix}',
            'price': last_price,
            'sl': last_price * (1 - 0.25) if sig_dir == 'call' else last_price * (1 + 0.25),
            'tp': last_price * (1 + 0.30) if sig_dir == 'call' else last_price * (1 - 0.30),
            'sl_pct': 0.25,
            'tp_partial_pct': self.cfg.get('pre_breakout_tp_activate', 0.30),
            'timeout_bars': self.cfg.get('pre_breakout_timeout_min', 8),
            'pos_mult': final_pos_mult,
            'regime': regime,
            'signal_type': 'pre_breakout',  # 标记信号类型
        }
        self._execute_trade(sig)

    def _detect_realtime_breakout(self, last_price):
        """实时突破（受信号锁保护）"""
        if not self._signal_lock.acquire(timeout=0.001):
            return
        try:
            return self._detect_realtime_breakout_inner(last_price)
        finally:
            self._signal_lock.release()

    def _detect_realtime_breakout_inner(self, last_price):
        """
        V5.3 P2: 实时价触发（内部实现）。
        在Tick回调中用最新价与已完成K线高低点比较，不等1分钟K线收盘。
        同方向30秒冷却，避免反复触发。
        """
        if not self.cfg.get('realtime_trigger_enabled', False):
            return
        if self.position:
            return
        if not self._in_0dte_window(datetime.now(TZ_ET).hour * 60 + datetime.now(TZ_ET).minute):
            return

        cs = self.one_min_candles
        if len(cs) < 3:
            return

        # 用已完成K线的高低点（不用当前未完成K线）
        regime_params = self.engine.get_regime_params()
        lb = regime_params['lookback']
        if len(cs) < lb + 1:
            return

        upper = max(c['high'] for c in cs[-lb-1:-1])
        lower = min(c['low'] for c in cs[-lb-1:-1])
        max_gap = self.cfg['max_gap'] * regime_params['gap_mult']

        sig_dir = None
        if last_price > upper:
            gap_up = (last_price - upper) / upper if upper > 0 else 999
            if gap_up < max_gap:
                sig_dir = 'call'
        elif last_price < lower:
            gap_dn = (lower - last_price) / lower if lower > 0 else 999
            if gap_dn < max_gap:
                sig_dir = 'put'
        if not sig_dir:
            return

        # === Modification 2: 最小触发幅度过滤 ===
        min_trigger = self.cfg.get('realtime_min_trigger_pct', 0.0008)
        actual_gap = gap_up if sig_dir == 'call' else gap_dn
        if actual_gap < min_trigger:
            return  # 微波动噪声，跳过

        # === [V10.5 PATCH] 结构破坏熔断（实时触发，最高优先级）===
        _pos_mult_override = None
        _skip_wss = False
        if self._check_structure_broken():
            if sig_dir == 'put':
                print(f"  [V10.5][X] 实时PUT冻结: 下跌结构已破坏(HL+vwap+grind), 禁止做空")
                self._add_event('PUT_FROZEN_BY_STRUCTURE_BREAK', {'price': last_price})
                return
            elif sig_dir == 'call':
                _pos_mult_override = 0.5
                _skip_wss = True
                print(f"  [V10.5][!] 实时结构破坏覆盖: 半仓试多CALL @${last_price:.2f}")
                self._add_event('STRUCTURE_BREAK_FORCE_CALL', {'price': last_price})

        # === [V10.4 PATCH A] WSS分歧减仓（实时触发，结构未破坏时生效）===
        if not _skip_wss:
            wss = getattr(self, 'wss', None)
            _conflict_wss = False
            if wss is not None:
                if sig_dir == 'call' and wss < -0.3:
                    if len(cs) >= 2:
                        c1 = cs[-2]
                        c2 = cs[-1]
                        pa_strong = (c1['close'] > c1['open'] and
                                     (c1['close']-c1['open'])/c1['open'] > 0.0015 and
                                     c2['close'] > c2['open'] and
                                     (c2['close']-c2['open'])/c2['open'] > 0.0015)
                        if pa_strong:
                            vol_avg = np.mean(self.volume_history[-20:]) if len(self.volume_history) >= 20 else 0
                            if vol_avg > 0 and c2['volume'] > vol_avg * 1.2:
                                _pos_mult_override = 0.5
                                _conflict_wss = True
                                print(f"  [V10.4][✓] 实时PA覆盖WSS: WSS={wss:.2f}连续阳线+放量, 半仓")
                                self._add_event('WSS_OVERRIDE_BY_PA', {'wss': wss})

                    if not _conflict_wss and wss < -0.5:
                        _pos_mult_override = 0.3
                        print(f"  [V10.4][!] 实时WSS分歧: WSS={wss:.2f}极度看空, 仓位30%")

                if sig_dir == 'put' and wss > 0.5:
                    if not _conflict_wss:
                        _pos_mult_override = 0.3
                        print(f"  [V10.4][!] 实时WSS分歧: WSS={wss:.2f}极度看涨, 仓位30%")

            if _pos_mult_override is not None:
                self._add_event('WSS_CONFLICT_REDUCE_POS', {'wss': wss, 'mult': _pos_mult_override})

        # 同方向冷却检查
        cooldown = self.cfg.get('realtime_cooldown_seconds', 30)
        last_time = self._last_rt_signal_time.get(sig_dir, 0)
        if time.time() - last_time < cooldown:
            return

        # RSI检查（使用放宽后的阈值）
        rsi = self._calc_rsi(self.cfg['rsi_period'])
        if rsi > 80 or rsi < 20:
            return

        # 简化的量能和动量检查
        cur_bar = cs[-1]
        mom_ok = (cur_bar['close'] >= cur_bar['open']) if sig_dir == 'call' else (cur_bar['close'] <= cur_bar['open'])
        if not mom_ok:
            return

        # 通过，记录冷却时间并执行
        self._last_rt_signal_time[sig_dir] = time.time()
        print(f"  [FAST] [实时触发] {sig_dir.upper()}突破@${last_price:.2f} (区间${lower:.2f}-${upper:.2f})")
        self._add_event(f"[FAST] 实时触发 {sig_dir.upper()}@${last_price:.2f}", "signal")

        # 计算仓位倍数（含WSS分歧覆盖）
        base_pos_mult = regime_params['pos_mult'] * 0.5
        if _pos_mult_override is not None:
            final_pos_mult = base_pos_mult * _pos_mult_override
            reason_suffix = f'[WSS分歧x{_pos_mult_override}]'
        else:
            final_pos_mult = base_pos_mult
            reason_suffix = ''

        sig = {
            'dir': sig_dir,
            'reason': f'实时触发{sig_dir}@{last_price:.2f}{reason_suffix}',
            'price': last_price,
            'sl_pct': regime_params['sl_pct'],
            'tp_partial_pct': regime_params['tp_partial_pct'],
            'timeout_bars': regime_params['timeout_bars'],
            'pos_mult': final_pos_mult,
            'regime': regime_params['regime'],
            'signal_type': 'realtime_breakout',
        }
        self._execute_trade(sig)

    def _check_reversal_enhanced(self, bar, cur_min_et):
        """增强反转（受信号锁保护）"""
        if not self._signal_lock.acquire(timeout=0.001):
            return
        try:
            return self._check_reversal_enhanced_inner(bar, cur_min_et)
        finally:
            self._signal_lock.release()

    def _check_reversal_enhanced_inner(self, bar, cur_min_et):
        """
        v6.4 增强版衰竭反转信号（内部实现）。
        在原版基础上增加：
        1. VWAP关键价位触碰
        2. 恐慌情绪极值（成交量异常放大后萎缩）
        3. 反转K线形态确认（锤子线/吞没）
        4. 波动率条件
        5. RSI辅助
        """
        if not self.cfg.get('reversal_enhanced_enabled', True):
            return False

        # 时间窗口
        if not self._in_0dte_window(cur_min_et):
            return False
        if self.position:
            return False
        if self.reversal_fired:
            return False

        cs = self.one_min_candles
        if len(cs) < 20:
            return False

        entry = bar['close']
        vwap = self.engine.vwap
        if vwap <= 0:
            return False

        # 1. VWAP关键价位触碰
        vwap_band = self.cfg.get('reversal_vwap_band', 0.001)
        near_vwap_low = entry < vwap * (1 - vwap_band)   # 价格跌到VWAP下方
        near_vwap_high = entry > vwap * (1 + vwap_band)  # 价格涨到VWAP上方

        # 2. 恐慌情绪极值：前一根成交量 > 20根均量×2.0，当前回落至均量以下
        vol_avg_20 = np.mean([c['volume'] for c in cs[-20:]])
        panic_mult = self.cfg.get('reversal_vol_panic_mult', 2.0)
        prev_vol = cs[-2]['volume'] if len(cs) >= 2 else 0
        cur_vol = bar['volume']
        vol_panic = prev_vol > vol_avg_20 * panic_mult and cur_vol < vol_avg_20

        # 3. 反转K线形态
        prev = cs[-2] if len(cs) >= 2 else cs[-1]
        prev_body = abs(prev['close'] - prev['open'])
        prev_upper_shadow = prev['high'] - max(prev['close'], prev['open'])
        prev_lower_shadow = min(prev['close'], prev['open']) - prev['low']

        # 锤子线（做多）：下影线≥实体2倍，实体较小
        hammer = (prev_lower_shadow >= prev_body * 2 and
                  prev_body < (prev['high'] - prev['low']) * 0.3 and
                  prev['close'] > prev['open'])

        # 看涨吞没（做多）：前一根阴线，当前阳线，当前实体包裹前一根实体
        bullish_engulf = (len(cs) >= 2 and
                         cs[-2]['close'] < cs[-2]['open'] and
                         bar['close'] > bar['open'] and
                         bar['close'] > cs[-2]['open'] and
                         bar['open'] < cs[-2]['close'])

        # 上吊线（做空）：上影线≥实体2倍
        shooting_star = (prev_upper_shadow >= prev_body * 2 and
                        prev_body < (prev['high'] - prev['low']) * 0.3 and
                        prev['close'] < prev['open'])

        # 看跌吞没（做空）
        bearish_engulf = (len(cs) >= 2 and
                         cs[-2]['close'] > cs[-2]['open'] and
                         bar['close'] < bar['open'] and
                         bar['close'] < cs[-2]['open'] and
                         bar['open'] > cs[-2]['close'])

        # 4. 波动率条件：当前5分钟波动率 > 0.3%
        recent_5 = cs[-5:] if len(cs) >= 5 else cs
        atr_5 = np.mean([c['high'] - c['low'] for c in recent_5])
        atr_pct = atr_5 / entry if entry > 0 else 0
        vol_ok = atr_pct >= self.cfg.get('reversal_vol_min_atr_pct', 0.003)

        # 5. RSI辅助
        rsi = self._calc_rsi(self.cfg['rsi_period'])
        rsi_low = self.cfg.get('reversal_rsi_low', 35)
        rsi_high = self.cfg.get('reversal_rsi_high', 65)

        # === 做多增强反转 ===
        if (near_vwap_low and
            vol_panic and
            (hammer or bullish_engulf) and
            vol_ok and
            rsi < rsi_low):
            sig = {
                'dir': 'call',
                'reason': f'[增强反转]VWAP触碰+恐慌极值+K线形态(RSI{rsi:.0f})',
                'price': entry,
                'sl': entry * (1 - 0.15),  # 正股不利波动0.15%
                'tp': entry * (1 + self.cfg['tp']),
            }
            if self.cooldown_remaining > 0:
                self.cooldown_remaining -= 1
                if self.last_loss_dir == 'call':
                    return False
            self.reversal_fired = True
            self.daily_signals += 1
            print(f"  [LOOP] [增强反转] 做多! VWAP触碰+恐慌极值+{'锤子线' if hammer else '看涨吞没'}")
            self._add_event(f"[LOOP] [增强反转] 做多! RSI{rsi:.0f}", "signal")
            self._execute_trade(sig)
            return True

        # === 做空增强反转 ===
        if (near_vwap_high and
            vol_panic and
            (shooting_star or bearish_engulf) and
            vol_ok and
            rsi > rsi_high):
            sig = {
                'dir': 'put',
                'reason': f'[增强反转]VWAP触碰+恐慌极值+K线形态(RSI{rsi:.0f})',
                'price': entry,
                'sl': entry * (1 + 0.15),
                'tp': entry * (1 - self.cfg['tp']),
            }
            if self.cooldown_remaining > 0:
                self.cooldown_remaining -= 1
                if self.last_loss_dir == 'put':
                    return False
            self.reversal_fired = True
            self.daily_signals += 1
            print(f"  [LOOP] [增强反转] 做空! VWAP触碰+恐慌极值+{'上吊线' if shooting_star else '看跌吞没'}")
            self._add_event(f"[LOOP] [增强反转] 做空! RSI{rsi:.0f}", "signal")
            self._execute_trade(sig)
            return True

        return False

    def _check_exhaustion(self, bar, cur_min_et):
        """趋势衰竭（受信号锁保护）"""
        if not self._signal_lock.acquire(timeout=0.001):
            return
        try:
            return self._check_exhaustion_inner(bar, cur_min_et)
        finally:
            self._signal_lock.release()

    def _check_exhaustion_inner(self, bar, cur_min_et):
        """趋势衰竭检测（内部实现） - 抓住趋势即将反转的时刻
        
        检测条件：
        1. 连续同向K线后出现十字星/长影线
        2. 价格接近VWAP但量能萎缩
        3. RSI处于极端区域但开始回落
        """
        if not self._in_0dte_window(cur_min_et):
            return
        if self.position:
            return
        try:
            if self._check_longbridge_position() > 0:
                return
        except:
            return
        if self.daily_pnl <= -self.actual_capital * self.cfg['daily_limit'] / 100:
            return

        cs = self.one_min_candles
        if len(cs) < 5:
            return

        recent_5 = cs[-5:]
        entry = bar['close']

        # ===== 检测做多衰竭 =====
        # 条件：连续3根阳线后出现十字星或长上影
        if len(recent_5) >= 4:
            last_4 = recent_5[-4:]
            # 检查前3根是否连续阳线
            consecutive_bull = sum(1 for c in last_4[:3] if c['close'] >= c['open'])
            if consecutive_bull >= 3:
                # 检查第4根是否为十字星或长上影
                last_bar = last_4[-1]
                body = abs(last_bar['close'] - last_bar['open'])
                total_range = last_bar['high'] - last_bar['low']
                upper_wick = last_bar['high'] - max(last_bar['close'], last_bar['open'])
                # 十字星：实体很小
                is_doji = body < total_range * 0.3 if total_range > 0 else False
                # 长上影：上影线 > 实体×2
                has_long_upper = upper_wick > body * 2 if body > 0 else False
                if is_doji or has_long_upper:
                    # 检查RSI是否超买
                    rsi = self._calc_rsi(self.cfg['rsi_period'])
                    if rsi > 70:
                        sig = {
                            'dir': 'put',
                            'reason': f'趋势衰竭|连续3阳后{"十字星" if is_doji else "长上影"}+RSI{rsi:.0f}',
                            'price': entry,
                            'sl': entry * (1 + self.cfg['sl']),
                            'tp': entry * (1 - self.cfg['tp']),
                        }
                        # 冷却检查
                        if self.cooldown_remaining > 0:
                            self.cooldown_remaining -= 1
                            if self.last_loss_dir == 'put':
                                return
                        # 方向一致性检查
                        dir_allowed, dir_reason, dir_pos_mult = self._check_direction_consistency('put')
                        if not dir_allowed:
                            return
                        self.daily_signals += 1
                        print(f"  [FIRE] 趋势衰竭做空! 连续3阳后{'十字星' if is_doji else '长上影'}+RSI{rsi:.0f}")
                        self._add_event(f"[FIRE] 趋势衰竭做空", "signal")
                        sig['pos_mult'] = dir_pos_mult
                        self._execute_trade(sig)
                        return

        # ===== 检测做空衰竭 =====
        if len(recent_5) >= 4:
            last_4 = recent_5[-4:]
            consecutive_bear = sum(1 for c in last_4[:3] if c['close'] <= c['open'])
            if consecutive_bear >= 3:
                last_bar = last_4[-1]
                body = abs(last_bar['close'] - last_bar['open'])
                total_range = last_bar['high'] - last_bar['low']
                lower_wick = min(last_bar['close'], last_bar['open']) - last_bar['low']
                is_doji = body < total_range * 0.3 if total_range > 0 else False
                has_long_lower = lower_wick > body * 2 if body > 0 else False
                if is_doji or has_long_lower:
                    rsi = self._calc_rsi(self.cfg['rsi_period'])
                    if rsi < 30:
                        sig = {
                            'dir': 'call',
                            'reason': f'趋势衰竭|连续3阴后{"十字星" if is_doji else "长下影"}+RSI{rsi:.0f}',
                            'price': entry,
                            'sl': entry * (1 - self.cfg['sl']),
                            'tp': entry * (1 + self.cfg['tp']),
                        }
                        if self.cooldown_remaining > 0:
                            self.cooldown_remaining -= 1
                            if self.last_loss_dir == 'call':
                                return
                        dir_allowed, dir_reason, dir_pos_mult = self._check_direction_consistency('call')
                        if not dir_allowed:
                            return
                        self.daily_signals += 1
                        print(f"  [FIRE] 趋势衰竭做多! 连续3阴后{'十字星' if is_doji else '长下影'}+RSI{rsi:.0f}")
                        self._add_event(f"[FIRE] 趋势衰竭做多", "signal")
                        sig['pos_mult'] = dir_pos_mult
                        self._execute_trade(sig)
                        return

    def _check_stock_stop_loss(self, current_stock, opt_price, entry_opt):
        """
        v6.4 正股不利波动止损（优先级高于期权止损）。
        做多持仓：若QQQ正股当前价 < 入场后最高价 × (1 - stock_stop_loss)，则平仓。
        做空持仓：若QQQ正股当前价 > 入场后最低价 × (1 + stock_stop_loss)，则平仓。
        """
        pos = self.position
        if not pos:
            return None

        regime = pos.get('regime', 'neutral')
        if regime == 'trending':
            ssl = self.cfg.get('stock_stop_loss_trending', 0.0012)
        elif regime == 'choppy':
            ssl = self.cfg.get('stock_stop_loss_choppy', 0.0008)
        else:
            ssl = self.cfg.get('stock_stop_loss_neutral', 0.0010)

        entry_stock = pos['entry_price']
        peak = pos.get('stock_peak', entry_stock)

        if pos['dir'] == 'call' and peak > entry_stock:
            # 做多：正股从最高点回撤超过阈值
            pullback = (peak - current_stock) / peak if peak > 0 else 0
            if pullback >= ssl:
                return f"正股止损(高点${peak:.2f}→${current_stock:.2f},回撤{pullback*100:.3f}%≥{ssl*100:.3f}%)"
        elif pos['dir'] == 'put' and peak < entry_stock:
            # 做空：正股从最低点反弹超过阈值
            pullback = (current_stock - peak) / peak if peak > 0 else 0
            if pullback >= ssl:
                return f"正股止损(低点${peak:.2f}→${current_stock:.2f},反弹{pullback*100:.3f}%≥{ssl*100:.3f}%)"

        return None

    # ===== [V10.6 PATCH] Death spiral fuse =====
    def _check_death_spiral_lock(self, direction):
        """Check if existing same-direction position is floating in loss.
        If so, block new entries to prevent averaging-down death spiral.
        Returns True=locked(block entry), False=allow.
        """
        if not self.position:
            return False
        pos_dir = self.position.get('dir', '')
        if pos_dir != direction:
            return False
        pnl_pct = self.position.get('pnl_pct', 0) or 0
        if pnl_pct < 0:
            print("  [V10.6][X] Death spiral lock: existing {} pos floating {:.1f}%, block new {} entry".format(pos_dir, pnl_pct * 100, direction))
            self._add_event('DEATH_SPIRAL_LOCK dir={} pnl={:.1f}%'.format(direction, pnl_pct * 100), 'error')
            return True
        return False

    # ===== [SYM-LOCK] 行权价连续止损锁定 =====
    def _check_symbol_loss_lock(self, opt_symbol, direction):
        """
        检查某期权合约是否因连续亏损被锁定。
        同一行权价连续2次亏损后，锁定30分钟。
        返回: True=锁定中(禁止开仓), False=可开仓
        """
        try:
            # 提取行权价前缀用于锁定（去掉C/P后缀）
            _key = opt_symbol
            if _key in self._symbol_lock_until:
                _until = self._symbol_lock_until[_key]
                if datetime.now() < _until:
                    _remaining = (_until - datetime.now()).total_seconds()
                    print(f"  [SYM-LOCK][X] {_key} 连续 {self._symbol_loss_count.get(_key, 0)} 次亏损，"
                          f"锁定中，剩余 {_remaining:.0f} 秒")
                    return True
                else:
                    # 锁定到期，清除状态
                    del self._symbol_lock_until[_key]
                    self._symbol_loss_count[_key] = 0
                    print(f"  [SYM-LOCK][OK] {_key} 锁定到期，已解锁")
        except Exception as e:
            print(f"  [SYM-LOCK][WARN] 检查异常: {e}")
        return False

    def _check_scale_in(self, current_price):
        """
        v6.4 分批加仓逻辑。
        开仓后5分钟内，价格朝有利方向运行超过scale_in_threshold，
        且信号条件依然满足，再追加仓位。
        """
        pos = self.position
        if not pos or self.scale_in_done:
            return

        # [V10.6] death spiral lock: no scale-in when floating loss
        if self._check_death_spiral_lock(pos['dir']):
            return

        entry_time = pos.get('entry_time')
        if not entry_time:
            return

        # 检查时间窗口
        elapsed_min = (datetime.now() - entry_time).total_seconds() / 60
        window = self.cfg.get('scale_in_window_min', 5)
        if elapsed_min > window or elapsed_min < 1:
            return

        # 检查价格方向
        entry_stock = pos['entry_price']
        threshold = self.cfg.get('scale_in_threshold', 0.001)
        if pos['dir'] == 'call':
            price_change = (current_price - entry_stock) / entry_stock
        else:
            price_change = (entry_stock - current_price) / entry_stock

        if price_change < threshold:
            return

        # L1/L2/L3 方向一致性控制（加仓也要检查）
        dir_allowed, dir_reason, dir_pos_mult = self._check_direction_consistency(pos['dir'])
        if not dir_allowed:
            print(f"  [X] 加仓方向一致性拒绝: {dir_reason}")
            return

        # 检查原始信号条件是否仍满足（简化版：检查突破方向）
        cs = self.one_min_candles
        if len(cs) < 3:
            return
        lb = 3
        upper = max(c['high'] for c in cs[-lb-1:-1])
        lower = min(c['low'] for c in cs[-lb-1:-1])

        if pos['dir'] == 'call' and current_price <= upper:
            return  # 价格已回落到突破区间
        if pos['dir'] == 'put' and current_price >= lower:
            return

        # 执行加仓
        scale_pct = self.cfg.get('scale_in_pct', 3.0)
        try:
            assets = self.trade_ctx.account_balance()
            total_cash = 0
            if assets:
                for asset in assets:
                    if hasattr(asset, 'total_cash') and asset.total_cash:
                        total_cash += float(asset.total_cash)
            capital = total_cash if total_cash > 0 else self.actual_capital
        except:
            capital = self.actual_capital

        opt_symbol = pos['opt_symbol']
        try:
            opt_quotes = self.quote_ctx.quote([opt_symbol])
            if not opt_quotes or not hasattr(opt_quotes[0], 'last_done') or opt_quotes[0].last_done <= 0:
                return
            opt_price = float(opt_quotes[0].last_done)
        except:
            return

        order_amount = capital * scale_pct / 100
        contracts = max(1, int(order_amount / (opt_price * self.cfg['contract_multiplier'])))
        if contracts < 1:
            return

        print(f"  [UP] [加仓] {pos['dir']} {opt_symbol} x{contracts}张 | 价格变化{price_change*100:.2f}%")
        self._add_event(f"[UP] [加仓] {pos['dir']} x{contracts}张", "trade")

        try:
            resp = self.trade_ctx.submit_order(
                symbol=opt_symbol,
                order_type=OrderType.MO,
                side=OrderSide.Buy,
                submitted_quantity=Decimal(str(contracts)),
                time_in_force=TimeInForceType.Day,
                outside_rth=OutsideRTH.AnyTime,
                remark=f"v6_scale_in",
            )
            # 更新持仓数量
            pos['contracts'] += contracts
            pos['quantity'] = pos['contracts'] * self.cfg['contract_multiplier']
            self.scale_in_done = True
            print(f"  [OK] [加仓] 成功! 总持仓: {pos['contracts']}张")
            self._notify_feishu(
                f"[UP] 加仓: {opt_symbol} x{contracts}张\n"
                f"总持仓: {pos['contracts']}张\n"
                f"价格变化: {price_change*100:.2f}%"
            )
        except Exception as e:
            print(f"  [FAIL] [加仓] 失败: {e}")

    def _get_dynamic_order_pct(self):
        """
        v6.4 动态资金比例调整。
        当日盈利2% → 恢复至order_pct_win
        当日亏损5% → 降至order_pct_loss
        """
        if not self.cfg.get('dynamic_order_pct_enabled', True):
            return self.cfg['order_pct']

        base_pct = self.cfg['order_pct']
        profit_trigger = self.cfg.get('order_pct_profit_trigger', 0.02)
        loss_trigger = self.cfg.get('order_pct_loss_trigger', 0.05)
        pct_win = self.cfg.get('order_pct_win', 5.0)
        pct_loss = self.cfg.get('order_pct_loss', 2.0)

        daily_return = self.daily_pnl / self.actual_capital if self.actual_capital > 0 else 0

        if daily_return >= profit_trigger:
            return pct_win
        elif daily_return <= -loss_trigger:
            return pct_loss
        return base_pct

    # ===== 1DTE 子系统（与0DTE完全一致的突破策略）=====
    def _check_1dte_signal(self, bar):
        """1DTE信号（受信号锁保护）"""
        if not self._signal_lock.acquire(timeout=0.001):
            return
        try:
            return self._check_1dte_signal_inner(bar)
        finally:
            self._signal_lock.release()

    def _check_1dte_signal_inner(self, bar):
        """
        1DTE 信号检测（内部实现，13:30 ET 后启用）。
        使用 FilterEngine.check_breakout_signal() 公共方法，
        与0DTE完全一致的四层过滤突破策略，仅参数有差异：
          - RSI: >80 / <20（更宽松）
          - Gap: 0.5%（更宽松）
          - 量能: regime自适应（与0DTE一致）
          - 预加载: 4取N（与0DTE一致）
          - 回踩确认: regime自适应（与0DTE一致）
        """
        if not self.one_dte_sig:
            return
        if self.one_dte_position:
            return  # 已有1DTE持仓
        # 日亏损熔断
        if self.daily_pnl <= -self.actual_capital * self.cfg['daily_limit'] / 100:
            return
        # 连续亏损冷却（与0DTE一致：方向冷却）
        if self.cooldown_remaining > 0 and self.last_loss_dir is not None:
            self.cooldown_remaining -= 1
            # 1DTE在冷却期间完全禁止（更保守）
            return

        # 时间窗口：13:30-15:40 ET
        ts = bar.get('time')
        if ts is None:
            return
        if hasattr(ts, 'astimezone'):
            et = ts.astimezone(TZ_ET) if ts.tzinfo else ts.replace(tzinfo=TZ_ET)
            et_time = et.hour * 60 + et.minute
            if not (13*60+30 <= et_time < 15*60+40):
                return

        cs = self.one_min_candles
        if len(cs) < 4:
            return

        # ===== Regime 参数（共享0DTE的FilterEngine）=====
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']
        lb = regime_params['lookback']

        if len(cs) < lb + 1:
            return

        entry_price = bar['close']

        # ===== 突破检测（与0DTE完全一致）=====
        upper = max(c['high'] for c in cs[-lb-1:-1])
        lower = min(c['low'] for c in cs[-lb-1:-1])
        max_gap = self.cfg['max_gap'] * regime_params['gap_mult']
        # 1DTE Gap放宽至0.5%
        max_gap = max(max_gap, 0.005)

        sig_dir = None
        if entry_price > upper:
            gap_up = (entry_price - upper) / upper if upper > 0 else 999
            if gap_up < max_gap:
                sig_dir = 'call'
        elif entry_price < lower:
            gap_dn = (lower - entry_price) / lower if lower > 0 else 999
            if gap_dn < max_gap:
                sig_dir = 'put'
        if not sig_dir:
            return

        # ===== RSI 过滤（1DTE: >80 / <20，比0DTE更宽松）=====
        rsi = self._calc_rsi(self.cfg['rsi_period'])
        if rsi > 80 or rsi < 20:
            return

        # ===== 四层过滤（使用 FilterEngine 公共方法）=====
        signal_dir, detail = self.engine.check_breakout_signal(
            entry_price=entry_price,
            bar=bar,
            sig_dir=sig_dir,
            rsi_ob=80, rsi_os=20,
            max_gap_mult=regime_params['gap_mult'],
            vol_mult=regime_params['vol_mult'],
            min_body=regime_params['min_body'],
            preloaded_pass=regime_params['preloaded_pass'],
            pullback=regime_params['pullback'],
        )

        if signal_dir is None:
            return

        # ===== 全部通过，构建信号（与0DTE完全一致的格式）=====
        gap_pct = detail.get('gap_pct', 0)
        sl_pct = regime_params['sl_pct']
        tp_partial = regime_params['tp_partial_pct']
        direction = '做多' if sig_dir == 'call' else '做空'
        mode_tag = f'{regime}({lb}根)'

        vol_t = f"{detail['vol_val']}>={detail['vol_avg']}"
        mom_v = '阳' if bar['close'] >= bar['open'] else '阴'
        body_v = detail['body_val']
        vwap_v = '[X]' if detail.get('vwap_ok') else '[X]'
        macd_v = '[X]' if detail.get('macd_ok') else '[X]'
        filters_str = (
            f"regime={regime} | "
            f"LB{lb} | "
            f"量能({vol_t}) | "
            f"动量({mom_v}) | "
            f"实体({body_v}) | "
            f"VWAP({vwap_v}) | "
            f"MACD({macd_v}) | "
            f"滤镜({detail['pre_bonus']}/{detail['pre_required']})"
        )
        print(f"  [TARGET] [1DTE] {direction}[{regime}]突破@${entry_price:.2f} | {filters_str}")
        print(f"  [OK] [1DTE] {direction}信号四层过滤全部通过!")
        print(f"    第一层(预加载): {detail['pre_bonus']}/{detail['pre_required']} 过滤通过")
        print(f"    第二层(突破): {sig_dir}突破@${entry_price:.2f} (跳空{gap_pct*100:.2f}%)")
        print(f"    第三层(动量): [X] {mom_v}")
        print(f"    第四层(核心): 量能[X] 实体[X]")

        self._add_event(f"[TARGET] [1DTE] {direction}[{regime}]@${entry_price:.2f} | O={bar['open']:.2f} H={bar['high']:.2f} L={bar['low']:.2f} C={bar['close']:.2f} V={bar['volume']:,} | {filters_str}", "signal")

        sig = {
            'dir': sig_dir,
            'reason': f'[1DTE]{regime}突破@{entry_price:.2f}{direction}(跳空{gap_pct*100:.2f}%,LB{lb})',
            'price': entry_price,
            'sl': entry_price * (1 - sl_pct) if sig_dir == 'call' else entry_price * (1 + sl_pct),
            'tp': entry_price * (1 + self.cfg['tp']) if sig_dir == 'call' else entry_price * (1 - self.cfg['tp']),
            'sl_pct': sl_pct,
            'tp_partial_pct': tp_partial,
            'timeout_bars': regime_params['timeout_bars'],
            'pos_mult': regime_params['pos_mult'],
            'regime': regime,
            'signal_type': '1dte',
        }
        sig['reason'] += f" [{', '.join([f'regime={regime}', f'LB{lb}', '量能[X]', '动量[X]', '实体[X]', f'滤镜{detail["pre_bonus"]}/{detail["pre_required"]}'])}]"

        self.daily_signals += 1
        self._open_1dte_position(sig)

    def _open_1dte_position(self, sig):
        """
        开启1DTE仓位（与0DTE完全一致的下单流程）。
        sig 格式与0DTE _execute_trade 的参数完全一致。
        """
        if self.one_dte_position:
            return

        # V5.3 L4: 全局仓位上限检查
        max_exp_pct = self.cfg.get('global_max_exposure_pct', 0.18)
        if max_exp_pct > 0:
            try:
                current_exposure = 0
                # 计算0DTE持仓暴露
                if self.position:
                    opt_sym = self.position.get('opt_symbol', '')
                    try:
                        qt = self.quote_ctx.quote([opt_sym])
                        cur_price = float(qt[0].last_done) if qt and qt[0].last_done > 0 else 0
                        current_exposure += self.position['contracts'] * self.cfg['contract_multiplier'] * cur_price
                    except:
                        current_exposure += self.position['contracts'] * 500
                # 计算1DTE持仓暴露
                if self.one_dte_position:
                    opt_sym = self.one_dte_position.get('opt_symbol', '')
                    try:
                        qt = self.quote_ctx.quote([opt_sym])
                        cur_price = float(qt[0].last_done) if qt and qt[0].last_done > 0 else 0
                        current_exposure += self.one_dte_position['contracts'] * self.cfg['contract_multiplier'] * cur_price
                    except:
                        current_exposure += self.one_dte_position['contracts'] * 500
                _max_ct_est = self.cfg.get('alpha_v7', {}).get('position_sizing', {}).get('max_contracts', 200)
                est_cost = int(_max_ct_est) * self.cfg['contract_multiplier'] * max(float(sig.get('price', 0)) * 0.02, 1.0)
                try:
                    assets = self.trade_ctx.account_balance()
                    net_liquidation = sum(float(a.total_cash) for a in assets) if assets else 0
                except:
                    net_liquidation = 0
                if net_liquidation > 0:
                    total_exposure = current_exposure + est_cost
                    exposure_pct = total_exposure / net_liquidation
                    if exposure_pct > max_exp_pct:
                        print(f"  [X] 1DTE全局仓位上限: {exposure_pct:.1%} > {max_exp_pct:.0%}")
                        return
            except Exception as e:
                print(f"  [WARN][X] 1DTE全局暴露检查失败: {e}")

        direction = sig['dir']
        price = sig['price']

        # 获取账户资金（与0DTE一致）
        try:
            assets = self.trade_ctx.account_balance()
            total_cash = 0
            if assets:
                for asset in assets:
                    if hasattr(asset, 'total_cash') and asset.total_cash:
                        total_cash += float(asset.total_cash)
            capital = total_cash if total_cash > 0 else self.actual_capital
        except:
            capital = self.actual_capital

        # 1DTE 合约选择（次日到期）
        offset = self.cfg.get('option_offset', 3.0)
        opt_symbol = get_option_symbol_1dte(price, direction, offset)

        # 获取期权报价（与0DTE一致）
        try:
            opt_quotes = self.quote_ctx.quote([opt_symbol])
            if not opt_quotes or not hasattr(opt_quotes[0], 'last_done') or opt_quotes[0].last_done <= 0:
                print(f"  [FAIL] [1DTE] 无法获取期权报价: {opt_symbol}")
                return
            opt_price = float(opt_quotes[0].last_done)
        except Exception as e:
            print(f"  [FAIL] [1DTE] 获取报价失败: {e}")
            return

        # 计算张数（与0DTE一致：资金百分比 × pos_mult）
        pos_mult = sig.get('pos_mult', 1.0)
        order_amount = capital * self.cfg['order_pct'] / 100 * pos_mult
        contracts = max(1, int(order_amount / (opt_price * self.cfg['contract_multiplier'])))
        if contracts < 1:
            return

        qty = contracts * self.cfg['contract_multiplier']

        direction_label = '做多' if direction == 'call' else '做空'
        reason = sig['reason']
        sl = sig['sl']
        tp = sig['tp']
        tp_pct = self.cfg['tp']
        tp_partial = sig.get('tp_partial_pct', 1.00)
        regime = sig.get('regime', 'neutral')

        print(f"  [STAT] [1DTE] {direction_label} {opt_symbol}")
        print(f"  [LIST] 原因: {reason}")
        print(f"  [PnL] 止损: ${sl:.2f} | 止盈: ${tp:.2f} (+{tp_pct*100:.0f}%) | 部分止盈: +{tp_partial*100:.0f}%")
        print(f"  [STAT] 张数: {contracts}张 ({qty}股) | 资金占用: ${contracts * opt_price * self.cfg['contract_multiplier']:,.2f}")
        print(f"  [TARGET] Regime: {regime} | pos_mult: {pos_mult}x")
        self._add_event(f"[STAT] [1DTE] {direction_label} {opt_symbol} x{contracts}张", "trade")

        # 下单（与0DTE完全一致）
        try:
            resp = self.trade_ctx.submit_order(
                symbol=opt_symbol,
                order_type=OrderType.MO,
                side=OrderSide.Buy,
                submitted_quantity=Decimal(str(contracts)),
                time_in_force=TimeInForceType.Day,
                outside_rth=OutsideRTH.AnyTime,
                remark=f"v6_1dte_{direction}",
            )
            order_id = resp.order_id
            print(f"  [OK] [1DTE] 下单成功! 订单ID: {order_id}")
            self._add_event(f"[LIST] [1DTE] 订单提交: {order_id}", "order")

            # 等待成交（与0DTE一致）
            executed_price = 0
            executed_qty = 0
            max_retries = 5
            retry_interval = 3

            for attempt in range(max_retries):
                time.sleep(retry_interval)
                try:
                    order_info = None
                    try:
                        orders = self.trade_ctx.today_orders(order_id=order_id)
                        if orders:
                            order_info = orders[0]
                    except:
                        pass
                    if not order_info:
                        try:
                            all_orders = self.trade_ctx.today_orders()
                            for o in all_orders:
                                if hasattr(o, 'order_id') and o.order_id == order_id:
                                    order_info = o
                                    break
                        except:
                            pass
                    if order_info:
                        status = getattr(order_info, 'status', None)
                        executed_qty = float(getattr(order_info, 'executed_quantity', 0) or 0)
                        avg_price = float(getattr(order_info, 'executed_price', 0) or 0)
                        if avg_price > 0:
                            executed_price = avg_price
                        elif executed_qty > 0:
                            executed_price = opt_price
                        break
                except:
                    pass

            if executed_price <= 0:
                executed_price = opt_price

            print(f"  [OK] [1DTE] 成交: {executed_qty}股 @${executed_price:.2f}")

            # 重置1DTE实时止损标记
            self._1dte_pnl_stop_loss_fired = False

            # 建立持仓（与0DTE完全一致的格式）
            self.one_dte_position = {
                'order_id': order_id,
                'dir': direction,
                'entry_price': float(price),
                'opt_symbol': opt_symbol,
                'entry_opt_price': float(executed_price) if executed_price > 0 else None,
                'sl_pct': sig.get('sl_pct', self.cfg['sl']),
                'tp_pct': tp_pct,
                'contracts': contracts,
                'quantity': qty,
                'entry_time': datetime.now(),
                'entry_bar': len(self.one_min_candles),
                # V5.3 P0: 入场K线价格边界
                'entry_bar_low': self.one_min_candles[-1]['low'] if self.one_min_candles else float(price),
                'entry_bar_high': self.one_min_candles[-1]['high'] if self.one_min_candles else float(price),
                'stop_status': 'active',  # V5.3 止损状态机
                'reason': reason,
                'max_pnl_pct': 0,
                'peak_tick_price': opt_price,
                'half_closed': False,
                'half_closed_max_pct': 0.0,
                'order_status': 'filled',
                'tp_partial_pct': tp_partial,
                'timeout_bars': sig.get('timeout_bars', 10),
                'regime': regime,
                'stock_peak': float(price),
                'peak_opt_pnl': 0,
                'signal_type': '1dte',
            }

            print(f"  [OK] [1DTE] 持仓建立: {opt_symbol} x{contracts}张 @${executed_price:.2f}")
            self._add_event(f"[OK] [1DTE] 成交: {opt_symbol} x{contracts}张 @${executed_price:.2f}", "order")

            # 飞书通知（与0DTE一致的格式）
            signal_tag = '[1DTE] '
            # 获取策略名称
            strategy_name = sig.get('signal_type', '1dte')
            strategy_display = {
                '1dte': '1DTE突破',
                'breakout': '突破',
                'pre_breakout': '预突破',
                'realtime_breakout': '实时突破',
                'slow_breakout': '慢速突破',
                'reversal': '反转',
                'exhaustion_reversal': '衰竭反转'
            }.get(strategy_name, strategy_name)
            # 获取评分（1DTE可能没有评分）
            sig_score = sig.get('score', 0)
            min_score = sig.get('min_score', 0)
            score_breakdown = sig.get('score_breakdown', '')
            # 格式化评分明细
            if isinstance(score_breakdown, dict):
                score_detail = ' '.join([f"{k}:{v}" for k, v in score_breakdown.items()])
            else:
                score_detail = str(score_breakdown)
            score_str = f"评分: {sig_score}/{min_score} ({score_detail})\n" if sig_score > 0 else ''
            self._notify_feishu(
                f"[TARGET] {signal_tag}{direction_label} {opt_symbol}\n"
                f"正股入场: ${float(price):.2f}\n"
                f"期权入场: ${executed_price:.2f}\n"
                f"张数: {contracts}张 ({qty}股)\n"
                f"策略: {strategy_display}\n"
                f"{score_str}"
                f"原因: {reason}\n"
                f"Regime: {regime}\n"
                f"状态: [OK]已成交"
            )

            # v6.4.1: 如果入场价未获取，优先从broker持仓获取真实成本
            if self.one_dte_position['entry_opt_price'] is None:
                time.sleep(2)
                # 方式1: broker持仓成本
                try:
                    stock_positions = self.trade_ctx.stock_positions()
                    if stock_positions and hasattr(stock_positions, 'channels'):
                        for channel in stock_positions.channels:
                            if hasattr(channel, 'positions'):
                                for p in channel.positions:
                                    if hasattr(p, 'symbol') and str(p.symbol) == opt_symbol:
                                        cost_px = float(getattr(p, 'cost_price', 0) or 0)
                                        if cost_px > 0:
                                            self.one_dte_position['entry_opt_price'] = cost_px
                                            if self.trades_today:
                                                self.trades_today[-1]['entry_opt_price'] = cost_px
                                            print(f"  [CHART] [1DTE] 期权入场价(持仓成本): ${cost_px:.2f}")
                                            break
                except Exception as e:
                    print(f"  [WARN] [1DTE] 获取持仓成本失败: {e}")
                # 方式2: tick缓存
                if self.one_dte_position['entry_opt_price'] is None:
                    tick_px = self._get_tick_price(opt_symbol)
                    if tick_px and tick_px > 0:
                        self.one_dte_position['entry_opt_price'] = tick_px
                        if self.trades_today:
                            self.trades_today[-1]['entry_opt_price'] = tick_px
                        print(f"  [CHART] [1DTE] 期权入场价(tick): ${tick_px:.2f}")
                # 方式3: quote API
                if self.one_dte_position['entry_opt_price'] is None:
                    try:
                        opt_q = self.quote_ctx.quote([opt_symbol])
                        if opt_q and opt_q[0].last_done > 0:
                            self.one_dte_position['entry_opt_price'] = float(opt_q[0].last_done)
                            if self.trades_today:
                                self.trades_today[-1]['entry_opt_price'] = self.one_dte_position['entry_opt_price']
                            print(f"  [CHART] [1DTE] 期权入场价(quote): ${self.one_dte_position['entry_opt_price']:.2f}")
                    except Exception as e:
                        print(f"  [WARN][X] [1DTE] 获取期权入场价失败: {e}")

        except Exception as e:
            print(f"  [FAIL] [1DTE] 下单失败: {e}")
            self._add_event(f"[FAIL] [1DTE] 下单失败: {e}", "error")

    def _check_1dte_position(self, current_stock):
        """
        1DTE 持仓监控（与 _check_position 完全一致的退出逻辑）。
        额外增加：15:50 ET 时间退出 + 隔夜判断。
        """
        pos = self.one_dte_position
        if not pos:
            return

        opt_symbol = pos['opt_symbol']
        entry_stock = pos['entry_price']
        entry_opt = pos.get('entry_opt_price', 0)

        # 获取期权实时价格（与0DTE一致）
        opt_price = self._get_tick_price(opt_symbol)
        if not opt_price or opt_price <= 0:
            try:
                opt_quotes = self.quote_ctx.quote([opt_symbol])
                if opt_quotes and hasattr(opt_quotes[0], 'last_done') and opt_quotes[0].last_done > 0:
                    opt_price = float(opt_quotes[0].last_done)
            except:
                pass

        has_real_opt_quote = opt_price is not None and opt_price > 0

        # 如果仍无价格，用BS估算（与0DTE一致的兜底方案，防止跳过止损检查）
        if not opt_price or opt_price <= 0:
            try:
                from scipy.stats import norm
                import numpy as np
                now_et = datetime.now(TZ_ET)
                close_et = now_et.replace(hour=16, minute=0, second=0, microsecond=0)
                remaining_seconds = max((close_et - now_et).total_seconds(), 60)
                T = remaining_seconds / (6.5 * 3600 * 252)
                r = 0.05
                sigma = 0.25
                is_call = pos.get('dir', 'call') == 'call'
                strike = pos.get('strike_price', entry_stock + (2.0 if is_call else -2.0))
                if is_call:
                    d1 = (np.log(current_stock/strike) + (r + sigma**2/2)*T) / (sigma*np.sqrt(T))
                    d2 = d1 - sigma*np.sqrt(T)
                    opt_price = current_stock * norm.cdf(d1) - strike * np.exp(-r*T) * norm.cdf(d2)
                else:
                    d1 = (np.log(current_stock/strike) + (r + sigma**2/2)*T) / (sigma*np.sqrt(T))
                    d2 = d1 - sigma*np.sqrt(T)
                    opt_price = strike * np.exp(-r*T) * norm.cdf(-d2) - current_stock * norm.cdf(-d1)
            except:
                # 备用：简单杠杆估算
                opt_price = abs(current_stock - entry_stock) * 10 + 0.5

        # 最终兜底：如果仍无有效价格，记录警告但不跳过止损（用入场价的50%作为保守估计）
        if not opt_price or opt_price <= 0:
            opt_price = entry_opt * 0.5 if entry_opt > 0 else 0.01
            print(f"  [WARN][X] [1DTE] 无法获取期权价格，使用保守估计 ${opt_price:.2f}")

        # v6.4.1: 兜底 - 优先从broker持仓获取真实成本
        if not entry_opt or entry_opt <= 0:
            try:
                stock_positions = self.trade_ctx.stock_positions()
                if stock_positions and hasattr(stock_positions, 'channels'):
                    for channel in stock_positions.channels:
                        if hasattr(channel, 'positions'):
                            for p in channel.positions:
                                if hasattr(p, 'symbol') and str(p.symbol) == opt_symbol:
                                    cost_px = float(getattr(p, 'cost_price', 0) or 0)
                                    if cost_px > 0:
                                        entry_opt = cost_px
                                        pos['entry_opt_price'] = cost_px
                                        print(f"  [UP] [1DTE] 从broker获取入场价: ${cost_px:.2f}")
                                        break
            except Exception:
                pass
        if not entry_opt or entry_opt <= 0:
            entry_opt = opt_price if opt_price and opt_price > 0 else 1.0
            pos['entry_opt_price'] = entry_opt
            print(f"  [UP] [1DTE] 入场价无效，使用当前价: ${entry_opt:.2f}")
        elif entry_opt > 200:
            entry_opt = opt_price if opt_price and opt_price > 0 else 1.0
            pos['entry_opt_price'] = entry_opt
            print(f"  [WARN][X] [1DTE] entry_opt_price异常大: ${entry_opt:.4f}，修正")
        elif entry_opt < 0.01:
            entry_opt = opt_price if opt_price and opt_price > 0 else 1.0
            pos['entry_opt_price'] = entry_opt
            print(f"  [WARN][X] [1DTE] entry_opt_price异常小: ${entry_opt:.4f}，修正")

        # 更新最大盈亏（与0DTE一致）
        pnl_pct = (opt_price - entry_opt) / entry_opt * 100 if entry_opt > 0 else 0
        # Sanity check: 异常P&L警告（可能entry_opt_price有误）
        if abs(pnl_pct) > 500:
            print(f"  [WARN][X] [1DTE] P&L异常: pnl={pnl_pct:.1f}% | entry_opt=${entry_opt:.4f} opt_price=${opt_price:.4f} | 可能入场价有误")
        pos['max_pnl_pct'] = max(pos.get('max_pnl_pct', 0), pnl_pct)
        if pos.get('half_closed'):
            pos['half_closed_max_pct'] = max(pos.get('half_closed_max_pct', 0), pnl_pct)

        # 更新正股峰值（与0DTE一致）
        if pos['dir'] == 'call':
            pos['stock_peak'] = max(pos.get('stock_peak', entry_stock), current_stock)
        else:
            pos['stock_peak'] = min(pos.get('stock_peak', entry_stock), current_stock)

        # 持仓时间（用实际经过秒数，不依赖K线数量）
        bars_held = len(self.one_min_candles) - pos['entry_bar']
        entry_time = pos.get('entry_time')
        if entry_time and isinstance(entry_time, datetime):
            elapsed_minutes = (datetime.now() - entry_time).total_seconds() / 60
        else:
            elapsed_minutes = bars_held

        # ===== 与0DTE完全一致的动态退出条件 =====
        ex = None
        sl_pct = pos.get('sl_pct', self.cfg['sl']) * 100
        tp_partial = pos.get('tp_partial_pct', 1.00) * 100
        tp_trail_drop = self.cfg['tp_trail_drop'] * 100

        # --- 0. 正股不利波动止损（已禁用，回退到纯期权止损）---
        # stock_sl_reason = self._check_stock_stop_loss(current_stock, opt_price, entry_opt)
        # if stock_sl_reason:
        #     ex = stock_sl_reason

        # --- 1. 止损（期权价格，最高优先，不低于实时止损阈值）---
        # v6.4.2: 触发前用quote API二次验证P&L
        realtime_sl = self.cfg.get('realtime_stop_loss_pct', 26)
        effective_sl = max(sl_pct, realtime_sl)
        if not ex and pnl_pct <= -effective_sl:
            verified = self._verify_pnl_with_quote(pos, entry_opt)
            if verified is not None and verified > -effective_sl:
                print(f"  [WARN][X] [1DTE] 止损二次验证失败: tick={pnl_pct:.1f}% quote={verified:.1f}%, 跳过")
            else:
                use_pnl = verified if verified is not None else pnl_pct
                ex = f"止损({use_pnl:.1f}%≤-{effective_sl:.0f}%)"

        # --- [DIAG OPT] 快速止盈增强: 脉冲止盈 + 多阶段窗口 + 峰值回撤 (1DTE) ---
        if not ex:
            ex = self._check_rapid_take_profit(pos, pnl_pct, elapsed_minutes, entry_opt, tag='[1DTE]')

        # --- [DIAG OPT] Modification 1: 阶段超时逻辑重构 (1DTE) ---
        # 删除原有三个阶段超时逻辑，替换为：
        #   1) 时间止损(time_stop_loss): 持仓≥3分钟 + 浮亏≥10% → 立即平仓
        #   2) 硬超时(hard_timeout): 持仓≥6分钟，无论盈亏强制平仓
        if not ex and not pos['half_closed']:
            ts_enabled = self.cfg.get('time_stop_enabled', True)
            ts_minutes = self.cfg.get('time_stop_minutes', 3)
            ts_loss_pct = self.cfg.get('time_stop_loss_pct', -0.10) * 100
            ht_minutes = self.cfg.get('hard_timeout_minutes', 6)

            if ts_enabled:
                # 时间止损（优先级最高）：3min + 浮亏≥10% → 立即市价平仓
                if elapsed_minutes >= ts_minutes and pnl_pct <= ts_loss_pct:
                    ex = f"time_stop_loss(持仓{elapsed_minutes:.1f}min,浮亏{pnl_pct:.1f}%≤{ts_loss_pct:.0f}%)"
                # 硬超时（兜底）：6min，无论盈亏强制平仓
                elif elapsed_minutes >= ht_minutes:
                    ex = f"hard_timeout(持仓{elapsed_minutes:.1f}min≥{ht_minutes}min,强制平仓)"

        # --- 2.5 纯百分比止盈（防止高浮盈回吐）---
        # v6.4.1: 触发前用quote API二次验证P&L
        if not ex and pnl_pct < 500:
            tp_take = self.cfg.get('tp_take_profit_pct', 0.55) * 100  # 默认55%
            if pnl_pct >= tp_take:
                verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
                if verified_pnl is not None and verified_pnl < tp_take:
                    print(f"  [WARN][X] [1DTE] 百分比止盈二次验证失败: tick={pnl_pct:.1f}% quote={verified_pnl:.1f}%, 跳过")
                else:
                    use_pnl = verified_pnl if verified_pnl is not None else pnl_pct
                    ex = f"百分比止盈({use_pnl:.1f}%≥{tp_take:.0f}%)"

        # --- 3. 动态止盈：盈利≥阈值平仓一半 ---
        # v6.4.1: 触发前用quote API二次验证P&L
        if not ex and not pos['half_closed'] and pnl_pct >= tp_partial:
            verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
            if verified_pnl is not None and verified_pnl < tp_partial:
                print(f"  [WARN][X] [1DTE] 动态止盈二次验证失败: tick={pnl_pct:.1f}% quote={verified_pnl:.1f}%, 跳过")
            else:
                self._close_1dte_partial(f"盈利{tp_partial:.0f}%平仓一半", opt_price)
                return

        # --- 4. 半仓后：正股跟踪止损 ---
        if not ex and pos['half_closed']:
            stock_trail = self.cfg.get('stock_trail_pct', 0.003)
            peak = pos.get('stock_peak', entry_stock)
            if pos['dir'] == 'call' and peak > entry_stock:
                pullback = (peak - current_stock) / peak
                if pullback >= stock_trail:
                    ex = f"正股跟踪止损(高点${peak:.2f}→${current_stock:.2f},回撤{pullback*100:.2f}%)"
            elif pos['dir'] == 'put' and peak < entry_stock:
                pullback = (current_stock - peak) / peak if peak > 0 else 0
                if pullback >= stock_trail:
                    ex = f"正股跟踪止损(低点${peak:.2f}→${current_stock:.2f},回撤{pullback*100:.2f}%)"

        # --- 5. 半仓后：期权峰值回撤30%全平 ---
        if not ex and pos['half_closed']:
            peak_pnl = pos.get('half_closed_max_pct', 0)
            if peak_pnl >= tp_partial:
                drawdown = peak_pnl - pnl_pct
                if drawdown >= tp_trail_drop:
                    ex = f"半仓跟踪止盈(峰值{peak_pnl:.0f}%→{pnl_pct:.1f}%,回撤{drawdown:.0f}%)"

        # --- 6. 半仓后超时（用实际时间）---
        if not ex and pos['half_closed']:
            s3_bars = pos.get('timeout_bars', 10)
            if elapsed_minutes >= s3_bars:
                ex = f"硬超时({s3_bars}分钟,实际{elapsed_minutes:.1f}min)"

        # --- 7. 1DTE 特有：15:50 ET 时间退出 ---
        if not ex:
            try:
                now_et = datetime.now(TZ_ET)
                if now_et.hour >= 15 and now_et.minute >= 50:
                    # 检查隔夜条件
                    can_overnight = (
                        pnl_pct > 5.0 and  # 盈利>5%
                        pos.get('max_pnl_pct', 0) > 3.0  # 曾经盈利>3%
                    )
                    if can_overnight:
                        print(f"  [X] [1DTE] 满足隔夜条件(盈利{pnl_pct:.1f}%), 保留持仓过夜")
                        self._add_event(f"[X] [1DTE] 隔夜持仓 盈利{pnl_pct:.1f}%", "trade")
                        return
                    else:
                        ex = f"15:50 ET收盘平仓(盈利{pnl_pct:.1f}%,不满足隔夜条件)"
            except:
                pass

        if ex:
            self._close_1dte_position(ex, opt_price)
            return

        # 每5根K线打印一次持仓状态（与0DTE一致）
        if bars_held > 0 and bars_held % 5 == 0:
            d = "[GREEN]" if pnl_pct > 0 else "[RED]" if pnl_pct < 0 else "[X]"
            peak = pos.get('stock_peak', entry_stock)
            trail_dist = abs(current_stock - peak) / peak * 100 if peak > 0 else 0
            print(f"  {d} [1DTE] 期权持仓 | 正股${current_stock:.2f}(峰${peak:.2f}距{trail_dist:.2f}%) | 期权${opt_price:.2f} | "
                  f"盈亏: {pnl_pct:+.1f}% | 最大: {pos['max_pnl_pct']:.1f}% | 持仓: {bars_held}min")

    def _close_1dte_partial(self, reason, opt_price):
        """
        1DTE 部分平仓（与0DTE _close_partial 一致）。
        """
        pos = self.one_dte_position
        if not pos or pos['contracts'] <= 1:
            return

        half = pos['contracts'] // 2
        if half <= 0:
            return

        try:
            resp = self.trade_ctx.submit_order(
                symbol=pos['opt_symbol'],
                order_type=OrderType.MO,
                side=OrderSide.Sell,
                submitted_quantity=Decimal(str(half)),
                time_in_force=TimeInForceType.Day,
                outside_rth=OutsideRTH.AnyTime,
                remark=f"v6_1dte_partial",
            )

            entry_opt = pos.get('entry_opt_price') or opt_price
            if entry_opt <= 0:
                entry_opt = 1.0

            pnl_pct = (opt_price - entry_opt) / entry_opt * 100
            pnl_usd = half * self.cfg['contract_multiplier'] * (opt_price - entry_opt)
            self.daily_pnl += pnl_usd

            pos['contracts'] -= half
            pos['half_closed'] = True
            pos['half_closed_max_pct'] = pnl_pct

            print(f"  {'='*50}")
            print(f"  [X] [1DTE] 部分平仓: {reason}")
            print(f"  [UP] 期权: {pos['opt_symbol']}")
            print(f"  [PnL] 入场: ${entry_opt:.2f} → 平仓: ${opt_price:.2f}")
            print(f"  [STAT] 平仓: {half}张 | 剩余: {pos['contracts']}张")
            print(f"  [X] 本次盈亏: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})")
            print(f"  {'='*50}")

            self._notify_feishu(
                f"[X] [1DTE] 部分平仓: {reason}\n"
                f"期权: {pos['opt_symbol']}\n"
                f"平仓: {half}张 | 剩余: {pos['contracts']}张\n"
                f"本次盈亏: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})"
            )
            self._save_state()

        except Exception as e:
            print(f"  [FAIL] [1DTE] 部分平仓失败: {e}")

    def _close_1dte_position(self, reason, opt_price):
        """平仓1DTE持仓（使用公共平仓逻辑）"""
        # 非交易时间禁止平仓
        if not self._is_market_hours():
            now_et = datetime.now(TZ_ET)
            print(f"  [X] 非交易时间 ({now_et.strftime('%H:%M')} ET)，跳过1DTE平仓: {reason}")
            return
        pos = self.one_dte_position
        if not pos:
            return

        opt_symbol = pos['opt_symbol']
        entry_opt = pos.get('entry_opt_price', 0)
        if entry_opt <= 0:
            entry_opt = opt_price

        try:
            exit_opt, order_id, close_filled = self._submit_close_order(
                opt_symbol, pos['contracts'], remark="v6_1dte_close"
            )

            if not close_filled:
                exit_opt = opt_price  # 兜底用传入的价格

            pnl_pct = (exit_opt - entry_opt) / entry_opt * 100 if entry_opt > 0 else 0
            pnl_usd = pos['contracts'] * self.cfg['contract_multiplier'] * (exit_opt - entry_opt)
            self.daily_pnl += pnl_usd
            win = exit_opt > entry_opt

            # 用实际成交价重建reason（替换超时检查时的过时盈亏）
            import re as _re
            reason_actual = _re.sub(r'盈利[\-\d.]+%', f'盈利{pnl_pct:+.1f}%', reason)
            reason_actual = _re.sub(r'盈利\$[\-\d,.]+', f'盈利${pnl_usd:+,.0f}', reason_actual)

            if pnl_pct < 0:
                self.consecutive_losses += 1
                self.last_loss_dir = pos['dir']
                if self.consecutive_losses >= 2:
                    cooldown = self.cfg.get('loss_cooldown_enhanced', self.cfg['loss_cooldown'])
                    self.cooldown_remaining = cooldown
                # [SYM-LOCK] 行权价连亏计数 (1DTE)
                _sym = pos.get('opt_symbol', '')
                if _sym:
                    self._symbol_loss_count[_sym] = self._symbol_loss_count.get(_sym, 0) + 1
                    if self._symbol_loss_count[_sym] >= 2:
                        _until = datetime.now() + timedelta(minutes=self._symbol_lock_duration)
                        self._symbol_lock_until[_sym] = _until
                        print(f"  [SYM-LOCK][!] {_sym} 连续 {self._symbol_loss_count[_sym]} 次亏损，"
                              f"锁定至 {_until.strftime('%H:%M')} ET")
            else:
                self.consecutive_losses = 0
                # [SYM-LOCK] 盈利则重置该行权价的亏损计数
                _sym = pos.get('opt_symbol', '')
                if _sym and _sym in self._symbol_loss_count:
                    self._symbol_loss_count[_sym] = 0
                    if _sym in self._symbol_lock_until:
                        del self._symbol_lock_until[_sym]
                        print(f"  [SYM-LOCK][OK] {_sym} 已盈利，解除锁定")

            emoji = "[GREEN]" if win else "[RED]"
            print(f"\n  {'='*50}")
            print(f"  {emoji} [1DTE] {'盈利' if win else '亏损'}平仓: {reason_actual}")
            print(f"  [UP] 期权: {opt_symbol}")
            print(f"  [PnL] 入场: ${entry_opt:.2f} → 平仓: ${exit_opt:.2f}")
            print(f"  [STAT] 盈亏: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})")
            print(f"  [LIST] 订单: {order_id}")
            print(f"  {'='*50}\n")

            self._add_event(
                f"{'[GREEN]' if win else '[RED]'} [1DTE] {reason_actual} | "
                f"${entry_opt:.2f}→${exit_opt:.2f} | "
                f"{pnl_pct:+.2f}%", "trade"
            )

            self._notify_feishu(
                f"{'[GREEN]' if win else '[RED]'} [1DTE] {'盈利' if win else '亏损'}平仓: {reason_actual}\n"
                f"期权: {opt_symbol}\n"
                f"入场: ${entry_opt:.2f} → 平仓: ${exit_opt:.2f}\n"
                f"盈亏: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})"
            )

        except Exception as e:
            print(f"  [FAIL] [1DTE] 平仓失败: {e}")
            self._add_event(f"[FAIL] [1DTE] 平仓失败: {e}", "error")
            # 平仓失败时重置止损标记，允许下次重试
            self._1dte_pnl_stop_loss_fired = False
            return  # 平仓失败，保留持仓状态等待重试

        self.one_dte_position = None
        self._1dte_pnl_stop_loss_fired = False
        # L1/L2/L3 记录1DTE交易结果
        if 'pos' in dir() and pos and 'dir' in pos and 'pnl_usd' in dir():
            self._record_trade_result(pos['dir'], pnl_usd)
        self._save_state()

    def _check_longbridge_position(self):
        """检查长桥实际期权持仓张数（仅统计今日0DTE合约）- 带30秒缓存防限频"""
        now = time.time()
        # 缓存60秒，避免API限频(429002) — 2026-07-20 因频繁429002从10s→60s
        if now - self._lb_pos_cache_time < 60:
            return self._lb_pos_cache
        try:
            stock_positions = _sdk_call_with_timeout(
                self.trade_ctx.stock_positions, timeout=10,
                call_name="check_longbridge_pos"
            )
            if not stock_positions or not hasattr(stock_positions, 'channels'):
                self._lb_pos_cache = 0
                self._lb_pos_cache_time = now
                return 0
            
            today_str = datetime.now(TZ_ET).strftime('%y%m%d')  # 今日到期日
            total_contracts = 0
            for channel in stock_positions.channels:
                if not hasattr(channel, 'positions'):
                    continue
                for pos in channel.positions:
                    symbol = str(getattr(pos, 'symbol', ''))
                    qty = int(getattr(pos, 'quantity', 0) or 0)
                    # 只统计今日到期的QQQ期权（精确匹配0DTE）
                    if qty > 0 and 'QQQ' in symbol and '.US' in symbol and today_str in symbol:
                        total_contracts += qty
                        print(f"  [STAT] 长桥持仓: {symbol} x {qty}张")
            self._lb_pos_cache = total_contracts
            self._lb_pos_cache_time = now
            return total_contracts
        except Exception as e:
            print(f"  [WARN][X] 检查长桥持仓异常: {e}")
            return self._lb_pos_cache  # 异常时返回缓存值

    # ===== [PATCH V10.4] Module 1: 合约价区刚性过滤（含早盘放宽） =====
    def _validate_strike_zone(self, opt_symbol, current_price, direction):
        """
        [V10.4] 强制只开仓OTM区间合约，早盘（09:30-10:00 ET）放宽PUT上限
        opt_symbol: 期权合约代码，如 'QQQ260422C656000.US'
        current_price: 正股当前价格
        direction: 'call' 或 'put'
        返回: True=允许开仓, False=价区拒绝
        """
        try:
            # 从期权代码中提取行权价
            # 格式: QQQ260422C656000.US → 数字部分从C或P之后到.US
            if direction == 'call':
                parts = opt_symbol.split('C')
            else:
                parts = opt_symbol.split('P')
            if len(parts) < 2:
                return True  # 解析失败，放行
            strike_str = parts[1].replace('.US', '')
            strike = float(strike_str) / 1000.0
        except Exception as e:
            print(f"  [WARN][X] 解析期权行权价失败: {e}")
            return True  # 解析失败，放行

        # [V10.4 PATCH D] 早盘（09:30-10:00 ET）大幅波动期放宽价区
        from zoneinfo import ZoneInfo
        _et_now = datetime.now(ZoneInfo("America/New_York"))
        _et_min = _et_now.hour * 60 + _et_now.minute
        _early_open = _et_min < 10 * 60 + 0  # 10:00 ET之前

        if direction == 'put':
            if strike > current_price:
                self._add_event('REJECTED_ITM_PUT strike=%.2f price=%.2f' % (strike, current_price), 'error')
                print(f"  [V10.4][X] 价区拒绝: PUT实值 strike=${strike:.2f} > price=${current_price:.2f}")
                return False
            otm_dist = current_price - strike
            # 早盘放宽PUT上限
            # [V10.6] tighten PUT OTM limit to 3.0 (was 4.5 early / 4.0 normal - too loose)
            max_otm = 3.5 if _early_open else 3.0
            if not (0.5 <= otm_dist <= max_otm):
                self._add_event('REJECTED_STRIKE_ZONE strike=%.2f diff=%.2f' % (strike, otm_dist), 'error')
                print(f"  [V10.6][X] Strike zone reject: PUT OTM {otm_dist:.2f} not in [0.5, {max_otm}], strike=${strike:.2f}")
                return False
        else:  # call
            if strike < current_price:
                self._add_event('REJECTED_ITM_CALL strike=%.2f price=%.2f' % (strike, current_price), 'error')
                print(f"  [V10.6][X] Strike zone reject: CALL ITM strike=${strike:.2f} < price=${current_price:.2f}")
                return False
            otm_dist = strike - current_price
            # [V10.6] tighten CALL OTM limit to 3.0 (was 4.5 early / 4.0 normal - too loose)
            max_otm = 3.5 if _early_open else 3.0
            if not (0.5 <= otm_dist <= max_otm):
                self._add_event('REJECTED_STRIKE_ZONE strike=%.2f diff=%.2f' % (strike, otm_dist), 'error')
                print(f"  [V10.6][X] Strike zone reject: CALL OTM {otm_dist:.2f} not in [0.5, {max_otm}], strike=${strike:.2f}")
                return False
        return True

    # ===== [V10.5 PATCH] 结构破坏检测 + 早盘判定 =====
    def _is_early_session(self):
        """开盘后45分钟内（09:30-10:15 ET），避免早盘剧烈波动误判结构"""
        from zoneinfo import ZoneInfo
        _et = datetime.now(ZoneInfo("America/New_York"))
        _et_min = _et.hour * 60 + _et.minute
        session_start = 9 * 60 + 30  # 09:30 ET
        return 0 <= (_et_min - session_start) < 45

    # ===== [V10.6 PATCH] overnight session detection =====
    def _is_overnight_session(self):
        """Check if currently outside US regular trading hours (09:30-16:00 ET).
        Returns True if overnight session (put trading banned).
        """
        from zoneinfo import ZoneInfo
        _et = datetime.now(ZoneInfo("America/New_York"))
        _et_min = _et.hour * 60 + _et.minute
        return _et_min < 9 * 60 + 30 or _et_min > 16 * 60

    def _check_structure_broken(self):
        """
        [V10.5] 检测下跌结构是否已被破坏
        条件：Higher Low + 站上VWAP + 震荡上行
        开盘前45分钟内（09:30-10:15 ET）不生效，避免误判
        返回: True=结构破坏(应冻结PUT/允许CALL), False=结构未破坏
        """
        # 缓存结果（每秒刷新）
        _now = time.time()
        if hasattr(self, '_sb_cache_time') and _now - self._sb_cache_time < 1.0:
            return self._sb_cache_result

        result = False
        try:
            # 早盘45分钟内不生效
            if self._is_early_session():
                result = False
                return result

            cs = self.one_min_candles
            if len(cs) < 20:
                result = False
                return result

            # 1. Higher Low：最近20根的最低点(A) vs 最近5根的最低点(B)
            recent_20_low = min(c['low'] for c in cs[-20:-5])
            recent_5_low = min(c['low'] for c in cs[-5:])
            has_hl = recent_5_low > recent_20_low * 1.001  # 至少高0.1%

            # 2. 站上VWAP
            vwap = self.vwap if hasattr(self, 'vwap') and self.vwap else 0
            has_vwap = vwap > 0 and self.current_price > vwap

            # 3. 震荡上行：最近10根中 >= 6根阳线
            if len(cs) >= 10:
                bullish_count = sum(1 for c in cs[-10:] if c['close'] > c['open'])
                is_grinding = bullish_count >= 6
            else:
                is_grinding = False

            result = has_hl and has_vwap and is_grinding

            if result:
                self._add_event('DOWNTREND_STRUCTURE_BROKEN', {
                    'hl': recent_5_low,
                    'vwap': round(vwap, 2),
                    'price': self.current_price,
                })
        except Exception as e:
            result = False

        self._sb_cache_time = _now
        self._sb_cache_result = result
        return result

    # ===== [PATCH V10.1] Module 2: 刚性合约张数上限 =====
    # ===== [v7.4] 重构：支持固定张数 / 资金比例 双模式 =====
    def _calculate_capped_quantity(self, option_price, capital_pct, direction, strike, current_price):
        """
        计算期权张数。双模式：
        1. 资金比例模式（旧）: capital × pct / (opt_price × 100)
        2. 固定张数模式（新）: base_contracts × 乘数链

        Args:
            option_price: 期权当前价
            capital_pct: 资金比例 (如 0.08 = 8%)
            direction: 'call' / 'put'
            strike: 行权价
            current_price: 正股当前价
        """
        _ps = self.cfg.get('alpha_v7', {}).get('position_sizing', {})
        _mode = _ps.get('mode', 'capital_pct')  # 'capital_pct' | 'fixed_contracts'

        # ================================================================ #
        #  模式1: 固定张数模式
        # ================================================================ #
        if _mode == 'fixed_contracts':
            return self._calc_fixed_contracts(option_price, direction, strike, current_price)

        # ================================================================ #
        #  模式2: 资金比例模式（旧逻辑）
        # ================================================================ #
        # 1. 基础计算
        raw = int((self.actual_capital * capital_pct) / (option_price * 100))

        # 2. 硬上限：单笔绝不允许超过 1000 张
        MAX_CONTRACTS = 1000
        if raw > MAX_CONTRACTS:
            self._add_event('QUANTITY_CAPPED raw=%d capped=%d' % (raw, MAX_CONTRACTS), 'error')
            print(f"  [PATCH V10.1][X] 张数上限: {raw}→{MAX_CONTRACTS}张 (硬上限)")
            raw = MAX_CONTRACTS

        # 3. 极度虚值（距离 > 2.5）仓位减半：gamma小，不值得重仓
        if direction == 'put':
            otm_dist = current_price - strike  # PUT OTM: price > strike, OTM dist = price - strike
        else:
            otm_dist = current_price - strike  # CALL OTM: strike < price, OTM dist = price - strike
        if otm_dist > 2.5:
            raw = int(raw * 0.5)
            self._add_event('DEEP_OTM_HALF dist=%.2f' % otm_dist, 'error')
            print(f"  [PATCH V10.1][X] 极度虚值减半: dist={otm_dist:.2f}, 张数→{raw}")

        # 4. 强制最少 10 张（保证流动性覆盖手续费）
        return max(10, min(raw, 1000))

    # ===== [v7.4] 固定张数模式计算 =====
    def _calc_fixed_contracts(self, opt_price, direction, strike, current_price):
        """
        固定张数 × 乘数链 计算仓位。
        复用 settings.json 的 alpha_v7.position_sizing 配置。
        """
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")

        _ps = self.cfg.get('alpha_v7', {}).get('position_sizing', {})
        base = int(_ps.get('base_contracts', 5))
        max_ct = int(_ps.get('max_contracts', 150))
        min_ct = int(_ps.get('min_contracts', 1))
        daily_limit = int(_ps.get('daily_open_contracts_limit', 800))
        multipliers = _ps.get('multipliers', {})

        # 乘数链累积
        chain = {}
        contracts = float(base)
        chain['base'] = base

        # -- [ATR-VOL] 1. 波幅自适应降级（含开盘09:30-10:00 ET 放宽期） --
        try:
            _atr_bars = self.one_min_candles[-10:] if len(self.one_min_candles) >= 10 else self.one_min_candles
            if len(_atr_bars) >= 5:
                _atr = sum(b['high'] - b['low'] for b in _atr_bars) / len(_atr_bars)
                _current = self.current_price or _atr_bars[-1].get('close', 1)
                _atr_pct = _atr / _current if _current > 0 else 0

                # 开盘放宽期 09:30-09:59 ET（覆盖开盘前30分钟）
                _now_dt = datetime.now(TZ_ET)
                _open_buffer = _now_dt.hour == 9 and _now_dt.minute >= 30

                if _open_buffer:
                    # 开盘放宽：极低波幅阈值从 0.2% → 0.1%，低波幅从 0.4% → 0.25%
                    _hard_block = 0.001
                    _low_vol = 0.0025
                    _vol_tag = "开盘放宽"
                else:
                    _hard_block = 0.002
                    _low_vol = 0.004
                    _vol_tag = ""

                if _atr_pct < _hard_block:
                    _pct_str = f"{_atr_pct*100:.3f}%"
                    _thresh_str = f"{_hard_block*100:.1f}%"
                    print(f"  [ATR-VOL][X] 极低波幅 ATR%={_pct_str} < {_thresh_str}{' ('+_vol_tag+')' if _vol_tag else ''}，拒绝开新仓")
                    return 0
                elif _atr_pct < _low_vol:
                    _vol_mult = 0.3
                    contracts *= _vol_mult
                    chain['vol'] = _vol_mult
                    _pct_str = f"{_atr_pct*100:.3f}%"
                    _thresh_str = f"{_low_vol*100:.1f}%"
                    print(f"  [ATR-VOL] 低波幅 ATR%={_pct_str} < {_thresh_str}{' ('+_vol_tag+')' if _vol_tag else ''}，仓位×{_vol_mult}")
                else:
                    print(f"  [ATR-VOL][OK] 正常波幅 ATR%={_atr_pct*100:.3f}%")
                    chain['vol'] = 1.0
            else:
                chain['vol'] = 1.0
        except Exception as e:
            print(f"  [ATR-VOL][WARN] ATR计算异常: {e}")
            chain['vol'] = 1.0

        # -- 2. 方向乘数 --
        dir_mult = multipliers.get('direction', {}).get(direction, 1.0)
        if direction == 'put':
            dir_mult = dir_mult if 'put' in multipliers.get('direction', {}) else 0.6
        contracts *= dir_mult
        chain['dir'] = dir_mult
        if contracts < 1:
            return 0

        # -- 3. 时间乘数 --
        now_et = datetime.now(TZ_ET).time()
        time_mult = 1.0
        for slot in multipliers.get('time', []):
            from datetime import time as _time
            s = _time.fromisoformat(slot['start'])
            e = _time.fromisoformat(slot['end'])
            if s <= now_et < e:
                time_mult = slot['multiplier']
                break
        contracts *= time_mult
        chain['time'] = time_mult
        if contracts < 1:
            return 0

        # -- 4. 位置惩罚乘数 --
        pos_penalty = self._calc_pos_penalty(direction)
        if pos_penalty == 0.0:
            print(f"  [v7.4][X] 位置极端拒绝开仓: {direction}")
            return 0
        contracts *= pos_penalty
        chain['pos'] = pos_penalty

        # -- 5. 信号质量乘数 (从sig['pos_mult']取，此函数无sig，兜底1.0) --
        # 实际执行时sig['pos_mult']已在调用前计算好，这里保持乘数链完整性
        chain['qual'] = 1.0

        # -- 6. 期权低价减半 --
        half_thr = _ps.get('half_position_price_threshold', 1.00)
        if 0 < opt_price < half_thr:
            contracts *= 0.5
            chain['low_opt'] = 0.5

        # -- 7. 连败手数缩减 --
        consecutive = getattr(self, 'consecutive_losses', 0)
        loss_reduce = max(0.1, 1.0 - consecutive * 0.2)
        contracts *= loss_reduce
        chain['loss'] = loss_reduce

        # -- 8. 保护模式 --
        protect_cfg = multipliers.get('profit_protection', {})
        if protect_cfg.get('enabled', True):
            daily_target = protect_cfg.get('daily_target', 15000)
            if self.daily_pnl >= daily_target:
                p_mult = protect_cfg.get('protect_multiplier', 0.3)
                contracts *= p_mult
                chain['protect'] = p_mult
            # 峰值回撤保护
            _peak = getattr(self, 'daily_peak_pnl', self.daily_pnl) if hasattr(self, 'daily_peak_pnl') else self.daily_pnl
            if _peak > 0:
                dd = (_peak - self.daily_pnl) / abs(_peak)
                if dd > protect_cfg.get('drawdown_stop_pct', 0.30):
                    print(f"  [v7.4][X] 峰值回撤{dd*100:.0f}% > 阈值，停止开仓")
                    return 0

        # -- 9. 亏损熔断 --
        breaker_cfg = multipliers.get('loss_breaker', {})
        if breaker_cfg.get('enabled', True):
            consec_threshold = breaker_cfg.get('consecutive_losses_threshold', 3)
            if consecutive >= consec_threshold:
                if self._breaker_active and self._breaker_until:
                    if datetime.now(TZ_ET) < self._breaker_until:
                        remaining = (self._breaker_until - datetime.now(TZ_ET)).total_seconds()
                        print(f"  [v7.4][X] 连亏{consecutive}次熔断中，剩余{int(remaining)}秒")
                        return 0
                    else:
                        self._breaker_active = False
                        self._breaker_until = None
                else:
                    cooldown = timedelta(seconds=breaker_cfg.get('cooldown_seconds', 900))
                    self._breaker_until = datetime.now(TZ_ET) + cooldown
                    self._breaker_active = True
                    print(f"  [v7.4][!] 连亏{consecutive}次，触发冷却{int(cooldown.total_seconds())}秒")
                    return 0
            else:
                self._breaker_active = False
                self._breaker_until = None
            daily_loss_limit = breaker_cfg.get('daily_loss_limit', 5000)
            if self.daily_pnl <= -abs(daily_loss_limit):
                print(f"  [v7.4][X] 日亏损${self.daily_pnl:.0f} > 限额${daily_loss_limit}，停止开仓")
                return 0

        # -- 10. 取整 + 边界 --
        final = int(round(contracts))
        final = max(min_ct, min(max_ct, final))
        chain['final'] = final

        # -- 11. 日总量检查 --
        if self._daily_open_contracts + final > daily_limit:
            print(f"  [v7.4][X] 日开仓张数超限: {self._daily_open_contracts}+{final} > {daily_limit}")
            return 0

        # 输出乘数链
        chain_str = " ".join(f"{k}={v}" for k, v in chain.items())
        print(f"  [v7.4][FIX] 固定张数: base={base} | {chain_str}")

        return final

    def _calc_pos_penalty(self, direction):
        """计算位置惩罚乘数"""
        cs = getattr(self, 'one_min_candles', [])
        if len(cs) < 5:
            return 1.0
        lookback = cs[-30:] if len(cs) >= 30 else cs
        high = max(c['high'] for c in lookback)
        low = min(c['low'] for c in lookback)
        current = self.current_price
        if high <= low:
            return 1.0
        percentile = (current - low) / (high - low)

        _ps = self.cfg.get('alpha_v7', {}).get('position_sizing', {})
        mults = _ps.get('multipliers', {})
        pp = mults.get('position_penalty', {})

        if direction == 'call':
            reject = pp.get('call_reject_percentile', 0.90)
            penalty = pp.get('call_max_percentile', 0.80)
            pen_mult = pp.get('call_penalty', 0.3)
            if percentile > reject:
                return 0.0
            elif percentile > penalty:
                return pen_mult
        else:
            reject = pp.get('put_reject_percentile', 0.10)
            penalty = pp.get('put_min_percentile', 0.20)
            pen_mult = pp.get('put_penalty', 0.3)
            if percentile < reject:
                return 0.0
            elif percentile < penalty:
                return pen_mult
        return 1.0

    # ===== [PATCH V10.1] Module 3: 动能衰竭检测 =====
    def _check_momentum_exhaustion(self):
        """
        检测下跌动能是否衰竭。返回 True 表示动能尚在（允许开PUT），False 表示衰竭（拒绝）。
        基于 2026-07-07 704.9 双十字星场景：双十字星+缩量 → 拒绝追空
        """
        cs = self.one_min_candles
        if len(cs) < 3:
            return True

        c1 = cs[-2]  # 倒数第二根
        c2 = cs[-1]  # 最新一根

        def is_doji(c):
            return abs(c['close'] - c['open']) < (c['high'] - c['low']) * 0.2

        def is_small_body(c):
            return abs(c['close'] - c['open']) < 0.02 * c['close']

        exhaustion_score = 0

        # 1. 连续两根十字星 -> 最强衰竭信号（+2分）
        if is_doji(c1) and is_doji(c2):
            exhaustion_score += 2
        elif is_small_body(c1) and is_small_body(c2):
            exhaustion_score += 1

        # 2. 长下影线（+1分）
        lower_shadow = min(c2['open'], c2['close']) - c2['low']
        if lower_shadow > abs(c2['close'] - c2['open']) * 2.5:
            exhaustion_score += 1

        # 3. 成交量萎缩至均量 50% 以下（+1分）
        avg_vol = self._calc_avg_volume(10)
        if avg_vol > 0 and c2['volume'] < avg_vol * 0.5:
            exhaustion_score += 1

        # 若总分 >= 2，拒绝开PUT（说明空头力竭）
        if exhaustion_score >= 2:
            self._add_event('REJECTED_MOMENTUM_EXHAUSTION score=%d' % exhaustion_score, 'signal')
            print(f"  [PATCH V10.1][X] 动能衰竭拒绝做空: score={exhaustion_score} (双十字星/缩量/长下影)")
            return False

        return True

    def _calc_avg_volume(self, n=10):
        """计算最近n根K线的平均成交量"""
        vh = self.volume_history
        if len(vh) >= n:
            import numpy as np
            return float(np.mean(vh[-n:]))
        return 0.0

    # ===== [PATCH V10.1] Module 5: 方向偏见自适应过滤器 =====
    def _apply_trend_bias_filter(self, direction, signal_score):
        """
        方向偏见自适应过滤器（V10.1 - 彻底废除硬配额）
        原则：趋势市用结构/衰竭做逆势，震荡市纯看评分，绝不强制配比

        参数:
            direction: 'call' 或 'put'
            signal_score: 当前信号的评分 (0-100)

        返回:
            int: 修改后的信号评分，0表示拒绝此信号
        """
        # ===== [V10.6 PATCH] overnight put ban =====
        if direction == 'put' and self._is_overnight_session():
            # Overnight: low liquidity, unreliable structure. Block puts unless price >> VWAP (>0.3%)
            try:
                vwap_val = float(self.engine.get_vwap() or 0)
                current_price = self.current_price or 0
                if current_price > 0 and vwap_val > 0 and (current_price - vwap_val) / vwap_val > 0.003:
                    pass  # price well above VWAP, allow put
                else:
                    print("  [V10.6][X] Overnight ban: reject PUT (overnight, price=${:.2f}, vwap=${:.2f})".format(current_price, vwap_val))
                    self._add_event('OVERNIGHT_PUT_BLOCK dir=put', 'signal')
                    return 0
            except:
                print("  [V10.6][X] Overnight ban: reject PUT (VWAP/Price unavailable)")
                return 0

        # 获取市场状态
        regime_params = self.engine.get_regime_params()
        regime = regime_params['regime']
        wss_val = self.wss if self.wss is not None else 0.0

        # ==========================================
        # 场景 1：强单边下跌趋势（如 2026-07-07）
        # ==========================================
        if wss_val < -0.3 and regime == 'trending_down':
            if direction == 'put':
                # 做空：必须通过动能衰竭检查（防止空在地板 704.9）
                # 注意：_check_momentum_exhaustion 已在 Module 3 前置调用过
                # 这里作为二次安全网（针对其他入口如reverse信号）
                if signal_score > 0:
                    # 已在 Module 3 中检查过，默认放行
                    pass
                return signal_score
            else:
                # 做多：传统 MACD/VWAP 金叉信号全部驳回
                # 做多完全交由 StructureEngine 处理（Module 4）
                print(f"  [PATCH V10.1][X] 方向过滤: 下跌趋势中拒绝CALL信号 (score={signal_score})")
                self._add_event('BIAS_FILTER_REJECT_CALL_IN_DOWNTREND score=%d wss=%.2f' % (signal_score, wss_val), 'signal')
                return 0

        # ==========================================
        # 场景 2：强单边上涨趋势（对称逻辑）
        # ==========================================
        if wss_val > 0.3 and regime == 'trending_up':
            if direction == 'call':
                # 做多：暂无条件，直接放行
                return signal_score
            else:
                # 做空：不在此处处理，由结构引擎处理
                print(f"  [PATCH V10.1][X] 方向过滤: 上涨趋势中拒绝PUT信号 (score={signal_score})")
                self._add_event('BIAS_FILTER_REJECT_PUT_IN_UPTREND score=%d wss=%.2f' % (signal_score, wss_val), 'signal')
                return 0

        # ==========================================
        # 场景 3：震荡市（Choppy）或 中性
        # ==========================================
        # 关键修正：此处不再有任何配额比例！
        # 完全依赖 Signal_Score 和 Lead_Score，谁高分谁赢
        return signal_score

    def _execute_trade(self, sig):
        """执行期权交易（L2交易锁保护）"""
        # V5.3 L2: 交易锁（与_close_position互斥）
        if not self._trade_lock.acquire(timeout=0.01):
            print(f"  [X] 交易锁获取失败，跳过")
            return
        try:
            if self._trading_lock:
                print(f"  [X] 开仓锁定中，跳过")
                return
            self._trading_lock = True
            try:
                self._execute_trade_inner(sig)
            finally:
                self._trading_lock = False
        finally:
            self._trade_lock.release()

    def _execute_trade_inner(self, sig):
        """执行期权交易（内部实现）"""
        # ===== [V10.6] death spiral fuse: block new same-direction entry when floating loss =====
        if self._check_death_spiral_lock(sig['dir']):
            return

        # ===== 开仓前检查：已有持仓禁止重复开仓 =====
        try:
            existing = self._check_longbridge_position()
            if existing > 0:
                print(f"  [X] 已有持仓 {existing}张，禁止重复开仓")
                return
        except Exception as e:
            print(f"  [WARN][X] 检查持仓失败: {e}，跳过本次开仓")
            return

        # ===== V5.3 L4: 全局仓位上限检查 =====
        max_exp_pct = self.cfg.get('global_max_exposure_pct', 0.18)
        if max_exp_pct > 0:
            try:
                # 计算当前总暴露 = 持仓市值
                current_exposure = 0
                if self.position:
                    opt_sym = self.position.get('opt_symbol', '')
                    try:
                        qt = self.quote_ctx.quote([opt_sym])
                        cur_price = float(qt[0].last_done) if qt and qt[0].last_done > 0 else 0
                        current_exposure = self.position['contracts'] * self.cfg['contract_multiplier'] * cur_price
                    except:
                        current_exposure = self.position['contracts'] * 500  # 保守估计
                # 本次订单估算金额
                sig_price = float(sig.get('price', 0))
                _max_ct_est = self.cfg.get('alpha_v7', {}).get('position_sizing', {}).get('max_contracts', 200)
                est_cost = int(_max_ct_est) * self.cfg['contract_multiplier'] * max(sig_price * 0.02, 1.0)
                # 获取账户净值
                try:
                    assets = self.trade_ctx.account_balance()
                    net_liquidation = sum(float(a.total_cash) for a in assets) if assets else 0
                except:
                    net_liquidation = 0
                if net_liquidation > 0:
                    total_exposure = current_exposure + est_cost
                    exposure_pct = total_exposure / net_liquidation
                    if exposure_pct > max_exp_pct:
                        print(f"  [X] 全局仓位上限: {exposure_pct:.1%} > {max_exp_pct:.0%}")
                        print(f"      持仓暴露: ${current_exposure:.0f}, 本次估算: ${est_cost:.0f}")
                        return
                    else:
                        print(f"  [OK] 全局暴露检查: {exposure_pct:.1%} < {max_exp_pct:.0%}")
            except Exception as e:
                print(f"  [WARN][X] 全局暴露检查失败: {e}，放行")

        price = Decimal(str(sig['price']))  # 正股入场价
        # ==================================================================== #
        #  [PA-V1] 入场位置百分位否决权 (指令#1 P0)
        # ==================================================================== #
        _entry_f = float(price)
        try:
            _pa_candles = self.one_min_candles[-30:] if len(self.one_min_candles) >= 30 else self.one_min_candles
            if len(_pa_candles) >= 5:
                _pa_h = max(c['high'] for c in _pa_candles)
                _pa_l = min(c['low'] for c in _pa_candles)
                _pa_range = _pa_h - _pa_l
                _pa_pct = (_entry_f - _pa_l) / _pa_range * 100.0 if _pa_range > 0 else 50.0
                _dir = sig.get('dir', '')
                if _dir == 'call':
                    if _pa_pct > 90.0:
                        print(f"  [PA-V1][X] 追高拒绝: 百分位 {_pa_pct:.0f}% > 90% (30根区间 ${_pa_l:.2f}-${_pa_h:.2f})")
                        return
                    elif _pa_pct > 80.0:
                        sig['pos_mult'] = sig.get('pos_mult', 1.0) * 0.3
                        print(f"  [PA-V1][W] 追高减仓: 百分位 {_pa_pct:.0f}% > 80%, pos_mult->{sig['pos_mult']:.2f}")
                elif _dir == 'put':
                    if _pa_pct < 10.0:
                        print(f"  [PA-V1][X] 追低拒绝: 百分位 {_pa_pct:.0f}% < 10% (30根区间 ${_pa_l:.2f}-${_pa_h:.2f})")
                        return
                    elif _pa_pct < 20.0:
                        sig['pos_mult'] = sig.get('pos_mult', 1.0) * 0.3
                        print(f"  [PA-V1][W] 追低减仓: 百分位 {_pa_pct:.0f}% < 20%, pos_mult->{sig['pos_mult']:.2f}")
                print(f"  [PA-V1][OK] 30根百分位 {_pa_pct:.0f}% (${_pa_l:.2f}-${_pa_h:.2f})")

            # ===== 全日位置百分位 (严格补充) =====
            if getattr(self, 'session_high', 0) > getattr(self, 'session_low', 0):
                _dly_range = self.session_high - self.session_low
                if _dly_range > 0.01:
                    _dly_pct = (_entry_f - self.session_low) / _dly_range * 100.0
                    if _dir == 'call':
                        if _dly_pct > 85.0:
                            print(f"  [PA-V1][X] 全日追高拒绝: 百分位 {_dly_pct:.0f}% > 85% (全日 ${self.session_low:.2f}-${self.session_high:.2f})")
                            return
                        elif _dly_pct > 70.0:
                            sig['pos_mult'] = sig.get('pos_mult', 1.0) * 0.3
                            print(f"  [PA-V1][W] 全日追高减仓: 百分位 {_dly_pct:.0f}% > 70%, pos_mult->{sig['pos_mult']:.2f}")
                    elif _dir == 'put':
                        if _dly_pct < 15.0:
                            print(f"  [PA-V1][X] 全日追低拒绝: 百分位 {_dly_pct:.0f}% < 15% (全日 ${self.session_low:.2f}-${self.session_high:.2f})")
                            return
                        elif _dly_pct < 30.0:
                            sig['pos_mult'] = sig.get('pos_mult', 1.0) * 0.3
                            print(f"  [PA-V1][W] 全日追低减仓: 百分位 {_dly_pct:.0f}% < 30%, pos_mult->{sig['pos_mult']:.2f}")
                    print(f"  [PA-V1][OK] 全日百分位 {_dly_pct:.0f}% (${self.session_low:.2f}-${self.session_high:.2f})")
        except Exception as e:
            print(f"  [PA-V1][WARN] 位置百分位计算失败: {e}, 放行")

        # ==================================================================== #
        #  [SWEEP-V1] 闪崩反弹过滤器 (指令#2 P0)
        # ==================================================================== #
        try:
            if len(self.one_min_candles) >= 2:
                _last = self.one_min_candles[-1]
                _prev = self.one_min_candles[-2]
                _dir = sig.get('dir', '')
                # 检查上一根或当前K线是否为极端K线 (实体>0.3%)
                def _extreme_body(bar, direction):
                    body = abs(bar['close'] - bar['open'])
                    body_pct = body / bar['open'] * 100.0 if bar['open'] > 0 else 0
                    if direction == 'put':
                        # 阴线下跌
                        return body_pct > 0.3 and bar['close'] < bar['open'], body_pct, bar
                    else:
                        # 阳线上涨
                        return body_pct > 0.3 and bar['close'] > bar['open'], body_pct, bar

                is_extreme, body_pct, extreme_bar = _extreme_body(_last, _dir)
                if not is_extreme and len(self.one_min_candles) >= 2:
                    is_extreme, body_pct, extreme_bar = _extreme_body(_prev, _dir)

                if is_extreme and extreme_bar is not None:
                    o, c = extreme_bar['open'], extreme_bar['close']
                    if _dir == 'put':
                        # 阴线: 必须收复50%实体才能做空
                        ref_close = min(o, c)
                        recovery_50 = o - (o - ref_close) * 0.5
                        if _entry_f < recovery_50:
                            print(f"  [SWEEP-V1][X] 闪崩做空拒绝: 上K线跌{body_pct:.1f}%, 价${_entry_f:.2f}<${recovery_50:.2f}(50%收复位)")
                            return
                        else:
                            print(f"  [SWEEP-V1][OK] 已收复50%: ${_entry_f:.2f}>${recovery_50:.2f}")
                    elif _dir == 'call':
                        # 阳线: 必须回踩50%实体才能做多
                        ref_close = max(o, c)
                        recovery_50 = o + (ref_close - o) * 0.5
                        if _entry_f > recovery_50:
                            print(f"  [SWEEP-V1][X] 脉冲做多拒绝: 上K线涨{body_pct:.1f}%, 价${_entry_f:.2f}>${recovery_50:.2f}(50%回踩位)")
                            return
                        else:
                            print(f"  [SWEEP-V1][OK] 已回踩50%: ${_entry_f:.2f}<${recovery_50:.2f}")
        except Exception as e:
            print(f"  [SWEEP-V1][WARN] 闪崩过滤器异常: {e}, 放行")


        # ===== 获取实际账户余额（自动识别货币，统一转USD）=====
        try:
            assets = self.trade_ctx.account_balance()
            total_cash = 0
            acct_currency = 'USD'  # 默认美元
            if assets:
                for asset in assets:
                    if hasattr(asset, 'total_cash') and asset.total_cash:
                        total_cash += float(asset.total_cash)
                    if hasattr(asset, 'currency') and asset.currency:
                        acct_currency = str(asset.currency)
            # 根据实际货币决定是否转换
            if acct_currency == 'HKD':
                capital = total_cash / 7.8
                print(f"  [PnL] 账户余额: HKD {total_cash:,.2f} → USD {capital:,.2f}")
            else:
                capital = total_cash
                print(f"  [PnL] 账户余额: USD {capital:,.2f}")
            self.actual_capital = capital if capital > 0 else self.cfg['capital']
        except Exception as e:
            print(f"  [WARN][X] 获取余额失败: {e}，使用默认资金: ${self.cfg['capital']:,}")
            capital = self.cfg['capital']

        # ===== 生成期权合约代码 =====
        # ===== [PA-V1] 动态行权价偏移: ATR替代固定偏移 (指令#3 P1) =====
        _cfg_offset = float(self.cfg.get('option_offset', 3.0))
        try:
            _atr_bars = self.one_min_candles[-10:] if len(self.one_min_candles) >= 10 else self.one_min_candles
            _atr = sum(b['high'] - b['low'] for b in _atr_bars) / len(_atr_bars)
            _offset_used = max(1.5, min(4.0, _atr * 0.6))
            print(f"  [PA-V1][OPT] ATR动态偏移: ATR=${_atr:.2f} *0.6 = ${_offset_used:.2f} (cfg默认={_cfg_offset})")
        except Exception as e:
            _offset_used = _cfg_offset
            print(f"  [PA-V1][WARN] ATR计算失败:{e}, 使用配置偏移 ${_offset_used:.0f}")

        # ===== 生成期权合约代码 =====
        # ===== [FIX] 14:00 ET 后自动切换至 1DTE 期权 =====
        _et_now = datetime.now(TZ_ET)
        _et_min = _et_now.hour * 60 + _et_now.minute
        if _et_min >= 14 * 60:  # 14:00 ET 之后
            opt_symbol = get_option_symbol_1dte(float(price), sig['dir'], _offset_used)
            print(f"  [STAT] 1DTE期权偏移: {_offset_used} (14:00 ET后自动切换)")
        else:
            opt_symbol = get_option_symbol(float(price), sig['dir'], _offset_used)
        print(f"  [STAT] 期权偏移: {_offset_used} (配置中option_offset={self.cfg.get('option_offset', 'MISSING')})")

        # ===== [SYM-LOCK] 行权价连续止损锁定检查 =====
        if self._check_symbol_loss_lock(opt_symbol, sig.get('dir', '')):
            return

        # ===== 获取期权当前价格 =====
        opt_price = None
        try:
            opt_quotes = self.quote_ctx.quote([opt_symbol])
            if opt_quotes and hasattr(opt_quotes[0], 'last_done') and opt_quotes[0].last_done > 0:
                opt_price = float(opt_quotes[0].last_done)
                print(f"  [STAT] 期权价格: ${opt_price:.2f}")
        except Exception as e:
            print(f"  [WARN][X] 获取期权价格失败: {e}")

        if opt_price is None or opt_price <= 0:
            print(f"  [X] 无法获取期权价格，放弃下单")
            return

        # ===== [PATCH V10.1] Module 1: 合约价区刚性过滤 =====
        if self._enable_strike_filter and not self._validate_strike_zone(opt_symbol, float(price), sig['dir']):
            print(f"  [PATCH V10.1][X] 价区过滤拒绝开仓: {sig['dir']} @ ${float(price):.2f} sym={opt_symbol}")
            return

        # ===== [PATCH V10.1] Module 2: 刚性合约张数上限（替换原张数计算）=====
        # ===== [PA-V1] 开盘时间衰减: 09:30-09:45 ET 仓位降至50% (指令#4 P1) =====
        try:
            _now_et = datetime.now(TZ_ET)
            _et_min = _now_et.hour * 60 + _now_et.minute
            _open_start = 9 * 60 + 30  # 09:30 ET
            _open_end = 9 * 60 + 45   # 09:45 ET
            if _open_start <= _et_min < _open_end:
                sig['pos_mult'] = sig.get('pos_mult', 1.0) * 0.5
                print(f"  [PA-V1] 开盘衰减: ET {_now_et.hour}:{_now_et.minute:02d}, pos_mult降至{sig['pos_mult']:.2f}")
        except Exception as e:
            print(f"  [PA-V1][WARN] 开盘衰减异常: {e}")

        # ===== [ALPHA-v7] 右侧确认加码 / 左侧试探减仓 =====
        # 从 alpha_v7.position_sizing 读取右侧/左侧乘数
        _ps_sizing = self.cfg.get('alpha_v7', {}).get('position_sizing', {})
        _rs_bonus = _ps_sizing.get('right_side_bonus', 1.2)
        _ls_penalty = _ps_sizing.get('left_side_penalty', 0.4)
        try:
            if len(self.one_min_candles) >= 5:
                _recent = self.one_min_candles[-5:]
                _dl = sig.get('dir', '')
                _entry_f2 = float(price)
                if _dl == 'call':
                    _bounce = (_entry_f2 - getattr(self, 'session_low', _entry_f2)) / max(getattr(self, 'session_low', _entry_f2), 1.0)
                    _three_bull = sum(1 for b in _recent[-3:] if b['close'] > b['open']) >= 3
                    if _bounce > 0.003 and _three_bull:
                        sig['pos_mult'] = sig.get('pos_mult', 1.0) * _rs_bonus
                        print(f"  [ALPHA-v7] ✅ 右侧确认做多: 反弹{_bounce*100:.2f}% + 3连阳, pos_mult→{sig['pos_mult']:.2f}")
                    elif _bounce < 0.002:
                        sig['pos_mult'] = sig.get('pos_mult', 1.0) * _ls_penalty
                        print(f"  [ALPHA-v7] ⚠️ 左侧试探做多: 反弹{_bounce*100:.2f}%, pos_mult→{sig['pos_mult']:.2f}")
                elif _dl == 'put':
                    _pullback = (getattr(self, 'session_high', _entry_f2) - _entry_f2) / max(getattr(self, 'session_high', _entry_f2), 1.0)
                    _three_bear = sum(1 for b in _recent[-3:] if b['close'] < b['open']) >= 3
                    if _pullback > 0.003 and _three_bear:
                        sig['pos_mult'] = sig.get('pos_mult', 1.0) * _rs_bonus
                        print(f"  [ALPHA-v7] ✅ 右侧确认做空: 回撤{_pullback*100:.2f}% + 3连阴, pos_mult→{sig['pos_mult']:.2f}")
                    elif _pullback < 0.002:
                        sig['pos_mult'] = sig.get('pos_mult', 1.0) * _ls_penalty
                        print(f"  [ALPHA-v7] ⚠️ 左侧试探做空: 回撤{_pullback*100:.2f}%, pos_mult→{sig['pos_mult']:.2f}")
        except Exception as e:
            print(f"  [ALPHA-v7][WARN] 右侧/左侧仓位调整异常: {e}")

        pos_mult = sig.get('pos_mult', 1.0)  # 震荡市0.5，趋势市1.0

        # v6.4 动态资金比例
        dynamic_pct = self._get_dynamic_order_pct()
        order_pct = dynamic_pct * pos_mult  # 综合资金比例
        # 从期权代码中提取行权价用于计算虚值距离
        try:
            if sig['dir'] == 'call':
                parts = opt_symbol.split('C')
            else:
                parts = opt_symbol.split('P')
            strike_price = float(parts[1].replace('.US', '')) / 1000.0
        except:
            strike_price = float(price) + _offset_used  # 兜底估算

        contracts = self._calculate_capped_quantity(opt_price, order_pct / 100, sig['dir'], strike_price, float(price))
        qty = contracts * self.cfg['contract_multiplier']
        _mode_label = self.cfg.get('alpha_v7', {}).get('position_sizing', {}).get('mode', 'capital_pct')
        if _mode_label == 'fixed_contracts':
            print(f"  [v7.4][STAT] 张数: {contracts}张 × ${opt_price:.2f} = ${opt_price * contracts * 100:,.0f} (固定张数模式)")
        else:
            print(f"  [PATCH V10.1][STAT] 张数: {contracts}张 × ${opt_price:.2f} = ${opt_price * contracts * 100:,.0f} ({order_pct:.1f}%资金)")

        # ===== 仓位为0时提前退出 =====
        if contracts <= 0:
            print(f"  [X] 仓位为0，跳过下单 (熔断/乘数链归零)")
            return

        # ===== [FEE-OPT] Fix#2: 最低期权价格过滤 =====
        _cl_cfg = self.cfg.get('contract_limits', {})
        if _cl_cfg.get('enabled', True):
            _min_price = _cl_cfg.get('min_option_price', 0.60)
            if opt_price < _min_price:
                print(f"  [FEE-OPT][X] 期权价格过低 ${opt_price:.2f} < ${_min_price:.2f}，拒绝开仓 (避免张数爆炸)")
                return
            _half_thr = _cl_cfg.get('half_position_price_threshold', 1.00)
            if opt_price < _half_thr:
                _orig_pct = order_pct
                order_pct *= 0.5
                print(f"  [FEE-OPT] 低价期权 (${opt_price:.2f} < ${_half_thr:.2f})，仓位减半 ({_orig_pct:.1f}% → {order_pct:.1f}%)")
                # 重新计算张数
                contracts = self._calculate_capped_quantity(opt_price, order_pct / 100, sig['dir'], strike_price, float(price))
                qty = contracts * self.cfg['contract_multiplier']

        # ===== [FEE-OPT] Fix#1: 单笔最大张数硬上限 =====
        _max_ct = _cl_cfg.get('max_contracts_per_trade', 200)
        if contracts > _max_ct:
            print(f"  [FEE-OPT][X] 张数 {contracts} > 上限 {_max_ct}，强制降至 {_max_ct} 张 (期权价 ${opt_price:.2f})")
            contracts = _max_ct
            qty = contracts * self.cfg['contract_multiplier']

        # ===== [FEE-OPT] Fix#3: 12:00后仓位衰减 =====
        _td_cfg = self.cfg.get('time_decay', {})
        if _td_cfg.get('enabled', True):
            try:
                _now_et2 = datetime.now(TZ_ET).time()
                for _slot in _td_cfg.get('slots', []):
                    _s = datetime.strptime(_slot['start'], '%H:%M').time()
                    _e = datetime.strptime(_slot['end'], '%H:%M').time()
                    if _s <= _now_et2 < _e:
                        _pm = _slot.get('position_multiplier', 1.0)
                        _sb = _slot.get('score_bonus', 0)
                        order_pct *= _pm
                        contracts = self._calculate_capped_quantity(opt_price, order_pct / 100, sig['dir'], strike_price, float(price))
                        qty = contracts * self.cfg['contract_multiplier']
                        print(f"  [FEE-OPT] 时段衰减: {_slot['start']}-{_slot['end']} ET, pos_mult={_pm}, 张数→{contracts}")
                        # 信号收紧：评分要求提升
                        if _sb > 0:
                            _sig_score = sig.get('score', 0)
                            if _sig_score < (60 + _sb):
                                print(f"  [FEE-OPT][X] 午后信号评分{_sig_score} < {(60 + _sb)}，跳过")
                                return
                        break
            except Exception as e:
                print(f"  [FEE-OPT][WARN] 时间衰减异常: {e}")

        # ===== [FEE-OPT] Fix#4: 手续费盈亏比保护 =====
        _fv_cfg = self.cfg.get('fee_viability', {})
        if _fv_cfg.get('enabled', True):
            _fee_per_ct = _cl_cfg.get('fee_per_contract', 1.0)
            _total_fee = contracts * _fee_per_ct * 2  # 开+平
            _fee_ratio = _total_fee / max(contracts * opt_price * 100, 0.01)
            _fee_warn = _fv_cfg.get('fee_ratio_warning_threshold', 0.10)
            if _fee_ratio > _fee_warn:
                print(f"  [FEE-OPT][X] 手续费占比过高: ${_total_fee:.0f}/{contracts * opt_price * 100:.0f} = {_fee_ratio*100:.1f}% > {_fee_warn*100:.0f}%，拒绝")
                return
            _exp_profit = contracts * opt_price * 100 * _fv_cfg.get('min_expected_roi_pct', 15) / 100
            _fee_mult = _fv_cfg.get('profit_fee_multiplier', 2.0)
            if _exp_profit < _total_fee * _fee_mult:
                print(f"  [FEE-OPT][X] 预期盈利 ${_exp_profit:.0f} < 手续费${_total_fee:.0f}×{_fee_mult:.0f}=${_total_fee * _fee_mult:.0f}，拒绝")
                return

        # ===== [FEE-OPT] Fix#5: 日手续费熔断 =====
        if _cl_cfg.get('enabled', True):
            _daily_limit = _cl_cfg.get('daily_fee_limit', 2000)
            _est_fee = contracts * _fee_per_ct * 2
            if getattr(self, 'daily_total_fee', 0) + _est_fee > _daily_limit:
                _df = getattr(self, 'daily_total_fee', 0)
                print(f"  [FEE-OPT][X] 日手续费${_df:.0f}+${_est_fee:.0f} > 上限${_daily_limit}，停止开仓")
                return

        # ===== [DIAG OPT] Modification 3: 单笔最大亏损硬上限预检 =====
        max_loss_pct = self.cfg.get('max_trade_loss_pct', 0.015)
        max_possible_loss = opt_price * contracts * self.cfg['contract_multiplier']
        max_allowed_loss = capital * max_loss_pct
        if max_possible_loss > max_allowed_loss:
            reduced_contracts = int(max_allowed_loss / (opt_price * self.cfg['contract_multiplier']))
            if reduced_contracts < 1:
                print(f"  [X] 单笔亏损超限: 最大可能亏损${max_possible_loss:,.2f} > 允许上限${max_allowed_loss:,.2f}({max_loss_pct:.1%}资金)，放弃开仓")
                return
            contracts = reduced_contracts
            qty = contracts * self.cfg['contract_multiplier']
            print(f"  [X] 单笔亏损超限: 合约数缩减至 {contracts}张 (最大亏损${max_possible_loss:,.2f}→${max_allowed_loss:,.2f})")

        side = OrderSide.Buy  # 买入期权（Call看多/ Put看空，都是Buy开仓）

        # Phase 2: 使用 executor 下单（保留现有重试逻辑）
        _use_executor = self._executor and self._lb_broker and self._lb_broker.connected
        try:
            if _use_executor:
                _order = Order(
                    symbol=opt_symbol, side='buy', quantity=contracts,
                    order_type='market', strategy_id=sig.get('signal_type', 'breakout'),
                    remark=f"v6_opt_{sig['dir']}",
                )
                broker_id = self._lb_broker.submit_order_sync(_order)
                resp_order_id = str(broker_id)
            else:
                resp = self.trade_ctx.submit_order(
                    symbol=opt_symbol,
                    order_type=OrderType.MO,
                    side=side,
                    submitted_quantity=Decimal(str(contracts)),  # 下单张数
                    time_in_force=TimeInForceType.Day,
                    outside_rth=OutsideRTH.AnyTime,
                    remark=f"v6_opt_{sig['dir']}",
                )
                resp_order_id = str(resp.order_id)

            order_id = resp_order_id
            print(f"  [LIST] 订单已提交: {order_id}")
            print(f"  [STAT] 期权: {opt_symbol} | 张数: {contracts} | 方向: {sig['dir']}")

            # ===== [BUGFIX] 飞书推送：每笔开仓通知 =====
            try:
                _sig_type = sig.get('signal_type', 'breakout')
                _sig_reason = sig.get('reason', '')
                _dir_text = 'CALL做多' if sig['dir'] == 'call' else 'PUT做空'
                _strategy_display = {
                    'breakout': '突破信号', 'pre_breakout': '前置预突破',
                    'realtime_breakout': '实时突破', 'slow_breakout': '慢速突破',
                    'reversal': '衰竭反转', 'exhaustion_reversal': '衰竭反转',
                    'structure_breakout': '结构突破', 'alpha_v2_breakout': '蓄力爆发',
                    'pa_breakout': 'PA回踩确认', 'iron_breakout': '趋势铁律',
                }.get(_sig_type, _sig_type)
                _score = f" 评分:{sig.get('score',0)}" if sig.get('score',0) > 0 else ''
                _entry_stock = float(price)
                _ts = datetime.now().strftime('%H:%M:%S')
                self._notify_feishu(
                    f"🟢 开仓 {_dir_text}\n"
                    f"策略: {_strategy_display}{_score}\n"
                    f"期权: {opt_symbol}\n"
                    f"正股: ${_entry_stock:.2f}\n"
                    f"期权价: ${opt_price:.2f}\n"
                    f"张数: {contracts}张\n"
                    f"原因: {_sig_reason}"
                )
            except Exception as _feishu_e:
                print(f"  [WARN][X] 开仓飞书推送失败: {_feishu_e}")

            # ===== 记录所有提交的订单（用于追踪）=====
            self._log_order(order_id, opt_symbol, sig['dir'], contracts, 'submitted')

            # v8.0: 异步等待成交 - 记录pending订单，状态确认移入 _process_pending_orders
            self._pending_orders[order_id] = {
                'order_id': order_id,
                'sig': sig,
                'opt_symbol': opt_symbol,
                'opt_price': opt_price,
                'contracts': contracts,
                'qty': qty,
                'entry_price': float(price),
                'submitted_at': time.time(),
                'retry_count': 0,
                'max_retries': self.cfg.get('alpha_v7', {}).get('order_timeout', {}).get('max_retries', 12),
                'retry_interval': self.cfg.get('alpha_v7', {}).get('order_timeout', {}).get('retry_interval_seconds', 3),
                'status': 'submitting',
            }
            self._add_event('ORDER_SUBMITTED', {'order_id': order_id, 'symbol': opt_symbol})
            self._update_heartbeat()
            # 立即返回，成交检测由 _process_pending_orders 轮询处理（非阻塞）
            return

        except Exception as e:
            print(f"  [FAIL] 下单失败: {e}")
            import traceback
            traceback.print_exc()

    # ========== v8.0 异步轮询方法 ==========

    def _process_pending_orders(self):
        """在每5秒主循环中调用，处理所有异步订单状态（非阻塞）"""
        if not self._pending_orders:
            return

        now = time.time()
        completed_ids = []

        for order_id, pending in list(self._pending_orders.items()):
            # [V10.6 Hotfix] update heartbeat per order to prevent watchdog false-kill
            self._update_heartbeat()
            status = pending.get('status', 'submitting')

            if status == 'submitting':
                # 首次等待：提交后等3秒再查状态
                if now - pending.get('submitted_at', 0) < 3:
                    continue

            # 检查重试次数
            retry_count = pending.get('retry_count', 0)
            max_retries = pending.get('max_retries', 8)
            last_check = pending.get('last_check', 0)
            retry_interval = pending.get('retry_interval', 3)

            # 控制检查频率
            if status != 'submitting' and now - last_check < retry_interval:
                continue

            if retry_count >= max_retries:
                # 超时，处理失败
                self._handle_order_timeout(order_id, pending)
                completed_ids.append(order_id)
                continue

            # 异步查询订单状态
            pending['retry_count'] = retry_count + 1
            pending['last_check'] = now
            pending['status'] = 'checking'

            task = self._sdk_worker.submit(
                self.trade_ctx.today_orders,
                timeout=8.0
            )
            pending['query_task'] = task
            pending['query_task_id'] = task.task_id

            # 异步处理结果
            def _on_query_done(tid, oid=order_id):
                self._check_pending_order_status(oid)

            task.callback = _on_query_done

        # 清理超时订单
        for oid in completed_ids:
            self._pending_orders.pop(oid, None)

    def _check_pending_order_status(self, order_id: str):
        """检查单个pending订单的查询结果"""
        pending = self._pending_orders.get(order_id)
        if not pending:
            return

        query_task = pending.get('query_task')
        if not query_task:
            return

        # 任务可能还在执行中
        if not query_task.is_done():
            pending['status'] = 'checking'
            return

        if not query_task.is_success():
            # SDK调用失败，记录错误但继续重试
            print(f"  [WARN][X] 查询订单状态失败: {query_task.error}")
            pending['status'] = 'submitting'
            pending.pop('query_task', None)
            pending.pop('query_task_id', None)
            return

        # 查询成功，遍历今日订单
        all_orders = query_task.result
        order_info = None
        try:
            for o in all_orders:
                o_id = getattr(o, 'order_id', None)
                if str(o_id) == str(order_id):
                    order_info = o
                    break
        except Exception as e:
            print(f"  [WARN][X] 遍历订单失败: {e}")
            pending['status'] = 'submitting'
            pending.pop('query_task', None)
            pending.pop('query_task_id', None)
            return

        if not order_info:
            # 订单未找到，可能还在处理中
            print(f"  [X] 未找到订单 {order_id} (重试{pending['retry_count']}/{pending['max_retries']})")
            pending['status'] = 'submitting'
            pending.pop('query_task', None)
            pending.pop('query_task_id', None)
            return

        # 获取订单状态
        order_status = getattr(order_info, 'status', None)
        executed_qty = float(getattr(order_info, 'executed_quantity', 0) or 0)
        executed_price = float(getattr(order_info, 'executed_price', 0) or 0)
        contracts = pending['contracts']

        print(f"  [STAT] 订单 {order_id}: {order_status} | 成交 {executed_qty}/{contracts}张 @ ${executed_price}")

        if executed_qty >= contracts:
            # 完全成交！
            self._handle_order_filled(order_id, pending, executed_qty, executed_price)
        elif executed_qty > 0:
            # 部分成交
            print(f"  [WARN][X] 部分成交: {executed_qty}/{contracts}张")
            if pending['retry_count'] >= pending['max_retries']:
                # 最后重试，部分成交也算成功
                self._handle_order_filled(order_id, pending, executed_qty, executed_price)
            else:
                pending['status'] = 'submitting'
                pending.pop('query_task', None)
                pending.pop('query_task_id', None)
        else:
            # 未成交，继续等待
            print(f"  [X] 等待成交... ({pending['retry_count']}/{pending['max_retries']})")
            pending['status'] = 'submitting'
            pending.pop('query_task', None)
            pending.pop('query_task_id', None)

    def _handle_order_filled(self, order_id: str, pending: dict, executed_qty: float, executed_price: float):
        """订单成交后的持仓建立（原 _execute_trade_inner 后半段）"""
        sig = pending['sig']
        opt_symbol = pending['opt_symbol']
        contracts = max(1, int(executed_qty))
        qty = contracts * self.cfg['contract_multiplier']
        opt_price = pending['opt_price']
        entry_price = pending['entry_price']

        self._log_order(order_id, opt_symbol, sig['dir'], contracts, 'filled', contracts, executed_price)
        print(f"  [OK] 订单完全成交! {contracts}张 @ ${executed_price:.2f}")

        # 建立持仓
        signal_type = sig.get('signal_type', 'breakout')
        self._pnl_stop_loss_fired = False

        # [T0a-ATTRIBUTION] 构建信号链与市场上下文（用于策略归因）
        try:
            _chain = [signal_type]
            if signal_type == 'alpha_v2_breakout':
                _chain = ['compression', 'alpha_v2_breakout']
                if getattr(self, '_lead_score', 0) > 0:
                    _chain.append(f'lead:{self._lead_score:.0f}')
            elif signal_type == 'pre_breakout':
                _chain = ['pre_breakout']
            elif sig.get('is_slow_trend'):
                _chain.append('slow_trend')
            # 市场上下文（仅取当前可用数据；SPY/VIX/Breadth 待 T8 接入）
            _vwap = getattr(self.engine, 'vwap', 0) or 0
            _vwap_dist = ((entry_price - _vwap) / _vwap * 100) if _vwap else 0.0
            _atr10 = 0.0
            if len(self.one_min_candles) >= 10:
                _atr10 = sum(b['high'] - b['low'] for b in self.one_min_candles[-10:]) / 10
            _atr_pct = (_atr10 / entry_price * 100) if entry_price else 0.0
            _market_ctx = {
                'qqq_change': None,
                'spy_change': None,
                'vix': None,
                'breadth': None,
                'vwap_distance_pct': round(_vwap_dist, 3),
                'atr_pct': round(_atr_pct, 4),
                'wss': round(self.wss, 3) if getattr(self, 'wss', None) is not None else None,
            }
        except Exception as _attr_err:
            _chain = [signal_type]
            _market_ctx = {}
            print(f"  [WARN][X] T0a归因字段构建失败: {_attr_err}")

        self.position = {
            'order_id': order_id,
            'dir': sig['dir'],
            'entry_price': entry_price,
            'opt_symbol': opt_symbol,
            'entry_opt_price': executed_price if executed_price > 0 else None,
            'sl_pct': sig.get('sl_pct', self.cfg['sl']),
            'tp_pct': self.cfg['tp'],
            'contracts': contracts,
            'quantity': qty,
            'entry_time': datetime.now(),
            'entry_bar': len(self.one_min_candles),
            'entry_bar_low': self.one_min_candles[-1]['low'] if self.one_min_candles else entry_price,
            'entry_bar_high': self.one_min_candles[-1]['high'] if self.one_min_candles else entry_price,
            'stop_status': 'active',
            'reason': sig['reason'],
            'max_pnl_pct': 0,
            'peak_tick_price': float(opt_price),
            'half_closed': False,
            'half_closed_max_pct': 0.0,
            'order_status': 'filled',
            'tp_partial_pct': sig.get('tp_partial_pct', 1.00),
            'timeout_bars': sig.get('timeout_bars', 10),
            'regime': sig.get('regime', 'neutral'),
            'stock_peak': entry_price,
            'peak_opt_pnl': 0,
            'peak_rapid_pnl': 0,
            'signal_type': signal_type,
            'signal_chain': _chain,
            'strategy_version': self.cfg.get('strategy_version', 'v7.0-T0a'),
            'market_context': _market_ctx,
            'score': sig.get('score', 0),
            'is_slow_trend': sig.get('is_slow_trend', False),
        }

        if signal_type == 'pre_breakout':
            self.pre_breakout_position = self.position
            self.scale_in_done = False

        self.trades_today.append(self.position.copy())
        if sig.get('is_slow_trend', False):
            self.slow_trend_trade_count += 1

        # v9.0: 重置动态利润保护状态
        self._entry_time = time.time()
        self._peak_pnl_pct = 0.0
        self._peak_pnl_timestamp = None
        self._profit_surge_armed = False
        self._early_stop_triggered = False
        self._consecutive_bad_ticks = 0

        self._add_event(f"[UP] 开仓: {opt_symbol} x{contracts}张 @${executed_price:.2f}", "trade")

        # Phase 1: LiveMonitor
        if self._live_monitor:
            try:
                self._live_monitor.on_trade(
                    symbol=opt_symbol, side='buy', quantity=contracts,
                    price=float(executed_price),
                    commission=0,
                    strategy_id=signal_type,
                    entry_price=float(executed_price),
                )
            except Exception as e:
                print(f"  [Phase1] Monitor on_trade 失败: {e}")

        # Phase 4: 审计日志
        self._phase4_audit('trade_open', f"{opt_symbol} x{contracts} @{executed_price} {sig['dir']}")

        # v6.4.2: 异步验证broker持仓（非阻塞）
        self._verify_position_async(opt_symbol, contracts, executed_price)

        # 订阅期权tick
        self._subscribe_option_ticks()

        # 飞书通知
        signal_tag = '[预信号] ' if signal_type == 'pre_breakout' else ''
        strategy_name = signal_type if signal_type else 'breakout'
        strategy_display = {
            'breakout': '突破', 'pre_breakout': '预突破',
            'realtime_breakout': '实时突破', 'slow_breakout': '慢速突破',
            'reversal': '反转', 'exhaustion_reversal': '衰竭反转'
        }.get(strategy_name, strategy_name)
        sig_score = sig.get('score', 0)
        min_score = sig.get('min_score', 0)
        score_breakdown = sig.get('score_breakdown', '')
        if isinstance(score_breakdown, dict):
            score_detail = ' '.join([f"{k}:{v}" for k, v in score_breakdown.items()])
        else:
            score_detail = str(score_breakdown)
        self._notify_feishu(
            f"[TARGET] {signal_tag}{'做多' if sig['dir']=='call' else '做空'} {opt_symbol}\n"
            f"正股入场: ${entry_price:.2f}\n"
            f"期权入场: ${executed_price:.2f}\n"
            f"张数: {contracts}张 ({qty}股)\n"
            f"策略: {strategy_display}\n"
            f"评分: {sig_score}/{min_score} ({score_detail})\n"
            f"原因: {sig['reason']}\n"
            f"状态: [OK]已成交"
        )

        # 清理pending记录
        self._pending_orders.pop(order_id, None)

    def _handle_order_timeout(self, order_id: str, pending: dict):
        """订单超时处理 [Fix#2: 增加broker最终状态确认]"""
        opt_symbol = pending.get('opt_symbol', '?')
        contracts = pending.get('contracts', 0)
        sig = pending.get('sig', {})

        # [Fix#2] 超时前先同步broker确认最终状态
        _post_sync_enabled = self.cfg.get('alpha_v7', {}).get('order_timeout', {}).get('post_timeout_sync_enabled', True)
        if _post_sync_enabled:
            print(f"  [X] 订单{order_id}等待超时，进行最终broker状态确认...")
            try:
                self._sync_longbridge_orders(force=True)
                # 从已同步订单中查找
                _lb_file = os.path.join(str(_app_dir()), 'longbridge_orders.json')
                if os.path.exists(_lb_file):
                    with open(_lb_file, encoding='utf-8') as f:
                        _lb_data = json.load(f)
                    for _o in _lb_data.get('orders', []):
                        if str(_o.get('order_id')) == str(order_id) and _o.get('status') == 'Filled':
                            _exec_qty = float(_o.get('executed_qty', 0) or _o.get('quantity', 0))
                            _exec_price = float(_o.get('executed_price', 0) or 0)
                            print(f"  ✅ 订单{order_id}在broker端已成交! qty={_exec_qty:.0f} price=${_exec_price:.2f}")
                            # 直接执行成交处理
                            self._handle_order_filled(order_id, pending, _exec_qty, _exec_price)
                            return
            except Exception as e:
                print(f"  [WARN][X] 超时后同步确认失败: {e}")

        print(f"  [FAIL] 订单超时未成交: {order_id}")
        self._log_order(order_id, opt_symbol, sig.get('dir', ''), contracts, 'cancelled_timeout')
        try:
            self.trade_ctx.cancel_order(order_id)
            print(f"  [X] 已取消超时订单")
        except Exception as e:
            print(f"  [WARN][X] 取消订单失败: {e}")
        self._pending_orders.pop(order_id, None)

    def _verify_position_async(self, opt_symbol: str, contracts: int, executed_price: float):
        """异步验证broker持仓（非阻塞版 _verify_position）"""
        def _do_verify():
            time.sleep(2)  # broker同步等待
            try:
                stock_positions = self.trade_ctx.stock_positions()
                if stock_positions and hasattr(stock_positions, 'channels'):
                    for channel in stock_positions.channels:
                        if hasattr(channel, 'positions'):
                            for p in channel.positions:
                                if hasattr(p, 'symbol') and str(p.symbol) == opt_symbol:
                                    cost_price = float(getattr(p, 'cost_price', 0) or 0)
                                    actual_qty = int(getattr(p, 'quantity', 0) or 0)
                                    if cost_price > 0 and abs(cost_price - executed_price) <= 0.50:
                                        if self.position:
                                            self.position['entry_opt_price'] = cost_price
                                            self.position['broker_cost_price'] = cost_price
                                        print(f"  [OK] broker确认入场价: ${cost_price:.2f}")
                                    if actual_qty != contracts and actual_qty > 0:
                                        print(f"  [WARN][X] broker持仓张数不一致: broker={actual_qty}, 内部={contracts}")
                                    return
            except Exception as e:
                print(f"  [WARN][X] 异步验证broker持仓失败: {e}")

        self._sdk_worker.submit(_do_verify, timeout=10.0)

    def _async_get_quote(self, symbol: str):
        """异步获取报价，使用缓存防重复"""
        # 检查缓存
        cached = self._quote_cache.get(symbol)
        if cached is not None:
            fake = TaskFuture(
                task_id='cached_' + symbol,
                func_name='get_quote',
                args=(), kwargs={},
                status=TaskStatus.SUCCESS,
                result=cached
            )
            return fake

        # 检查是否已有进行中的请求
        if symbol in self._quote_tasks:
            task = self._sdk_worker.get_task(self._quote_tasks[symbol])
            if task and not task.is_done():
                return task

        # 提交新的异步报价请求
        task = self._sdk_worker.submit(
            self.quote_ctx.quote, [symbol],
            timeout=8.0
        )
        self._quote_tasks[symbol] = task.task_id
        return task

    def _process_quote_results(self):
        """处理已完成的异步报价任务"""
        completed = []
        for symbol, task_id in list(self._quote_tasks.items()):
            task = self._sdk_worker.get_task(task_id)
            if not task:
                completed.append(symbol)
                continue
            if not task.is_done():
                continue
            completed.append(symbol)
            if task.is_success() and task.result:
                try:
                    price = float(task.result[0].last_done)
                    # v10.8: 写入quote cache前sanity check，防止正股价(>50)混入期权报价
                    if price <= 0 or price > 50:
                        print(f"  [WARN][X] 期权报价异常丢弃: {symbol}=${price:.2f} (疑似正股价混入)")
                        self._quote_tasks.pop(symbol, None)
                        continue
                    self._quote_cache.set(symbol, price, ttl=2.0)
                    # 如果有等待报价的信号，现在处理
                    if symbol in self._pending_quote_signals:
                        sig_data = self._pending_quote_signals.pop(symbol)
                        print(f"  [ASYNC] 报价就绪 {symbol}=${price:.2f}，处理待处理信号")
                        self._execute_trade_inner(sig_data)
                except Exception as e:
                    print(f"  [WARN][X] 解析报价失败 {symbol}: {e}")

        for symbol in completed:
            self._quote_tasks.pop(symbol, None)
            self._sdk_worker.pop_task(task_id)

    def _log_order(self, order_id, opt_symbol, direction, contracts, status, executed_qty=0, executed_price=0):
        """记录订单日志（用于追踪所有提交的订单）"""
        try:
            log_dir = os.path.join(_app_dir(), 'logs')
            os.makedirs(log_dir, exist_ok=True)
            today = datetime.now().strftime('%Y-%m-%d')
            log_file = os.path.join(log_dir, f'orders_{today}.log')
            
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            log_entry = f"{timestamp} | {order_id} | {opt_symbol} | {direction} | {contracts}张 | {status}"
            if executed_qty > 0:
                log_entry += f" | 成交:{executed_qty}张 @{executed_price}"
            
            with open(log_file, 'a', encoding='utf-8') as f:
                f.write(log_entry + '\n')
        except Exception as e:
            print(f"  [WARN][X] 订单日志写入失败: {e}")

    def _verify_position(self, opt_symbol, expected_qty):
        """同步验证长桥账户实际持仓"""
        print(f"\n  [X] 验证长桥持仓...")
        try:
            time.sleep(2)  # 等待持仓更新
            
            # 查询股票持仓
            stock_positions = self.trade_ctx.stock_positions()
            if stock_positions and hasattr(stock_positions, 'channels'):
                for channel in stock_positions.channels:
                    if hasattr(channel, 'positions'):
                        for pos in channel.positions:
                            if hasattr(pos, 'symbol') and pos.symbol == opt_symbol:
                                actual_qty = int(getattr(pos, 'quantity', 0) or 0)
                                done_qty = actual_qty
                                print(f"  [STAT] 找到期权持仓: {pos.symbol}")
                                print(f"  [STAT] 持仓数量: {actual_qty} | 已成交: {done_qty}")
                                
                                if done_qty >= expected_qty:
                                    print(f"  [OK] 持仓验证通过!")
                                    return True
                                else:
                                    print(f"  [WARN][X] 持仓不足: 期望{expected_qty}, 实际{done_qty}")
                                    # 更新实际持仓数量
                                    if self.position:
                                        self.position['contracts'] = done_qty
                                        self.position['quantity'] = done_qty * self.cfg['contract_multiplier']
                                        print(f"  [X] 已更新持仓数量为: {done_qty}张")
                                    return True
            
            # 如果没找到，尝试查询所有持仓
            print(f"  [WARN][X] 未在持仓中找到 {opt_symbol}，查询所有持仓...")
            if stock_positions and hasattr(stock_positions, 'channels'):
                for channel in stock_positions.channels:
                    if hasattr(channel, 'positions'):
                        for pos in channel.positions:
                            if hasattr(pos, 'symbol'):
                                print(f"  [STAT] 持仓: {pos.symbol} x {getattr(pos, 'quantity', 0)}")
            
            print(f"  [WARN][X] 持仓验证未找到匹配项，但订单已确认成交")
            return False
            
        except Exception as e:
            print(f"  [WARN][X] 持仓验证失败: {e}")
            print(f"  [X] 继续执行（订单已确认成交）")
            return False

    def _sync_position_from_longbridge(self):
        """从长桥同步持仓到内部状态 — 带30秒冷却防429002"""
        now = time.time()
        if now - getattr(self, '_last_pos_sync_time', 0) < 30:
            return
        self._last_pos_sync_time = now
        try:
            stock_positions = _sdk_call_with_timeout(
                self.trade_ctx.stock_positions, timeout=10,
                call_name="sync_position_from_lb"
            )
            if not stock_positions or not hasattr(stock_positions, 'channels'):
                return
            
            for channel in stock_positions.channels:
                if not hasattr(channel, 'positions'):
                    continue
                for pos in channel.positions:
                    symbol = getattr(pos, 'symbol', '')
                    qty = int(getattr(pos, 'quantity', 0) or 0)
                    cost = float(getattr(pos, 'cost_price', 0) or 0)
                    
                    # 只处理QQQ期权持仓（0DTE + 1DTE）
                    if qty > 0 and 'QQQ' in str(symbol) and '.US' in str(symbol) and ('C' in str(symbol) or 'P' in str(symbol)):
                        # 检查DTE：同步0DTE和1DTE，跳过已过期
                        dte, exp_date = get_option_dte(str(symbol))
                        if dte < 0:
                            continue  # 跳过已过期期权
                        # 获取当前价格
                        try:
                            opt_quotes = self.quote_ctx.quote([symbol])
                            if opt_quotes and opt_quotes[0].last_done > 0:
                                current_price = float(opt_quotes[0].last_done)
                            else:
                                current_price = cost if cost > 0 else 1.0
                        except:
                            current_price = cost if cost > 0 else 1.0
                        # 修复：cost_price可能为0或异常，用当前价修正
                        # 上限：超过当前价3倍（旧逻辑）
                        # 下限：低于当前价5%（cost_price可能返回per-share/100等异常小值）
                        if cost <= 0 or cost > current_price * 3:
                            cost = current_price
                            print(f"  [STAT] 同步入场价修正(上限): 用当前价${current_price:.2f}")
                        elif cost < current_price * 0.05:
                            print(f"  [WARN][X] cost_price异常小: ${cost:.4f} << 当前价${current_price:.2f}, 用当前价修正")
                            cost = current_price
                        # 计算盈亏
                        pnl_pct = (current_price - cost) / cost * 100 if cost > 0 else 0
                        
                        # 尝试从长桥订单获取真实入场时间
                        real_entry_time = datetime.now()
                        try:
                            all_orders = self.trade_ctx.today_orders()
                            if all_orders:
                                buy_orders = [
                                    o for o in all_orders
                                    if hasattr(o, 'symbol') and str(o.symbol) == str(symbol)
                                    and hasattr(o, 'side') and str(o.side) == 'OrderSide.Buy'
                                    and hasattr(o, 'status') and 'Filled' in str(o.status)
                                    and hasattr(o, 'submitted_at') and o.submitted_at
                                ]
                                if buy_orders:
                                    # v6.4.2: 取最近一次买入（而非最早），防止买入→卖出→再买入时时间虚高
                                    latest = max(buy_orders, key=lambda o: o.submitted_at)
                                    real_entry_time = latest.submitted_at
                                    if isinstance(real_entry_time, str):
                                        real_entry_time = datetime.fromisoformat(real_entry_time)
                                    elapsed_since_entry = (datetime.now() - real_entry_time).total_seconds() / 60
                                    print(f"  [STAT] 从订单获取入场时间: {real_entry_time.strftime('%H:%M:%S')} (已持仓{elapsed_since_entry:.1f}min)")
                        except Exception as e:
                            print(f"  [WARN] 获取入场时间失败: {e}, 使用当前时间")
                        
                        # v6.4.2: 使用 broker cost_price 作为入场价，但需验证
                        raw_cost = float(getattr(pos, 'cost_price', 0) or 0)
                        # 尝试从今日订单获取实际成交价作为交叉验证
                        fill_price_from_order = None
                        try:
                            all_orders = self.trade_ctx.today_orders()
                            if all_orders:
                                buy_orders = [
                                    o for o in all_orders
                                    if hasattr(o, 'symbol') and str(o.symbol) == str(symbol)
                                    and hasattr(o, 'side') and 'Buy' in str(o.side)
                                    and hasattr(o, 'status') and 'Filled' in str(o.status)
                                ]
                                if buy_orders:
                                    latest = max(buy_orders, key=lambda o: getattr(o, 'submitted_at', datetime.min))
                                    fill_price_from_order = float(getattr(latest, 'price', 0) or getattr(latest, 'executed_price', 0) or 0)
                        except Exception:
                            pass
                        # 验证 broker cost 与 fill price 偏差不超过30%
                        if fill_price_from_order and fill_price_from_order > 0 and raw_cost > 0:
                            deviation = abs(raw_cost - fill_price_from_order) / fill_price_from_order
                            if deviation > 0.30:
                                print(f"  [WARN][X] 同步: broker成本 ${raw_cost:.2f} 与成交价 ${fill_price_from_order:.2f} 偏差{deviation*100:.0f}%>30%，使用成交价")
                                final_entry = fill_price_from_order
                            else:
                                final_entry = raw_cost
                        else:
                            final_entry = raw_cost if raw_cost > 0 else cost
                        print(f"  [STAT] 同步入场价: broker_cost=${raw_cost:.2f} final=${final_entry:.2f}")
                        # 恢复内部持仓状态
                        self.position = {
                            'order_id': 'synced',
                            'dir': 'call' if 'C' in str(symbol) else 'put',
                            'entry_price': final_entry,
                            'opt_symbol': symbol,
                            'entry_opt_price': final_entry,
                            'sl_pct': self.cfg['sl'],
                            'tp_pct': self.cfg['tp'],
                            'contracts': qty,
                            'quantity': qty * self.cfg['contract_multiplier'],
                            'entry_time': real_entry_time,
                            'entry_bar': len(self.one_min_candles),
                            'reason': '长桥持仓同步',
                            'max_pnl_pct': pnl_pct,
                            'half_closed': False,
                            'half_closed_max_pct': 0.0,
                            'order_status': 'synced',
                        }
                        print(f"  [LOOP] 从长桥同步持仓: {symbol} x {qty}张, 成本${cost:.2f}, 盈亏{pnl_pct:+.1f}%")
                        # v9.0.1: 同步持仓时重置v9.0动态利润保护状态
                        if real_entry_time:
                            # 将real_entry_time (datetime) 转为timestamp
                            try:
                                self._entry_time = real_entry_time.timestamp()
                            except:
                                self._entry_time = time.time()
                        else:
                            self._entry_time = time.time()  # 保守估计
                        self._peak_pnl_pct = max(0, pnl_pct / 100)  # pnl_pct是百分比，转小数
                        self._peak_pnl_timestamp = time.time()
                        self._profit_surge_armed = False
                        self._early_stop_triggered = False
                        # v6.4.2: 同步持仓时重置止损标志，防止旧标志阻止新持仓的止损
                        self._pnl_stop_loss_fired = False
                        if hasattr(self, '_1dte_pnl_stop_loss_fired'):
                            self._1dte_pnl_stop_loss_fired = False
                        # v6.4.2: 清除旧的tick缓存，防止过时价格影响新持仓的P&L计算
                        self._tick_price_cache.pop(symbol, None)
                        # 同步后订阅该期权tick
                        self._subscribe_option_ticks()
                        self._save_state()
                        return

        except Exception as e:
            print(f"  [WARN][X] 长桥持仓同步失败: {e}")

        # V5.3 Bug Fix: 遍历完没找到持仓时，递增计数
        if self.position:
            if not hasattr(self, '_missing_position_count'):
                self._missing_position_count = 0
            self._missing_position_count += 1
            if self._missing_position_count >= 2:
                print(f"  [FAIL] 长桥连续{self._missing_position_count}次未找到持仓，清除内部持仓")
                self.position = None
                self._missing_position_count = 0
                self._save_state()
            else:
                print(f"  [X] 长桥未找到持仓 (第{self._missing_position_count}/2次)，保留等待")

    # ========== v9.0 动态利润保护 + 超紧初始止损 ==========

    def _get_current_pnl_pct(self):
        """基于当前tick报价计算期权浮动盈亏（小数形式，如0.30=30%盈利）"""
        if not self.position:
            return None
        entry_opt = self.position.get('entry_opt_price', 0)
        if not entry_opt or entry_opt <= 0:
            return None
        current_opt = self._get_tick_price(self.position.get('opt_symbol'))
        if current_opt is None or current_opt <= 0:
            return None
        return (current_opt - entry_opt) / entry_opt  # 小数：=0.30 即30%盈利

    def _check_early_hard_stop(self):
        """
        情况2：开仓后N秒内亏损达到阈值，立即平仓。
        优先级最高，比任何其他退出逻辑都先执行。
        """
        if not self.position:
            return False
        if self._early_stop_triggered:
            return False
        if self._entry_time is None:
            return False

        hold_seconds = time.time() - self._entry_time
        early_window = self.cfg.get('early_stop_loss_time_seconds', 120)
        if hold_seconds > early_window:
            return False

        current_pnl = self._get_current_pnl_pct()
        if current_pnl is None:
            return False

        early_threshold = self.cfg.get('early_hard_stop_loss_pct', -0.10)
        if current_pnl <= early_threshold:
            self._early_stop_triggered = True
            self._add_event('EARLY_HARD_STOP', {
                'hold_seconds': hold_seconds,
                'pnl': f'{current_pnl*100:.1f}%',
                'threshold': f'{early_threshold*100:.0f}%',
                'reason': f'Early loss {current_pnl*100:.1f}% <= {early_threshold*100:.0f}% within {hold_seconds:.0f}s'
            })
            self._close_position(
                f'early_hard_stop({current_pnl*100:.1f}%<=-{abs(early_threshold)*100:.0f}%,{hold_seconds:.0f}s)'
            )
            return True
        return False

    def _check_profit_surge_trail(self):
        """
        情况1：若持仓盈利曾达到阈值，启用峰值回撤保护。
        当盈利从峰值回撤超过设定比例时平仓，锁住利润。
        """
        if not self.position:
            return False
        if self._entry_time is None:
            return False

        cfg_enabled = self.cfg.get('profit_surge_tracking_enabled', True)
        if not cfg_enabled:
            return False

        hold_seconds = time.time() - self._entry_time
        min_time = self.cfg.get('profit_surge_min_time_seconds', 180)

        # 超时退出：开仓超过10分钟，退出此模式交给常规跟踪止损
        if hold_seconds > 600:
            self._profit_surge_armed = False
            return False

        # 峰值过期检测：超过N秒未创新高，动能消失
        if self._peak_pnl_timestamp is not None:
            peak_decay = self.cfg.get('profit_surge_peak_decay_seconds', 60)
            if time.time() - self._peak_pnl_timestamp > peak_decay:
                self._profit_surge_armed = False
                return False

        current_pnl = self._get_current_pnl_pct()
        if current_pnl is None:
            return False

        # 更新峰值
        if current_pnl > self._peak_pnl_pct:
            self._peak_pnl_pct = current_pnl
            self._peak_pnl_timestamp = time.time()

        # 激活条件：持有时间达标 + 峰值达到阈值
        surge_min = self.cfg.get('profit_surge_min_pct', 0.20)
        if hold_seconds >= min_time and self._peak_pnl_pct >= surge_min:
            self._profit_surge_armed = True

        if not self._profit_surge_armed:
            return False

        # 核心判断：从峰值回撤是否超过阈值
        if self._peak_pnl_pct >= surge_min:
            drawdown = self._peak_pnl_pct - current_pnl
            drawdown_ratio = drawdown / self._peak_pnl_pct
            trail_threshold = self.cfg.get('profit_surge_trail_drawdown_pct', 0.40)
            if drawdown_ratio >= trail_threshold:
                self._profit_surge_armed = False
                self._peak_pnl_pct = 0.0
                self._add_event('PROFIT_SURGE_TRAIL', {
                    'peak_pnl': f'{self._peak_pnl_pct*100:.1f}%',
                    'current_pnl': f'{current_pnl*100:.1f}%',
                    'drawdown_ratio': f'{drawdown_ratio*100:.0f}%',
                    'hold_seconds': f'{hold_seconds:.0f}s'
                })
                self._close_position(
                    f'profit_surge_trail(peak{self._peak_pnl_pct*100:.0f}%->{current_pnl*100:.0f}%,drawdown{drawdown_ratio*100:.0f}%)'
                )
                return True
        return False

    def _check_position(self):
        """检查持仓状态（每5秒调用）"""
        # 更新心跳，防止看门狗因SDK调用卡死而误判主线程卡死
        self._last_main_loop_heartbeat = time.time()

        # ===== 0DTE 强制收盘平仓（16:00 ET）=====
        now_et = datetime.now(TZ_ET)
        if now_et.hour >= 16 and now_et.minute >= 0:
            if self.position:
                self._close_position("[TIME] 16:00 ET 强制收盘平仓")
            return

        # 如果没有内部持仓，尝试从长桥同步
        if not self.position:
            self._sync_position_from_longbridge()
            if not self.position:
                lb_count = self._check_longbridge_position()
                if lb_count == 0:
                    self.position = None
                return

        # ===== v9.0: 动态利润保护 + 超紧初始止损（最高优先级）=====
        if self._check_early_hard_stop():
            return  # 早期硬止损已平仓
        if self._check_profit_surge_trail():
            return  # 利润激增保护已平仓

        pos = self.position

        # ===== 安全检查：确保是0DTE或1DTE期权 =====
        dte, _ = get_option_dte(pos['opt_symbol'])
        if dte < 0:
            print(f"  [WARN][X] 持仓已过期 (DTE={dte})，清除内部持仓")
            self.position = None
            self._save_state()
            return
        entry_stock = pos['entry_price']  # 正股入场价

        # ===== 检查条件单是否已触发 =====
        cond_reason = self._check_condition_orders_filled()
        if cond_reason:
            pos['stop_status'] = 'closed_by_condition'  # V5.3 状态机
            self._record_condition_close(cond_reason)
            return

        # ===== 定期验证长桥实际持仓（每60秒一次，异步）=====
        current_time = time.time()
        if current_time - self._last_position_verify >= 60:
            self._last_position_verify = current_time
            # v8.0: 异步验证，不阻塞主循环
            self._sdk_worker.submit(
                self._sync_verify_position,
                timeout=10.0
            )

        # v8.0: 获取正股当前价格（优先缓存，避免阻塞SDK调用）
        current_stock = 0
        # 兜底1: 优先使用tick缓存的正股价格（实时，零延迟）
        stock_tick = self._tick_price_cache.get(self.cfg.get('symbol', 'QQQ.US'), {})
        current_stock = stock_tick.get('price', 0)
        # 兜底2: 使用最近已知的正股价格
        if current_stock <= 0:
            current_stock = self.current_price
        # 兜底3: 使用入场价（保守估计，确保止损能触发）
        if current_stock <= 0:
            current_stock = entry_stock

        # ===== 优先使用tick实时价格（PnL监控核心改造）=====
        # 1. 先查tick缓存（最实时）
        opt_price = self._get_tick_price(pos['opt_symbol'])

        # V6.7 FIX: tick cache sanity check
        if opt_price is not None and opt_price > 50:
            print(f"  [WARN][X] tick cache returned suspicious price ${opt_price:.2f} for {pos['opt_symbol']}, invalidating")
            self._tick_price_cache.pop(pos['opt_symbol'], None)
            opt_price = None

        # v8.0: 如果没有tick数据，使用异步quote（不阻塞，用缓存兜底）
        if opt_price is None:
            cached_quote = self._quote_cache.get(pos['opt_symbol'])
            if cached_quote is not None:
                # v10.8: quote cache读取同样要sanity check（tick cache有>50检查，这里之前漏了）
                if cached_quote > 50 or cached_quote <= 0:
                    print(f"  [WARN][X] quote cache异常价 ${cached_quote:.2f}，忽略并清除")
                    self._quote_cache.delete(pos['opt_symbol'])
                else:
                    opt_price = cached_quote
            else:
                self._async_get_quote(pos['opt_symbol'])

        # 标记是否拿到真实期权报价（tick缓存或quote API）
        has_real_opt_quote = opt_price is not None

        # 3. 如果仍无价格，用BS估算（备用方案）
        if opt_price is None:
            try:
                from scipy.stats import norm
                import numpy as np
                # 用实际剩余交易时间（美东9:30-16:00 = 6.5小时）
                now_et = datetime.now(TZ_ET)
                close_et = now_et.replace(hour=16, minute=0, second=0, microsecond=0)
                remaining_seconds = max((close_et - now_et).total_seconds(), 60)
                T = remaining_seconds / (6.5 * 3600 * 252)  # 年化剩余时间
                r = 0.05
                sigma = 0.25  # 隐含波动率估算
                K = entry_stock + (2.0 if pos['dir'] == 'call' else -2.0)
                if pos['dir'] == 'call':
                    d1 = (np.log(current_stock/K) + (r + sigma**2/2)*T) / (sigma*np.sqrt(T))
                    d2 = d1 - sigma*np.sqrt(T)
                    opt_price = current_stock * norm.cdf(d1) - K * np.exp(-r*T) * norm.cdf(d2)
                else:
                    d1 = (np.log(current_stock/K) + (r + sigma**2/2)*T) / (sigma*np.sqrt(T))
                    d2 = d1 - sigma*np.sqrt(T)
                    opt_price = K * np.exp(-r*T) * norm.cdf(-d2) - current_stock * norm.cdf(-d1)
            except:
                # 备用：简单杠杆估算
                opt_price = abs(current_stock - entry_stock) * 10 + 0.5

        # v6.4.1: entry_opt_price 兜底逻辑 - 优先从broker持仓获取真实成本
        entry_opt = pos.get('entry_opt_price')
        if not entry_opt or entry_opt <= 0:
            # 尝试从 broker 持仓获取真实成本价
            try:
                stock_positions = self.trade_ctx.stock_positions()
                if stock_positions and hasattr(stock_positions, 'channels'):
                    for channel in stock_positions.channels:
                        if hasattr(channel, 'positions'):
                            for p in channel.positions:
                                if hasattr(p, 'symbol') and str(p.symbol) == pos['opt_symbol']:
                                    cost_px = float(getattr(p, 'cost_price', 0) or 0)
                                    if cost_px > 0:
                                        entry_opt = cost_px
                                        pos['entry_opt_price'] = cost_px
                                        print(f"  [UP] [0DTE] 从broker获取入场价: ${cost_px:.2f}")
                                        break
            except Exception:
                pass
        if not entry_opt or entry_opt <= 0:
            entry_opt = opt_price if opt_price and opt_price > 0 else 1.0
            pos['entry_opt_price'] = entry_opt
            print(f"  [UP] [0DTE] 入场价无效，使用当前价: ${entry_opt:.2f}")
        elif entry_opt > 200:
            # 明显不合理（可能是正股价），用BS估算或当前价
            entry_opt = opt_price if opt_price and opt_price > 0 else 1.0
            pos['entry_opt_price'] = entry_opt
            print(f"  [WARN][X] [0DTE] entry_opt_price异常大: ${entry_opt:.4f}，修正")
        elif entry_opt < 0.01:
            entry_opt = opt_price if opt_price and opt_price > 0 else 1.0
            pos['entry_opt_price'] = entry_opt
            print(f"  [WARN][X] [0DTE] entry_opt_price异常小: ${entry_opt:.4f}，修正")

        # 计算期权盈亏百分比
        pnl_pct = (opt_price - entry_opt) / entry_opt * 100 if entry_opt > 0 else 0
        # Sanity check: 异常P&L警告（可能entry_opt_price有误）
        if abs(pnl_pct) > 500:
            print(f"  [WARN][X] P&L异常: pnl={pnl_pct:.1f}% | entry_opt=${entry_opt:.4f} opt_price=${opt_price:.4f} | 可能入场价有误")
        pos['max_pnl_pct'] = max(pos['max_pnl_pct'], pnl_pct)
        # 半仓后峰值跟踪
        if pos['half_closed']:
            pos['half_closed_max_pct'] = max(pos.get('half_closed_max_pct', 0), pnl_pct)

        # ===== v6.2 正股跟踪止损：更新正股峰值 =====
        if pos['dir'] == 'call':
            pos['stock_peak'] = max(pos.get('stock_peak', entry_stock), current_stock)
        else:  # put
            pos['stock_peak'] = min(pos.get('stock_peak', entry_stock), current_stock)

        # 持仓时间（用实际经过秒数，不依赖K线数量，防止数据缺失导致超时失效）
        bars_held = len(self.one_min_candles) - pos['entry_bar']
        entry_time = pos.get('entry_time')
        if entry_time and isinstance(entry_time, datetime):
            elapsed_minutes = (datetime.now() - entry_time).total_seconds() / 60
        else:
            elapsed_minutes = bars_held  # fallback

        # ===== V5.3 止损状态机守卫 =====
        stop_status = pos.get('stop_status', 'active')
        if stop_status in ('closing_L1', 'closing_P0', 'closed_by_condition', 'closed'):
            return  # 已在平仓流程中，跳过所有止损检查

        # ===== V5.3 P0: Tick实时P&L止损（替代原价格行为止损）=====
        ex = None
        if self.cfg.get('use_price_action_stop', False):
            # 使用tick实时查询的期权价格计算P&L，而非等待1分钟K线收盘
            last_tick_price = pos.get('last_tick_price', 0)
            entry_opt_for_tick = pos.get('entry_opt_price', 0)
            if last_tick_price > 0 and entry_opt_for_tick > 0:
                tick_pnl_pct = (last_tick_price - entry_opt_for_tick) / entry_opt_for_tick * 100
                # 可配置的tick止损阈值（默认-10%），比硬止损-26%更灵敏
                tick_stop_pct = self.cfg.get('price_action_tick_stop_pct', -10)
                if tick_pnl_pct <= tick_stop_pct:
                    # v6.4.2: 止损前用quote API二次验证
                    verified = self._verify_pnl_with_quote(pos, entry_opt_for_tick)
                    if verified is not None and verified > tick_stop_pct:
                        print(f"  [WARN][X] Tick止损二次验证失败: tick={tick_pnl_pct:.1f}% quote={verified:.1f}%, 跳过")
                    else:
                        ex = f"Tick实时止损: P&L {tick_pnl_pct:.1f}% ≤ {tick_stop_pct:.0f}% | 入场${entry_opt_for_tick:.2f} → tick${last_tick_price:.2f}"
            # 兜底：持仓超过N分钟 + 浮亏≤阈值 → 强制平仓
            if not ex and elapsed_minutes > self.cfg.get('price_action_timeout_min', 5):
                floor_pct = self.cfg.get('price_action_floor_pct', -15)
                if pnl_pct <= floor_pct:
                    # v6.4.2: 兜底止损前用quote API二次验证
                    verified = self._verify_pnl_with_quote(pos, entry_opt)
                    if verified is not None and verified > floor_pct:
                        print(f"  [WARN][X] 兜底止损二次验证失败: tick={pnl_pct:.1f}% quote={verified:.1f}%, 跳过")
                    else:
                        ex = f"兜底止损: 持仓{elapsed_minutes:.1f}min + 浮亏{pnl_pct:.1f}%≤{floor_pct}%"

        # ===== v6.3 动态退出条件（使用regime参数）=====
        sl_pct = pos.get('sl_pct', self.cfg['sl']) * 100    # 动态止损（震荡30%/趋势25%）
        tp_partial = pos.get('tp_partial_pct', 1.00) * 100  # 动态止盈（震荡50%/趋势100%）
        tp_trail_drop = self.cfg['tp_trail_drop'] * 100  # 30%

        # V5.3.1: 慢趋势持仓收紧参数
        is_st = pos.get('is_slow_trend', False)
        if is_st:
            st_risk = self._slow_trend_cfg.get('risk', {})
            sl_pct = min(sl_pct, st_risk.get('hard_stop_pct', 0.20) * 100)
            tp_partial = min(tp_partial, 80)  # 慢趋势更早锁定利润
            tp_trail_drop = min(tp_trail_drop, 15)  # 跟踪止盈回撤更紧

        # --- 1. 止损（期权价格，最高优先，不低于实时止损阈值）---
        # v6.4.2: 触发前用quote API二次验证P&L
        if not ex:
            realtime_sl = self.cfg.get('realtime_stop_loss_pct', 26)
            effective_sl = max(sl_pct, realtime_sl)
            if pnl_pct <= -effective_sl:
                verified = self._verify_pnl_with_quote(pos, entry_opt)
                if verified is not None and verified > -effective_sl:
                    print(f"  [WARN][X] 止损二次验证失败: tick={pnl_pct:.1f}% quote={verified:.1f}%, 跳过")
                else:
                    use_pnl = verified if verified is not None else pnl_pct
                    ex = f"止损({use_pnl:.1f}%≤-{effective_sl:.0f}%)"

        # --- [DIAG OPT] 快速止盈增强: 脉冲止盈 + 多阶段窗口 + 峰值回撤 ---
        if not ex:
            ex = self._check_rapid_take_profit(pos, pnl_pct, elapsed_minutes, entry_opt, tag='')

        # --- 1.6 V5.3.1: 慢趋势持仓专用风控 ---
        if not ex and is_st:
            st_risk = self._slow_trend_cfg.get('risk', {})
            st_time_stop = st_risk.get('time_stop_minutes', 6)
            st_breakeven = st_risk.get('breakeven_active_pct', 0.05) * 100  # +5%
            st_trail_activate = st_risk.get('trail_activate_pct', 0.12) * 100  # +12%
            defense_offset = st_risk.get('defense_bar_offset', 2)

            # 防线止损：入场后第N根K线最低/最高价
            entry_bar_idx = pos.get('entry_bar', 0)
            defense_bar_idx = entry_bar_idx + defense_offset
            cs_def = self.one_min_candles
            if defense_bar_idx < len(cs_def):
                defense_bar = cs_def[defense_bar_idx]
                if pos['dir'] == 'call':
                    defense_price = defense_bar['low']
                    if current_stock < defense_price:
                        ex = f"慢趋势防线止损(入场+{defense_offset}K线低点${defense_price:.2f},当前${current_stock:.2f})"
                else:
                    defense_price = defense_bar['high']
                    if current_stock > defense_price:
                        ex = f"慢趋势防线止损(入场+{defense_offset}K线高点${defense_price:.2f},当前${current_stock:.2f})"

            # 保本止损：盈利达+5%后，不允许亏损出局
            if not ex and elapsed_minutes >= 2:
                if pnl_pct >= st_breakeven:
                    pos['_st_breakeven_armed'] = True
                if pos.get('_st_breakeven_armed') and pnl_pct <= 0:
                    ex = f"慢趋势保本止损(曾盈利{st_breakeven:.0f}%,现{pnl_pct:.1f}%)"

            # 时间止损
            if not ex and elapsed_minutes >= st_time_stop:
                if pnl_pct > 0:
                    ex = f"慢趋势时间止盈({st_time_stop}min,盈利{pnl_pct:.1f}%)"
                else:
                    ex = f"慢趋势时间止损({st_time_stop}min,亏损{pnl_pct:.1f}%)"

            # 亏损加速平仓：4分钟内亏损超3%
            if not ex and elapsed_minutes >= 4 and pnl_pct <= -3:
                ex = f"慢趋势亏损平仓({elapsed_minutes:.0f}min,PnL{pnl_pct:.1f}%)"

        # --- [DIAG OPT] Modification 1: 阶段超时逻辑重构 ---
        # 删除原有三个阶段超时逻辑，替换为：
        #   1) 时间止损(time_stop_loss): 持仓≥3分钟 + 浮亏≥10% → 立即平仓
        #   2) 硬超时(hard_timeout): 持仓≥6分钟，无论盈亏强制平仓
        if not ex and not pos['half_closed']:
            # 从配置读取time_stop参数
            ts_enabled = self.cfg.get('time_stop_enabled', True)
            ts_minutes = self.cfg.get('time_stop_minutes', 3)
            ts_loss_pct = self.cfg.get('time_stop_loss_pct', -0.10) * 100  # -10%
            ht_minutes = self.cfg.get('hard_timeout_minutes', 6)

            if ts_enabled:
                # 时间止损（优先级最高）：3min + 浮亏≥10% → 立即市价平仓
                if elapsed_minutes >= ts_minutes and pnl_pct <= ts_loss_pct:
                    ex = f"time_stop_loss(持仓{elapsed_minutes:.1f}min,浮亏{pnl_pct:.1f}%≤{ts_loss_pct:.0f}%)"
                # 硬超时（兜底）：6min，无论盈亏强制平仓
                elif elapsed_minutes >= ht_minutes:
                    ex = f"hard_timeout(持仓{elapsed_minutes:.1f}min≥{ht_minutes}min,强制平仓)"

        # --- 2.5 纯百分比止盈（防止高浮盈回吐）---
        # v6.4.1: 触发前用quote API二次验证P&L
        if not ex and pnl_pct < 500:
            tp_take = self.cfg.get('tp_take_profit_pct', 0.55) * 100  # 默认55%
            if pnl_pct >= tp_take:
                verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
                if verified_pnl is not None and verified_pnl < tp_take:
                    print(f"  [WARN][X] 百分比止盈二次验证失败: tick={pnl_pct:.1f}% quote={verified_pnl:.1f}%, 跳过")
                else:
                    use_pnl = verified_pnl if verified_pnl is not None else pnl_pct
                    ex = f"百分比止盈({use_pnl:.1f}%≥{tp_take:.0f}%)"

        # --- 3. 动态止盈：盈利≥150%平仓一半 ---
        # v6.4.1: 触发前用quote API二次验证P&L
        if not ex and not pos['half_closed'] and pnl_pct >= tp_partial and pnl_pct < 500:
            verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
            if verified_pnl is not None and verified_pnl < tp_partial:
                print(f"  [WARN][X] 动态止盈二次验证失败: tick={pnl_pct:.1f}% quote={verified_pnl:.1f}%, 跳过")
            else:
                self._close_partial(f"盈利{tp_partial:.0f}%平仓一半")
                return

        # --- 4. 半仓后：正股跟踪止损（替代期权峰值回撤，更稳定）---
        if not ex and pos['half_closed']:
            stock_trail = self.cfg.get('stock_trail_pct', 0.003)
            peak = pos.get('stock_peak', entry_stock)
            if pos['dir'] == 'call' and peak > entry_stock:
                pullback = (peak - current_stock) / peak
                if pullback >= stock_trail:
                    ex = f"正股跟踪止损(高点${peak:.2f}→${current_stock:.2f},回撤{pullback*100:.2f}%)"
            elif pos['dir'] == 'put' and peak < entry_stock:
                pullback = (current_stock - peak) / peak if peak > 0 else 0
                if pullback >= stock_trail:
                    ex = f"正股跟踪止损(低点${peak:.2f}→${current_stock:.2f},回撤{pullback*100:.2f}%)"

        # --- 5. 半仓后：期权峰值回撤30%全平（备用，正股跟踪优先）---
        if not ex and pos['half_closed']:
            peak_pnl = pos.get('half_closed_max_pct', 0)
            if peak_pnl >= tp_partial:
                drawdown = peak_pnl - pnl_pct
                if drawdown >= tp_trail_drop:
                    ex = f"半仓跟踪止盈(峰值{peak_pnl:.0f}%→{pnl_pct:.1f}%,回撤{drawdown:.0f}%)"

        # --- 6. 半仓后超时（动态timeout_bars，用实际时间）---
        if not ex and pos['half_closed']:
            s3_bars = pos.get('timeout_bars', 10)  # 使用动态超时
            if elapsed_minutes >= s3_bars:
                ex = f"硬超时({s3_bars}分钟,实际{elapsed_minutes:.1f}min)"

        if ex:
            self._close_position(ex)
            return

        # 每5根K线打印一次持仓状态
        if bars_held > 0 and bars_held % 5 == 0:
            d = "[GREEN]" if pnl_pct > 0 else "[RED]" if pnl_pct < 0 else "[X]"
            peak = pos.get('stock_peak', entry_stock)
            trail_dist = abs(current_stock - peak) / peak * 100 if peak > 0 else 0
            # 显示价格来源
            price_src = "tick" if self._get_tick_price(pos['opt_symbol']) else "quote"
            print(f"  {d} 期权持仓[{price_src}] | 正股${current_stock:.2f}(峰${peak:.2f}距{trail_dist:.2f}%) | 期权${opt_price:.2f} | "
                  f"盈亏: {pnl_pct:+.1f}% | 最大: {pos['max_pnl_pct']:.1f}% | 持仓: {bars_held}min")

    def _verify_pnl_with_quote(self, pos, entry_opt):
        """用quote API二次验证P&L，防止tick缓存过时导致误触发
        
        Returns:
            float: 验证后的 pnl_pct，或 None (验证失败)
        """
        try:
            opt_quotes = self.quote_ctx.quote([pos['opt_symbol']])
            if opt_quotes and hasattr(opt_quotes[0], 'last_done') and opt_quotes[0].last_done > 0:
                # v10.7: 优先用bid/ask mid验证（陈旧last_done不可靠），无bid/ask时回退last_done
                _q = opt_quotes[0]
                _q_bid = float(getattr(_q, 'bid', 0) or 0)
                _q_ask = float(getattr(_q, 'ask', 0) or 0)
                if _q_bid > 0 and _q_ask > 0:
                    quote_price = (_q_bid + _q_ask) / 2
                else:
                    quote_price = float(_q.last_done)
                if entry_opt and entry_opt > 0:
                    return (quote_price - entry_opt) / entry_opt * 100
        except Exception:
            pass
        return None

    def _check_rapid_take_profit(self, pos, pnl_pct, elapsed_minutes, entry_opt, tag=''):
        """增强版快速止盈: 脉冲止盈 + 多阶段窗口止盈 + 峰值回撤止盈

        Args:
            pos: 持仓字典
            pnl_pct: 当前浮盈百分比
            elapsed_minutes: 持仓时间(分钟)
            entry_opt: 入场期权价格
            tag: 日志前缀 ('[1DTE]' 或 '')

        Returns:
            str: 止盈原因，None表示不触发
        """
        # ===== 记录浮盈历史（用于脉冲检测）=====
        now = time.time()
        self._pnl_history.append((now, pnl_pct))
        # 清理60秒以上的历史
        cutoff = now - 65
        self._pnl_history = [x for x in self._pnl_history if x[0] >= cutoff]
        # 最多保留30条
        if len(self._pnl_history) > 30:
            self._pnl_history = self._pnl_history[-30:]

        cfg = self.cfg
        enabled = cfg.get('rapid_tp_enabled', True)
        if not enabled:
            return None

        verification = cfg.get('rapid_tp_verification_enabled', True)

        # ===== 0. 获取持仓峰值浮盈（脉冲检测和阶段止盈共用）=====
        peak_pnl = pos.get('peak_rapid_pnl', 0)

        # ===== 1. 脉冲止盈（优先级最高）：最近1分钟内浮盈增量超过阈值 =====
        pulse_enabled = cfg.get('pulse_tp_enabled', True)
        pulse_pct = cfg.get('pulse_tp_pct', 30)
        if pulse_enabled:
            # 找1分钟前的浮盈
            pnl_1m_ago = None
            for ts, p in reversed(self._pnl_history):
                if now - ts >= 55:  # 约1分钟前
                    pnl_1m_ago = p
                    break
            if pnl_1m_ago is not None:
                # 用峰值浮盈计算delta（防采样间隔错过尖峰）
                pulse_delta = max(peak_pnl, pnl_pct) - pnl_1m_ago
                if pulse_delta >= pulse_pct:
                    if verification:
                        verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
                        if verified_pnl is not None:
                            pulse_delta_v = verified_pnl - pnl_1m_ago
                            if pulse_delta_v < pulse_pct:
                                pass
                            else:
                                return f"{tag}脉冲止盈(1min暴增{pulse_delta:.0f}%≥{pulse_pct:.0f}%)"
                        else:
                            return f"{tag}脉冲止盈(1min暴增{pulse_delta:.0f}%≥{pulse_pct:.0f}%)"
                    else:
                        return f"{tag}脉冲止盈(1min暴增{pulse_delta:.0f}%≥{pulse_pct:.0f}%)"

        # ===== 2. 更新持仓峰值浮盈（供阶段窗口+回撤止盈使用）=====
        # v10.8: 峰值写入前消毒——跳变>30pp或峰值>100%时须quote二次验证，脏tick不得污染峰值
        if pnl_pct > peak_pnl:
            _jump = pnl_pct - peak_pnl
            _accept_peak = True
            if _jump >= 30 or pnl_pct >= 100:
                _v_peak = self._verify_pnl_with_quote(pos, entry_opt)
                if _v_peak is not None and abs(_v_peak - pnl_pct) > 30:
                    print(f"  [WARN][X] 峰值更新被拒: tick={pnl_pct:.1f}% quote={_v_peak:.1f}% "
                          f"(偏离{abs(_v_peak-pnl_pct):.1f}pp，疑似脏tick)")
                    _accept_peak = False
            if _accept_peak:
                peak_pnl = pnl_pct
                pos['peak_rapid_pnl'] = peak_pnl

        # ===== 3. 多阶段窗口止盈（使用峰值,非当前值,防采样间隔错过尖峰）=====
        if peak_pnl >= 500:
            return None  # 异常值跳过

        # 阶段1: 0~2分钟 (原 rapid_tp, 25%)
        stage1_pct = cfg.get('rapid_tp_pct', 25)
        if elapsed_minutes <= 2 and peak_pnl >= stage1_pct:
            if verification:
                verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
                if verified_pnl is not None and verified_pnl < stage1_pct:
                    pass  # 跳过
                else:
                    use_pnl = verified_pnl if verified_pnl is not None else peak_pnl
                    return f"{tag}阶段1止盈(峰值{use_pnl:.1f}%≥{stage1_pct:.0f}%)"
            else:
                return f"{tag}阶段1止盈(峰值{peak_pnl:.1f}%≥{stage1_pct:.0f}%)"

        # 阶段2: 2~4分钟 (默认20%)
        stage2_enabled = cfg.get('stage2_enabled', True)
        stage2_pct = cfg.get('stage2_threshold_pct', 20)
        if stage2_enabled and 2 < elapsed_minutes <= 4 and peak_pnl >= stage2_pct:
            if verification:
                verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
                if verified_pnl is not None and verified_pnl < stage2_pct:
                    pass
                else:
                    use_pnl = verified_pnl if verified_pnl is not None else peak_pnl
                    return f"{tag}阶段2止盈(峰值{use_pnl:.1f}%≥{stage2_pct:.0f}%)"
            else:
                return f"{tag}阶段2止盈(峰值{peak_pnl:.1f}%≥{stage2_pct:.0f}%)"

        # 阶段3: 4~6分钟 (默认15%)
        stage3_enabled = cfg.get('stage3_enabled', True)
        stage3_pct = cfg.get('stage3_threshold_pct', 15)
        if stage3_enabled and 4 < elapsed_minutes <= 6 and peak_pnl >= stage3_pct:
            if verification:
                verified_pnl = self._verify_pnl_with_quote(pos, entry_opt)
                if verified_pnl is not None and verified_pnl < stage3_pct:
                    pass
                else:
                    use_pnl = verified_pnl if verified_pnl is not None else peak_pnl
                    return f"{tag}阶段3止盈(峰值{use_pnl:.1f}%≥{stage3_pct:.0f}%)"
            else:
                return f"{tag}阶段3止盈(峰值{peak_pnl:.1f}%≥{stage3_pct:.0f}%)"

        # ===== 4. 峰值回撤止盈（跟踪保护）=====
        trail_enabled = cfg.get('trail_tp_enabled', True)
        trail_activate = cfg.get('trail_activate_pct', 40)
        trail_drop = cfg.get('trail_drop_pct', 15)
        if trail_enabled:
            if peak_pnl >= trail_activate:
                drawdown = peak_pnl - pnl_pct
                if drawdown >= trail_drop:
                    # v10.8: 峰值可信度检查（无条件，防脏峰值误触发）——
                    # 峰值>=100%时用quote验证：验证价不足峰值的30% → 峰值疑似脏数据，拒绝触发并清零
                    _verified = None
                    if peak_pnl >= 100:
                        _verified = self._verify_pnl_with_quote(pos, entry_opt)
                        if _verified is not None and _verified < peak_pnl * 0.3:
                            print(f"  [WARN][X] 回撤止盈峰值可疑(peak={peak_pnl:.0f}% quote={_verified:.1f}%)，清零峰值，跳过本次")
                            pos['peak_rapid_pnl'] = 0
                            return None
                    if verification:
                        verified_pnl = _verified if _verified is not None else self._verify_pnl_with_quote(pos, entry_opt)
                        if verified_pnl is not None:
                            drawdown_v = peak_pnl - verified_pnl
                            if drawdown_v < trail_drop:
                                pass  # 跳过
                            else:
                                # v10.8: 回撤用回撤率(peak-current)/peak展示，避免>100%的百分点差误导
                                dd_ratio = drawdown_v / peak_pnl * 100 if peak_pnl > 0 else 0
                                return f"{tag}回撤止盈(峰值{peak_pnl:.0f}%→{verified_pnl:.1f}%,回撤率{dd_ratio:.0f}%≥{trail_drop:.0f}%)"
                        else:
                            return f"{tag}回撤止盈(峰值{peak_pnl:.0f}%→{pnl_pct:.1f}%,回撤率{drawdown:.0f}pp)"
                    else:
                        return f"{tag}回撤止盈(峰值{peak_pnl:.0f}%→{pnl_pct:.1f}%,回撤率{drawdown:.0f}pp)"

        return None

    def _sync_verify_position(self):
        """同步验证长桥实际持仓与内部持仓是否一致"""
        if not self.position:
            return
        
        pos = self.position
        opt_symbol = pos['opt_symbol']
        expected_qty = pos['contracts']
        
        try:
            stock_positions = _sdk_call_with_timeout(
                self.trade_ctx.stock_positions, timeout=10,
                call_name="sync_verify_stock_positions"
            )
            if stock_positions and hasattr(stock_positions, 'channels'):
                for channel in stock_positions.channels:
                    if hasattr(channel, 'positions'):
                        for p in channel.positions:
                            if hasattr(p, 'symbol') and p.symbol == opt_symbol:
                                actual_qty = int(getattr(p, 'quantity', 0) or 0)
                                if actual_qty != expected_qty:
                                    print(f"  [WARN][X] 持仓不一致! 内部:{expected_qty}张, 长桥:{actual_qty}张")
                                    # 更新为实际数量
                                    pos['contracts'] = actual_qty
                                    pos['quantity'] = actual_qty * self.cfg['contract_multiplier']
                                    print(f"  [X] 已同步持仓数量为: {actual_qty}张")
                                    
                                    # 如果实际持仓为0，说明被强平或出错
                                    if actual_qty == 0:
                                        print(f"  [FAIL] 持仓已清空! 清除内部持仓")
                                        self.position = None
                                        self._save_state()
                                    return
                                else:
                                    # 数量一致，持仓正常
                                    self._missing_position_count = 0  # 重置未找到计数
                                    return
                # 如果遍历完没找到
                # [WARN][X] 不要立即清空持仓！可能是网络延迟或持仓尚未更新
                # 记录警告，下次验证时再检查
                print(f"  [WARN][X] 长桥未找到 {opt_symbol} 持仓（可能是网络延迟，等待下次验证）")
                if not hasattr(self, '_missing_position_count'):
                    self._missing_position_count = 0
                self._missing_position_count += 1
                # 连续2次（2分钟）都找不到才清空持仓
                if self._missing_position_count >= 2:
                    print(f"  [FAIL] 连续{self._missing_position_count}次未找到持仓，清除内部持仓")
                    self.position = None
                    self._save_state()
                    self._missing_position_count = 0
                    print(f"  [X] 已清除内部持仓")
                else:
                    print(f"  [X] 第{self._missing_position_count}/3次未找到，继续保留持仓")
        except Exception as e:
            print(f"  [WARN][X] 持仓同步验证失败: {e}")

    def _close_partial(self, reason):
        """平仓一半仓位（动态止盈用）"""
        pos = self.position
        if not pos or pos['contracts'] <= 1:
            return

        half = pos['contracts'] // 2
        if half <= 0:
            return

        side = OrderSide.Sell  # 卖出平仓

        try:
            resp = self.trade_ctx.submit_order(
                symbol=pos['opt_symbol'],
                order_type=OrderType.MO,
                side=side,
                submitted_quantity=Decimal(str(half)),
                time_in_force=TimeInForceType.Day,
                outside_rth=OutsideRTH.AnyTime,
                remark=f"v6_partial_close",
            )

            # 获取平仓时的期权价格
            try:
                opt_quotes = self.quote_ctx.quote([pos['opt_symbol']])
                if opt_quotes and hasattr(opt_quotes[0], 'last_done') and opt_quotes[0].last_done > 0:
                    exit_opt = float(opt_quotes[0].last_done)
                else:
                    exit_opt = pos.get('entry_opt_price') or 1.0
            except:
                exit_opt = pos.get('entry_opt_price') or 1.0

            entry_opt = pos.get('entry_opt_price') or exit_opt
            if entry_opt <= 0:
                entry_opt = 1.0

            pnl_pct = (exit_opt - entry_opt) / entry_opt * 100
            pnl_usd = half * self.cfg['contract_multiplier'] * (exit_opt - entry_opt)
            self.daily_pnl += pnl_usd

            # 计算整体持仓在平仓时的盈亏（用于设置半仓后的跟踪止损基准）
            try:
                opt_quotes_all = self.quote_ctx.quote([pos['opt_symbol']])
                if opt_quotes_all and hasattr(opt_quotes_all[0], 'last_done') and opt_quotes_all[0].last_done > 0:
                    overall_opt_price = float(opt_quotes_all[0].last_done)
                else:
                    overall_opt_price = exit_opt
            except:
                overall_opt_price = exit_opt
            overall_pnl_pct = (overall_opt_price - entry_opt) / entry_opt * 100

            # 更新持仓：减少张数
            pos['contracts'] -= half
            # 标记半仓状态，并重置峰值起点（剩余仓位的跟踪从当前价格开始）
            pos['half_closed'] = True
            pos['half_closed_max_pct'] = overall_pnl_pct   # 用整体盈亏作基准，而非已平仓半张的盈亏
            # 重置正股峰值：剩余仓位的跟踪止损从当前正股价格开始计算
            try:
                stock_quotes = self.quote_ctx.quote([self.cfg['symbol']])
                if stock_quotes:
                    current_stock = float(stock_quotes[0].last_done)
                    pos['stock_peak'] = current_stock
            except:
                pass  # 如果获取失败，保持原peak不变，不阻塞流程

            print(f"\n  {'='*50}")
            print(f"  [X] 部分平仓: {reason}")
            print(f"  [UP] 期权: {pos['opt_symbol']}")
            print(f"  [PnL] 入场: ${entry_opt:.2f} → 平仓: ${exit_opt:.2f}")
            print(f"  [STAT] 平仓: {half}张 | 剩余: {pos['contracts']}张")
            print(f"  [X] 本次盈亏: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})")
            print(f"  [LIST] 订单: {resp.order_id}")
            print(f"  {'='*50}\n")

            self._notify_feishu(
                f"[X] 部分平仓: {reason}\n"
                f"期权: {pos['opt_symbol']}\n"
                f"平仓: {half}张 | 剩余: {pos['contracts']}张\n"
                f"本次盈亏: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})"
            )

            self._save_state()
            self._sync_gist()  # 实时同步到小程序

        except Exception as e:
            print(f"  [FAIL] 部分平仓失败: {e}")

    def _submit_close_order(self, opt_symbol, contracts, remark="v6_opt_close"):
        """公共平仓订单逻辑：获取报价→选择下单方式→提交→等待成交
        
        Returns:
            (exit_opt, order_id, close_filled) or (0, None, False) on failure
        """
        side = OrderSide.Sell

        # 获取bid/ask，评估滑点
        bid, ask, mid, spread_pct = self._get_option_bid_ask(opt_symbol)
        if bid > 0:
            print(f"  [STAT] 期权报价: bid=${bid:.2f} ask=${ask:.2f} spread={spread_pct:.1f}%")

        # 根据spread决定下单方式
        spread_threshold = self.cfg.get('close_spread_threshold', 15)
        _use_executor = self._executor and self._lb_broker and self._lb_broker.connected

        if spread_pct > spread_threshold and bid > 0:
            limit_price = round(bid * 100) / 100
            if _use_executor:
                _order = Order(
                    symbol=opt_symbol, side='sell', quantity=contracts,
                    order_type='limit', limit_price=limit_price,
                    strategy_id='close', remark=f"{remark}_limit",
                )
                order_id = self._lb_broker.submit_order_sync(_order)
            else:
                resp = self.trade_ctx.submit_order(
                    symbol=opt_symbol,
                    order_type=OrderType.LO,
                    side=side,
                    submitted_quantity=Decimal(str(contracts)),
                    submitted_price=Decimal(str(limit_price)),
                    time_in_force=TimeInForceType.Day,
                    outside_rth=OutsideRTH.AnyTime,
                    remark=f"{remark}_limit",
                )
                order_id = str(resp.order_id)
            print(f"  [LIST] 平仓限价单: ${limit_price:.2f} (spread={spread_pct:.1f}%>{spread_threshold}%)")
        else:
            if _use_executor:
                _order = Order(
                    symbol=opt_symbol, side='sell', quantity=contracts,
                    order_type='market', strategy_id='close', remark=remark,
                )
                order_id = self._lb_broker.submit_order_sync(_order)
            else:
                resp = self.trade_ctx.submit_order(
                    symbol=opt_symbol,
                    order_type=OrderType.MO,
                    side=side,
                    submitted_quantity=Decimal(str(contracts)),
                    time_in_force=TimeInForceType.Day,
                    outside_rth=OutsideRTH.AnyTime,
                    remark=remark,
                )
                order_id = str(resp.order_id)
            print(f"  [LIST] 平仓市价单 (spread={spread_pct:.1f}%)")

        order_id = str(resp.order_id)
        print(f"  [LIST] 平仓订单已提交: {order_id}")

        # 等待成交
        close_filled = False
        max_retries = 5
        retry_interval = 3
        exit_opt = 0

        for attempt in range(max_retries):
            # 每次重试前更新心跳，防止看门狗误判
            self._last_main_loop_heartbeat = time.time()
            time.sleep(retry_interval)
            try:
                order_info = None
                try:
                    orders = self.trade_ctx.today_orders(order_id=order_id)
                    if orders:
                        order_info = orders[0]
                except Exception:
                    try:
                        all_orders = self.trade_ctx.today_orders()
                        if all_orders:
                            for o in all_orders:
                                if hasattr(o, 'order_id') and o.order_id == order_id:
                                    order_info = o
                                    break
                    except Exception as e2:
                        print(f"  [WARN][X] 平仓查询失败(方式2): {e2}")

                if order_info:
                    order_status = getattr(order_info, 'status', None)
                    executed_qty = float(getattr(order_info, 'executed_quantity', 0) or 0)
                    executed_price = float(getattr(order_info, 'executed_price', 0) or 0)
                    print(f"  [STAT] 平仓状态: {order_status} | 已成交: {executed_qty}张 @ ${executed_price}")

                    if str(order_status) == 'OrderStatus.Rejected':
                        print(f"  [FAIL] 平仓订单被拒!")
                        return 0, order_id, False

                    if executed_qty >= contracts:
                        close_filled = True
                        exit_opt = float(executed_price) if executed_price > 0 else 0
                        print(f"  [OK] 平仓完全成交!")
                        break
                    elif executed_qty > 0:
                        if attempt == max_retries - 1:
                            close_filled = True
                            exit_opt = float(executed_price) if executed_price > 0 else 0
                            print(f"  [WARN][X] 平仓部分成交: {executed_qty}/{contracts}张")
                            break
                    elif str(order_status) in ['OrderStatus.Submitted', 'OrderStatus.PendingSubmit', 'OrderStatus.NotReported']:
                        if attempt == max_retries - 1:
                            print(f"  [WARN][X] 平仓订单未成交，尝试获取报价...")
                            try:
                                opt_quotes = self.quote_ctx.quote([opt_symbol])
                                if opt_quotes and opt_quotes[0].last_done > 0:
                                    exit_opt = float(opt_quotes[0].last_done)
                            except:
                                pass
                    else:
                        if attempt == max_retries - 1:
                            print(f"  [WARN][X] 平仓订单状态异常: {order_status}")
                else:
                    if attempt == max_retries - 1:
                        print(f"  [WARN][X] 无法获取平仓订单信息")
            except Exception as e:
                if attempt == max_retries - 1:
                    print(f"  [WARN][X] 平仓查询异常: {e}")

        # 兜底：如果还是没有exit_opt，用quote获取
        if exit_opt <= 0:
            try:
                opt_quotes = self.quote_ctx.quote([opt_symbol])
                if opt_quotes and opt_quotes[0].last_done > 0:
                    exit_opt = float(opt_quotes[0].last_done)
            except:
                pass
        if exit_opt <= 0:
            exit_opt = 1.0

        return exit_opt, order_id, close_filled

    def _is_market_hours(self):
        """是否在美东交易时间 09:30-16:05（含收盘平仓缓冲）"""
        now_et = datetime.now(TZ_ET)
        h, m = now_et.hour, now_et.minute
        t = h * 60 + m
        return 570 <= t <= 965  # 09:30=570, 16:05=965（5分钟缓冲给收盘平仓）

    def _close_position(self, reason):
        """平仓（期权）- L2交易锁保护，与_execute_trade互斥"""
        # 非交易时间禁止平仓（允许09:30-16:00 ET，含边界）
        if not self._is_market_hours():
            now_et = datetime.now(TZ_ET)
            print(f"  [X] 非交易时间 ({now_et.strftime('%H:%M')} ET)，跳过平仓: {reason}")
            return
        # V5.3 L2: 交易锁
        if not self._trade_lock.acquire(timeout=0.01):
            print(f"  [X] 交易锁获取失败，跳过平仓: {reason}")
            return
        try:
            if self._closing_lock:
                print(f"  [X] 平仓进行中，跳过重复平仓请求: {reason}")
                self._trade_lock.release()
                return
            pos = self.position
            if not pos:
                self._trade_lock.release()
                return
            self._closing_lock = True
        except:
            self._trade_lock.release()
            raise
        # 注意：release在函数末尾的finally块中

        # 撤销条件单（手动平仓前）
        self._cancel_condition_orders()

        opt_symbol = pos['opt_symbol']

        # v8.0: 更新心跳，防止看门狗误判
        self._last_main_loop_heartbeat = time.time()
        self._last_close_attempt = time.time()

        # Bug fix: 平仓前验证broker持仓，避免卖出不存在的仓位
        broker_has_position = False
        try:
            stock_positions = self.trade_ctx.stock_positions()
            if stock_positions and hasattr(stock_positions, 'channels'):
                for channel in stock_positions.channels:
                    if hasattr(channel, 'positions'):
                        for p in channel.positions:
                            if str(getattr(p, 'symbol', '')) == opt_symbol:
                                actual_qty = int(getattr(p, 'quantity', 0) or 0)
                                if actual_qty > 0:
                                    broker_has_position = True
                                    # 同步数量
                                    if actual_qty != pos['contracts']:
                                        print(f"  [WARN][X] 平仓前数量修正: 内部{pos['contracts']}张 -> broker{actual_qty}张")
                                        pos['contracts'] = actual_qty
        except Exception as e:
            print(f"  [WARN][X] 平仓前持仓验证失败: {e}")
            broker_has_position = True  # 查询失败时假设有持仓，继续尝试平仓

        if not broker_has_position:
            print(f"  [WARN][X] broker无{opt_symbol}持仓，清除内部状态")
            self.position = None
            if pos.get('signal_type') == 'pre_breakout':
                self.pre_breakout_position = None
            self._pnl_stop_loss_fired = False
            self._save_state()
            self._closing_lock = False
            try:
                self._trade_lock.release()
            except:
                pass
            return

        try:
            # 更新心跳，防止看门狗误判（_submit_close_order 含多次 SDK 调用）
            self._last_main_loop_heartbeat = time.time()
            exit_opt, order_id, close_filled = self._submit_close_order(
                opt_symbol, pos['contracts'], remark="v6_opt_close"
            )

            if not close_filled:
                # V5.3 Bug Fix: 连续失败计数，防止无限重试
                if not hasattr(self, '_close_fail_count'):
                    self._close_fail_count = 0
                self._close_fail_count += 1
                print(f"  [X] 平仓失败 (第{self._close_fail_count}次)，保留持仓，等待下次平仓重试")

                # 连续3次失败后，检查长桥实际持仓
                if self._close_fail_count >= 3:
                    print(f"  [WARN] 连续{self._close_fail_count}次平仓失败，检查长桥实际持仓...")
                    lb_has_pos = False
                    try:
                        stock_positions = self.trade_ctx.stock_positions()
                        if stock_positions and hasattr(stock_positions, 'channels'):
                            for channel in stock_positions.channels:
                                if hasattr(channel, 'positions'):
                                    for p in channel.positions:
                                        if hasattr(p, 'symbol') and p.symbol == opt_symbol:
                                            actual_qty = int(getattr(p, 'quantity', 0) or 0)
                                            if actual_qty > 0:
                                                lb_has_pos = True
                    except Exception as e:
                        print(f"  [WARN] 长桥持仓查询失败: {e}")

                    if not lb_has_pos:
                        print(f"  [FAIL] 长桥无该持仓，清除内部持仓状态")
                        self.position = None
                        self._close_fail_count = 0
                        self._save_state()
                        self._closing_lock = False
                        self._trade_lock.release()
                        return
                    else:
                        print(f"  [X] 长桥仍有持仓，继续保留")
                        self._close_fail_count = 0  # 重置，下次再试

                # 重置止损触发标记，允许下次tick/监控线程再次触发止损
                self._pnl_stop_loss_fired = False
                if hasattr(self, '_1dte_pnl_stop_loss_fired'):
                    self._1dte_pnl_stop_loss_fired = False
                self._save_state()
                self._closing_lock = False
                self._trade_lock.release()
                return

            entry_opt = pos.get('entry_opt_price') or exit_opt
            if entry_opt <= 0:
                entry_opt = 1.0

            # 平仓成功，重置失败计数
            self._close_fail_count = 0

            pnl_pct = (exit_opt - entry_opt) / entry_opt * 100
            pnl_usd = pos['contracts'] * self.cfg['contract_multiplier'] * (exit_opt - entry_opt)
            self.daily_pnl += pnl_usd

            pos['win'] = pnl_pct > 0
            pos['exit_opt_price'] = exit_opt
            pos['exit_time'] = datetime.now()
            pos['pnl_pct'] = pnl_pct
            pos['pnl_usd'] = pnl_usd
            pos['exit_reason'] = reason

            for t in self.trades_today:
                if t.get('opt_symbol') == pos['opt_symbol'] and t.get('exit_opt_price') is None:
                    t.update({
                        'win': pos['win'],
                        'exit_opt_price': exit_opt,
                        'exit_time': pos['exit_time'],
                        'pnl_pct': pnl_pct,
                        'pnl_usd': pnl_usd,
                        'exit_reason': reason,
                    })
                    break

            # 用实际成交价重建reason（替换超时检查时的过时盈亏）
            import re as _re
            reason_actual = _re.sub(r'盈利[\-\d.]+%', f'盈利{pnl_pct:+.1f}%', reason)

            d = "[OK]盈利" if pnl_pct > 0 else "[FAIL]亏损"
            print(f"\n  {'='*50}")
            print(f"  [X] 平仓: {reason_actual}")
            print(f"  [UP] 期权: {opt_symbol}")
            print(f"  [PnL] 入场: ${entry_opt:.2f} → 平仓: ${exit_opt:.2f}")
            print(f"  {d}: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})")
            print(f"  [LIST] 订单: {order_id}")
            print(f"  {'='*50}\n")

            # Phase 1: 通知 LiveMonitor 平仓
            if self._live_monitor:
                try:
                    self._live_monitor.on_trade(
                        symbol=opt_symbol, side='sell', quantity=pos['contracts'],
                        price=float(exit_opt),
                        commission=0,
                        strategy_id=pos.get('signal_type', 'breakout'),
                        entry_price=float(entry_opt),
                    )
                except Exception as e:
                    print(f"  [Phase1] Monitor on_trade(sell) 失败: {e}")

            # Phase 1: 记录到绩效分析器
            if self._perf_analyzer:
                try:
                    self._perf_analyzer._trades.append({
                        'time': datetime.now().isoformat(),
                        'symbol': opt_symbol,
                        'side': 'sell',
                        'qty': pos['contracts'],
                        'price': float(exit_opt),
                        'entry_price': float(entry_opt),
                        'pnl': pnl_usd,
                        'pnl_pct': pnl_pct,
                        'commission': 0,
                        'strategy_id': pos.get('signal_type', 'breakout'),
                        'dte': 0,
                        'reason': reason,
                    })
                except Exception as e:
                    print(f"  [Phase1] PerfAnalyzer 记录失败: {e}")

            # Phase 4: 审计日志
            self._phase4_audit('trade_close', f"{opt_symbol} P&L=${pnl_usd:+.2f} ({pnl_pct:+.1f}%) reason={reason}")

            self._notify_feishu(
                f"[X] 平仓: {reason_actual}\n"
                f"期权: {opt_symbol}\n"
                f"{entry_opt:.2f} → {exit_opt:.2f}\n"
                f"{'🟢 盈利' if pnl_pct>0 else '🔴 亏损'}: {pnl_pct:+.2f}% (${pnl_usd:+,.2f})"
            )

            self.position = None
            # v9.0: 清理动态利润保护状态
            self._entry_time = None
            self._peak_pnl_pct = 0.0
            self._peak_pnl_timestamp = None
            self._profit_surge_armed = False
            self._early_stop_triggered = False

            if pos.get('signal_type') == 'pre_breakout':
                self.pre_breakout_position = None
            self.scale_in_done = False
            self._record_trade_result(pos['dir'], pnl_usd)
            # V5.3.1: 慢趋势连续亏损追踪
            if pos.get('is_slow_trend', False):
                if pnl_pct < 0:
                    self.slow_trend_consecutive_losses += 1
                else:
                    self.slow_trend_consecutive_losses = 0
            if pnl_pct < 0:
                self.consecutive_losses += 1
                self.last_loss_dir = pos['dir']
                if self.consecutive_losses >= 2:
                    cooldown = self.cfg.get('loss_cooldown_enhanced', self.cfg['loss_cooldown'])
                    self.cooldown_remaining = cooldown
                # [SYM-LOCK] 行权价连亏计数
                _sym = pos.get('opt_symbol', '')
                if _sym:
                    self._symbol_loss_count[_sym] = self._symbol_loss_count.get(_sym, 0) + 1
                    if self._symbol_loss_count[_sym] >= 2:
                        _until = datetime.now() + timedelta(minutes=self._symbol_lock_duration)
                        self._symbol_lock_until[_sym] = _until
                        print(f"  [SYM-LOCK][!] {_sym} 连续 {self._symbol_loss_count[_sym]} 次亏损，"
                              f"锁定至 {_until.strftime('%H:%M')} ET")
            else:
                self.consecutive_losses = 0
                # [SYM-LOCK] 盈利则重置该行权价的亏损计数
                _sym = pos.get('opt_symbol', '')
                if _sym and _sym in self._symbol_loss_count:
                    self._symbol_loss_count[_sym] = 0
                    if _sym in self._symbol_lock_until:
                        del self._symbol_lock_until[_sym]
                        print(f"  [SYM-LOCK][OK] {_sym} 已盈利，解除锁定")
            self._save_state()
            self._sync_gist()

        except Exception as e:
            print(f"  [FAIL] 平仓失败: {e}（持仓保留，下次重试）")
            import traceback
            traceback.print_exc()
        finally:
            self._closing_lock = False
            try:
                self._trade_lock.release()
            except:
                pass

    def _load_wss_background(self):
        """后台线程：等待09:30 ET后获取权重股快照并计算WSS"""
        try:
            # 等待到09:30 ET
            now_et = datetime.now(TZ_ET)
            target = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
            if now_et < target:
                wait_sec = (target - now_et).total_seconds()
                print(f"[X] 宏观情绪: 等待09:30 ET ({wait_sec:.0f}秒后获取)")
                time.sleep(wait_sec)

            # 加载权重股列表
            weights_file = self._macro_cfg.get('weight_symbols_file', 'data/qqq_weights.json')
            weight_symbols = load_weight_symbols(weights_file)
            if not weight_symbols:
                print(f"[WARN][X] 宏观情绪: 权重股列表为空，WSS禁用")
                return

            print(f"[STAT] 宏观情绪: 开始获取{len(weight_symbols)}只权重股快照...")

            # 获取快照
            snapshot = load_market_open_snapshot(
                self.quote_ctx, weight_symbols, self._macro_cfg
            )

            if snapshot.get('status') == 'success':
                self._macro_snapshot = snapshot
                self.wss = calculate_wss(
                    snapshot['stock_snapshots'],
                    snapshot.get('qqq_pcr'),
                    self._macro_cfg
                )
                print(f"[OK] 宏观情绪: WSS = {self.wss:+.3f}")

                # 记录事件
                stocks = snapshot['stock_snapshots']
                up = sum(1 for s in stocks if s['change_pct'] > 0)
                self._add_event(
                    f"[STAT] WSS={self.wss:+.3f} | {up}/{len(stocks)}只上涨 | PCR={snapshot.get('qqq_pcr', 'N/A')}",
                    "macro"
                )
            else:
                print(f"[WARN][X] 宏观情绪: 快照获取失败，WSS设为None(中性降级)")
                self.wss = None

        except Exception as e:
            print(f"[WARN][X] 宏观情绪: 异常 {e}，WSS设为None(中性降级)")
            import traceback
            traceback.print_exc()
            self.wss = None

    def _notify_feishu(self, msg):
        """飞书通知 - 发送消息到用户（自动附加时间戳）"""
        try:
            import requests
            # 自动附加时间（独立行）
            ts = datetime.now().strftime('%H:%M:%S')
            msg = f"⏱ {ts}\n{msg}"
            # 读取飞书凭据
            env_path = ENV_FILE_PATH
            app_id = app_secret = None
            if os.path.exists(env_path):
                for line in open(env_path, encoding='utf-8'):
                    if line.strip().startswith('FEISHU_APP_ID'):
                        app_id = line.split('=', 1)[1].strip()
                    elif line.strip().startswith('FEISHU_APP_SECRET'):
                        app_secret = line.split('=', 1)[1].strip()
            if not app_id or not app_secret:
                print(f"  [WARN][X] 飞书凭据未配置，写日志: {msg}")
                log_path = os.path.join(_app_dir(), 'logs', 'trade_log.txt')
                os.makedirs(os.path.dirname(log_path), exist_ok=True)
                with open(log_path, 'a', encoding='utf-8') as f:
                    f.write(f'[{datetime.now():%H:%M}] {msg}\n')
                return

            # 获取 token
            token_resp = requests.post(
                'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
                json={'app_id': app_id, 'app_secret': app_secret},
                timeout=10
            )
            token_data = token_resp.json()
            if token_data.get('code') != 0:
                print(f"  [WARN][X] 飞书token获取失败: {token_data}")
                return
            token = token_data['tenant_access_token']

            # 发送消息给用户
            user_open_id = self.cfg.get('feishu', {}).get('open_id', '')
            payload = {
                'receive_id': "ou_ebdece547f87fda315e77c91c21f39ed",
                'msg_type': 'text',
                'content': json.dumps({'text': f"[QQQ Trader]\n{msg}"})
            }
            resp = requests.post(
                'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                json=payload,
                timeout=10
            )
            result = resp.json()
            if result.get('code') == 0:
                print(f"  [OK] 飞书推送成功")
            else:
                print(f"  [WARN][X] 飞书推送失败: {result}")
        except Exception as e:
            import traceback
            print(f"  [WARN][X] 飞书通知异常: {e}")
            traceback.print_exc()
            log_path = os.path.join(_app_dir(), 'logs', 'trade_log.txt')
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, 'a', encoding='utf-8') as f:
                f.write(f'[{datetime.now():%H:%M}] {msg}\n')

    def _sync_gist(self):
        """实时同步交易记录到Gist（供小程序读取）"""
        try:
            # 先保存当日记录
            self._save_daily_records()
            # 同步到Gist（打包后直接import调用，避免subprocess无法启动子进程）
            from update_gist import main as sync_gist_main
            sync_gist_main()
            print("  [OUTBOX] Gist同步完成")
        except Exception as e:
            print(f"  [WARN][X] Gist同步失败: {e}")

    # ===== Phase 1: 新增方法（旁路增强） =====
    def _phase1_generate_daily_report(self) -> str:
        """Phase 1: 生成日终绩效报告"""
        if not self._report_gen:
            return "绩效分析模块未加载"
        try:
            # 加载今日交易数据
            if self._perf_analyzer:
                self._perf_analyzer.load_trades(self._perf_analyzer._trades)
            report = self._report_gen.generate_weekly()
            return report
        except Exception as e:
            return f"报告生成失败: {e}"

    def _phase1_get_monitor_status(self) -> dict:
        """Phase 1: 获取监控状态（供仪表盘读取）"""
        result = {}
        if self._live_monitor:
            try:
                pnl = self._live_monitor.pnl.get_snapshot()
                result['pnl'] = pnl.to_dict()
                result['alert_stats'] = self._live_monitor.alerts.get_alert_stats()
            except Exception:
                pass
        if self._health_checker:
            try:
                status = self._health_checker.get_latest_status()
                if status:
                    result['health'] = status.to_dict()
            except Exception:
                pass
        if self._perf_analyzer:
            try:
                metrics = self._perf_analyzer.compute_metrics()
                result['performance'] = metrics.to_dict()
            except Exception:
                pass
        return result

    def _phase1_cleanup_cache(self):
        """Phase 1: 清理过期缓存"""
        if self._data_fetcher:
            try:
                self._data_fetcher.cleanup_cache()
                info = self._data_fetcher.get_cache_info()
                print(f"  [Phase1] 缓存清理完成: {info['size_mb']:.1f}MB")
            except Exception as e:
                print(f"  [Phase1] 缓存清理失败: {e}")

    def _phase3_update_greeks(self):
        """Phase 3: 更新持仓 Greek 敞口到监控器"""
        if not self._live_monitor or not self.position:
            return
        try:
            opt_sym = self.position.get('opt_symbol', '')
            if not opt_sym:
                return
            # 从 SDK 获取期权 Greeks
            greeks_data = []
            try:
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    future = ex.submit(self.quote_ctx.option_quote, [opt_sym])
                    opt_quotes = future.result(timeout=8)
                if opt_quotes and len(opt_quotes) > 0:
                    oq = opt_quotes[0]
                    greeks_data.append({
                        'symbol': opt_sym,
                        'qty': self.position.get('contracts', 0),
                        'delta': float(getattr(oq, 'delta', 0) or 0),
                        'gamma': float(getattr(oq, 'gamma', 0) or 0),
                        'theta': float(getattr(oq, 'theta', 0) or 0),
                        'vega': float(getattr(oq, 'vega', 0) or 0),
                        'dte': 0,
                    })
            except Exception:
                pass
            if greeks_data:
                self._live_monitor.on_position_update(greeks_data)
        except Exception as e:
            pass  # Greek 更新失败不影响主逻辑

    def _phase4_get_system_status(self) -> dict:
        """Phase 4: 获取完整系统状态（供仪表盘和健康检查）"""
        status = {
            'timestamp': datetime.now().isoformat(),
            'running': self.running,
            'connected': self._check_api_alive() if hasattr(self, 'quote_ctx') else False,
            'uptime_seconds': round(time.time() - self._start_time) if hasattr(self, '_start_time') else 0,
        }
        # 监控状态
        status['monitor'] = self._phase1_get_monitor_status()
        # 线程状态
        status['threads'] = self.get_thread_status() if hasattr(self, 'get_thread_status') else {}
        # 健康检查
        if self._health_checker:
            try:
                hs = self._health_checker.get_latest_status()
                if hs:
                    status['health'] = hs.to_dict()
            except Exception:
                pass
        # 缓存状态
        if self._data_fetcher:
            try:
                status['cache'] = self._data_fetcher.get_cache_info()
            except Exception:
                pass
        # 执行统计
        if self._executor:
            try:
                status['execution'] = self._executor.get_order_stats()
            except Exception:
                pass
        return status

    def _phase4_audit(self, action: str, detail: str):
        """Phase 4: 写入审计日志"""
        if _HAS_DEVOPS:
            try:
                log_mgr = LogManager(log_dir=os.path.join(_app_dir(), 'logs'))
                log_mgr.audit_log(action, detail)
            except Exception:
                pass

    def _print_summary(self):
        """打印今日总结"""
        wins = len([t for t in self.trades_today if t.get('win')])
        total = len(self.trades_today)
        print("\n" + "=" * 60)
        print("[STAT] 今日交易总结")
        print("=" * 60)
        print(f"  策略版本: v6.4 买入分歧卖出一致量化交易系统 | 09:35-13:30美东(0DTE) + 13:30-15:40(1DTE)")
        print(f"  交易次数: {total} (做多: {sum(1 for t in self.trades_today if t.get('dir')=='call')}, "
              f"做空: {sum(1 for t in self.trades_today if t.get('dir')=='put')})")
        print(f"  胜率: {wins}/{total} ({wins/total*100:.0f}%)" if total > 0 else "  胜率: N/A")
        print(f"  累计盈亏: ${self.daily_pnl:+,.2f}")
        print("=" * 60)

    def _send_daily_summary(self):
        """发送每日交易总结到飞书（含详细交易列表）"""
        try:
            # 从broker对账获取最准确的交易数据
            broker_trades = self._reconcile_trades_from_broker()
            seen_symbols = set()
            all_trades = []
            for bt in broker_trades:
                key = f"{bt['opt_symbol']}_{bt['contracts']}"
                if key not in seen_symbols:
                    seen_symbols.add(key)
                    all_trades.append(bt)
            for t in (self.trades_today or []):
                opt_sym = t.get('opt_symbol', '')
                contracts = t.get('contracts', 0)
                entry_time = t.get('entry_time', '')
                time_key = entry_time.strftime('%H%M') if isinstance(entry_time, datetime) else str(entry_time)[:5].replace(':', '')
                key = f"{opt_sym}_{contracts}_{time_key}"
                sym_key = f"{opt_sym}_{contracts}"
                if key not in seen_symbols and sym_key not in seen_symbols:
                    if isinstance(entry_time, datetime):
                        time_str = entry_time.strftime('%H:%M')
                    else:
                        time_str = str(entry_time)[:5]
                    all_trades.append({
                        'date': datetime.now(TZ_ET).strftime('%Y-%m-%d'),
                        'time': time_str,
                        'dir': t.get('dir', ''),
                        'entry_price': t.get('entry_price', 0),
                        'exit_price': t.get('exit_opt_price', t.get('entry_price', 0)),
                        'qty': t.get('quantity', 0),
                        'contracts': t.get('contracts', 0),
                        'pnl_pct': round(t.get('pnl_pct', t.get('max_pnl_pct', 0)), 2),
                        'pnl_usd': round(t.get('pnl_usd', 0), 2),
                        'result': 'win' if t.get('win') else ('lose' if t.get('win') is False else ''),
                        'reason': t.get('reason', ''),
                        'exit_reason': t.get('exit_reason', ''),
                        'opt_symbol': opt_sym,
                    })
                    seen_symbols.add(key)
                    seen_symbols.add(sym_key)

            if not all_trades:
                # 无交易也要推送一条空报告
                msg = (
                    f"[STAT] 每日交易总结\n"
                    f"[X] {datetime.now().strftime('%Y-%m-%d')}\n"
                    f"[UP] 交易次数: 0\n"
                    f"[STAT] 胜率: N/A\n"
                    f"[PnL] 累计盈亏: $0.00\n"
                    f"[X] 策略: 买入分歧卖出一致"
                )
                self._notify_feishu(msg)
                return

            wins = sum(1 for t in all_trades if t.get('result') == 'win')
            losses = sum(1 for t in all_trades if t.get('result') == 'lose')
            total = len(all_trades)
            win_rate = wins / total * 100 if total > 0 else 0

            # 从broker对账数据计算总PnL
            broker_pnl = sum(t.get('pnl_usd', 0) for t in all_trades if t.get('_source') == 'broker_reconcile')
            total_pnl = broker_pnl if broker_pnl != 0 else self.daily_pnl

            calls = sum(1 for t in all_trades if t.get('dir') == 'call')
            puts = sum(1 for t in all_trades if t.get('dir') == 'put')

            # 构建消息：汇总 + 详细列表
            lines = [
                f"[STAT] 每日交易总结",
                f"[X] {datetime.now().strftime('%Y-%m-%d')}",
                f"",
                f"[UP] 交易次数: {total} (做多{calls} 做空{puts})",
                f"[TROPHY] 胜率: {wins}胜/{losses}负 ({win_rate:.1f}%)",
                f"[PnL] 累计盈亏: ${total_pnl:+,.2f}",
                f"[X] 策略: v5.2",
                f"",
                f"--- 交易明细 ---",
            ]

            for i, t in enumerate(all_trades, 1):
                result_icon = "[OK]" if t.get('result') == 'win' else "[FAIL]" if t.get('result') == 'lose' else "[X]"
                dir_label = "做多" if t.get('dir') == 'call' else "做空" if t.get('dir') == 'put' else "未知"
                pnl = t.get('pnl_usd', 0)
                pnl_pct = t.get('pnl_pct', 0)
                opt_sym = t.get('opt_symbol', 'N/A')
                entry = t.get('entry_opt_price', t.get('entry_price', 0))
                exit_p = t.get('exit_price', entry)
                contracts = t.get('contracts', 0)
                exit_reason = t.get('exit_reason', '')

                lines.append(
                    f"{i}. {result_icon} {dir_label} {opt_sym} | "
                    f"{contracts}张 | "
                    f"${entry:.2f}→${exit_p:.2f} | "
                    f"${pnl:+,.2f} ({pnl_pct:+.1f}%)"
                )
                if exit_reason:
                    lines.append(f"   平仓原因: {exit_reason}")

            msg = "\n".join(lines)
            self._notify_feishu(msg)

        except Exception as e:
            print(f"  [WARN][X] 飞书每日总结推送失败: {e}")

    def _sync_longbridge_orders(self, force=False):
        """从长桥同步今日所有订单信息，保存到本地文件供web端读取

        参数:
            force: 为True时忽略同步间隔，强制同步
        """
        now = time.time()
        if not force and now - self._last_sync_orders_time < self._sync_orders_interval:
            return
        self._last_sync_orders_time = now
        try:
            all_orders = self.trade_ctx.today_orders()
            if not all_orders:
                print(f"  [WARN][X] 长桥返回空订单列表")
                return
            
            print(f"  [INBOX] 长桥返回 {len(all_orders)} 笔订单")
            
            orders = []
            for o in all_orders:
                try:
                    exec_qty = float(getattr(o, 'executed_quantity', 0) or 0)
                    exec_price = float(getattr(o, 'executed_price', 0) or 0)
                    side = '买入' if str(o.side) == 'OrderSide.Buy' else '卖出'
                    orders.append({
                        'order_id': str(getattr(o, 'order_id', '')),
                        'symbol': str(o.symbol),
                        'side': side,
                        'quantity': int(o.quantity),
                        'executed_qty': exec_qty,
                        'executed_price': exec_price,
                        'status': str(o.status).replace('OrderStatus.', ''),
                    })
                except Exception as e:
                    print(f"  [WARN][X] 解析订单失败: {e}")
            
            # 保存到本地文件（原子写入，防止截断）
            script_dir = str(_app_dir())
            filepath = os.path.join(script_dir, 'longbridge_orders.json')
            tmp_path = filepath + '.tmp'
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'orders': orders,
                    'total': len(orders),
                    'buy_count': sum(1 for o in orders if o['side'] == '买入'),
                    'sell_count': sum(1 for o in orders if o['side'] == '卖出'),
                    'updated': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                }, f, ensure_ascii=False, indent=2, default=_json_default)
            # Windows 下 replace 可能因文件被占用失败，重试3次
            for _attempt in range(3):
                try:
                    os.replace(tmp_path, filepath)
                    break
                except PermissionError:
                    import time as _time
                    _time.sleep(0.5)
            else:
                # 最终回退：直接写目标文件（非原子但能用）
                with open(filepath, 'w', encoding='utf-8') as f:
                    json.dump({
                        'orders': orders,
                        'total': len(orders),
                        'buy_count': sum(1 for o in orders if o['side'] == '买入'),
                        'sell_count': sum(1 for o in orders if o['side'] == '卖出'),
                        'updated': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    }, f, ensure_ascii=False, indent=2, default=_json_default)
                try: os.remove(tmp_path)
                except: pass
            
            print(f"  [OUTBOX] 长桥订单已同步: {len(orders)}笔 (买入:{sum(1 for o in orders if o['side']=='买入')}, 卖出:{sum(1 for o in orders if o['side']=='卖出')})")
            
        except Exception as e:
            import traceback
            print(f"  [FAIL] 同步长桥订单失败: {e}")
            print(f"  {traceback.format_exc()}")

    def _count_broker_trades(self, lb_data):
        """计算broker数据中可配对的交易数（只有买有卖的才算）"""
        from collections import defaultdict
        orders = lb_data.get('orders', [])
        filled = [o for o in orders if o.get('status') == 'Filled']
        symbol_data = defaultdict(lambda: {'buys': 0, 'sells': 0})
        for o in filled:
            sym = o['symbol']
            if o.get('side') == '买入':
                symbol_data[sym]['buys'] += 1
            elif o.get('side') == '卖出':
                symbol_data[sym]['sells'] += 1
        return sum(1 for d in symbol_data.values() if d['buys'] > 0 and d['sells'] > 0)

    def _save_pending_records(self):
        """启动时保存上次未写入的交易记录（进程被kill -9不会调stop()）

        关键修复：统一使用美东到期日（ET date）作为文件名，
        与 _save_daily_records() 保持一致，避免日期边界导致重复记录。
        """
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")

        script_dir = str(_app_dir())
        lb_file = os.path.join(script_dir, 'longbridge_orders.json')
        if not os.path.exists(lb_file):
            return

        try:
            with open(lb_file, encoding='utf-8') as f:
                lb_data = json.load(f)
        except:
            return

        orders = lb_data.get('orders', [])
        filled = [o for o in orders if o.get('status') == 'Filled']
        if not filled:
            return

        # 从期权代码推断交易日期（到期日=交易日，0DTE）
        from collections import Counter
        dates = []
        for o in filled:
            sym = o['symbol'].replace('.US', '')
            date_part = sym[3:9]  # QQQ260429 → 260429
            try:
                y = 2000 + int(date_part[:2])
                m = int(date_part[2:4])
                d = int(date_part[4:6])
                dates.append(f"{y}-{m:02d}-{d:02d}")
            except:
                pass

        if not dates:
            return

        most_common_date = Counter(dates).most_common(1)[0][0]
        today_et = datetime.now(TZ_ET).strftime('%Y-%m-%d')

        # 统一使用美东日期作为文件名（与_save_daily_records一致）
        # 如果broker数据的日期是今天，说明是当前交易日，由stop()保存，启动时跳过
        if most_common_date == today_et:
            return
        # 如果broker数据的日期在未来，跳过
        if most_common_date > today_et:
            return

        # 使用美东日期作为文件名（与_save_daily_records保持一致）
        trade_date = most_common_date
        records_dir = os.path.join(script_dir, 'records')
        record_file = os.path.join(records_dir, f'{trade_date}.json')

        # 先用broker数据计算期望的交易数
        expected_trades = self._count_broker_trades(lb_data)

        if os.path.exists(record_file):
            try:
                with open(record_file, encoding='utf-8') as f:
                    existing = json.load(f)
                # 如果已有文件且交易数>=broker对账数，跳过（已完整保存）
                existing_count = len(existing.get('trades', []))
                if existing_count >= expected_trades:
                    print(f"[LIST] {trade_date}记录已存在({existing_count}笔,期望{expected_trades}笔)，跳过")
                    return
                else:
                    print(f"[WARN][X] {trade_date}记录不完整({existing_count}/{expected_trades}笔)，将用broker数据覆盖")
            except:
                pass
        print(f"[LOOP] 发现未保存的{trade_date}交易记录，正在对账...")
        # 用对账逻辑重建并保存
        self._reconcile_and_save(lb_data, trade_date)

    def _save_pending_from_reconcile(self, sym, direction, strike, avg_buy, contracts, trade_date):
        """将启动对账发现的未平仓持仓保存到pending_positions.json"""
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")
        try:
            script_dir = str(_app_dir())
            pending_path = os.path.join(script_dir, 'records', 'pending_positions.json')
            os.makedirs(os.path.dirname(pending_path), exist_ok=True)
            existing = {}
            if os.path.exists(pending_path):
                try:
                    with open(pending_path, 'r', encoding='utf-8') as f:
                        for p in json.load(f).get('positions', []):
                            existing[p['opt_symbol']] = p
                except:
                    pass
            existing[sym] = {
                'date': trade_date,
                'time': 'reconcile',
                'dir': direction,
                'entry_price': strike,
                'entry_opt_price': round(avg_buy, 2),
                'contracts': contracts,
                'qty': contracts * 100,
                'opt_symbol': sym,
            }
            with open(pending_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'date': datetime.now(TZ_ET).strftime('%Y-%m-%d'),
                    'positions': list(existing.values()),
                }, f, ensure_ascii=False, indent=2, default=_json_default)
        except Exception as e:
            print(f"  [WARN][X] 保存pending记录失败: {e}")

    def _reconcile_and_save(self, lb_data, trade_date):
        """从broker数据对账并保存到指定日期的records文件

        trade_date 应为美东日期（与期权到期日一致），
        与 _save_daily_records() 的文件名逻辑保持一致。
        """
        from collections import defaultdict
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")

        orders = lb_data.get('orders', [])
        filled = [o for o in orders if o.get('status') == 'Filled']

        symbol_data = defaultdict(lambda: {'buys': [], 'sells': []})
        for o in filled:
            sym = o['symbol']
            qty = float(o.get('executed_qty', 0) or o.get('quantity', 0))
            price = float(o.get('executed_price', 0) or 0)
            if o.get('side') == '买入':
                symbol_data[sym]['buys'].append({'qty': qty, 'price': price})
            elif o.get('side') == '卖出':
                symbol_data[sym]['sells'].append({'qty': qty, 'price': price})

        formatted_trades = []
        total_pnl = 0

        for sym in sorted(symbol_data.keys()):
            d = symbol_data[sym]
            buys = list(d['buys'])
            sells = list(d['sells'])
            # 有买无卖 = 未平仓，记录为pending
            if not sells:
                total_buy_qty = sum(b['qty'] for b in buys)
                if total_buy_qty <= 0:
                    continue
                avg_buy = sum(b['qty'] * b['price'] for b in buys) / total_buy_qty
                contracts = int(total_buy_qty)

                opt_code = sym.replace('.US', '')
                rest = opt_code[9:]
                opt_type = rest[0]
                strike = float(rest[1:]) / 1000
                direction = 'call' if opt_type == 'C' else 'put'

                formatted_trades.append({
                    'date': trade_date,
                    'time': 'reconcile',
                    'dir': direction,
                    'entry_price': strike,
                    'exit_price': 0,
                    'qty': contracts * 100,
                    'contracts': contracts,
                    'pnl_pct': 0,
                    'pnl_usd': 0,
                    'result': 'pending',
                    'reason': f'启动对账-未平仓({len(buys)}买/{len(sells)}卖,持仓{contracts}张)',
                    'exit_reason': 'pending',
                    'opt_symbol': sym,
                    'entry_opt_price': round(avg_buy, 2),
                    '_source': 'startup_reconcile',
                })
                # 同时保存到pending_positions.json
                self._save_pending_from_reconcile(sym, direction, strike, avg_buy, contracts, trade_date)
                continue

            total_buy_qty = sum(b['qty'] for b in buys)
            total_sell_qty = sum(s['qty'] for s in sells)
            if total_buy_qty <= 0 or total_sell_qty <= 0:
                continue

            unmatched_buys = list(buys)
            sym_pnl = 0
            matched_qty = 0
            avg_buy = sum(b['qty'] * b['price'] for b in buys) / total_buy_qty
            avg_sell = sum(s['qty'] * s['price'] for s in sells) / total_sell_qty

            for sell in sells:
                sq = sell['qty']
                sp = sell['price']
                while sq > 0 and unmatched_buys:
                    buy = unmatched_buys[0]
                    match = min(sq, buy['qty'])
                    pnl = match * (sp - buy['price']) * 100
                    sym_pnl += pnl
                    matched_qty += match
                    buy['qty'] -= match
                    sq -= match
                    if buy['qty'] <= 0:
                        unmatched_buys.pop(0)

            opt_code = sym.replace('.US', '')
            rest = opt_code[9:]
            opt_type = rest[0]
            strike = float(rest[1:]) / 1000
            direction = 'call' if opt_type == 'C' else 'put'
            pnl_pct = (avg_sell - avg_buy) / avg_buy * 100 if avg_buy > 0 else 0
            matched_contracts = int(matched_qty)
            total_pnl += sym_pnl

            formatted_trades.append({
                'date': trade_date,
                'time': 'reconcile',
                'dir': direction,
                'entry_price': strike,
                'exit_price': avg_sell,
                'qty': matched_contracts * 100,
                'contracts': matched_contracts,
                'pnl_pct': round(pnl_pct, 2),
                'pnl_usd': round(sym_pnl, 2),
                'result': 'win' if sym_pnl > 0 else 'lose' if sym_pnl < 0 else '',
                'reason': f'启动对账({len(buys)}买/{len(sells)}卖)',
                'exit_reason': '启动对账',
                'opt_symbol': sym,
                'entry_opt_price': round(avg_buy, 2),
                '_source': 'startup_reconcile',
            })

        if not formatted_trades:
            return

        # 保存
        script_dir = str(_app_dir())
        records_dir = os.path.join(script_dir, 'records')
        os.makedirs(records_dir, exist_ok=True)
        filepath = os.path.join(records_dir, f'{trade_date}.json')
        tmp_path = filepath + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump({
                'date': trade_date,
                'trades': formatted_trades,
                'total': len(formatted_trades),
                'wins': sum(1 for t in formatted_trades if t.get('result') == 'win'),
                'pnl': round(total_pnl, 2),
            }, f, ensure_ascii=False, indent=2, default=_json_default)
        try:
            os.replace(tmp_path, filepath)
        except OSError:
            try:
                if os.path.exists(filepath):
                    os.remove(filepath)
                os.rename(tmp_path, filepath)
            except OSError:
                pass
        print(f"[X] 启动对账完成: {filepath} ({len(formatted_trades)}笔, PnL=${total_pnl:+,.2f})")

    def _reconcile_trades_from_broker(self):
        """从 longbridge_orders.json 对账重建今日交易记录（FIFO配对）

        关键修复：统一使用美东到期日（ET date）作为交易日期，避免
        北京时间/美东时间边界导致同一笔交易被写入两个不同日期的文件。
        """
        from collections import defaultdict
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")

        script_dir = str(_app_dir())
        lb_file = os.path.join(script_dir, 'longbridge_orders.json')
        if not os.path.exists(lb_file):
            return []

        try:
            with open(lb_file, encoding='utf-8') as f:
                lb_data = json.load(f)
        except:
            return []

        orders = lb_data.get('orders', [])
        # 只处理 Filled 的订单
        filled = [o for o in orders if o.get('status') == 'Filled']
        if not filled:
            return []

        # 按合约分组，FIFO配对买卖
        symbol_data = defaultdict(lambda: {'buys': [], 'sells': []})
        for o in filled:
            sym = o['symbol']
            qty = float(o.get('executed_qty', 0) or o.get('quantity', 0))
            price = float(o.get('executed_price', 0) or 0)
            if o.get('side') == '买入':
                symbol_data[sym]['buys'].append({'qty': qty, 'price': price})
            elif o.get('side') == '卖出':
                symbol_data[sym]['sells'].append({'qty': qty, 'price': price})

        reconciled = []
        for sym in sorted(symbol_data.keys()):
            d = symbol_data[sym]
            buys = list(d['buys'])
            sells = list(d['sells'])

            # 有买无卖 = 未平仓（1DTE隔夜持仓），记录为pending
            if not sells:
                total_buy_qty = sum(b['qty'] for b in buys)
                if total_buy_qty <= 0:
                    continue
                avg_buy = sum(b['qty'] * b['price'] for b in buys) / total_buy_qty
                contracts = int(total_buy_qty)

                opt_code = sym.replace('.US', '')
                rest = opt_code[9:]
                opt_type = rest[0]
                strike = float(rest[1:]) / 1000
                direction = 'call' if opt_type == 'C' else 'put'
                date_part = opt_code[3:9]
                try:
                    exp_year = 2000 + int(date_part[:2])
                    exp_month = int(date_part[2:4])
                    exp_day = int(date_part[4:6])
                    trade_date = f"{exp_year}-{exp_month:02d}-{exp_day:02d}"
                except:
                    trade_date = datetime.now(TZ_ET).strftime('%Y-%m-%d')

                reconciled.append({
                    'date': trade_date,
                    'time': datetime.now(TZ_ET).strftime('%H:%M'),
                    'dir': direction,
                    'entry_price': strike,
                    'exit_price': 0,
                    'qty': contracts * 100,
                    'contracts': contracts,
                    'pnl_pct': 0,
                    'pnl_usd': 0,
                    'result': 'pending',
                    'reason': f'未平仓({len(buys)}买/{len(sells)}卖,持仓{contracts}张)',
                    'exit_reason': 'pending',
                    'opt_symbol': sym,
                    'entry_opt_price': round(avg_buy, 2),
                    '_source': 'broker_reconcile',
                })
                continue

            total_buy_qty = sum(b['qty'] for b in buys)
            total_sell_qty = sum(s['qty'] for s in sells)
            if total_buy_qty <= 0 or total_sell_qty <= 0:
                continue

            # FIFO配对计算盈亏
            unmatched_buys = list(buys)
            total_pnl = 0
            matched_qty = 0
            avg_buy = sum(b['qty'] * b['price'] for b in buys) / total_buy_qty
            avg_sell = sum(s['qty'] * s['price'] for s in sells) / total_sell_qty

            for sell in sells:
                sq = sell['qty']
                sp = sell['price']
                while sq > 0 and unmatched_buys:
                    buy = unmatched_buys[0]
                    match = min(sq, buy['qty'])
                    pnl = match * (sp - buy['price']) * 100  # 期权乘数100
                    total_pnl += pnl
                    matched_qty += match
                    buy['qty'] -= match
                    sq -= match
                    if buy['qty'] <= 0:
                        unmatched_buys.pop(0)

            # 判断方向：从期权代码提取
            # QQQ260429C662000.US → C = Call, P = Put
            opt_code = sym.replace('.US', '')
            date_part = opt_code[3:9]  # 260429
            rest = opt_code[9:]  # C662000 or P655000
            opt_type = rest[0]  # C or P
            strike = float(rest[1:]) / 1000  # 662000 → 662.0
            direction = 'call' if opt_type == 'C' else 'put'

            # 统一使用期权到期日（美东日期）作为交易日期
            # 这是唯一的权威日期来源，避免北京时间/美东时间边界问题
            try:
                exp_year = 2000 + int(date_part[:2])
                exp_month = int(date_part[2:4])
                exp_day = int(date_part[4:6])
                trade_date = f"{exp_year}-{exp_month:02d}-{exp_day:02d}"
            except:
                trade_date = datetime.now(TZ_ET).strftime('%Y-%m-%d')

            # 计算盈亏百分比
            pnl_pct = (avg_sell - avg_buy) / avg_buy * 100 if avg_buy > 0 else 0
            matched_contracts = int(matched_qty)

            reconciled.append({
                'date': trade_date,
                'time': datetime.now(TZ_ET).strftime('%H:%M'),
                'dir': direction,
                'entry_price': strike,
                'exit_price': avg_sell,
                'qty': matched_contracts * 100,
                'contracts': matched_contracts,
                'pnl_pct': round(pnl_pct, 2),
                'pnl_usd': round(total_pnl, 2),
                'result': 'win' if total_pnl > 0 else 'lose' if total_pnl < 0 else '',
                'reason': f'broker对账({len(buys)}买/{len(sells)}卖,配对{matched_contracts}张)',
                'exit_reason': 'broker对账',
                'opt_symbol': sym,
                'entry_opt_price': round(avg_buy, 2),
                '_source': 'broker_reconcile',  # 标记来源
            })

        # 保存未平仓的pending记录到文件，供次日回溯匹配
        pending_records = [r for r in reconciled if r.get('result') == 'pending']
        if pending_records:
            try:
                script_dir = str(_app_dir())
                pending_path = os.path.join(script_dir, 'records', 'pending_positions.json')
                os.makedirs(os.path.dirname(pending_path), exist_ok=True)
                # 加载已有pending，合并（同symbol覆盖）
                existing = {}
                if os.path.exists(pending_path):
                    try:
                        with open(pending_path, 'r', encoding='utf-8') as f:
                            for p in json.load(f).get('positions', []):
                                existing[p['opt_symbol']] = p
                    except:
                        pass
                for p in pending_records:
                    existing[p['opt_symbol']] = p
                with open(pending_path, 'w', encoding='utf-8') as f:
                    json.dump({
                        'date': datetime.now(TZ_ET).strftime('%Y-%m-%d'),
                        'positions': list(existing.values()),
                    }, f, ensure_ascii=False, indent=2, default=_json_default)
                print(f"  [X] 保存 {len(pending_records)} 笔未平仓pending记录")
            except Exception as e:
                print(f"  [WARN][X] 保存pending记录失败: {e}")

        return reconciled

    def _reconcile_overnight_positions(self, today_trades):
        """次日启动时，回溯匹配前一天的pending持仓与今日的卖出订单

        流程：
        1. 读取 pending_positions.json 中昨日未平仓的买入记录
        2. 从 longbridge_orders.json 中查找今日对应的卖出
        3. FIFO配对计算盈亏，更新pending记录为已完成
        4. 返回需要补充到今日交易记录中的已完成交易
        """
        from collections import defaultdict
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")

        script_dir = str(_app_dir())
        pending_path = os.path.join(script_dir, 'records', 'pending_positions.json')
        if not os.path.exists(pending_path):
            return []

        try:
            with open(pending_path, 'r', encoding='utf-8') as f:
                pending_data = json.load(f)
        except:
            return []

        pending_positions = pending_data.get('positions', [])
        if not pending_positions:
            return []

        # 读取今日broker订单
        lb_file = os.path.join(script_dir, 'longbridge_orders.json')
        if not os.path.exists(lb_file):
            return []

        try:
            with open(lb_file, encoding='utf-8') as f:
                lb_data = json.load(f)
        except:
            return []

        orders = lb_data.get('orders', [])
        filled_sells = [o for o in orders if o.get('status') == 'Filled' and o.get('side') == '卖出']
        if not filled_sells:
            return []

        # 按symbol分组今日卖出
        sells_by_sym = defaultdict(list)
        for o in filled_sells:
            sym = o['symbol']
            qty = float(o.get('executed_qty', 0) or o.get('quantity', 0))
            price = float(o.get('executed_price', 0) or 0)
            sells_by_sym[sym].append({'qty': qty, 'price': price})

        reconciled_overnight = []
        remaining_pending = []

        for p in pending_positions:
            sym = p['opt_symbol']
            if sym not in sells_by_sym:
                # 今日仍未平仓，保留pending
                remaining_pending.append(p)
                continue

            # 找到今日卖出，计算盈亏
            entry_price = p.get('entry_opt_price', 0)
            entry_contracts = p.get('contracts', 0)
            entry_qty = entry_contracts * 100

            sells = sells_by_sym[sym]
            total_sell_qty = sum(s['qty'] for s in sells)
            avg_sell = sum(s['qty'] * s['price'] for s in sells) / total_sell_qty if total_sell_qty > 0 else 0

            # 取最小匹配数量（pending可能部分平仓）
            matched_qty = min(entry_qty, total_sell_qty)
            matched_contracts = int(matched_qty / 100)

            pnl_pct = (avg_sell - entry_price) / entry_price * 100 if entry_price > 0 else 0
            pnl_usd = matched_contracts * 100 * (avg_sell - entry_price) if entry_price > 0 else 0

            reconciled_overnight.append({
                'date': p.get('date', ''),
                'time': p.get('time', ''),
                'dir': p.get('dir', ''),
                'entry_price': p.get('entry_price', 0),
                'exit_price': round(avg_sell, 2),
                'qty': matched_contracts * 100,
                'contracts': matched_contracts,
                'pnl_pct': round(pnl_pct, 2),
                'pnl_usd': round(pnl_usd, 2),
                'result': 'win' if pnl_usd > 0 else 'lose' if pnl_usd < 0 else '',
                'reason': f'隔夜平仓(昨买今卖,配对{matched_contracts}张)',
                'exit_reason': '隔夜平仓',
                'opt_symbol': sym,
                'entry_opt_price': round(entry_price, 2),
                '_source': 'overnight_reconcile',
            })

            # 如果还有剩余未平仓，保留pending
            if total_sell_qty < entry_qty:
                remaining_qty = entry_qty - total_sell_qty
                remaining_contracts = int(remaining_qty / 100)
                p['contracts'] = remaining_contracts
                p['qty'] = remaining_contracts * 100
                remaining_pending.append(p)

        # 更新pending文件
        try:
            if remaining_pending:
                with open(pending_path, 'w', encoding='utf-8') as f:
                    json.dump({
                        'date': datetime.now(TZ_ET).strftime('%Y-%m-%d'),
                        'positions': remaining_pending,
                    }, f, ensure_ascii=False, indent=2, default=_json_default)
            else:
                # 所有pending都已平仓，删除文件
                os.remove(pending_path)
        except Exception as e:
            print(f"  [WARN][X] 更新pending文件失败: {e}")

        if reconciled_overnight:
            print(f"  [LOOP] 隔夜持仓对账: {len(reconciled_overnight)}笔完成")
            for r in reconciled_overnight:
                d = "[OK]" if r['pnl_usd'] > 0 else "[FAIL]"
                print(f"    {d} {r['opt_symbol']}: ${r['pnl_usd']:+,.2f}")

        return reconciled_overnight

    def _save_daily_records(self):
        """保存今日交易记录到 JSON 文件"""
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")

        # 先同步长桥订单信息
        self._sync_longbridge_orders()

        # 从broker对账重建交易记录（即使trades_today为空也能记录）
        broker_trades = self._reconcile_trades_from_broker()

        # 回溯匹配昨日pending持仓（1DTE隔夜平仓）
        overnight_trades = self._reconcile_overnight_positions(broker_trades)

        # 构建信号查询表：opt_symbol → 入场信号信息
        # 用于 enrich broker 对账记录（broker只有成交价，没有信号信息）
        # [V7.0 P0-ATTRIBUTION] 优先从主策略 trades_today 查询信号类型（开仓时已保存 signal_type/reason），
        # PA 引擎降为兜底。修复历史问题：broker 对账记录 entry_signal_type 全部为空，导致策略归因无法统计。
        signal_lookup = {}
        try:
            for it in (self.trades_today or []):
                if not isinstance(it, dict):
                    continue
                sym = it.get('opt_symbol', '')
                if not sym:
                    continue
                sig_type = it.get('signal_type') or it.get('entry_signal_type') or ''
                sig_reason = it.get('reason', '')
                sig_score = it.get('score', 0)
                sig_regime = it.get('regime', '')
                sig_chain = it.get('signal_chain', []) or []
                sig_ver = it.get('strategy_version', '')
                sig_ctx = it.get('market_context', {}) or {}
                # 同合约可能多次交易，保留首个非空信号
                if sym not in signal_lookup or (sig_type and not signal_lookup[sym].get('entry_signal_type')):
                    signal_lookup[sym] = {
                        'entry_signal_type': sig_type,
                        'signal_chain': sig_chain,
                        'strategy_version': sig_ver,
                        'market_context': sig_ctx,
                        'entry_signal_detail': {
                            'reason': sig_reason,
                            'score': sig_score,
                            'regime': sig_regime,
                        } if (sig_reason or sig_score or sig_regime) else {},
                    }
        except Exception as tt_err:
            print(f"  [WARN][X] 主策略信号查询失败: {tt_err}")

        # PA 引擎兜底：主策略 trades_today 缺失时补充
        if getattr(self, 'pa_engine', None) and self.pa_engine is not None:
            try:
                pa_trades = self.pa_engine.state.trades_today
                for pt in pa_trades:
                    sym = pt.get('symbol') or pt.get('opt_symbol', '')
                    if sym and sym not in signal_lookup:
                        signal_lookup[sym] = {
                            'entry_signal_type': pt.get('entry_signal_type', ''),
                            'entry_signal_detail': pt.get('entry_signal_detail', {}) if isinstance(pt.get('entry_signal_detail'), dict) else {},
                        }
            except Exception as sig_err:
                print(f"  [WARN][X] PA信号查询失败: {sig_err}")

        # 合并：broker对账 + 隔夜对账 + 内部trades_today（去重）
        # broker数据更可靠，作为主源；trades_today补充未平仓的
        seen_symbols = set()
        all_trades = []

        # 先放broker对账数据（完整准确），补充入场信号信息
        for bt in broker_trades:
            key = f"{bt['opt_symbol']}_{bt['contracts']}"
            if key not in seen_symbols:
                seen_symbols.add(key)
                if bt.get('result') != 'pending':  # pending不在当日记录
                    # 从 PA 引擎信号中补充入场信号信息
                    bt_sym = bt.get('opt_symbol', '')
                    bt_signal = signal_lookup.get(bt_sym, {})
                    if bt_signal:
                        bt['entry_signal_type'] = bt_signal.get('entry_signal_type', '')
                        bt['entry_signal_detail'] = bt_signal.get('entry_signal_detail', {})
                        bt['signal_chain'] = bt_signal.get('signal_chain', [])
                        bt['strategy_version'] = bt_signal.get('strategy_version', '')
                        bt['market_context'] = bt_signal.get('market_context', {})
                    else:
                        bt.setdefault('entry_signal_type', '')
                        bt.setdefault('entry_signal_detail', {})
                        bt.setdefault('signal_chain', [])
                        bt.setdefault('strategy_version', '')
                        bt.setdefault('market_context', {})
                    all_trades.append(bt)

        # 放隔夜对账数据（昨日pending今日平仓）
        for ot in overnight_trades:
            key = f"{ot['opt_symbol']}_{ot['contracts']}"
            if key not in seen_symbols:
                seen_symbols.add(key)
                all_trades.append(ot)

        # 再补internal trades_today中没有被broker覆盖的
        for t in (self.trades_today or []):
            opt_sym = t.get('opt_symbol', '')
            contracts = t.get('contracts', 0)
            entry_time = t.get('entry_time', '')
            time_key = entry_time.strftime('%H%M') if isinstance(entry_time, datetime) else str(entry_time)[:5].replace(':', '')
            key = f"{opt_sym}_{contracts}_{time_key}"
            # 同时检查symbol+contracts级去重（防止broker对账和internal重复）
            sym_key = f"{opt_sym}_{contracts}"
            if key not in seen_symbols and sym_key not in seen_symbols:
                # 跳过未平仓的internal持仓（exit_opt_price为None表示还在持仓中）
                if t.get('exit_opt_price') is None and t.get('win') is None:
                    continue
                # 这笔交易broker没有对账记录，用internal数据
                entry_time = t.get('entry_time', '')
                if isinstance(entry_time, datetime):
                    time_str = entry_time.strftime('%H:%M')
                else:
                    time_str = str(entry_time)[:5]
                pnl = t.get('pnl_pct', t.get('max_pnl_pct', 0))
                all_trades.append({
                    'date': datetime.now(TZ_ET).strftime('%Y-%m-%d'),
                    'time': time_str,
                    'dir': t.get('dir', ''),
                    'entry_price': t.get('entry_price', 0),
                    'exit_price': t.get('exit_opt_price', t.get('entry_price', 0)),
                    'qty': t.get('quantity', 0),
                    'contracts': t.get('contracts', 0),
                    'pnl_pct': round(pnl, 2) if pnl else 0,
                    'pnl_usd': round(t.get('pnl_usd', 0), 2),
                    'result': 'win' if t.get('win') else ('lose' if t.get('win') is False else ''),
                    'reason': t.get('reason', ''),
                    'exit_reason': t.get('exit_reason', ''),
                    'opt_symbol': opt_sym,
                    '_source': 'internal',
                    'entry_signal_type': t.get('signal_type') or t.get('entry_signal_type', ''),
                    'entry_signal_detail': t.get('entry_signal_detail', {}),
                    'signal_chain': t.get('signal_chain', []),
                    'strategy_version': t.get('strategy_version', ''),
                    'market_context': t.get('market_context', {}),
                })
                seen_symbols.add(key)
                seen_symbols.add(sym_key)
        
        if not all_trades:
            print("[LIST] 今日无交易记录，跳过保存")
            return

        # Modification 4: broker对账亏损纳入方向一致性计数
        # 按时间排序，将broker对账的同方向亏损同步到 dir_consecutive_losses / daily_dir_losses
        broker_losses = [t for t in all_trades if t.get('_source') == 'broker_reconcile' and t.get('result') == 'lose']
        if broker_losses:
            # 按时间排序（broker对账默认按symbol排序，不是按时间）
            broker_losses.sort(key=lambda x: x.get('time', ''))
            for bl in broker_losses:
                bl_dir = bl.get('dir', '')  # 'call' or 'put'
                if bl_dir not in ('call', 'put'):
                    continue
                # 同方向连续亏损计数（只在日初启动时执行，不覆盖盘中实时计数）
                if not hasattr(self, '_broker_dir_synced') or not self._broker_dir_synced:
                    if hasattr(self, '_last_broker_dir') and self._last_broker_dir == bl_dir:
                        self._consecutive_dir_losses = getattr(self, '_consecutive_dir_losses', 0) + 1
                    else:
                        self._consecutive_dir_losses = 1
                    self._last_broker_dir = bl_dir
                # 每日方向亏损计数（只在日初启动时执行，防止与盘中internal交易双重计数）
                if not hasattr(self, '_broker_dir_synced') or not self._broker_dir_synced:
                    if hasattr(self, '_daily_dir_losses'):
                        self._daily_dir_losses[bl_dir] = self._daily_dir_losses.get(bl_dir, 0) + 1
                pnl_usd = bl.get('pnl_usd', 0)
                print(f"  [X] broker对账{bl_dir}亏损 ${pnl_usd:+,.0f} -> dir_losses={self._daily_dir_losses.get(bl_dir,0)} consecutive={self._consecutive_dir_losses}")
            # 标记已同步，防止盘中重复计数
            self._broker_dir_synced = True

        try:
            # 统一使用美东日期作为records文件名
            # 原因：交易记录的date字段来自期权到期日（美东日期），
            # 如果用北京时间会导致文件名和date字段不一致，
            # 在日期边界时同一笔交易被写入两个文件
            today_et = datetime.now(TZ_ET).strftime('%Y-%m-%d')
            script_dir = str(_app_dir())
            records_dir = os.path.join(script_dir, 'records')
            os.makedirs(records_dir, exist_ok=True)

            # all_trades 已经是格式化好的（来自broker对账 + internal补充）
            formatted_trades = all_trades

            # 从broker对账数据计算总PnL（比self.daily_pnl更准确）
            broker_pnl = sum(t.get('pnl_usd', 0) for t in formatted_trades if t.get('_source') == 'broker_reconcile')
            total_pnl = broker_pnl if broker_pnl != 0 else self.daily_pnl

            # 保存当日文件（用美东日期，与trade记录的date字段一致）
            filepath = os.path.join(records_dir, f'{today_et}.json')
            tmp_path = filepath + '.tmp'
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'date': today_et,
                    'trades': formatted_trades,
                    'total': len(formatted_trades),
                    'wins': sum(1 for t in formatted_trades if t.get('result') == 'win'),
                    'pnl': round(total_pnl, 2),
                }, f, ensure_ascii=False, indent=2, default=_json_default)
            try:
                os.replace(tmp_path, filepath)  # 原子替换
            except OSError:
                try:
                    if os.path.exists(filepath):
                        os.remove(filepath)
                    os.rename(tmp_path, filepath)
                except OSError:
                    pass

            broker_count = sum(1 for t in formatted_trades if t.get('_source') == 'broker_reconcile')
            internal_count = sum(1 for t in formatted_trades if t.get('_source') == 'internal')
            print(f"[X] 交易记录已保存: {filepath} ({len(formatted_trades)}笔: broker={broker_count}, internal={internal_count})")
            print(f"[STAT] 总盈亏: ${total_pnl:+,.2f}")
            print(f"[OUTBOX] 正在同步到 Gist...")

            # 自动调用 update_gist（打包后直接import，避免subprocess无法启动子进程）
            try:
                from update_gist import main as sync_gist_main
                sync_gist_main()
            except Exception as gist_err:
                print(f"[WARN][X] Gist同步失败: {gist_err}")

        except Exception as e:
            print(f"[FAIL] 保存记录失败: {e}")


def _is_process_alive(pid):
    """检查PID是否存活（跨平台，Windows用OpenProcess避免权限问题）"""
    if sys.platform != 'win32':
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        SYNCHRONIZE = 0x00100000
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return False
    except Exception:
        return False


def _acquire_single_instance_lock():
    """单实例锁：防止多个 live_trader.py 同时运行导致 state.json 竞争/重复下单。

    机制：
      1. 锁文件 (.live_trader.lock) 存在且其中PID存活 → 退出
      2. 扫描现有 python 进程命令行（兜底，兼容无锁文件的旧实例）
      3. 通过则写入本进程PID
    返回锁文件路径（main退出时负责清理）。
    """
    import subprocess
    lock_path = os.path.join(str(_app_dir()), '.live_trader.lock')
    my_pid = os.getpid()

    # 1) 锁文件检查
    if os.path.exists(lock_path):
        try:
            with open(lock_path, 'r', encoding='utf-8') as f:
                old_pid = int(f.read().strip())
            if old_pid != my_pid and _is_process_alive(old_pid):
                print(f"[LOCK] 已有 live_trader 实例在运行 (PID={old_pid})，本实例退出")
                sys.exit(0)
        except (ValueError, OSError):
            pass  # 锁文件损坏/过期 → 继续

    # 2) 进程扫描（兜底：旧版本实例无锁文件时也能发现）
    try:
        if sys.platform == 'win32':
            out = subprocess.run(
                ['wmic', 'process', 'where', "name='python.exe' or name='pythonw.exe'", 'get', 'ProcessId,CommandLine'],
                capture_output=True, text=True, timeout=15).stdout or ''
        else:
            out = subprocess.run(
                ['ps', '-eo', 'pid,args'], capture_output=True, text=True, timeout=15).stdout or ''
        for line in out.splitlines():
            if 'live_trader.py' not in line:
                continue
            try:
                pid = int(line.split()[-1])
            except (ValueError, IndexError):
                continue
            if pid != my_pid and _is_process_alive(pid):
                print(f"[LOCK] 检测到另一个 live_trader.py (PID={pid})，本实例退出")
                sys.exit(0)
    except Exception as e:
        print(f"[WARN][X] 单实例扫描失败（继续启动）: {e}")

    # 3) 写入锁
    try:
        with open(lock_path, 'w', encoding='utf-8') as f:
            f.write(str(my_pid))
        print(f"[LOCK] 单实例锁已获取 (PID={my_pid})")
    except OSError as e:
        print(f"[WARN][X] 锁文件写入失败: {e}")
    return lock_path


def main():
    import threading as _th
    import signal as _sig
    import atexit as _atexit

    # 单实例锁：防止多开 live_trader 导致 state.json 竞争（WinError 32）和重复下单
    _lock_path = _acquire_single_instance_lock()

    def _release_lock():
        try:
            if _lock_path and os.path.exists(_lock_path):
                with open(_lock_path, 'r', encoding='utf-8') as f:
                    if f.read().strip() == str(os.getpid()):
                        os.remove(_lock_path)
        except OSError:
            pass
    _atexit.register(_release_lock)

    # 在线程内创建trader+启动，__init__/start()中的SDK阻塞不影响主进程存活
    def _thread_main():
        try:
            t = QQQLiveTrader(CONFIG)
            t.start()
        except Exception as e:
            print(f"[FAIL] 交易引擎异常: {e}")
            import traceback
            traceback.print_exc()

    trader_thread = _th.Thread(target=_thread_main, daemon=True)
    trader_thread.start()
    _th.Thread(target=lambda: trader_thread.join(30) or print(
        "[WARN][X] 引擎初始化>30s，后台继续中" if trader_thread.is_alive() else "[OK] 引擎启动完成"
    ), daemon=True).start()

    def signal_handler(sig, frame):
        sys.exit(0)
    try:
        _sig.signal(_sig.SIGINT, signal_handler)
        _sig.signal(_sig.SIGTERM, signal_handler)
    except (ValueError, OSError):
        pass

    try:
        while True:
            import time
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == '__main__':
    main()

