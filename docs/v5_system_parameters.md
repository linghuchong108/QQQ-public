# QQQ Trading System v5 全参数详解

> 最后更新: 2026-06-26 (v6.5)  
> 配置文件: `settings.json`（主配置）、`.env`（密钥）、`option_chain_analytics/config.yaml`（期权链分析）  
> 管理模块: `config_manager.py`（含类型校验、默认值、GUI分组）

---

## 目录

1. [信号参数 (signal)](#1-信号参数-signal)
2. [价格位置过滤 (price_position)](#2-价格位置过滤-price_position)
3. [风控参数 (risk)](#3-风控参数-risk)
4. [交易窗口 (trading)](#4-交易窗口-trading)
5. [飞书通知 (feishu)](#5-飞书通知-feishu)
6. [宏观情绪 (macro_sentiment)](#6-宏观情绪-macro_sentiment)
7. [全局仓位控制](#7-全局仓位控制)
8. [分时段参数 (session_params)](#8-分时段参数-session_params)
9. [PA子策略 (pa_strategy)](#9-pa子策略-pa_strategy)
10. [环境变量 (.env)](#10-环境变量-env)
11. [期权链分析 (config.yaml)](#11-期权链分析-configyaml)
12. [信号评分体系](#12-信号评分体系)
13. [市场状态自适应](#13-市场状态自适应)

---

## 1. 信号参数 (signal)

信号模块是系统的核心，决定了何时触发交易信号。

### 1.1 基础信号

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `signal.symbol` | str | `QQQ.US` | `QQQ.US` | — | 交易标的代码（只读） |
| `signal.rsi_period` | int | 14 | 14 | 5~50 | RSI指标计算周期。越大越平滑，越小越灵敏 |
| `signal.rsi_overbought` | int | 75 | 80 | 60~90 | RSI超买线。高于此值抑制做多信号 |
| `signal.rsi_oversold` | int | 25 | 30 | 10~40 | RSI超卖线。低于此值抑制做空信号 |
| `signal.lookback` | int | 3 | 2 | 2~10 | Classic突破策略回看K线根数 |
| `signal.lookback_accel` | int | 2 | 2 | 1~5 | Accelerated突破策略回看K线根数，比Classic更短 |
| `signal.vol_mult` | float | 0.8 | 0.4 | 0.3~3.0 | 量能倍数阈值。当前成交量需达到均量的此倍数才确认突破 |
| `signal.min_body` | float | 0.0003 | 0.00015 | 0.0001~0.01 | 最小K线实体比例（实体/收盘价），过滤十字星 |
| `signal.max_gap` | float | 0.002 | 0.005 | 0.001~0.02 | 最大跳空幅度。相邻K线跳空超过此比例则跳过信号 |
| `signal.pullback_confirm` | bool | False | False | — | 突破后是否需要回踩支撑/阻力位再入场 |
| `signal.max_vwap_deviation` | float | — | 0.003 | 0.001~0.01 | 价格偏离VWAP的最大允许比例 |
| `signal.trend_filter_enabled` | bool | True | True | — | 趋势方向过滤开关。启用后只做顺势方向 |
| `signal.symbol` | str | `QQQ.US` | `QQQ.US` | — | 交易标的代码（只读） |

### 1.2 信号评分与RSI限制

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `signal.min_signal_score` | int | 60 | 60 | 0~100 | 最低信号评分。综合评分低于此值不开仓（0=最宽松） |
| `signal.min_signal_score_call` | int | 70 | 70 | 0~100 | CALL信号最低评分。宏观看空时需更高分数 |
| `signal.min_signal_score_put` | int | 50 | 50 | 0~100 | PUT信号最低评分。宏观看空时可降低 |
| `signal.sentiment_filter_enabled` | bool | False | False | — | 期权隐含波动率方向过滤（需数据源支持） |
| `signal.rsi_normal_limit_long` | int | 75 | 75 | 50~80 | 常规行情下RSI高于此值不做多 |
| `signal.rsi_normal_limit_short` | int | 40 | 40 | 20~50 | 常规行情下RSI低于此值不做空 |
| `signal.rsi_strong_limit_long` | int | 90 | 90 | 60~90 | 强趋势中RSI做多上限（更宽松） |
| `signal.rsi_strong_limit_short` | int | 35 | 35 | 10~40 | 强趋势中RSI做空下限（更宽松） |
| `signal.realtime_trigger_enabled` | bool | False | true | — | 基于实时tick价格的信号触发（不等K线收盘） |
| `signal.realtime_cooldown_seconds` | int | 30 | 30 | 10~120 | 实时触发后的冷却秒数，防止连续触发 |
| `signal.realtime_min_trigger_pct` | float | — | 0.0008 | 0.0003~0.005 | 实时触发最小幅度。价格回撤/反弹必须≥此值才触发，过滤微波动噪声 |
| `signal.realtime_trend_filter.enabled` | bool | — | true | — | 实时触发WSS趋势过滤。启用后禁止逆势开仓 |
| `signal.realtime_trend_filter.wss_strong_bull` | float | — | 0.5 | 0.1~1.0 | WSS强看涨阈值。WSS>此值时禁止实时做空 |
| `signal.realtime_trend_filter.wss_strong_bear` | float | — | -0.5 | -1.0~-0.1 | WSS强看跌阈值。WSS<此值时禁止实时做多 |

### 1.3 衰竭反转

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `signal.reversal_drop` | float | 0.002 | 0.0012 | 0.001~0.01 | 从高点下跌此比例触发衰竭判定 |
| `signal.reversal_bounce` | float | 0.001 | 0.0006 | 0.0005~0.005 | 跌后反弹实体需达此比例确认反转 |
| `signal.reversal_enhanced_enabled` | bool | True | true | — | 启用v6.4增强反转逻辑（结合VWAP+量能+RSI） |
| `signal.reversal_vwap_band` | float | 0.001 | — | 0.0003~0.005 | 反转VWAP带宽。价格在此比例内视为触碰VWAP带 |
| `signal.reversal_vol_panic_mult` | float | 2.0 | — | 1.0~5.0 | 恐慌量能倍数。成交量达到均量此倍数判定为恐慌放量 |
| `signal.reversal_vol_min_atr_pct` | float | 0.003 | — | 0.001~0.01 | 最小ATR比例。ATR/价格需达此比例才允许反转入场 |
| `signal.reversal_rsi_low` | int | 35 | — | 20~50 | RSI低于此值且触发反弹条件时做多 |
| `signal.reversal_rsi_high` | int | 65 | — | 50~80 | RSI高于此值且触发回落条件时做空 |

### 1.4 前置突破（Pre-Breakout）

在K线确认前提前入场，捕捉更多行情。风控较标准突破更严格。

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `signal.pre_breakout_enabled` | bool | True | false | — | 启用前置突破信号 |
| `signal.pre_breakout_gold_only` | bool | True | true | — | **v6.5新增** 前置信号仅GOLD时段(13:00+ ET)触发，利用尾盘趋势惯性提高胜率 |
| `signal.pre_breakout_lookback_trending` | int | 2 | 2 | 1~5 | 趋势行情中前置突破的回看K线根数 |
| `signal.pre_breakout_lookback_default` | int | 3 | 3 | 2~8 | 震荡行情中前置突破的回看K线根数 |
| `signal.pre_breakout_vol_mult` | float | 1.5 | 0.8 | 0.5~3.0 | 前置突破要求的量能倍数，比标准突破更严格 |
| `signal.pre_breakout_max_gap` | float | 0.002 | 0.004 | 0.001~0.01 | 前置突破允许的最大跳空幅度 |
| `signal.pre_breakout_max_daily` | int | 5 | 10 | 1~10 | 每日前置突破信号最大触发次数 |
| `signal.pre_breakout_max_price_pos` | float | — | 0.85 | 0.5~1.0 | 前置做多位置上限。价格位置>此值不做多，防止追高 |
| `signal.pre_breakout_min_price_pos` | float | — | 0.15 | 0.0~0.5 | 前置做空位置下限。价格位置<此值不做空，防止追低 |

### 1.5 微状态（Micro-Regime）

5分钟微状态检测器，快速响应市场波动和方向变化。

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `signal.micro_regime_enabled` | bool | True | true | — | 启用市场微结构状态检测 |
| `signal.micro_regime_slope_threshold` | float | 0.0001 | — | 0.00005~0.001 | 均线斜率绝对值高于此值判定为趋势市 |
| `signal.micro_regime_vol_shock` | float | 1.2 | — | 0.8~2.0 | 量能冲击阈值。成交量突然放大到均量此倍数 |
| `signal.micro_regime_vol_surge` | float | 1.3 | — | 1.0~3.0 | 量能暴增阈值。成交量持续放大到均量此倍数 |
| `signal.micro_regime_vol_contraction` | float | 0.8 | — | 0.3~1.0 | 量能萎缩阈值。成交量低于均量此倍数 |
| `signal.micro_regime_mid_term_bars` | int | — | 15 | 8~30 | 中期趋势确认K线数（15根=15分钟） |
| `signal.micro_regime_mid_term_slope` | float | — | 0.0005 | 0.0001~0.002 | 中期趋势斜率阈值。15根K线斜率超此值强制判定为trending |

### 1.6 慢趋势自适应 (slow_trend)

独立于主信号的慢趋势检测子系统，用于捕捉持续性趋势行情。

#### 1.6.1 检测参数 (slow_trend.detection)

| 参数名 | 类型 | 当前值 | 说明 |
|--------|------|--------|------|
| `slow_trend.enabled` | bool | true | 慢趋势子系统开关 |
| `slow_trend.detection.min_consecutive_bars` | int | 2 | 最少连续同向K线数 |
| `slow_trend.detection.min_total_move_pct` | float | 0.001 | 最小累计涨跌幅(0.1%) |
| `slow_trend.detection.max_total_move_pct` | float | 0.02 | 最大累计涨跌幅(2%)，超过判定为急涨急跌 |
| `slow_trend.detection.max_opposite_bars` | int | 2 | 最大反向K线数（容忍回调） |
| `slow_trend.detection.vwap_check_enabled` | bool | true | 是否检查VWAP一致性 |
| `slow_trend.detection.max_distance_from_extreme` | float | 0.005 | 距离日内极值的最大偏离 |
| `slow_trend.detection.min_active_minutes` | int | 3 | 最少激活分钟数 |

#### 1.6.2 入场参数 (slow_trend.entry)

| 参数名 | 类型 | 当前值 | 说明 |
|--------|------|--------|------|
| `slow_trend.entry.consecutive_close_bars` | int | 2 | 连续收盘同向的K线数 |
| `slow_trend.entry.volume_mult` | float | 0.15 | 量能倍数（慢趋势量能要求低） |
| `slow_trend.entry.max_shadow_to_body_ratio` | float | 3.5 | 最大影线/实体比 |
| `slow_trend.entry.min_body_pct` | float | 0.00003 | 最小实体百分比 |
| `slow_trend.entry.rsi_limit_long` | int | 80 | 做多RSI上限 |
| `slow_trend.entry.rsi_limit_short` | int | 25 | 做空RSI下限 |
| `slow_trend.entry.preloaded_pass_required` | int | 1 | 预加载滤镜通过数要求 |
| `slow_trend.entry.bypass_score_check` | bool | true | 是否跳过信号评分检查 |

#### 1.6.3 风控参数 (slow_trend.risk)

| 参数名 | 类型 | 当前值 | 说明 |
|--------|------|--------|------|
| `slow_trend.risk.position_mult` | float | 0.5 | 仓位倍数（标准仓位×此值） |
| `slow_trend.risk.defense_bar_offset` | int | 2 | 防御K线偏移（止损参考K线） |
| `slow_trend.risk.hard_stop_pct` | float | 0.2 | 硬止损百分比(20%) |
| `slow_trend.risk.time_stop_minutes` | int | 10 | 时间止损分钟数 |
| `slow_trend.risk.trail_activate_pct` | float | 0.12 | 跟踪止损激活阈值(12%) |
| `slow_trend.risk.breakeven_active_pct` | float | 0.05 | 保本止损激活阈值(5%) |
| `slow_trend.risk.max_daily_signals` | int | 3 | 每日最大慢趋势信号数 |
| `slow_trend.risk.max_consecutive_losses` | int | 2 | 最大连续亏损次数 |

### 1.7 动态阈值 (dynamic_threshold)

根据市场状态动态调整信号评分阈值。

| 参数名 | 类型 | 当前值 | 说明 |
|--------|------|--------|------|
| `dynamic_threshold.enabled` | bool | true | 动态阈值开关 |
| `dynamic_threshold.trending` | int | 55 | 趋势市信号评分阈值（较低=更宽松） |
| `dynamic_threshold.neutral` | int | 65 | 中性市信号评分阈值 |
| `dynamic_threshold.choppy` | int | 80 | 震荡市信号评分阈值（较高=更严格） |

---

## 2. 价格位置过滤 (price_position)

根据当日价格在区间中的位置，动态限制做多/做空。

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `price_position.trending.max_long` | float | 1.0 | 1.0 | 0.5~1.0 | 趋势市做多上限。价格位置高于此值不做多 |
| `price_position.trending.min_short` | float | 0.0 | 0.0 | 0.0~0.5 | 趋势市做空下限。价格位置低于此值不做空 |
| `price_position.neutral.max_long` | float | 0.95 | 0.95 | 0.5~1.0 | 中性市做多上限 |
| `price_position.neutral.min_short` | float | 0.05 | 0.05 | 0.0~0.5 | 中性市做空下限 |
| `price_position.choppy.max_long` | float | 0.85 | 0.95 | 0.5~1.0 | 震荡市做多上限 |
| `price_position.choppy.min_short` | float | 0.15 | 0.05 | 0.0~0.5 | 震荡市做空下限 |

> **计算公式**: `price_pos = (当前价 - 日内最低) / (日内最高 - 日内最低)`  
> 趋势市允许追涨杀跌（max_long=1.0），震荡市限制极端位置入场。

---

## 3. 风控参数 (risk)

### 3.1 资金与仓位

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.capital` | float | 100000 | 100000 | 1000~10M | 账户总资金(USD)，用于计算仓位大小 |
| `risk.order_pct` | float | 8 | 15 | 1~50 | 单笔下单占总资金百分比 |
| `risk.contract_multiplier` | int | 100 | 100 | 1~1000 | 每张期权合约对应股数（美股期权=100） |
| `risk.option_offset` | float | 2.0 | 3.0 | 0.5~10.0 | 行权价偏移($)。选择虚值期权的行权价距当前价偏移量 |
| `risk.max_trades` | int | 999 | 999 | 1~999 | 日最大开仓次数，达到后不再开新仓 |
| `risk.daily_limit` | float | 25 | 25 | 5~50 | 日亏损熔断百分比。当日亏损达总资金此比例停止交易 |
| `global_max_exposure_pct` | float | 0.18 | 0.18 | 0.05~0.5 | 全局仓位上限。所有持仓总市值占净值的最大比例 |

### 3.2 止损止盈

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.sl` | float | 0.25 | 0.25 | 0.05~0.50 | 期权止损。期权价格从入场价下跌此比例止损 |
| `risk.tp` | float | 0.30 | 0.30 | 0.10~1.00 | 期权止盈（旧逻辑兼容） |
| `risk.tp_partial_pct` | float | 1.00 | 1.00 | 0.20~5.00 | 部分止盈触发。盈利达此比例先平一半锁定利润 |
| `risk.tp_trail_drop` | float | 0.30 | 0.30 | 0.05~0.50 | 峰值回撤平仓。从盈利峰值回撤此比例全部平仓 |
| `risk.tp_take_profit_pct` | float | 0.55 | — | — | 固定止盈百分比 |
| `risk.realtime_stop_loss_pct` | float | 30 | 30 | 5~50 | **v6.5更新** 实时硬止损(%)。实时监控线程的期权价格硬止损（应大于risk.sl 25%且小于条件单28%） |
| `risk.hard_stop_pct` | float | -0.25 | -0.25 | -0.50~-0.10 | 硬止损比例。浮亏达此比例强制平仓（最后防线） |
| `risk.use_price_action_stop` | bool | True | true | — | 启用基于正股价格行为的动态止损机制 |
| `risk.price_action_timeout_min` | int | 5 | 5 | 1~15 | 兜底止损最大等待分钟数 |
| `risk.price_action_floor_pct` | int | -15 | -15 | -30~-5 | 兜底止损浮亏阈值(%) |

### 3.3 跟踪止损

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.stock_trail_pct` | float | 0.003 | 0.003 | 0.001~0.02 | 正股跟踪止损。正股从阶段高点回撤此比例触发止损 |
| `risk.trail_activate` | float | 0.10 | 0.10 | 0.05~0.30 | 跟踪止损激活。期权盈利达此比例后激活跟踪止损 |
| `risk.trail_drop` | float | 0.05 | 0.05 | 0.01~0.15 | 跟踪止损回撤。激活后从峰值回撤此比例触发平仓 |

### 3.4 正股止损（按市场状态）

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.stock_stop_loss_trending` | float | 0.0012 | 0.0012 | 0.0005~0.005 | 趋势市正股止损阈值（允许较大波动） |
| `risk.stock_stop_loss_choppy` | float | 0.0008 | 0.0008 | 0.0003~0.003 | 震荡市正股止损阈值（收紧止损） |
| `risk.stock_stop_loss_neutral` | float | 0.001 | 0.001 | 0.0005~0.005 | 中性市正股止损阈值 |

### 3.5 超时退出

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.timeout_stage1_bars` | int | 8 | 8 | 2~15 | 第1阶段超时分钟数 |
| `risk.timeout_stage1_min` | float | 0.30 | 0.30 | 0.05~0.50 | 第1阶段需达此盈利否则降仓 |
| `risk.timeout_stage2_bars` | int | 12 | 12 | 5~30 | 第2阶段超时分钟数 |
| `risk.timeout_stage2_min` | float | 0.60 | 0.60 | 0.10~1.00 | 第2阶段需达此盈利否则降仓 |
| `risk.timeout_stage3_bars` | int | 15 | 15 | 5~60 | 第3阶段强制平仓分钟数 |

### 3.6 前置突破风控

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.pre_breakout_stock_trail` | float | 0.0008 | 0.0008 | 0.0003~0.005 | 前置突破持仓的正股跟踪止损比例 |
| `risk.pre_breakout_timeout_min` | int | 8 | 8 | 2~15 | 前置突破持仓最大持有分钟数 |
| `risk.pre_breakout_tp_activate` | float | 0.30 | 0.30 | 0.10~1.00 | 前置突破盈利达此比例激活止盈 |
| `risk.pre_breakout_tp_trail` | float | 0.20 | 0.20 | 0.05~0.50 | 激活后从峰值回撤此比例平仓 |
| `risk.pre_breakout_pos_mult` | float | 0.5 | 0.5 | 0.1~1.0 | 前置突破仓位=标准仓位×此倍数 |

### 3.7 分批入场（Scale-In）

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.scale_in_enabled` | bool | True | true | — | 启用分批入场。盈利时自动加仓 |
| `risk.scale_in_pct` | float | 3.0 | 3.0 | 1~10 | 每次加仓占原始仓位的百分比 |
| `risk.scale_in_threshold` | float | 0.001 | 0.001 | 0.0005~0.01 | 正股盈利达此比例触发加仓 |
| `risk.scale_in_window_min` | int | 5 | 5 | 2~15 | 两次加仓之间的最小间隔分钟数 |

### 3.8 动态仓位

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.dynamic_order_pct_enabled` | bool | True | true | — | 根据近期盈亏动态调整仓位大小 |
| `risk.order_pct_win` | float | 5.0 | 5.0 | 1~15 | 近期盈利时的仓位百分比 |
| `risk.order_pct_loss` | float | 2.0 | 2.0 | 1~10 | 近期亏损时的仓位百分比（更保守） |

### 3.9 方向一致性控制（L1/L2/L3）

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `risk.flip_cooldown_seconds` | int | 120 | 120 | 30~600 | 翻转冷却(秒)。亏后反向开仓前的最小等待时间 |
| `risk.flip_strong_confirm` | int | 4 | 4 | 2~8 | 翻转强确认数。连亏后反向需的连续确认信号数 |
| `risk.dir_loss_pos_decay` | float | 0.5 | 0.5 | 0.1~1.0 | 方向亏损衰减。连续亏损时仓位倍数的衰减系数 |
| `risk.dir_loss_min_mult` | float | 0.2 | 0.2 | 0.1~0.5 | 方向亏损最小倍数。连续亏损后仓位倍数下限 |
| `risk.dir_consistency_lookback` | int | 5 | 5 | 2~10 | 方向一致性回看。检查近N笔交易的方向一致性 |
| `risk.max_dir_daily_losses` | int | 3 | 3 | 1~10 | 单方向每日最大亏损次数，达到后暂停该方向 |
| `risk.close_spread_threshold` | float | 15 | 15 | 5~50 | 平仓价差阈值(%)。买卖价差超过此值跳过平仓 |
| `risk.loss_cooldown_enhanced` | int | 5 | 5 | 2~20 | 增强冷却次数。连续亏损后需等待的冷却周期数 |
| `risk.gold_session_cooldown_exempt` | bool | True | true | — | **v6.5新增** GOLD时段(13:00+ ET)自动清除冷却计时器，尾盘是高胜率窗口 |

---

## 4. 交易窗口 (trading)

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `trading.start_time` | time | `09:35` | `09:35` | — | 允许入场开始（美东时间） |
| `trading.end_time` | time | `15:50` | `15:50` | — | 允许入场结束（美东时间） |
| `trading.check_interval` | int | 20 | 5 | 5~60 | 主循环检测间隔（秒） |
| `trading.post_open_cooldown` | int | 15 | 5 | 0~60 | 开盘冷却（分钟）。开盘后等待N分钟再允许交易 |
| `trading.loss_cooldown` | int | 3 | 1 | 1~20 | 基础亏损冷却。连续亏损后暂停交易的次数 |

> **注意**: `start_time` 和 `end_time` 使用美东时间。系统内部自动处理夏令时/冬令时转换。

---

## 5. 飞书通知 (feishu)

| 参数名 | 类型 | 默认值 | 当前值 | 说明 |
|--------|------|--------|--------|------|
| `feishu.enabled` | bool | True | true | 开启交易信号和警报的飞书消息推送 |
| `feishu.open_id` | str | — | `ou_ebdece...` | 接收消息的飞书用户Open ID |

---

## 6. 宏观情绪 (macro_sentiment)

基于权重股期权数据分析市场整体情绪（V5.2核心功能）。

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `macro_sentiment.enabled` | bool | True | true | — | 宏观情绪开关，可一键关闭 |
| `macro_sentiment.weight` | float | 0.10 | 0.10 | 0.0~0.5 | 在信号评分中的权重占比 |
| `macro_sentiment.significant_threshold_pct` | float | 0.5 | 0.5 | 0.1~2.0 | 显著涨跌幅阈值(%)。权重股涨跌幅超此值视为显著 |
| `macro_sentiment.pcr_bull_threshold` | float | 0.8 | 0.8 | 0.3~1.5 | **v6.5更新** PCR看涨阈值。Put/Call Ratio低于此值判定看涨（推荐0.8） |
| `macro_sentiment.pcr_bear_threshold` | float | 1.0 | 1.0 | 0.5~3.0 | **v6.5更新** PCR看跌阈值。Put/Call Ratio高于此值判定看跌（推荐1.0） |
| `macro_sentiment.pcr_impact` | float | 0.2 | 0.2 | 0.0~0.5 | PCR修正幅度。PCR对信号评分的最大修正百分比 |
| `macro_sentiment.concentration_impact` | float | 1.2 | 1.2 | 1.0~2.0 | 涨跌集中度乘数。多只权重股同向时的信号放大系数 |
| `macro_sentiment.wss_extreme` | float | 0.4 | 0.4 | 0.1~0.8 | **v6.5更新** WSS极端值阈值。加权情绪得分绝对值超此值判定极端（提高避免开盘即触发） |
| `macro_sentiment.fetch_retries` | int | 3 | 3 | 1~10 | 获取权重股数据失败时的重试次数 |
| `macro_sentiment.fetch_retry_interval_sec` | int | 30 | 30 | 5~120 | 重试间隔(秒) |
| `macro_sentiment.weight_symbols_file` | str | `data/qqq_weights.json` | 同左 | — | 权重股配置文件路径 |

---

## 7. 全局仓位控制

| 参数名 | 类型 | 默认值 | 当前值 | 范围 | 说明 |
|--------|------|--------|--------|------|------|
| `global_max_exposure_pct` | float | 0.18 | 0.18 | 0.05~0.5 | 所有持仓总市值占净值的最大比例。独立于单笔仓位控制 |

---

## 8. 分时段参数 (session_params)

根据美东时段自动调整信号过滤参数。三个时段覆盖全天交易时间。

### 8.1 HIGH时段 (9:30-10:30 ET) — 开盘高波动

| 参数名 | 类型 | 默认值 | 当前值 | 说明 |
|--------|------|--------|--------|------|
| `session_params.high_session.vwap_check` | bool | False | true | 是否检查VWAP。开盘初期VWAP不稳定可关闭 |
| `session_params.high_session.shadow_ratio` | float | 3.0 | 3.0 | K线影线/实体的最小比值（放宽=允许更多信号） |
| `session_params.high_session.vol_lower_mult` | float | 0.7 | 0.7 | 量能阈值乘数（<1=降低量能要求） |

### 8.2 MID时段 (11:00-12:00 ET) — 正常波动

| 参数名 | 类型 | 默认值 | 当前值 | 说明 |
|--------|------|--------|--------|------|
| `session_params.mid_session.vwap_check` | bool | True | true | 是否检查VWAP |
| `session_params.mid_session.shadow_ratio` | float | 2.0 | 2.0 | 影线/实体比（标准要求） |
| `session_params.mid_session.vol_lower_mult` | float | 1.0 | 1.0 | 量能阈值乘数（标准要求） |

### 8.3 GOLD时段 (13:00-15:00 ET) — 尾盘黄金

| 参数名 | 类型 | 默认值 | 当前值 | 说明 |
|--------|------|--------|--------|------|
| `session_params.gold_session.vwap_check` | bool | True | true | 是否检查VWAP |
| `session_params.gold_session.shadow_ratio` | float | 2.0 | 2.0 | 影线/实体比 |
| `session_params.gold_session.vol_lower_mult` | float | 1.2 | 1.2 | 量能阈值乘数（>1=提高量能要求） |

> **时段覆盖**: 9:30-10:30 HIGH → 10:30-11:00 默认 → 11:00-12:00 MID → 12:00-13:00 默认 → 13:00-15:00 GOLD

---

## 9. PA子策略 (pa_strategy)

PA（Price Action）子策略是独立于主突破策略的纯价格行为交易系统，与主策略并行运行。

### 9.1 总开关

| 参数名 | 类型 | 当前值 | 说明 |
|--------|------|--------|------|
| `pa_strategy.enabled` | bool | true | PA子策略开关 |

### 9.2 交易窗口

| 参数名 | 类型 | 当前值 | 说明 |
|--------|------|--------|------|
| `pa_strategy.trading.0dte_window.start` | time | `09:35` | 0DTE交易窗口开始 |
| `pa_strategy.trading.0dte_window.end` | time | `13:59` | 0DTE交易窗口结束 |
| `pa_strategy.trading.1dte_window.start` | time | `14:00` | 1DTE交易窗口开始 |
| `pa_strategy.trading.1dte_window.end` | time | `15:50` | 1DTE交易窗口结束 |
| `pa_strategy.trading.no_open_after` | time | `15:20` | 此时间后PA不再开新仓 |
| `pa_strategy.trading.force_close_0dte` | time | `13:59` | 强制平仓所有0DTE持仓 |
| `pa_strategy.trading.force_close_all` | time | `15:50` | 强制平仓所有PA持仓 |
| `pa_strategy.trading.opening_extra_bars` | int | 3 | 开盘时段额外增加的确认K线数量 |

### 9.3 期权选择

| 参数名 | 类型 | 当前值 | 范围 | 说明 |
|--------|------|--------|------|------|
| `pa_strategy.option.0dte_offset` | float | 3.0 | 1.0~10.0 | 0DTE期权行权价偏移量($) |
| `pa_strategy.option.1dte_offset` | float | 4.0 | 1.0~10.0 | 1DTE期权行权价偏移量($) |
| `pa_strategy.option.iv_est_days` | int | 10 | — | IV估算天数 |
| `pa_strategy.option.ask_markup_0dte` | float | 0.08 | 0.0~0.5 | 0DTE期权买入价加价比例 |
| `pa_strategy.option.ask_markup_1dte` | float | 0.05 | 0.0~0.5 | 1DTE期权买入价加价比例 |

### 9.4 信号参数

| 参数名 | 类型 | 当前值 | 范围 | 说明 |
|--------|------|--------|------|------|
| `pa_strategy.signal.structure_lookback` | int | 20 | 10~50 | 市场结构判定的回看K线数量 |
| `pa_strategy.signal.swing_lookback` | int | 2 | 1~5 | 摆动点判定的单侧K线数量 |
| `pa_strategy.signal.pullback_confirm_bars` | int | 2 | — | 回踩确认K线数 |
| `pa_strategy.signal.safe_distance_pct` | float | 0.0025 | 0.0005~0.005 | 价格距关键位的最小安全距离百分比 |
| `pa_strategy.signal.confirmation_bars_main` | int | 1 | 0~3 | 主信号需要的确认K线数量 |
| `pa_strategy.signal.confirmation_bars_reversal` | int | 1 | 0~3 | 反转信号需要的确认K线数量 |
| `pa_strategy.signal.max_shadow_to_body_ratio` | float | 1.5 | 0.5~3.0 | K线影线与实体的最大比值 |
| `pa_strategy.signal.key_level_shadow_ratio` | float | 0.5 | — | 关键位影线比阈值 |
| `pa_strategy.signal.volume_mult_confirm` | float | 1.0 | 0.5~3.0 | 信号确认的成交量倍数阈值 |
| `pa_strategy.signal.confirmation_vol_min_ratio` | float | 0.6 | — | 确认最小量比 |
| `pa_strategy.signal.volume_mult_exhaustion` | float | 1.5 | — | 衰竭信号量能倍数 |
| `pa_strategy.signal.stall_volume_ratio` | float | 2.5 | 1.0~5.0 | 判定滞涨/滞跌的成交量倍数 |
| `pa_strategy.signal.min_amplitude` | float | 0.0008 | 0.0001~0.005 | 低于此振幅暂停开仓 |
| `pa_strategy.signal.opening_extra_confirmation` | bool | true | — | 开盘时段额外确认 |
| `pa_strategy.signal.opening_volume_mult` | float | 1.5 | — | 开盘量能倍数 |
| `pa_strategy.signal.lunch_extra_confirmation` | bool | true | — | 午盘额外确认 |

### 9.5 无量处理

| 参数名 | 类型 | 当前值 | 范围 | 说明 |
|--------|------|--------|------|------|
| `pa_strategy.signal.low_volume_enabled` | bool | true | — | 启用无量行情智能处理 |
| `pa_strategy.signal.low_volume_ratio` | float | 0.5 | 0.3~0.9 | 成交量低于均量此倍数判定为无量 |
| `pa_strategy.signal.low_volume_min_body_pct` | float | 0.0018 | 0.0005~0.005 | 无量信号的最小实体百分比 |
| `pa_strategy.signal.low_volume_trend_require` | bool | true | — | 无量信号是否要求趋势一致 |
| `pa_strategy.signal.low_volume_keylevel_proximity_penalty` | float | 0.003 | — | 无量+靠近关键位的惩罚系数 |
| `pa_strategy.signal.low_volume_extra_confirmation` | int | 2 | 1~5 | 无量信号需要的额外确认K线数 |
| `pa_strategy.signal.low_volume_position_mult` | float | 0.5 | 0.1~1.0 | 无量信号的仓位乘数 |
| `pa_strategy.signal.low_volume_time_stop_reduce` | float | 0.7 | 0.3~1.0 | 无量信号的时间止损缩减系数 |

### 9.6 风控参数

| 参数名 | 类型 | 当前值 | 范围 | 说明 |
|--------|------|--------|------|------|
| `pa_strategy.risk.risk_per_trade_pct` | float | 0.01 | 0.001~0.05 | 每笔PA交易占总资金的风险百分比 |
| `pa_strategy.risk.max_0dte_trades` | int | 10 | 1~10 | 0DTE时段PA最大开仓次数 |
| `pa_strategy.risk.max_1dte_trades` | int | 3 | 1~10 | 1DTE时段PA最大开仓次数 |
| `pa_strategy.risk.max_reversal_per_day` | int | 2 | 0~5 | 每日PA反转信号最大触发次数 |
| `pa_strategy.risk.consecutive_loss_reduce.count` | int | 2 | — | 连续亏损N次后降低风险 |
| `pa_strategy.risk.consecutive_loss_reduce.risk_to` | float | 0.005 | — | 降低后的风险百分比 |
| `pa_strategy.risk.max_consecutive_loss_stop` | int | 3 | 2~10 | 连续亏损N次后暂停PA子策略 |
| `pa_strategy.risk.daily_loss_limit_pct` | float | 0.05 | 0.01~0.10 | PA日亏损熔断。当日亏损达总资金此比例停止 |

### 9.7 时间止损

| 参数名 | 类型 | 当前值 | 范围 | 说明 |
|--------|------|--------|------|------|
| `pa_strategy.risk.time_stop_0dte_main` | int | 12 | 3~30 | 0DTE主信号时间止损(分钟) |
| `pa_strategy.risk.time_stop_0dte_aux` | int | 18 | 5~40 | 0DTE辅助信号时间止损(分钟) |
| `pa_strategy.risk.time_stop_1dte_main` | int | 25 | 10~60 | 1DTE主信号时间止损(分钟) |
| `pa_strategy.risk.time_stop_1dte_aux` | int | 35 | 15~80 | 1DTE辅助信号时间止损(分钟) |

### 9.8 跟踪止盈与保本

| 参数名 | 类型 | 当前值 | 范围 | 说明 |
|--------|------|--------|------|------|
| `pa_strategy.risk.trail_activate_0dte` | float | 0.2 | 0.05~0.50 | 0DTE跟踪止盈激活阈值(20%) |
| `pa_strategy.risk.trail_drop_0dte` | float | 0.0015 | 0.0005~0.01 | 0DTE跟踪止盈回撤比例 |
| `pa_strategy.risk.trail_activate_1dte` | float | 0.25 | 0.10~0.60 | 1DTE跟踪止盈激活阈值(25%) |
| `pa_strategy.risk.trail_drop_1dte` | float | 0.002 | 0.001~0.02 | 1DTE跟踪止盈回撤比例 |
| `pa_strategy.risk.breakeven_active_0dte` | float | 0.1 | 0.05~0.30 | 0DTE保本止损激活阈值(10%) |
| `pa_strategy.risk.breakeven_active_1dte` | float | 0.15 | 0.10~0.40 | 1DTE保本止损激活阈值(15%) |

---

## 10. 环境变量 (.env)

密钥和外部服务配置，存储在 `D:/.env` 文件中。

| 变量名 | 必需 | 说明 |
|--------|------|------|
| `LONGPORT_APP_KEY` | ✅ | 长桥API App Key |
| `LONGPORT_APP_SECRET` | ✅ | 长桥API App Secret |
| `LONGPORT_ACCESS_TOKEN` | ✅ | 长桥API Access Token |
| `GIST_ID` | ❌ | GitHub Gist ID（用于状态同步） |
| `GITHUB_TOKEN` | ❌ | GitHub Token（用于Gist同步） |
| `MINIMAX_API_KEY` | ❌ | MiniMax AI API Key（用于智能分析） |

---

## 11. 期权链分析 (config.yaml)

独立模块 `option_chain_analytics/` 的配置，用于权重股期权数据分析。

| 参数名 | 当前值 | 说明 |
|--------|--------|------|
| `symbols` | [NVDA, AAPL, MSFT, AMZN, MU, AMD, GOOGL, TSLA, GOOG, AVGO] | 分析的权重股列表 |
| `expiry_range_days` | 14 | 期权到期日范围（天） |
| `delta_filter.min` | 0.05 | Delta过滤最小值 |
| `delta_filter.max` | 0.50 | Delta过滤最大值 |
| `anomaly.volume_spike_ratio` | 3.0 | 成交量异常倍数 |
| `anomaly.oi_change_pct` | 0.5 | 持仓量变化百分比阈值 |
| `anomaly.spread_warning_pct` | 0.30 | 价差警告百分比 |
| `skew_thresholds.extreme_greed` | -0.03 | 极端贪婪偏度阈值 |
| `skew_thresholds.greed` | 0.0 | 贪婪偏度阈值 |
| `skew_thresholds.fear` | 0.03 | 恐惧偏度阈值 |
| `gamma_state.net_positive` | 稳定 | 正Gamma状态描述 |
| `gamma_state.net_negative` | 放大 | 负Gamma状态描述 |
| `composite_decay_factor` | 0.9 | 综合衰减因子 |
| `risk_free_rate` | 0.05 | 无风险利率(5%) |
| `feishu.open_id` | `ou_ebdece...` | 飞书推送目标 |
| `schedule.time` | `09:00` | 定时运行时间 |
| `schedule.timezone` | `US/Eastern` | 时区 |

---

## 12. 信号评分体系

系统使用六维评分体系（V5.3），总分0-100分。

| 维度 | 满分 | 说明 |
|------|------|------|
| 趋势综合 | 30分 | 合并: 预加载滤镜(10) + 均线关系(8) + VWAP(6) + MACD(6) |
| 量能强度 | 18分 | 成交量比率评分 |
| 动量确认 | 14分 | K线方向(8) + 实体大小(3+3) |
| 波动率环境 | 15分 | ATR百分位评估（高波动=高分） |
| 时间因子 | 13分 | 开盘/收盘时段=高分，午盘=低分 |
| 宏观情绪 | 10分 | 权重股WSS加权情绪得分 |

**时间因子详细分值**:
- 开盘冲刺 9:30-10:00 → 13分
- 开盘活跃 10:00-10:30 → 11分
- 上午中段 10:30-11:30 → 8分
- 午盘低迷 11:30-13:30 → 4分
- 下午活跃 13:30-15:00 → 10分
- 收盘冲刺 15:00-16:00 → 13分

---

## 13. 市场状态自适应

系统根据近20根K线自动检测市场状态，并动态调整策略参数。

### 13.1 状态检测算法

基于三个指标的加权评分:
1. **趋势强度** (40%): 价格连续创新高/低的次数
2. **方向一致性** (30%): 最近20根中同向K线比例
3. **波动幅度** (30%): 当前5根 vs 前15根的平均波幅比

辅助指标: ATR波动率百分比

### 13.2 各状态参数差异

| 参数 | 趋势市(trending) | 中性市(neutral) | 震荡市(choppy) |
|------|-------------------|-----------------|----------------|
| 回看K线 | 3 | 3 | 2 |
| 回踩确认 | ✅ 需要 | ❌ 不需要 | ❌ 不需要 |
| 量能倍数 | 0.5 (放宽) | 0.5 | 0.5 (更放宽) |
| 最小实体 | 0.0002 (放宽) | 0.0003 | 0.0001 (更放宽) |
| 预加载通过数 | 3/6 | 3/6 | 2/6 (放宽) |
| 跳空容忍 | 1.5x | 1.0x | 2.0x |
| 部分止盈 | 100% (让利润跑) | 80% | 50% (快进快出) |
| 止损 | 25% | 25% | 30% (容忍震荡) |
| 仓位倍数 | 70% | 40% (保守) | 80% |
| 信号评分阈值 | 55 (宽松) | 65 | 80 (严格) |

---

## 附录: 配置管理机制

### 热重载

系统支持 `settings.json` 的运行时热重载。修改配置文件后无需重启，主循环每5秒检测文件变更。

### 参数校验

`config_manager.py` 内置完整的参数校验:
- 类型检查: int/float/bool/str/time
- 范围检查: min/max 边界
- 格式检查: 时间格式 HH:MM
- null检查: 不允许null值

### 配置备份

每次通过Web修改配置时自动备份到 `config_backups/` 目录，文件名格式: `settings_YYYYMMDD_HHMMSS.json`

### 参数分组（GUI展示）

配置按以下分组展示在Web界面:
1. 📡 基础信号
2. 🔄 衰竭反转
3. 🎯 前置突破
4. 📊 微状态 & 评分
5. 💰 资金风控
6. 🛡️ 止损止盈
7. ⏱️ 跟踪止损 & 超时
8. 🔀 加仓 & 动态仓位
9. 🔁 方向一致性 & 冷却
10. 📈 预信号风控
11. ⏰ 交易窗口
12. 🌐 宏观情绪
13. 📊 分时段参数
14. 📱 通知
15. 🎯 PA子策略（6个子分组）


---

## v6.5 更新日志 (2026-06-26)

### P0 修复
- **时区统一**: `start_time`/`end_time` 统一存储美东时间(ET)，不再使用北京时间换算
- **止损层级统一**: 形成清晰梯队 L1(25%) → 条件单(28%) → 实时监控(30%)
  - `risk.realtime_stop_loss_pct`: 26 → 30
  - 条件单remark修正: "-26%" → "-28%(L0)"

### P1 优化
- **宏观情绪参数收紧**:
  - `pcr_bull_threshold`: 0.7 → 0.8（标准分水岭）
  - `pcr_bear_threshold`: 1.2 → 1.0（收紧避免漏判）
  - `wss_extreme`: 0.3 → 0.4（避免开盘即触发）

### P2 优化
- **前置信号限制GOLD时段**: 新增 `pre_breakout_gold_only`，仅13:00+ ET触发
- **冷却GOLD时段豁免**: 新增 `gold_session_cooldown_exempt`，13:00+ ET自动清除冷却
- **快速止盈可配置**: 新增 `rapid_tp_pct`，支持通过页面配置2分钟内涨幅止盈阈值
