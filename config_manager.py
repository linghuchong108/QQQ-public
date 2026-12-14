"""
买入分歧卖出一致量化交易系统 - 配置管理模块
管理 settings.json 的读写，提供默认值和验证
"""
import os
import sys
import json
import shutil
import re
from datetime import datetime
from pathlib import Path

# 获取exe所在目录（打包后）或脚本所在目录（开发时）
def get_base_dir():
    """获取应用根目录"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).parent

BASE_DIR = get_base_dir()
print(BASE_DIR)
SETTINGS_FILE = BASE_DIR / "settings.json"
ENV_FILE =  "D:/.env"
BACKUP_DIR = BASE_DIR / "config_backups"

# ===== 默认配置（所有可调参数的默认值）=====
DEFAULT_CONFIG = {
    "_version": "1.0",
    "_description": "买入分歧卖出一致量化交易系统 - 交易参数配置",
    "_last_modified": "",

    # ---- 信号参数 ----
    "signal": {
        "symbol": "QQQ.US",
        "rsi_period": 14,
        "rsi_overbought": 75,
        "rsi_oversold": 25,
        "lookback": 3,              # Classic突破窗口
        "lookback_accel": 2,        # Accelerated突破窗口
        "vol_mult": 0.8,            # 成交量倍数阈值
        "min_body": 0.0003,         # 最小K线实体比例
        "max_gap": 0.002,           # 最大跳空 0.20%
        "pullback_confirm": False,   # 是否需要回踩确认
        # 衰竭反转
        "reversal_drop": 0.002,     # 高点跌幅阈值
        "reversal_bounce": 0.001,   # 反弹实体阈值
        "min_signal_score": 60,       # 最低信号评分(0-100)
        "min_signal_score_call": 70,  # CALL信号最低评分(宏观看空时提高)
        "min_signal_score_put": 50,   # PUT信号最低评分(宏观看空时降低)
        "trend_filter_enabled": True,  # 趋势方向过滤开关
        # v6.4 前置实时突破信号
        "pre_breakout_enabled": True,
        "pre_breakout_lookback_trending": 2,
        "pre_breakout_lookback_default": 3,
        "pre_breakout_vol_mult": 1.5,
        "pre_breakout_max_gap": 0.002,
        "pre_breakout_rsi_ob": 80,
        "pre_breakout_rsi_os": 20,
        "pre_breakout_max_daily": 5,
        "pre_breakout_gold_only": True,  # 前置信号仅GOLD时段(13:00+)
        # v6.4 微状态
        "micro_regime_enabled": True,
        "micro_regime_slope_threshold": 0.0001,
        "micro_regime_vol_shock": 1.2,
        "micro_regime_vol_surge": 1.3,
        "micro_regime_vol_contraction": 0.8,
        # v6.4 增强反转
        "reversal_enhanced_enabled": True,
        "reversal_vwap_band": 0.001,
        "reversal_vol_panic_mult": 2.0,
        "reversal_vol_min_atr_pct": 0.003,
        "reversal_rsi_low": 35,
        "reversal_rsi_high": 65,
        # v6.4 动态价格位置过滤
        "price_position": {
            "trending": {"max_long": 1.0, "min_short": 0.0},
            "neutral": {"max_long": 0.95, "min_short": 0.05},
            "choppy": {"max_long": 0.85, "min_short": 0.15},
        },
    },

    # ---- 资金风控 ----
    "risk": {
        "capital": 100000,          # 账户总资金
        "order_pct": 8,             # 单笔下单占总资金百分比
        "sl": 0.25,                 # 止损 25%
        "tp": 0.30,                 # 止盈 30%（旧逻辑兼容）
        "daily_limit": 25,          # 日亏损熔断百分比
        "max_trades": 999,          # 日最大交易次数
        "contract_multiplier": 100, # 每张期权对应股数
        "option_offset": 2.0,       # 期权行权价偏移($2)
        # 动态止盈
        "tp_partial_pct": 1.00,     # 盈利100%平仓一半
        "tp_trail_drop": 0.30,      # 峰值回撤30%全部平仓
        # 跟踪止损
        "stock_trail_pct": 0.003,   # 正股从高点回撤0.3%
        "trail_activate": 0.10,     # 跟踪止损激活 10%
        "trail_drop": 0.05,         # 跟踪止损回撤 5%
        # 超时退出
        "timeout_stage1_bars": 8,
        "timeout_stage1_min": 0.30,
        "timeout_stage2_bars": 12,
        "timeout_stage2_min": 0.60,
        "timeout_stage3_bars": 15,
        # v6.4 正股止损
        "stock_stop_loss_trending": 0.0012,
        "stock_stop_loss_choppy": 0.0008,
        "stock_stop_loss_neutral": 0.0010,
        # v6.4 前置信号风控
        "pre_breakout_stock_trail": 0.0008,
        "pre_breakout_timeout_min": 8,
        "pre_breakout_tp_activate": 0.30,
        "pre_breakout_tp_trail": 0.20,
        "pre_breakout_pos_mult": 0.5,
        # v6.4 分批入场
        "scale_in_enabled": True,
        "scale_in_pct": 3.0,
        "scale_in_threshold": 0.001,
        "scale_in_window_min": 5,
        # v6.4 动态仓位
        "dynamic_order_pct_enabled": True,
        "order_pct_win": 5.0,
        "order_pct_loss": 2.0,
        "order_pct_profit_trigger": 0.02,
        "order_pct_loss_trigger": 0.05,
        "loss_cooldown_enhanced": 5,
        "max_dir_daily_losses": 3,   # 单方向每日最大亏损次数
        "gold_session_cooldown_exempt": True,  # GOLD时段自动清除冷却
    },

    # ---- 交易窗口 ----
    "trading": {
        "start_time": "09:35",      # 允许入场开始（美东）
        "end_time": "15:50",        # 允许入场结束（美东）
        "check_interval": 20,       # 检测间隔（秒）
        "post_open_cooldown": 15,   # 开盘冷却（分钟）
        "loss_cooldown": 3,         # 连续亏损后冷却次数
    },

    # ---- 飞书通知 ----
    "feishu": {
        "enabled": True,
        "open_id": "ou_....",
    },

    # ---- V5.2 宏观情绪（权重股期权数据）----
    "macro_sentiment": {
        "enabled": True,               # 开关，可一键关闭
        "weight": 0.10,                # 在信号评分中的权重
        "significant_threshold_pct": 0.5,  # 显著涨跌幅阈值(%)
        "pcr_bull_threshold": 0.8,     # PCR看涨阈值（0.8为标准分水岭）
        "pcr_bear_threshold": 1.0,     # PCR看跌阈值（收紧，避免漏判）
        "pcr_impact": 0.2,             # PCR修正幅度
        "concentration_impact": 1.2,   # 涨跌集中度乘数
        "wss_extreme": 0.4,            # WSS极端值阈值（提高避免开盘即触发）
        "fetch_retries": 3,            # 获取重试次数
        "fetch_retry_interval_sec": 30,  # 重试间隔(秒)
        "weight_symbols_file": "data/qqq_weights.json",  # 权重文件路径
    },
    "global_max_exposure_pct": 0.18,  # V5.3: 全局仓位上限(账户净值比例)

    # ===== Alpha v2: 蓄力-爆发双引擎 (v7.0) =====
    "alpha_v2": {
        "enable_two_stage_entry": True,      # 双引擎开关（默认开启）
        "compression_threshold": 70.0,        # 压缩评分阈值（回测优化值，>此值进入Armed状态）
        "lead_score_min": 60.0,               # 领先评分最低值（回测优化值，低于此值拒绝入场）
        "trigger_acceleration_window": 3,     # 加速度检测连续递增窗口
        "trigger_volume_burst_mult": 3.0,     # Tick量能爆发倍数
        "trigger_cooldown_seconds": 30,       # 触发冷却时间（秒）
        "entry_percentile_warning_threshold": 0.75,  # 入场百分位告警阈值
        "max_entry_percentile": 85.0,         # 入场百分位上限（>此值直接拒绝，防追高）
        "fallback_mode": "alpha_v2",          # "legacy"(旧逻辑) / "alpha_v2"(新逻辑) / "dual"(双轨对照)
        "alpha_position_mult": 0.5,           # 新逻辑仓位倍数（保护净值，默认半仓）
        "missed_opportunity_window_min": 5,   # 错失机会检测窗口（分钟）
        "missed_opportunity_threshold_pct": 0.003,  # 错失机会价格变动阈值
    },
    "session_params": {  # V5.3: 分时段参数
        "high_session": {
            "vwap_check": False,
            "shadow_ratio": 3.0,
            "vol_lower_mult": 0.7
        },
        "mid_session": {
            "vwap_check": True,
            "shadow_ratio": 2.0,
            "vol_lower_mult": 1.0
        },
        "gold_session": {
            "vwap_check": True,
            "shadow_ratio": 2.0,
            "vol_lower_mult": 1.2
        }
    }
}

# 参数类型映射（用于GUI和验证）
PARAM_TYPES = {
    # signal
    # signal - 基础信号
    "signal.symbol": {"type": "str", "label": "交易标的", "desc": "期权标的代码，格式如 QQQ.US", "readonly": True},
    "signal.rsi_period": {"type": "int", "min": 5, "max": 50, "label": "RSI周期", "desc": "RSI指标计算周期，越大越平滑，越小越灵敏"},
    "signal.rsi_overbought": {"type": "int", "min": 60, "max": 90, "label": "RSI超买线", "desc": "RSI高于此值判定超买，抑制做多信号"},
    "signal.rsi_oversold": {"type": "int", "min": 10, "max": 40, "label": "RSI超卖线", "desc": "RSI低于此值判定超卖，抑制做空信号"},
    "signal.lookback": {"type": "int", "min": 2, "max": 10, "label": "Classic突破窗口", "desc": "标准突破策略回看K线根数"},
    "signal.lookback_accel": {"type": "int", "min": 1, "max": 5, "label": "Accelerated突破窗口", "desc": "加速突破策略回看K线根数，比Classic更短"},
    "signal.vol_mult": {"type": "float", "min": 0.3, "max": 3.0, "label": "量能倍数阈值", "desc": "当前成交量需达到均量的倍数才确认突破"},
    "signal.min_body": {"type": "float", "min": 0.0001, "max": 0.01, "label": "最小实体比例", "desc": "K线实体/收盘价的最小比值，过滤十字星"},
    "signal.max_gap": {"type": "float", "min": 0.001, "max": 0.02, "label": "最大跳空幅度", "desc": "相邻K线最大允许跳空比例，超过则跳过信号"},
    "signal.pullback_confirm": {"type": "bool", "label": "回踩确认", "desc": "突破后是否需要回踩支撑/阻力位再入场"},
    "signal.max_vwap_deviation": {"type": "float", "min": 0.001, "max": 0.01, "label": "VWAP偏离阈值", "desc": "价格偏离VWAP的最大允许比例"},
    "signal.trend_filter_enabled": {"type": "bool", "label": "趋势方向过滤", "desc": "启用后只做顺势方向（趋势向上只做多）"},

    # risk - 基础风控
    "risk.capital": {"type": "float", "min": 1000, "max": 10000000, "label": "账户资金($)", "desc": "账户总资金(USD)，用于计算仓位大小"},
    "risk.order_pct": {"type": "float", "min": 1, "max": 50, "label": "单笔仓位(%)", "desc": "每笔交易占总资金的百分比"},
    "risk.contract_multiplier": {"type": "int", "min": 1, "max": 1000, "label": "合约乘数", "desc": "每张期权合约对应的股数（美股期权=100）"},
    "risk.option_offset": {"type": "float", "min": 0.5, "max": 10.0, "label": "行权价偏移($)", "desc": "选择虚值期权的行权价距当前价偏移量"},
    "risk.global_max_exposure_pct": {"type": "float", "min": 0.05, "max": 0.5, "label": "全局仓位上限(%)", "desc": "所有持仓总市值占净值的最大比例"},
    "risk.max_trades": {"type": "int", "min": 1, "max": 999, "label": "日最大交易次数", "desc": "当日最大开仓次数，达到后不再开新仓"},
    # risk - 止损止盈
    "risk.sl": {"type": "float", "min": 0.05, "max": 0.50, "label": "期权止损", "desc": "期权价格从入场价下跌此比例止损", "display_pct": True},
    "risk.tp": {"type": "float", "min": 0.10, "max": 1.00, "label": "期权止盈", "desc": "期权价格从入场价上涨此比例止盈（旧逻辑兼容）", "display_pct": True},
    "risk.tp_partial_pct": {"type": "float", "min": 0.20, "max": 5.00, "label": "部分止盈触发", "desc": "盈利达此比例时先平一半仓位锁定利润", "display_pct": True},
    "risk.tp_trail_drop": {"type": "float", "min": 0.05, "max": 0.50, "label": "峰值回撤平仓", "desc": "从盈利峰值回撤此比例全部平仓", "display_pct": True},
    "risk.realtime_stop_loss_pct": {"type": "float", "min": 5, "max": 50, "label": "实时硬止损(%)", "desc": "实时监控线程的期权价格硬止损百分比（应大于risk.sl且小于条件单阈值）"},
    "risk.hard_stop_pct": {"type": "float", "min": -0.50, "max": -0.10, "label": "硬止损比例", "desc": "浮亏达此比例强制平仓（最后防线）"},
    "risk.daily_limit": {"type": "float", "min": 5, "max": 50, "label": "日亏损熔断(%)", "desc": "当日亏损达总资金此比例停止交易"},
    "risk.use_price_action_stop": {"type": "bool", "label": "价格行为止损", "desc": "启用基于正股价格行为的动态止损机制"},
    "risk.price_action_timeout_min": {"type": "int", "min": 1, "max": 15, "label": "兜底止损时间(分)", "desc": "价格行为止损的最大等待分钟数"},
    "risk.price_action_floor_pct": {"type": "int", "min": -30, "max": -5, "label": "兜底止损浮亏(%)", "desc": "浮亏达此百分比触发兜底止损"},
    # risk - 跟踪止损 & 超时
    "risk.stock_trail_pct": {"type": "float", "min": 0.001, "max": 0.02, "label": "正股跟踪止损", "desc": "正股从阶段高点回撤此比例触发止损", "display_pct": True},
    "risk.trail_activate": {"type": "float", "min": 0.05, "max": 0.30, "label": "跟踪止损激活", "desc": "期权盈利达此比例后激活跟踪止损", "display_pct": True},
    "risk.trail_drop": {"type": "float", "min": 0.01, "max": 0.15, "label": "跟踪止损回撤", "desc": "激活后从峰值回撤此比例触发平仓", "display_pct": True},
    "risk.stock_stop_loss_trending": {"type": "float", "min": 0.0005, "max": 0.005, "label": "正股止损-趋势市", "desc": "趋势行情中正股止损阈值，允许较大波动", "display_pct": True},
    "risk.stock_stop_loss_choppy": {"type": "float", "min": 0.0003, "max": 0.003, "label": "正股止损-震荡市", "desc": "震荡行情中正股止损阈值，收紧止损", "display_pct": True},
    "risk.stock_stop_loss_neutral": {"type": "float", "min": 0.0005, "max": 0.005, "label": "正股止损-中性市", "desc": "中性行情中正股止损阈值", "display_pct": True},
    "risk.timeout_stage1_bars": {"type": "int", "min": 2, "max": 15, "label": "超时阶段1时间", "desc": "入场后第1阶段超时分钟数"},
    "risk.timeout_stage1_min": {"type": "float", "min": 0.05, "max": 0.50, "label": "超时阶段1目标", "desc": "第1阶段需达此盈利否则降仓", "display_pct": True},
    "risk.timeout_stage2_bars": {"type": "int", "min": 5, "max": 30, "label": "超时阶段2时间", "desc": "入场后第2阶段超时分钟数"},
    "risk.timeout_stage2_min": {"type": "float", "min": 0.10, "max": 1.00, "label": "超时阶段2目标", "desc": "第2阶段需达此盈利否则降仓", "display_pct": True},
    "risk.timeout_stage3_bars": {"type": "int", "min": 5, "max": 60, "label": "超时硬退出", "desc": "入场后第3阶段强制平仓分钟数"},

    # signal - 衰竭反转
    "signal.reversal_drop": {"type": "float", "min": 0.001, "max": 0.01, "label": "反转跌幅阈值", "desc": "从高点下跌此比例触发衰竭判定"},
    "signal.reversal_bounce": {"type": "float", "min": 0.0005, "max": 0.005, "label": "反转反弹阈值", "desc": "跌后反弹实体需达此比例确认反转"},
    "signal.reversal_enhanced_enabled": {"type": "bool", "label": "启用增强反转", "desc": "开启v6.4增强反转逻辑（结合VWAP+量能+RSI）"},
    "signal.reversal_vwap_band": {"type": "float", "min": 0.0003, "max": 0.005, "label": "反转VWAP带宽", "desc": "价格在VWAP此比例内视为触碰VWAP带"},
    "signal.reversal_vol_panic_mult": {"type": "float", "min": 1.0, "max": 5.0, "label": "恐慌量能倍数", "desc": "成交量达到均量此倍数判定为恐慌放量"},
    "signal.reversal_vol_min_atr_pct": {"type": "float", "min": 0.001, "max": 0.01, "label": "最小ATR比例", "desc": "ATR/价格需达此比例才允许反转入场"},
    "signal.reversal_rsi_low": {"type": "int", "min": 20, "max": 50, "label": "反转RSI下限", "desc": "RSI低于此值且触发反弹条件时做多"},
    "signal.reversal_rsi_high": {"type": "int", "min": 50, "max": 80, "label": "反转RSI上限", "desc": "RSI高于此值且触发回落条件时做空"},

    # signal - 前置突破
    "signal.pre_breakout_enabled": {"type": "bool", "label": "启用前置突破", "desc": "在K线确认前提前入场，捕捉更多行情"},
    "signal.pre_breakout_lookback_trending": {"type": "int", "min": 1, "max": 5, "label": "预信号回看-趋势", "desc": "趋势行情中前置突破的回看K线根数"},
    "signal.pre_breakout_lookback_default": {"type": "int", "min": 2, "max": 8, "label": "预信号回看-默认", "desc": "震荡行情中前置突破的回看K线根数"},
    "signal.pre_breakout_vol_mult": {"type": "float", "min": 0.5, "max": 3.0, "label": "预信号量能倍数", "desc": "前置突破要求的量能倍数，比标准突破更严格"},
    "signal.pre_breakout_max_gap": {"type": "float", "min": 0.001, "max": 0.01, "label": "预信号最大跳空", "desc": "前置突破允许的最大跳空幅度"},
    "signal.pre_breakout_rsi_ob": {"type": "int", "min": 65, "max": 90, "label": "预信号RSI超买", "desc": "前置突破时RSI超买阈值（比标准更宽松）"},
    "signal.pre_breakout_rsi_os": {"type": "int", "min": 10, "max": 35, "label": "预信号RSI超卖", "desc": "前置突破时RSI超卖阈值（比标准更宽松）"},
    "signal.pre_breakout_max_daily": {"type": "int", "min": 1, "max": 10, "label": "预信号日最大次数", "desc": "每日前置突破信号最大触发次数"},
    "signal.pre_breakout_gold_only": {"type": "bool", "label": "前置信号仅GOLD时段", "desc": "开启后前置突破信号仅在13:00-15:50 ET触发，利用尾盘趋势惯性提高胜率"},
    "signal.pre_breakout_max_price_pos": {"type": "float", "min": 0.5, "max": 1.0, "label": "前置做多位置上限", "desc": "价格位置>此值不做多，防止追高"},
    "signal.pre_breakout_min_price_pos": {"type": "float", "min": 0.0, "max": 0.5, "label": "前置做空位置下限", "desc": "价格位置<此值不做空，防止追低"},

    # signal - 微状态
    "signal.micro_regime_enabled": {"type": "bool", "label": "启用微状态", "desc": "开启市场微结构状态检测（趋势/震荡/中性）"},
    "signal.micro_regime_slope_threshold": {"type": "float", "min": 0.00005, "max": 0.001, "label": "微状态斜率阈值", "desc": "均线斜率绝对值高于此值判定为趋势市"},
    "signal.micro_regime_vol_shock": {"type": "float", "min": 0.8, "max": 2.0, "label": "量能冲击阈值", "desc": "成交量突然放大到均量此倍数判定为冲击"},
    "signal.micro_regime_vol_surge": {"type": "float", "min": 1.0, "max": 3.0, "label": "量能暴增阈值", "desc": "成交量持续放大到均量此倍数判定为暴增"},
    "signal.micro_regime_vol_contraction": {"type": "float", "min": 0.3, "max": 1.0, "label": "量能萎缩阈值", "desc": "成交量低于均量此倍数判定为萎缩"},
    "signal.micro_regime_mid_term_bars": {"type": "int", "min": 8, "max": 30, "label": "中期趋势K线数", "desc": "中期趋势确认的K线数量（默认15根=15分钟）"},
    "signal.micro_regime_mid_term_slope": {"type": "float", "min": 0.0001, "max": 0.002, "label": "中期趋势斜率阈值", "desc": "15根K线斜率超此值强制判定为trending"},

    # signal - 评分 & RSI限制
    "signal.min_signal_score": {"type": "int", "min": 0, "max": 100, "label": "最低信号评分", "desc": "综合评分低于此值不开仓（0=最宽松）"},
    "signal.min_signal_score_call": {"type": "int", "min": 0, "max": 100, "label": "CALL最低评分", "desc": "做多方向的最低评分，宏观看空时需更高"},
    "signal.min_signal_score_put": {"type": "int", "min": 0, "max": 100, "label": "PUT最低评分", "desc": "做空方向的最低评分，宏观看空时可降低"},
    "signal.sentiment_filter_enabled": {"type": "bool", "label": "期权情绪过滤", "desc": "启用期权隐含波动率方向过滤（需数据源支持）"},
    "signal.rsi_normal_limit_long": {"type": "int", "min": 50, "max": 80, "label": "正常RSI做多上限", "desc": "常规行情下RSI高于此值不做多"},
    "signal.rsi_normal_limit_short": {"type": "int", "min": 20, "max": 50, "label": "正常RSI做空下限", "desc": "常规行情下RSI低于此值不做空"},
    "signal.rsi_strong_limit_long": {"type": "int", "min": 60, "max": 90, "label": "强趋势RSI做多上限", "desc": "强趋势中RSI做多上限（更宽松）"},
    "signal.rsi_strong_limit_short": {"type": "int", "min": 10, "max": 40, "label": "强趋势RSI做空下限", "desc": "强趋势中RSI做空下限（更宽松）"},
    "signal.realtime_trigger_enabled": {"type": "bool", "label": "实时价触发", "desc": "基于实时tick价格的信号触发（不等K线收盘）"},
    "signal.realtime_cooldown_seconds": {"type": "int", "min": 10, "max": 120, "label": "实时触发冷却(秒)", "desc": "实时触发后的冷却秒数，防止连续触发"},
    "signal.realtime_min_trigger_pct": {"type": "float", "min": 0.0003, "max": 0.005, "label": "实时触发最小幅度", "desc": "价格回撤/反弹幅度必须≥此值才允许触发，过滤微波动噪声"},
    "signal.realtime_trend_filter.enabled": {"type": "bool", "label": "实时WSS趋势过滤", "desc": "实时触发时检查WSS方向，禁止逆势开仓"},
    "signal.realtime_trend_filter.wss_strong_bull": {"type": "float", "min": 0.1, "max": 1.0, "label": "WSS强看涨阈值", "desc": "WSS>此值时禁止实时做空"},
    "signal.realtime_trend_filter.wss_strong_bear": {"type": "float", "min": -1.0, "max": -0.1, "label": "WSS强看跌阈值", "desc": "WSS<此值时禁止实时做多"},

    # signal - 动态价格位置
    "signal.price_position.trending.max_long": {"type": "float", "min": 0.5, "max": 1.0, "label": "趋势市做多上限", "desc": "趋势行情中价格位置高于此值不做多"},
    "signal.price_position.trending.min_short": {"type": "float", "min": 0.0, "max": 0.5, "label": "趋势市做空下限", "desc": "趋势行情中价格位置低于此值不做空"},
    "signal.price_position.neutral.max_long": {"type": "float", "min": 0.5, "max": 1.0, "label": "中性市做多上限", "desc": "中性行情中价格位置高于此值不做多"},
    "signal.price_position.neutral.min_short": {"type": "float", "min": 0.0, "max": 0.5, "label": "中性市做空下限", "desc": "中性行情中价格位置低于此值不做空"},
    "signal.price_position.choppy.max_long": {"type": "float", "min": 0.5, "max": 1.0, "label": "震荡市做多上限", "desc": "震荡行情中价格位置高于此值不做多"},
    "signal.price_position.choppy.min_short": {"type": "float", "min": 0.0, "max": 0.5, "label": "震荡市做空下限", "desc": "震荡行情中价格位置低于此值不做空"},
    "global_max_exposure_pct": {"type": "float", "min": 0.05, "max": 0.5, "label": "全局仓位上限", "desc": "所有持仓总市值占净值的最大比例"},
    # trading - 交易窗口
    "trading.start_time": {"type": "time", "label": "允许入场开始(ET)", "desc": "美东时间，此时间后允许开新仓", "restart": True},
    "trading.end_time": {"type": "time", "label": "允许入场结束(ET)", "desc": "美东时间，此时间后不再开新仓", "restart": True},
    "trading.check_interval": {"type": "int", "min": 5, "max": 60, "label": "检测间隔(秒)", "desc": "主循环每隔N秒检测一次信号"},
    "trading.post_open_cooldown": {"type": "int", "min": 0, "max": 60, "label": "开盘冷却(分钟)", "desc": "开盘后等待N分钟再允许交易"},
    "trading.loss_cooldown": {"type": "int", "min": 1, "max": 20, "label": "基础亏损冷却", "desc": "连续亏损后暂停交易的次数"},

    # feishu - 通知
    "feishu.enabled": {"type": "bool", "label": "启用飞书推送", "desc": "开启交易信号和警报的飞书消息推送"},
    "feishu.open_id": {"type": "str", "label": "飞书Open ID", "desc": "接收消息的飞书用户Open ID"},

    # macro_sentiment - 宏观情绪
    "macro_sentiment.enabled": {"type": "bool", "label": "启用宏观情绪", "desc": "开启权重股期权数据分析（V5.2核心功能）"},
    "macro_sentiment.weight": {"type": "float", "min": 0.0, "max": 0.5, "label": "情绪权重", "desc": "宏观情绪在信号评分中的权重占比"},
    "macro_sentiment.significant_threshold_pct": {"type": "float", "min": 0.1, "max": 2.0, "label": "显著涨跌阈值", "desc": "权重股涨跌幅超此值视为显著变动"},
    "macro_sentiment.pcr_bull_threshold": {"type": "float", "min": 0.3, "max": 1.5, "label": "PCR看涨阈值", "desc": "Put/Call Ratio低于此值判定市场看涨（推荐0.8）"},
    "macro_sentiment.pcr_bear_threshold": {"type": "float", "min": 0.5, "max": 3.0, "label": "PCR看跌阈值", "desc": "Put/Call Ratio高于此值判定市场看跌（推荐1.0）"},
    "macro_sentiment.pcr_impact": {"type": "float", "min": 0.0, "max": 0.5, "label": "PCR修正幅度", "desc": "PCR对信号评分的最大修正百分比"},
    "macro_sentiment.concentration_impact": {"type": "float", "min": 1.0, "max": 2.0, "label": "集中度乘数", "desc": "多只权重股同向时的信号放大系数"},
    "macro_sentiment.wss_extreme": {"type": "float", "min": 0.1, "max": 0.8, "label": "WSS极端阈值", "desc": "加权情绪得分绝对值超此值判定极端"},
    "macro_sentiment.fetch_retries": {"type": "int", "min": 1, "max": 10, "label": "API重试次数", "desc": "获取权重股数据失败时的重试次数"},
    "macro_sentiment.fetch_retry_interval_sec": {"type": "int", "min": 5, "max": 120, "label": "重试间隔(秒)", "desc": "每次重试之间的等待秒数"},
    "macro_sentiment.weight_symbols_file": {"type": "str", "label": "权重文件路径", "desc": "权重股配置文件路径"},

    # risk - 加仓 & 动态仓位
    "risk.scale_in_enabled": {"type": "bool", "label": "启用分批入场", "desc": "盈利时自动加仓，分批建仓降低风险"},
    "risk.scale_in_pct": {"type": "float", "min": 1, "max": 10, "label": "加仓比例(%)", "desc": "每次加仓占原始仓位的百分比"},
    "risk.scale_in_threshold": {"type": "float", "min": 0.0005, "max": 0.01, "label": "加仓触发阈值", "desc": "正股盈利达此比例触发加仓", "display_pct": True},
    "risk.scale_in_window_min": {"type": "int", "min": 2, "max": 15, "label": "加仓窗口(分钟)", "desc": "两次加仓之间的最小间隔分钟数"},
    "risk.dynamic_order_pct_enabled": {"type": "bool", "label": "启用动态仓位", "desc": "根据近期盈亏动态调整仓位大小"},
    "risk.order_pct_win": {"type": "float", "min": 1, "max": 15, "label": "盈利时仓位(%)", "desc": "近期盈利时的仓位百分比"},
    "risk.order_pct_loss": {"type": "float", "min": 1, "max": 10, "label": "亏损时仓位(%)", "desc": "近期亏损时的仓位百分比（更保守）"},
    "risk.order_pct_profit_trigger": {"type": "float", "min": 0.01, "max": 0.10, "label": "仓位上调触发", "desc": "近N笔盈利比例达此值上调仓位"},
    "risk.order_pct_loss_trigger": {"type": "float", "min": 0.01, "max": 0.20, "label": "仓位下调触发", "desc": "近N笔亏损比例达此值下调仓位"},

    # risk - 方向一致性 & 冷却
    "risk.flip_cooldown_seconds": {"type": "int", "min": 30, "max": 600, "label": "翻转冷却(秒)", "desc": "反向开仓前的最小等待时间"},
    "risk.flip_strong_confirm": {"type": "int", "min": 2, "max": 8, "label": "翻转强确认数", "desc": "反向开仓需要的连续确认信号数量"},
    "risk.dir_loss_pos_decay": {"type": "float", "min": 0.1, "max": 1.0, "label": "方向亏损衰减", "desc": "连续亏损时仓位倍数的衰减系数"},
    "risk.dir_loss_min_mult": {"type": "float", "min": 0.1, "max": 0.5, "label": "方向亏损最小倍数", "desc": "连续亏损后仓位倍数的下限"},
    "risk.dir_consistency_lookback": {"type": "int", "min": 2, "max": 10, "label": "方向一致性回看", "desc": "检查近N笔交易的方向一致性"},
    "risk.max_dir_daily_losses": {"type": "int", "min": 1, "max": 10, "label": "单方向日亏损上限", "desc": "同方向当日最大亏损次数，达到后暂停该方向"},
    "risk.gold_session_cooldown_exempt": {"type": "bool", "label": "GOLD时段豁免冷却", "desc": "开启后13:00-15:50 ET自动清除冷却计时器"},
    "risk.close_spread_threshold": {"type": "float", "min": 5, "max": 50, "label": "平仓价差阈值(%)", "desc": "买卖价差超过此值跳过平仓（流动性保护）"},
    "risk.loss_cooldown_enhanced": {"type": "int", "min": 2, "max": 20, "label": "增强冷却次数", "desc": "连续亏损后需等待的冷却周期数"},

    # risk - 前置突破风控
    "risk.pre_breakout_stock_trail": {"type": "float", "min": 0.0003, "max": 0.005, "label": "预信号正股跟踪", "desc": "前置突破持仓的正股跟踪止损比例", "display_pct": True},
    "risk.pre_breakout_timeout_min": {"type": "int", "min": 2, "max": 15, "label": "预信号超时(分钟)", "desc": "前置突破持仓的最大持有分钟数"},
    "risk.pre_breakout_tp_activate": {"type": "float", "min": 0.10, "max": 1.00, "label": "预信号止盈激活", "desc": "前置突破盈利达此比例激活止盈", "display_pct": True},
    "risk.pre_breakout_tp_trail": {"type": "float", "min": 0.05, "max": 0.50, "label": "预信号止盈回撤", "desc": "激活后从峰值回撤此比例平仓", "display_pct": True},
    "risk.pre_breakout_pos_mult": {"type": "float", "min": 0.1, "max": 1.0, "label": "预信号仓位倍数", "desc": "前置突破仓位=标准仓位×此倍数"},

    # session_params - 分时段参数
    "session_params.high_session.vwap_check": {"type": "bool", "label": "HIGH时段VWAP", "desc": "开盘高波动时段(9:35-10:30)是否检查VWAP"},
    "session_params.high_session.shadow_ratio": {"type": "float", "min": 1.0, "max": 5.0, "label": "HIGH影线倍数", "desc": "高波动时段K线影线/实体的最小比值"},
    "session_params.high_session.vol_lower_mult": {"type": "float", "min": 0.3, "max": 2.0, "label": "HIGH量能下限", "desc": "高波动时段量能阈值乘数（降低要求）"},
    "session_params.mid_session.vwap_check": {"type": "bool", "label": "MID时段VWAP", "desc": "正常波动时段(10:30-14:00)是否检查VWAP"},
    "session_params.mid_session.shadow_ratio": {"type": "float", "min": 1.0, "max": 5.0, "label": "MID影线倍数", "desc": "正常时段K线影线/实体的最小比值"},
    "session_params.mid_session.vol_lower_mult": {"type": "float", "min": 0.3, "max": 2.0, "label": "MID量能下限", "desc": "正常时段量能阈值乘数（标准要求）"},
    "session_params.gold_session.vwap_check": {"type": "bool", "label": "GOLD时段VWAP", "desc": "尾盘黄金时段(14:00-15:50)是否检查VWAP"},
    "session_params.gold_session.shadow_ratio": {"type": "float", "min": 1.0, "max": 5.0, "label": "GOLD影线倍数", "desc": "黄金时段K线影线/实体的最小比值"},
    "session_params.gold_session.vol_lower_mult": {"type": "float", "min": 0.3, "max": 2.0, "label": "GOLD量能下限", "desc": "黄金时段量能阈值乘数（提高要求）"},

    # ===== PA-Strategy v1.1 子策略 =====
    "pa_strategy.enabled": {"type": "bool", "label": "启用PA子策略", "desc": "开启纯价格行为子策略（与主策略并行运行）"},
    # PA - 交易窗口
    "pa_strategy.trading.no_open_after": {"type": "time", "label": "PA截止入场(ET)", "desc": "美东时间，此时间后PA不再开新仓"},
    "pa_strategy.trading.force_close_0dte": {"type": "time", "label": "PA 0DTE强平(ET)", "desc": "美东时间，强制平仓所有0DTE持仓"},
    "pa_strategy.trading.force_close_all": {"type": "time", "label": "PA全部强平(ET)", "desc": "美东时间，强制平仓所有PA持仓"},
    "pa_strategy.trading.opening_extra_bars": {"type": "int", "min": 0, "max": 5, "label": "PA开盘额外确认", "desc": "开盘时段额外增加的确认K线数量"},
    # PA - 期权
    "pa_strategy.option.0dte_offset": {"type": "float", "min": 1.0, "max": 10.0, "label": "PA 0DTE偏移", "desc": "0DTE期权行权价偏移量"},
    "pa_strategy.option.1dte_offset": {"type": "float", "min": 1.0, "max": 10.0, "label": "PA 1DTE偏移", "desc": "1DTE期权行权价偏移量"},
    "pa_strategy.option.ask_markup_0dte": {"type": "float", "min": 0.0, "max": 0.5, "label": "PA 0DTE加价", "desc": "0DTE期权买入价加价比例"},
    "pa_strategy.option.ask_markup_1dte": {"type": "float", "min": 0.0, "max": 0.5, "label": "PA 1DTE加价", "desc": "1DTE期权买入价加价比例"},
    # PA - 信号
    "pa_strategy.signal.structure_lookback": {"type": "int", "min": 10, "max": 50, "label": "PA结构回看", "desc": "市场结构判定的回看K线数量"},
    "pa_strategy.signal.swing_lookback": {"type": "int", "min": 1, "max": 5, "label": "PA摆动回看", "desc": "摆动点判定的单侧K线数量"},
    "pa_strategy.signal.safe_distance_pct": {"type": "float", "min": 0.0005, "max": 0.005, "label": "PA安全距离", "desc": "价格距关键位的最小安全距离百分比"},
    "pa_strategy.signal.confirmation_bars_main": {"type": "int", "min": 0, "max": 3, "label": "PA主信号确认", "desc": "主信号需要的确认K线数量"},
    "pa_strategy.signal.confirmation_bars_reversal": {"type": "int", "min": 0, "max": 3, "label": "PA反转确认", "desc": "反转信号需要的确认K线数量"},
    "pa_strategy.signal.max_shadow_to_body_ratio": {"type": "float", "min": 0.5, "max": 3.0, "label": "PA影线/实体比", "desc": "K线影线与实体的最大比值"},
    "pa_strategy.signal.volume_mult_confirm": {"type": "float", "min": 0.5, "max": 3.0, "label": "PA量能倍数", "desc": "信号确认的成交量倍数阈值"},
    "pa_strategy.signal.stall_volume_ratio": {"type": "float", "min": 1.0, "max": 5.0, "label": "PA滞涨量比", "desc": "判定滞涨/滞跌的成交量倍数"},
    "pa_strategy.signal.min_amplitude": {"type": "float", "min": 0.0001, "max": 0.005, "label": "PA最小振幅", "desc": "低于此振幅暂停开仓"},
    # PA - 无量处理
    "pa_strategy.signal.low_volume_enabled": {"type": "bool", "label": "PA无量处理", "desc": "启用无量行情智能处理"},
    "pa_strategy.signal.low_volume_ratio": {"type": "float", "min": 0.3, "max": 0.9, "label": "PA无量阈值", "desc": "成交量低于均量此倍数判定为无量"},
    "pa_strategy.signal.low_volume_min_body_pct": {"type": "float", "min": 0.0005, "max": 0.005, "label": "PA无量最小实体", "desc": "无量信号的最小实体百分比"},
    "pa_strategy.signal.low_volume_extra_confirmation": {"type": "int", "min": 1, "max": 5, "label": "PA无量额外确认", "desc": "无量信号需要的额外确认K线数"},
    "pa_strategy.signal.low_volume_position_mult": {"type": "float", "min": 0.1, "max": 1.0, "label": "PA无量仓位倍数", "desc": "无量信号的仓位乘数"},
    "pa_strategy.signal.low_volume_time_stop_reduce": {"type": "float", "min": 0.3, "max": 1.0, "label": "PA无量时间缩减", "desc": "无量信号的时间止损缩减系数"},
    # PA - 风控
    "pa_strategy.risk.risk_per_trade_pct": {"type": "float", "min": 0.001, "max": 0.05, "label": "PA单笔风险", "desc": "每笔PA交易占总资金的风险百分比"},
    "pa_strategy.risk.max_0dte_trades": {"type": "int", "min": 1, "max": 10, "label": "PA 0DTE上限", "desc": "0DTE时段PA最大开仓次数"},
    "pa_strategy.risk.max_1dte_trades": {"type": "int", "min": 1, "max": 10, "label": "PA 1DTE上限", "desc": "1DTE时段PA最大开仓次数"},
    "pa_strategy.risk.max_reversal_per_day": {"type": "int", "min": 0, "max": 5, "label": "PA日反转上限", "desc": "每日PA反转信号最大触发次数"},
    "pa_strategy.risk.max_consecutive_loss_stop": {"type": "int", "min": 2, "max": 10, "label": "PA连亏暂停", "desc": "连续亏损N次后暂停PA子策略"},
    "pa_strategy.risk.time_stop_0dte_main": {"type": "int", "min": 3, "max": 30, "label": "PA 0DTE主止损(分)", "desc": "0DTE主信号时间止损分钟数"},
    "pa_strategy.risk.time_stop_0dte_aux": {"type": "int", "min": 5, "max": 40, "label": "PA 0DTE辅止损(分)", "desc": "0DTE辅助信号时间止损分钟数"},
    "pa_strategy.risk.time_stop_1dte_main": {"type": "int", "min": 10, "max": 60, "label": "PA 1DTE主止损(分)", "desc": "1DTE主信号时间止损分钟数"},
    "pa_strategy.risk.time_stop_1dte_aux": {"type": "int", "min": 15, "max": 80, "label": "PA 1DTE辅止损(分)", "desc": "1DTE辅助信号时间止损分钟数"},
    "pa_strategy.risk.trail_activate_0dte": {"type": "float", "min": 0.05, "max": 0.50, "label": "PA 0DTE跟踪激活", "desc": "0DTE跟踪止盈激活阈值"},
    "pa_strategy.risk.trail_drop_0dte": {"type": "float", "min": 0.0005, "max": 0.01, "label": "PA 0DTE跟踪回撤", "desc": "0DTE跟踪止盈回撤比例"},
    "pa_strategy.risk.trail_activate_1dte": {"type": "float", "min": 0.10, "max": 0.60, "label": "PA 1DTE跟踪激活", "desc": "1DTE跟踪止盈激活阈值"},
    "pa_strategy.risk.trail_drop_1dte": {"type": "float", "min": 0.001, "max": 0.02, "label": "PA 1DTE跟踪回撤", "desc": "1DTE跟踪止盈回撤比例"},
    "pa_strategy.risk.breakeven_active_0dte": {"type": "float", "min": 0.05, "max": 0.30, "label": "PA 0DTE保本", "desc": "0DTE保本止损激活阈值"},
    "pa_strategy.risk.breakeven_active_1dte": {"type": "float", "min": 0.10, "max": 0.40, "label": "PA 1DTE保本", "desc": "1DTE保本止损激活阈值"},
    "pa_strategy.risk.daily_loss_limit_pct": {"type": "float", "min": 0.01, "max": 0.10, "label": "PA日亏损熔断", "desc": "PA子策略当日亏损达总资金此比例停止交易"},
    "trend_iron_rule.enabled": {"type": "bool", "label": "启用IronRule", "desc": "开启纯价格行为趋势跟随策略"},
    "trend_iron_rule.swing_lookback": {"type": "int", "min": 1, "max": 5, "label": "摆动点回看", "desc": "摆动点检测前后比较K线根数"},
    "trend_iron_rule.key_level_touch_tolerance": {"type": "float", "min": 0.0005, "max": 0.005, "label": "关键位容差", "desc": "价格在关键位此比例内视为触碰"},
    "trend_iron_rule.key_level_test_count_min": {"type": "int", "min": 1, "max": 5, "label": "关键位最少测试", "desc": "测试次数达此值才算有效关键位"},
    "trend_iron_rule.key_level_max": {"type": "int", "min": 3, "max": 15, "label": "关键位最大数", "desc": "关键位列表最大保留数量"},
    "trend_iron_rule.volume_mult": {"type": "float", "min": 0.3, "max": 2.0, "label": "Iron量能倍数", "desc": "入场要求成交量达均量此倍数"},
    "trend_iron_rule.candle_signal.hammer_shadow_ratio": {"type": "float", "min": 1.0, "max": 5.0, "label": "锤子线影线比", "desc": "下影线/实体比达此值判定为锤子线"},
    "trend_iron_rule.candle_signal.engulfing_enabled": {"type": "bool", "label": "吞没形态", "desc": "启用吞没形态入场信号"},
    "trend_iron_rule.candle_signal.consecutive_bars": {"type": "int", "min": 2, "max": 4, "label": "连续K线数", "desc": "连续阳/阴线根数确认信号"},
    "trend_iron_rule.risk.risk_per_trade_pct": {"type": "float", "min": 0.005, "max": 0.05, "label": "Iron单笔风险(%)", "desc": "单笔交易占净值百分比"},
    "trend_iron_rule.risk.reward_risk_ratio": {"type": "float", "min": 1.5, "max": 5.0, "label": "Iron盈亏比", "desc": "目标盈亏比（止盈/止损）"},
    "trend_iron_rule.risk.daily_loss_limit_pct": {"type": "float", "min": 0.02, "max": 0.10, "label": "Iron日亏损熔断(%)", "desc": "日亏损达净值此比例停止交易"},
    "trend_iron_rule.risk.consecutive_loss_pause": {"type": "int", "min": 1, "max": 5, "label": "Iron连亏暂停", "desc": "连续亏损N笔后暂停交易"},
    "trend_iron_rule.risk.pause_minutes": {"type": "int", "min": 5, "max": 120, "label": "Iron暂停分钟", "desc": "连亏暂停的等待分钟数"},
    "trend_iron_rule.risk.max_trades_per_day": {"type": "int", "min": 1, "max": 30, "label": "Iron日最大交易", "desc": "每日最大交易次数"},
    # ===== Alpha v2: 蓄力-爆发双引擎 (v7.0) =====
    "alpha_v2.enable_two_stage_entry": {"type": "bool", "label": "启用双引擎", "desc": "开启Setup→Trigger双引擎架构（压缩检测+加速度触发），关闭则使用Legacy逻辑"},
    "alpha_v2.compression_threshold": {"type": "float", "min": 50.0, "max": 95.0, "label": "压缩评分阈值", "desc": "Compression Score > 此值进入Armed待命状态（回测推荐70）"},
    "alpha_v2.lead_score_min": {"type": "float", "min": 50.0, "max": 90.0, "label": "领先评分最低值", "desc": "Lead Score < 此值拒绝入场（回测推荐60）"},
    "alpha_v2.max_entry_percentile": {"type": "float", "min": 50.0, "max": 100.0, "label": "入场百分位上限", "desc": "Entry Percentile > 此值直接拒绝入场（防追高，建议85）"},
    "alpha_v2.trigger_acceleration_window": {"type": "int", "min": 2, "max": 5, "label": "加速度检测窗口", "desc": "V1连续递增次数（默认3）"},
    "alpha_v2.trigger_volume_burst_mult": {"type": "float", "min": 1.5, "max": 5.0, "label": "Tick量能爆发倍数", "desc": "当前Tick量 > 前N个Tick均量×此倍数判定爆发（默认3）"},
    "alpha_v2.trigger_cooldown_seconds": {"type": "int", "min": 10, "max": 120, "label": "触发冷却(秒)", "desc": "同方向两次触发间的最小间隔（默认30秒）"},
    "alpha_v2.entry_percentile_warning_threshold": {"type": "float", "min": 0.5, "max": 0.95, "label": "入场百分位告警", "desc": "Entry Percentile均值 > 此值时触发告警（默认0.75）"},
    "alpha_v2.fallback_mode": {"type": "str", "label": "回滚模式", "desc": "legacy=仅旧逻辑 | alpha_v2=仅新逻辑 | dual=双轨对照", "readonly": False},
    "alpha_v2.alpha_position_mult": {"type": "float", "min": 0.1, "max": 1.0, "label": "新逻辑仓位倍数", "desc": "新逻辑仓位 = 标准仓位 × 此倍数（默认0.5=半仓保护净值）"},
    "alpha_v2.missed_opportunity_window_min": {"type": "int", "min": 1, "max": 15, "label": "错失机会窗口(分)", "desc": "N分钟内涨幅超阈值且未开仓记为错失（默认5）"},
    "alpha_v2.missed_opportunity_threshold_pct": {"type": "float", "min": 0.001, "max": 0.01, "label": "错失机会阈值", "desc": "价格变动达此比例且未开仓视为错失机会"},

    # ===== [DIAG OPT] 7月2日诊断优化新增参数 =====
    "risk.time_stop_enabled": {"type": "bool", "label": "时间止损开关", "desc": "启用后持仓≥N分钟+浮亏≥阈值时强制平仓，替代原三阶段超时"},
    "risk.time_stop_minutes": {"type": "int", "min": 1, "max": 5, "label": "时间止损分钟", "desc": "持仓超过此分钟数且浮亏超阈值时触发时间止损"},
    "risk.time_stop_loss_pct": {"type": "float", "min": -0.20, "max": -0.05, "label": "时间止损浮亏(%)", "desc": "时间止损的浮亏触发阈值(负数)"},
    "risk.hard_timeout_minutes": {"type": "int", "min": 3, "max": 15, "label": "硬超时分钟", "desc": "持仓超过此分钟数无论盈亏强制平仓"},
    "risk.trend_force_close_enabled": {"type": "bool", "label": "趋势强制平仓", "desc": "趋势判定变化时自动平仓逆势持仓(CALL在下跌/ PUT在上涨)"},
    "risk.max_trade_loss_pct": {"type": "float", "min": 0.005, "max": 0.05, "label": "单笔亏损上限(%)", "desc": "单笔最大可能亏损占净值比例，超限自动缩减合约"},
    "risk.rapid_tp_enabled": {"type": "bool", "label": "快速止盈总开关", "desc": "启用增强型快速止盈(脉冲+多阶段窗口+峰值回撤)"},
    "risk.stage2_enabled": {"type": "bool", "label": "阶段2止盈", "desc": "启用持仓2~4分钟窗口止盈"},
    "risk.stage2_threshold_pct": {"type": "int", "min": 10, "max": 40, "label": "阶段2止盈阈值(%)", "desc": "持仓2~4分钟时浮盈达此值触发止盈"},
    "risk.stage3_enabled": {"type": "bool", "label": "阶段3止盈", "desc": "启用持仓4~6分钟窗口止盈"},
    "risk.stage3_threshold_pct": {"type": "int", "min": 5, "max": 30, "label": "阶段3止盈阈值(%)", "desc": "持仓4~6分钟时浮盈达此值触发止盈"},
    "risk.pulse_tp_enabled": {"type": "bool", "label": "脉冲止盈", "desc": "启用1分钟内浮盈暴增检测，优先级最高"},
    "risk.pulse_tp_pct": {"type": "int", "min": 15, "max": 60, "label": "脉冲止盈阈值(%)", "desc": "1分钟内浮盈增量达此值触发脉冲止盈"},
    "risk.trail_tp_enabled": {"type": "bool", "label": "回撤止盈", "desc": "启用峰值回撤止盈，防止大盈利回吐"},
    "risk.trail_activate_pct": {"type": "int", "min": 20, "max": 80, "label": "回撤止盈激活(%)", "desc": "浮盈达到此值后开始跟踪峰值回撤"},
    "risk.trail_drop_pct": {"type": "int", "min": 5, "max": 40, "label": "回撤止盈触发(%)", "desc": "从峰值回撤此百分点时触发止盈"},
    "risk.rapid_tp_verification_enabled": {"type": "bool", "label": "二次报价验证", "desc": "快速止盈触发前用quote API重新验证浮盈，防Tick过时误触发"},
}


# ===== 参数分组元数据（用于前端分组展示）=====
PARAM_GROUPS = {
    "signal_basic": {"label": "📡 基础信号", "keys": ["signal.symbol", "signal.rsi_period", "signal.rsi_overbought", "signal.rsi_oversold", "signal.lookback", "signal.lookback_accel", "signal.vol_mult", "signal.min_body", "signal.max_gap", "signal.pullback_confirm", "signal.max_vwap_deviation", "signal.trend_filter_enabled"]},
    "signal_reversal": {"label": "🔄 衰竭反转", "keys": ["signal.reversal_drop", "signal.reversal_bounce", "signal.reversal_enhanced_enabled", "signal.reversal_vwap_band", "signal.reversal_vol_panic_mult", "signal.reversal_vol_min_atr_pct", "signal.reversal_rsi_low", "signal.reversal_rsi_high"]},
    "signal_prebreakout": {"label": "🎯 前置突破", "keys": ["signal.pre_breakout_enabled", "signal.pre_breakout_gold_only", "signal.pre_breakout_lookback_trending", "signal.pre_breakout_lookback_default", "signal.pre_breakout_vol_mult", "signal.pre_breakout_max_gap", "signal.pre_breakout_rsi_ob", "signal.pre_breakout_rsi_os", "signal.pre_breakout_max_daily", "signal.pre_breakout_max_price_pos", "signal.pre_breakout_min_price_pos"]},
    "signal_micro": {"label": "📊 微状态 & 评分", "keys": ["signal.micro_regime_enabled", "signal.micro_regime_slope_threshold", "signal.micro_regime_vol_shock", "signal.micro_regime_vol_surge", "signal.micro_regime_vol_contraction", "signal.micro_regime_mid_term_bars", "signal.micro_regime_mid_term_slope", "signal.min_signal_score", "signal.min_signal_score_call", "signal.min_signal_score_put", "signal.sentiment_filter_enabled", "signal.rsi_normal_limit_long", "signal.rsi_normal_limit_short", "signal.rsi_strong_limit_long", "signal.rsi_strong_limit_short", "signal.realtime_trigger_enabled", "signal.realtime_cooldown_seconds", "signal.realtime_min_trigger_pct", "signal.realtime_trend_filter.enabled", "signal.realtime_trend_filter.wss_strong_bull", "signal.realtime_trend_filter.wss_strong_bear", "signal.price_position.trending.max_long", "signal.price_position.trending.min_short", "signal.price_position.neutral.max_long", "signal.price_position.neutral.min_short", "signal.price_position.choppy.max_long", "signal.price_position.choppy.min_short"]},
    "risk_basic": {"label": "💰 资金风控", "keys": ["risk.capital", "risk.order_pct", "risk.contract_multiplier", "risk.option_offset", "risk.global_max_exposure_pct", "global_max_exposure_pct", "risk.max_trades"]},
    "risk_stop": {"label": "🛡️ 止损止盈", "keys": ["risk.sl", "risk.tp", "risk.tp_partial_pct", "risk.tp_trail_drop", "risk.realtime_stop_loss_pct", "risk.hard_stop_pct", "risk.daily_limit", "risk.use_price_action_stop", "risk.price_action_timeout_min", "risk.price_action_floor_pct", "risk.rapid_tp_pct", "risk.rapid_tp_enabled", "risk.stage2_enabled", "risk.stage2_threshold_pct", "risk.stage3_enabled", "risk.stage3_threshold_pct", "risk.pulse_tp_enabled", "risk.pulse_tp_pct", "risk.trail_tp_enabled", "risk.trail_activate_pct", "risk.trail_drop_pct", "risk.rapid_tp_verification_enabled"]},
    "risk_trail": {"label": "⏱️ 跟踪止损 & 超时", "keys": ["risk.stock_trail_pct", "risk.trail_activate", "risk.trail_drop", "risk.stock_stop_loss_trending", "risk.stock_stop_loss_choppy", "risk.stock_stop_loss_neutral", "risk.timeout_stage1_bars", "risk.timeout_stage1_min", "risk.timeout_stage2_bars", "risk.timeout_stage2_min", "risk.timeout_stage3_bars", "risk.time_stop_enabled", "risk.time_stop_minutes", "risk.time_stop_loss_pct", "risk.hard_timeout_minutes"]},
    "risk_enhanced": {"label": "🔧 诊断优化增强", "keys": ["risk.trend_force_close_enabled", "risk.max_trade_loss_pct"]},
    "risk_scale": {"label": "🔀 加仓 & 动态仓位", "keys": ["risk.scale_in_enabled", "risk.scale_in_pct", "risk.scale_in_threshold", "risk.scale_in_window_min", "risk.dynamic_order_pct_enabled", "risk.order_pct_win", "risk.order_pct_loss", "risk.order_pct_profit_trigger", "risk.order_pct_loss_trigger"]},
    "risk_dir": {"label": "🔁 方向一致性 & 冷却", "keys": ["risk.flip_cooldown_seconds", "risk.flip_strong_confirm", "risk.dir_loss_pos_decay", "risk.dir_loss_min_mult", "risk.dir_consistency_lookback", "risk.max_dir_daily_losses", "risk.gold_session_cooldown_exempt", "risk.close_spread_threshold", "risk.loss_cooldown_enhanced"]},
    "risk_prebreakout": {"label": "📈 预信号风控", "keys": ["risk.pre_breakout_stock_trail", "risk.pre_breakout_timeout_min", "risk.pre_breakout_tp_activate", "risk.pre_breakout_tp_trail", "risk.pre_breakout_pos_mult"]},
    "trading": {"label": "⏰ 交易窗口", "keys": ["trading.start_time", "trading.end_time", "trading.check_interval", "trading.post_open_cooldown", "trading.loss_cooldown"]},
    "macro": {"label": "🌐 宏观情绪", "keys": ["macro_sentiment.enabled", "macro_sentiment.weight", "macro_sentiment.significant_threshold_pct", "macro_sentiment.pcr_bull_threshold", "macro_sentiment.pcr_bear_threshold", "macro_sentiment.pcr_impact", "macro_sentiment.concentration_impact", "macro_sentiment.wss_extreme", "macro_sentiment.fetch_retries", "macro_sentiment.fetch_retry_interval_sec", "macro_sentiment.weight_symbols_file"]},
    "session": {"label": "📊 分时段参数", "keys": ["session_params.high_session.vwap_check", "session_params.high_session.shadow_ratio", "session_params.high_session.vol_lower_mult", "session_params.mid_session.vwap_check", "session_params.mid_session.shadow_ratio", "session_params.mid_session.vol_lower_mult", "session_params.gold_session.vwap_check", "session_params.gold_session.shadow_ratio", "session_params.gold_session.vol_lower_mult"]},
    "feishu": {"label": "📱 通知", "keys": ["feishu.enabled", "feishu.open_id"]},
    "pa_basic": {"label": "🎯 PA子策略 - 开关", "keys": ["pa_strategy.enabled"]},
    "pa_trading": {"label": "🎯 PA子策略 - 交易窗口", "keys": ["pa_strategy.trading.no_open_after", "pa_strategy.trading.force_close_0dte", "pa_strategy.trading.force_close_all", "pa_strategy.trading.opening_extra_bars"]},
    "pa_option": {"label": "🎯 PA子策略 - 期权", "keys": ["pa_strategy.option.0dte_offset", "pa_strategy.option.1dte_offset", "pa_strategy.option.ask_markup_0dte", "pa_strategy.option.ask_markup_1dte"]},
    "pa_signal": {"label": "🎯 PA子策略 - 信号", "keys": ["pa_strategy.signal.structure_lookback", "pa_strategy.signal.swing_lookback", "pa_strategy.signal.safe_distance_pct", "pa_strategy.signal.confirmation_bars_main", "pa_strategy.signal.confirmation_bars_reversal", "pa_strategy.signal.max_shadow_to_body_ratio", "pa_strategy.signal.volume_mult_confirm", "pa_strategy.signal.stall_volume_ratio", "pa_strategy.signal.min_amplitude"]},
    "pa_low_vol": {"label": "🎯 PA子策略 - 无量处理", "keys": ["pa_strategy.signal.low_volume_enabled", "pa_strategy.signal.low_volume_ratio", "pa_strategy.signal.low_volume_min_body_pct", "pa_strategy.signal.low_volume_extra_confirmation", "pa_strategy.signal.low_volume_position_mult", "pa_strategy.signal.low_volume_time_stop_reduce"]},
    "pa_risk": {"label": "🎯 PA子策略 - 风控", "keys": ["pa_strategy.risk.risk_per_trade_pct", "pa_strategy.risk.max_0dte_trades", "pa_strategy.risk.max_1dte_trades", "pa_strategy.risk.max_reversal_per_day", "pa_strategy.risk.max_consecutive_loss_stop", "pa_strategy.risk.daily_loss_limit_pct"]},
    "pa_time_exit": {"label": "🎯 PA子策略 - 时间止损", "keys": ["pa_strategy.risk.time_stop_0dte_main", "pa_strategy.risk.time_stop_0dte_aux", "pa_strategy.risk.time_stop_1dte_main", "pa_strategy.risk.time_stop_1dte_aux"]},
    "pa_trail": {"label": "🎯 PA子策略 - 跟踪止盈", "keys": ["pa_strategy.risk.trail_activate_0dte", "pa_strategy.risk.trail_drop_0dte", "pa_strategy.risk.trail_activate_1dte", "pa_strategy.risk.trail_drop_1dte", "pa_strategy.risk.breakeven_active_0dte", "pa_strategy.risk.breakeven_active_1dte"]},
    "iron_rule": {"label": "?? IronRule纯价格行为", "keys": ["trend_iron_rule.enabled", "trend_iron_rule.swing_lookback", "trend_iron_rule.key_level_touch_tolerance", "trend_iron_rule.key_level_test_count_min", "trend_iron_rule.key_level_max", "trend_iron_rule.volume_mult", "trend_iron_rule.candle_signal.hammer_shadow_ratio", "trend_iron_rule.candle_signal.engulfing_enabled", "trend_iron_rule.candle_signal.consecutive_bars", "trend_iron_rule.risk.risk_per_trade_pct", "trend_iron_rule.risk.reward_risk_ratio", "trend_iron_rule.risk.daily_loss_limit_pct", "trend_iron_rule.risk.consecutive_loss_pause", "trend_iron_rule.risk.pause_minutes", "trend_iron_rule.risk.max_trades_per_day"]},
    "alpha_v2": {"label": "🧬 Alpha v2 蓄力-爆发", "keys": ["alpha_v2.enable_two_stage_entry", "alpha_v2.compression_threshold", "alpha_v2.lead_score_min", "alpha_v2.max_entry_percentile", "alpha_v2.trigger_acceleration_window", "alpha_v2.trigger_volume_burst_mult", "alpha_v2.trigger_cooldown_seconds", "alpha_v2.entry_percentile_warning_threshold", "alpha_v2.fallback_mode", "alpha_v2.alpha_position_mult", "alpha_v2.missed_opportunity_window_min", "alpha_v2.missed_opportunity_threshold_pct"]},
}


# ===== 参数验证函数 =====
def validate_config(data: dict) -> list:
    """
    递归验证参数类型和范围。
    返回错误列表，空列表=验证通过。
    """
    errors = []

    def _flatten(d, prefix=''):
        for k, v in d.items():
            full_key = f"{prefix}{k}" if not prefix else f"{prefix}.{k}"
            if isinstance(v, dict):
                yield from _flatten(v, full_key)
            else:
                yield full_key, v

    for full_key, value in _flatten(data):
        if full_key.startswith('_'):
            continue
        meta = PARAM_TYPES.get(full_key)
        if not meta:
            continue  # 未注册的key允许通过（向后兼容）
        # Bug fix: null 检查
        if value is None:
            errors.append(f"{full_key}: 值不能为 null")
            continue
        expected_type = meta.get('type', 'str')
        if expected_type == 'int':
            if not isinstance(value, int) or isinstance(value, bool):
                errors.append(f"{full_key}: 期望整数，收到 {type(value).__name__} ({value})")
                continue
        elif expected_type == 'float':
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                errors.append(f"{full_key}: 期望数值，收到 {type(value).__name__} ({value})")
                continue
        elif expected_type == 'bool':
            if not isinstance(value, bool):
                errors.append(f"{full_key}: 期望布尔值，收到 {type(value).__name__} ({value})")
                continue
        elif expected_type == 'str':
            if not isinstance(value, str):
                errors.append(f"{full_key}: 期望字符串，收到 {type(value).__name__} ({value})")
                continue
        elif expected_type == 'time':
            if not isinstance(value, str):
                errors.append(f"{full_key}: 期望时间字符串(HH:MM)，收到 {type(value).__name__}")
                continue
            if not re.match(r'^\d{2}:\d{2}$', value):
                errors.append(f"{full_key}: 时间格式错误 '{value}'，期望 HH:MM")
                continue
        if 'min' in meta and isinstance(value, (int, float)) and not isinstance(value, bool):
            if value < meta['min']:
                errors.append(f"{full_key}: {value} < 最小值 {meta['min']}")
        if 'max' in meta and isinstance(value, (int, float)) and not isinstance(value, bool):
            if value > meta['max']:
                errors.append(f"{full_key}: {value} > 最大值 {meta['max']}")
    return errors


class ConfigManager:
    """配置管理器 - 单例模式"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._config = {}
        self._observers = []  # 配置变更回调
        self.load()

    def load(self):
        """从 settings.json 加载配置"""
        if SETTINGS_FILE.exists():
            try:
                with open(SETTINGS_FILE, 'r', encoding='utf-8-sig') as f:
                    self._config = json.load(f)
                # 合并默认值（新字段自动补全）
                self._merge_defaults(self._config, DEFAULT_CONFIG)
            except (json.JSONDecodeError, Exception) as e:
                print(f"[Config] settings.json 读取失败: {e}, 使用默认配置")
                self._config = self._copy_default()
        else:
            self._config = self._copy_default()
            self.save()

    def reload(self):
        """强制从磁盘重新加载配置（用于热重载场景）"""
        self._config = {}
        self.load()

    def _merge_defaults(self, loaded, defaults):
        """递归合并默认值，保留用户已修改的"""
        for key, val in defaults.items():
            if key.startswith('_'):
                loaded[key] = val
                continue
            if key not in loaded:
                loaded[key] = val
            elif isinstance(val, dict) and isinstance(loaded[key], dict):
                self._merge_defaults(loaded[key], val)

    def _copy_default(self):
        """深拷贝默认配置"""
        return json.loads(json.dumps(DEFAULT_CONFIG))

    def save(self):
        """保存配置到 settings.json"""
        self._config['_last_modified'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        # 原子写入
        tmp = SETTINGS_FILE.with_suffix('.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self._config, f, indent=2, ensure_ascii=False)
        tmp.replace(SETTINGS_FILE)

    def backup(self):
        """备份当前配置"""
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        dst = BACKUP_DIR / f"settings_{ts}.json"
        shutil.copy2(SETTINGS_FILE, dst)
        return str(dst)

    def get(self, group, key, default=None):
        """获取配置值: config.get('signal', 'rsi_period')"""
        g = self._config.get(group, {})
        return g.get(key, default)

    def get_all(self, group=None):
        """获取整组或全部配置"""
        if group:
            return self._config.get(group, {})
        return self._config

    def set(self, group, key, value):
        """设置配置值"""
        if group not in self._config:
            self._config[group] = {}
        self._config[group][key] = value

    def set_group(self, group, values: dict):
        """批量设置整组配置"""
        self._config[group] = values

    def get_flat(self):
        """获取扁平化的 CONFIG dict（兼容 live_trader.py 的 CONFIG 格式）"""
        flat = {}
        for group in ['signal', 'risk', 'trading', 'feishu']:
            group_data = self._config.get(group, {})
            for k, v in group_data.items():
                flat[k] = v
        # macro_sentiment 保留为嵌套 dict（live_trader.py 用 cfg.get('macro_sentiment', {}) 访问）
        flat['macro_sentiment'] = self._config.get('macro_sentiment', {})
        # V5.3: 包含顶层非分组键
        for k, v in self._config.items():
            if not k.startswith('_') and k not in ('signal', 'risk', 'trading', 'feishu', 'macro_sentiment'):
                flat[k] = v
        return flat

    def reset_to_default(self, group=None):
        """重置为默认值"""
        if group:
            self._config[group] = json.loads(json.dumps(DEFAULT_CONFIG.get(group, {})))
        else:
            self._config = self._copy_default()
        self.save()

    def notify_change(self):
        """通知所有观察者配置已变更"""
        for cb in self._observers:
            try:
                cb(self._config)
            except Exception as e:
                print(f"[Config] 观察者回调异常: {e}")

    def add_observer(self, callback):
        """添加配置变更观察者"""
        self._observers.append(callback)

    # ===== .env 密钥管理 =====
    @staticmethod
    def load_env():
        """加载 .env 文件"""
        env = {}
        if ENV_FILE.exists():
            with open(ENV_FILE, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith('#') and '=' in line:
                        k, v = line.split('=', 1)
                        env[k.strip()] = v.strip()
        return env

    @staticmethod
    def save_env(env_dict: dict):
        """保存 .env 文件"""
        ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        for k, v in env_dict.items():
            lines.append(f"{k}={v}")
        tmp = ENV_FILE.with_suffix('.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        tmp.replace(ENV_FILE)

    @staticmethod
    def has_env_keys():
        """检查 .env 是否已配置密钥"""
        env = ConfigManager.load_env()
        return bool(env.get('LONGPORT_APP_KEY') and env.get('LONGPORT_ACCESS_TOKEN'))


# ===== 便捷函数 =====
def get_config():
    """获取配置管理器实例"""
    return ConfigManager()


def get_flat_config():
    """获取扁平配置（兼容 CONFIG 格式），每次强制从磁盘重新加载"""
    cm = ConfigManager()
    cm.reload()
    return cm.get_flat()
