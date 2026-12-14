# QQQ 0DTE+1DTE 期权日内交易系统 — 详细设计文档

**版本:** v6.4  
**日期:** 2026-06-18  
**状态:** 生产运行中  

---

## 目录

1. [系统概览](#1-系统概览)
2. [架构设计](#2-架构设计)
3. [核心模块详解](#3-核心模块详解)
4. [信号检测引擎](#4-信号检测引擎)
5. [过滤器系统 (FilterEngine v6.2)](#5-过滤器系统-filterengine-v62)
6. [信号评分系统 (v5.3)](#6-信号评分系统-v53)
7. [风险管理框架](#7-风险管理框架)
8. [仓位管理与退出逻辑](#8-仓位管理与退出逻辑)
9. [1DTE 子系统](#9-1dte-子系统)
10. [PA-Strategy v1.1](#10-pa-strategy-v11)
11. [宏观情绪模块 (WSS v5.2)](#11-宏观情绪模块-wss-v52)
12. [执行层](#12-执行层)
13. [数据层](#13-数据层)
14. [监控与运维 (Phase 1-4)](#14-监控与运维-phase-1-4)
15. [状态持久化与对账](#15-状态持久化与对账)
16. [通知系统](#16-通知系统)
17. [配置参数参考](#17-配置参数参考)
18. [已知问题与改进方向](#18-已知问题与改进方向)

---

## 1. 系统概览

### 1.1 系统定位

本系统是一个**高频率 QQQ ETF 期权日内交易系统**，核心策略为"买入分歧、卖出一致"的量化突破策略。系统同时运行 0DTE（当日到期）和 1DTE（次日到期）两条交易路径，覆盖美东 09:35 - 15:50 的完整交易时段。

### 1.2 核心特性

| 特性 | 说明 |
|------|------|
| 双路径交易 | 0DTE (09:35-13:30) + 1DTE (13:30-15:40) |
| 多信号源 | 经典突破 / 加速突破 / 预突破 / 增强反转 / 耗尽反转 / 慢趋势 |
| 动态阈值 | 根据市场 regime（趋势/震荡/中性）动态调整信号阈值 |
| 实时风控 | Tick 级止损、正股跟踪止损、分阶段超时、动态止盈 |
| 双执行通道 | LongBridge SDK 主通道 + 备用执行器 |
| 飞书通知 | 实时交易通知 + 每日总结 |
| 状态持久化 | 断线重连、进程重启后自动恢复持仓 |

### 1.3 技术栈

- **语言:** Python 3.12
- **券商 API:** LongBridge OpenAPI (SDK)
- **数据源:** LongBridge 实时行情 + CBOE BZX 期权数据
- **执行平台:** LongBridge (实盘/模拟)
- **通知:** 飞书 Webhook
- **部署:** Windows 10/11，后台进程

### 1.4 交易时段划分

```
美东时间 (ET)
09:30 ─── 开盘
09:35 ─── 0DTE 开始建仓 (开盘冷却5min)
09:35-13:30 ── 0DTE 主交易窗口
13:30 ─── 切换到 1DTE 模式
13:30-15:40 ── 1DTE 交易窗口
15:20 ─── 1DTE 停止开新仓
15:50 ─── 强制平仓所有持仓
16:00 ─── 收盘
```

---

## 2. 架构设计

### 2.1 整体架构

```
┌─────────────────────────────────────────────────────┐
│                   QQQLiveTrader (主引擎)              │
│                  live_trader.py (~8200行)             │
├─────────────────────────────────────────────────────┤
│  ┌──────────┐  ┌──────────┐  ┌──────────┐          │
│  │ 信号检测  │  │ 过滤引擎  │  │ 信号评分  │          │
│  │ (多路径)  │  │ Filter   │  │ (6维度)  │          │
│  └────┬─────┘  └────┬─────┘  └────┬─────┘          │
│       └──────────────┴──────────────┘               │
│                    ↓                                 │
│  ┌──────────────────────────────────┐               │
│  │        仓位管理 & 退出引擎         │               │
│  │  (止损/止盈/跟踪/超时/分阶段)      │               │
│  └────────────────┬─────────────────┘               │
│                   ↓                                  │
│  ┌──────────────────────────────────┐               │
│  │          执行层 (下单/平仓)         │               │
│  │  LongBridge SDK + 条件单          │               │
│  └──────────────────────────────────┘               │
│                                                      │
│  ┌──────┐  ┌──────┐  ┌──────┐  ┌──────┐            │
│  │PA策略 │  │1DTE  │  │宏观   │  │监控   │            │
│  │v1.1  │  │子系统│  │情绪   │  │运维   │            │
│  └──────┘  └──────┘  └──────┘  └──────┘            │
└─────────────────────────────────────────────────────┘
         ↓              ↓              ↓
   ┌──────────┐  ┌──────────┐  ┌──────────┐
   │ 飞书通知  │  │ 状态持久化│  │ Web Dashboard│
   └──────────┘  └──────────┘  └──────────┘
```

### 2.2 线程模型

系统采用**多线程架构**，通过 Watchdog 守护线程监控所有工作线程的健康状态：

| 线程 | 函数 | 周期 | 职责 |
|------|------|------|------|
| 主循环 | `_main_loop()` | 1s | 心跳、SDK 健康检查、定时任务调度 |
| 监控线程 | `_monitor_loop()` | 5s | 0DTE 持仓检查、Tick 价格更新 |
| 1DTE 监控 | `_1dte_monitor_loop()` | 5s | 1DTE 持仓检查 |
| K 线处理 | `_process_1min_candles()` | 1min | K 线聚合、信号检测、开仓决策 |
| PnL 监控 | `_pnl_monitor_loop()` | 实时 | Tick 级盈亏监控与止损 |
| 订单追踪 | `_order_tracking_loop()` | 3s | 订单状态追踪、条件单管理 |
| 条件单管理 | `_condition_order_manager_loop()` | 10s | LongBridge 条件单同步 |
| SDK 健康 | `_sdk_health_loop()` | 60s | SDK 连接状态监控与自动重连 |
| 宏观情绪 | `_load_wss_background()` | 日初 | 09:30 获取权重股快照计算 WSS |
| Watchdog | `_watchdog_loop()` | 30s | 线程健康检测、自动重启死线程 |

### 2.3 数据流

```
LongBridge 行情推送 (WS)
    ↓
_tick_price_cache (实时价格缓存)
    ↓
one_min_candles (1分钟K线聚合)
    ↓
信号检测 (多路径并行)
    ↓
过滤器 (预加载 + 核心)
    ↓
信号评分 (6维度, 100分制)
    ↓
开仓决策 (阈值判断)
    ↓
执行层 (下单 → 成交确认)
    ↓
仓位监控 (止损/止盈/退出)
    ↓
平仓 → 记录 → 通知
```

---

## 3. 核心模块详解

### 3.1 QQQLiveTrader 主类

**文件:** `live_trader.py` (~8200 行)  
**职责:** 系统总调度器，管理所有子模块的生命周期

#### 3.1.1 初始化流程

```python
class QQQLiveTrader:
    def __init__(self, config):
        # 1. 加载配置 (settings.json)
        # 2. 初始化 LongBridge SDK (quote_ctx, trade_ctx)
        # 3. 初始化子模块 (PA引擎, 1DTE信号, 执行器, 监控器)
        # 4. 恢复持久化状态 (state.json)
        # 5. 初始化事件缓冲区 (self.events)
```

#### 3.1.2 启动流程

```python
def start(self):
    # 1. 连接 LongBridge SDK
    # 2. 订阅 QQQ 实时行情
    # 3. 加载历史 K 线
    # 4. 启动后台线程池
    # 5. 运行启动对账 (reconcile)
    # 6. 进入主循环
```

#### 3.1.3 主循环

```python
def _main_loop(self):
    while self.running:
        # 1. SDK 健康检查 (每30s)
        # 2. 定时任务调度 (每日重置、收盘总结)
        # 3. 事件刷新
        # 4. Sleep 1s
```

### 3.2 配置管理

**文件:** `config_manager.py`

配置通过 `settings.json` 文件管理，支持热更新。关键配置节：

- `signal` — 信号检测参数
- `risk` — 风险管理参数
- `trading` — 交易时间窗口
- `feishu` — 飞书通知配置
- `macro_sentiment` — 宏观情绪参数
- `pa_strategy` — PA 策略参数
- `session_params` — 分时段参数

---

## 4. 信号检测引擎

系统支持 **6 种信号路径**，每种路径独立检测，最终统一评分：

### 4.1 经典突破信号 (Classic Breakout)

**逻辑:** 价格突破 N 根 K 线的高/低点 + 成交量确认 + 实体确认

```
触发条件:
- 收盘价 > 前N根K线最高价 (做多)
- 收盘价 < 前N根K线最低价 (做空)
- 当前K线成交量 > 前N根平均成交量 × vol_mult
- K线实体 > min_body
```

**参数:**
- `lookback`: 回看周期 (默认 2)
- `vol_mult`: 成交量倍数 (默认 0.4)
- `min_body`: 最小实体 (默认 0.00015)

### 4.2 加速突破信号 (Accelerated Breakout)

**逻辑:** 在经典突破基础上，检测价格加速运动

```
触发条件:
- 经典突破条件满足
- 连续N根K线同方向运动
- 加速度 > 阈值
```

**参数:**
- `lookback_accel`: 加速回看周期 (默认 2)

### 4.3 预突破信号 (Pre-Breakout, v6.4)

**逻辑:** 在价格接近突破点但尚未确认时提前入场

```
触发条件:
- 价格在突破点附近 (距离 < max_gap)
- 成交量放大 (vol_mult × 0.8)
- 趋势方向一致
- 未超过每日最大预突破次数
```

**参数:**
- `pre_breakout_enabled`: 是否启用 (默认 false)
- `pre_breakout_lookback_trending`: 趋势市回看 (默认 2)
- `pre_breakout_lookback_default`: 震荡市回看 (默认 3)
- `pre_breakout_max_daily`: 每日最大次数 (默认 10)

### 4.4 增强反转信号 (Enhanced Reversal)

**逻辑:** 检测价格在关键位置的反转行为

```
触发条件:
- 价格触及关键支撑/阻力位
- 出现反转 K 线形态 (锤子线/射击之星)
- RSI 处于超买/超卖区域
- VWAP 偏离确认
```

**参数:**
- `reversal_enhanced_enabled`: 是否启用 (默认 true)
- `reversal_drop`: 反转跌幅阈值 (默认 0.0012)
- `reversal_bounce`: 反弹幅度阈值 (默认 0.0006)

### 4.5 耗尽反转信号 (Exhaustion Reversal)

**逻辑:** 检测趋势耗尽后的反转机会

```
触发条件:
- 连续多根 K 线同方向运动
- 成交量逐步萎缩
- RSI 达到极端值 (>80 或 <20)
- 出现反转 K 线
```

### 4.6 慢趋势信号 (Slow Trend, v5.3.1)

**逻辑:** 检测缓慢但稳定的价格运动，使用更宽松的入场条件和更紧的风控

```
触发条件:
- 连续 N 根 K 线同方向收盘 (默认 2)
- 总涨幅在 [min_total_move, max_total_move] 范围内
- 反向 K 线数量 ≤ max_opposite_bars
- VWAP 方向确认
- 低成交量也能入场 (vol_mult=0.25)
```

**特殊参数:**
- `detection.min_consecutive_bars`: 最少连续同向 K 线 (默认 2)
- `detection.min_total_move_pct`: 最小总涨幅 (默认 0.15%)
- `detection.max_total_move_pct`: 最大总涨幅 (默认 1.5%)
- `entry.volume_mult`: 成交量倍数 (默认 0.25，比主路径低)
- `risk.position_mult`: 仓位倍数 (默认 0.5)
- `risk.hard_stop_pct`: 硬止损 (默认 20%)
- `risk.time_stop_minutes`: 时间止损 (默认 10 分钟)

### 4.7 实时触发信号 (Realtime Trigger, v6.4)

**逻辑:** 基于 Tick 实时价格变化触发，不等待 K 线收盘

```
触发条件:
- 价格在短时间内快速变动超过阈值
- 冷却时间满足
- 与当前持仓方向不冲突
```

**参数:**
- `realtime_trigger_enabled`: 是否启用 (默认 true)
- `realtime_cooldown_seconds`: 冷却时间 (默认 30s)

---

## 5. 过滤器系统 (FilterEngine v6.2)

### 5.1 架构

过滤器分为两层：**预加载过滤器** (Preloaded) 和 **核心过滤器** (Core)

```
信号 → 预加载过滤器 (快速，4选3通过) → 核心过滤器 (精确) → 评分
```

### 5.2 预加载过滤器 (3-of-4 通过)

| 过滤器 | 条件 | 说明 |
|--------|------|------|
| SMA20 | 价格在 SMA20 上/下方 | 趋势方向确认 |
| SMA50 | 价格在 SMA50 上/下方 | 长期趋势确认 |
| Price Position | 价格在 Bollinger Band 的位置 | 波动率位置 |
| Trend | MACD 方向一致 | 动量方向确认 |

**规则:** 4 个条件中满足 3 个即通过

### 5.3 核心过滤器

| 过滤器 | 条件 | 说明 |
|--------|------|------|
| Volume | 成交量 > 均量 × 倍数 | 确认突破有效性 |
| Momentum | RSI 在允许范围内 | 防止追高/追低 |
| Body | K 线实体 > 最小值 | 确认方向性 |

### 5.4 微观 Regime 检测器 (Micro-Regime Detector)

实时检测当前市场微观结构，用于动态调整过滤器参数：

- **Trending:** 连续同向 K 线，成交量放大
- **Choppy:** 频繁方向切换，成交量萎缩
- **Neutral:** 介于两者之间

### 5.5 分时段参数

系统根据交易时段动态调整过滤器参数：

| 时段 | 时间 (ET) | VWAP 检查 | 影子线比率 | 成交量倍数 |
|------|-----------|-----------|-----------|-----------|
| High Session | 09:30-10:30 | 启用 | 3.0 | 0.7 |
| Mid Session | 10:30-14:00 | 启用 | 2.0 | 1.0 |
| Gold Session | 14:00-16:00 | 启用 | 2.0 | 1.2 |

---

## 6. 信号评分系统 (v5.3)

### 6.1 评分维度

信号采用 **100 分制** 六维度评分：

| 维度 | 权重 | 说明 |
|------|------|------|
| 趋势 (Trend) | 30 分 | SMA/EMA 方向、MACD 交叉、趋势强度 |
| 成交量 (Volume) | 18 分 | 成交量比率、放量确认、量价配合 |
| 动量 (Momentum) | 14 分 | RSI 水平、MACD 柱状图、动量方向 |
| 波动率 (Volatility) | 15 分 | Bollinger Band 宽度、ATR 水平、IV 环境 |
| 时间 (Time) | 13 分 | 交易时段、持仓时间、临近收盘衰减 |
| 宏观 (Macro) | 10 分 | WSS 情绪、PCR、权重股一致性 |

### 6.2 动态阈值

信号阈值根据市场 regime 动态调整：

| Regime | 阈值 | 说明 |
|--------|------|------|
| Trending | 55 分 | 趋势市降低门槛，捕捉更多机会 |
| Neutral | 65 分 | 中性市标准门槛 |
| Choppy | 80 分 | 震荡市提高门槛，减少假信号 |

### 6.3 方向差异化阈值

- **做多 (Call):** 需要更高分数 (默认 70 分)
- **做空 (Put):** 可适当降低 (默认 50 分)

这反映了市场整体偏多头的特性，做空需要更强的确认。

---

## 7. 风险管理框架

### 7.1 风险层级

```
Layer 0 (P0): Tick 实时止损
Layer 1 (L1): 期权价格止损
Layer 2 (L2): 正股跟踪止损
Layer 3: 分阶段超时
Layer 4: 百分比止盈
Layer 5: 动态止盈 (半仓)
Layer 6: 跟踪止盈 (半仓后)
Layer 7: 硬超时
```

### 7.2 止损机制

#### 7.2.1 Tick 实时止损 (P0)

```python
# 每次 Tick 更新计算
tick_pnl_pct = (last_tick_price - entry_opt_price) / entry_opt_price * 100
if tick_pnl_pct <= tick_stop_pct:  # 默认 -10%
    → 触发止损
```

**特点:**
- 实时性最高，不等待 K 线收盘
- 阈值可配置 (默认 -10%)
- 比硬止损 (-26%) 更灵敏

#### 7.2.2 期权价格止损 (L1)

```python
# 每 5 秒检查
if pnl_pct <= -effective_sl:  # effective_sl = max(sl_pct, realtime_sl)
    → 触发止损
```

**参数:**
- `sl`: 基础止损百分比 (默认 25%)
- `realtime_stop_loss_pct`: 实时止损百分比 (默认 26%)
- 动态调整: 震荡市 30% / 趋势市 25%

#### 7.2.3 正股跟踪止损 (L2)

```python
# 半仓后启用
if pos['dir'] == 'call':
    pullback = (peak - current_stock) / peak
    if pullback >= stock_trail_pct:  # 默认 0.3%
        → 触发止损
```

**参数:**
- `stock_trail_pct`: 正股跟踪回撤阈值 (默认 0.3%)
- 按 regime 区分: trending 0.12% / choppy 0.08% / neutral 0.1%

### 7.3 止盈机制

#### 7.3.1 快速止盈

```python
# 持仓 ≤ 2 分钟内涨幅 ≥ 25%
if elapsed_minutes <= 2 and 25 <= pnl_pct < 500:
    → 全部止盈
```

#### 7.3.2 百分比止盈

```python
# 期权涨幅达到阈值
tp_take = tp_take_profit_pct * 100  # 默认 55%
if pnl_pct >= tp_take and pnl_pct < 500:
    → 全部止盈
```

**安全防护:** `pnl_pct < 500` 防止 entry_opt_price 异常导致误触发

#### 7.3.3 动态止盈 (半仓)

```python
# 期权涨幅达到阈值，先平一半
tp_partial = tp_partial_pct * 100  # 默认 100%
if pnl_pct >= tp_partial and not pos['half_closed']:
    → 平仓一半
```

#### 7.3.4 半仓后跟踪止盈

```python
# 半仓后，从峰值回撤超过阈值
peak_pnl = pos['half_closed_max_pct']
drawdown = peak_pnl - pnl_pct
if drawdown >= tp_trail_drop:  # 默认 30%
    → 全部平仓
```

### 7.4 超时机制

| 阶段 | 时间 | 条件 | 动作 |
|------|------|------|------|
| 阶段 1 | 8 分钟 | 盈利 < 30% | 平仓 |
| 阶段 2 | 12 分钟 | 盈利 < 60% | 平仓 |
| 阶段 3 (硬超时) | 15 分钟 | 无条件 | 平仓 |
| 半仓后 | 动态 | 根据 regime | 平仓 |

### 7.5 全局风控

#### 7.5.1 每日亏损限制

```python
if daily_pnl <= -daily_loss_limit:
    → 停止交易，等待次日
```

**参数:**
- `daily_limit`: 每日最大亏损 (默认 $25,000)
- `daily_loss_limit_pct`: 百分比限制 (默认 5%)

#### 7.5.2 连续亏损冷却

```python
if consecutive_losses >= 2:
    cooldown = loss_cooldown_enhanced  # 默认 5 分钟
    → 冷却期内不开仓
```

#### 7.5.3 方向性亏损衰减

```python
# 连续同方向亏损后，降低该方向仓位
if dir_consecutive_losses >= 2:
    position_mult *= dir_loss_pos_decay  # 默认 0.5
    position_mult = max(position_mult, dir_loss_min_mult)  # 默认 0.2
```

#### 7.5.4 方向翻转冷却

```python
# 方向翻转需要更强确认
if flip_cooldown_remaining > 0:
    → 需要 flip_strong_confirm (默认 4) 倍确认
```

**参数:**
- `flip_cooldown_seconds`: 翻转冷却 (默认 120s)
- `flip_strong_confirm`: 强确认倍数 (默认 4)

### 7.6 仓位管理

#### 7.6.1 动态仓位

```python
# 根据近期胜率动态调整仓位
if recent_win_rate > threshold:
    order_pct = order_pct_win  # 默认 5%
else:
    order_pct = order_pct_loss  # 默认 2%
```

#### 7.6.2 加仓逻辑

```python
# 盈利达到阈值后加仓
if pnl_pct >= scale_in_pct and not scale_in_done:
    → 加仓 (增加合约数量)
```

**参数:**
- `scale_in_enabled`: 是否启用 (默认 true)
- `scale_in_pct`: 加仓触发百分比 (默认 3%)
- `scale_in_threshold`: 正股加仓阈值 (默认 0.1%)

---

## 8. 仓位管理与退出逻辑

### 8.1 退出检查顺序

```
_check_position() 每 5 秒调用:

1. 强制收盘平仓检查 (16:00 ET)
2. DTE 过期检查
3. 条件单触发检查
4. 长桥持仓验证 (每 60s)
5. 获取正股价格 (多层兜底)
6. 获取期权价格 (tick → quote → BS估算)
7. 计算 P&L

退出决策 (按优先级):
  P0: Tick 实时止损 (-10%)
  L1: 期权价格止损 (-26%)
  → 快速止盈 (2min/25%)
  → 慢趋势专用风控
  → 分阶段超时
  → 百分比止盈 (55%)
  → 动态止盈 (100% → 半仓)
  → 正股跟踪止损 (半仓后)
  → 期权峰值回撤 (半仓后 30%)
  → 硬超时 (半仓后)
```

### 8.2 期权价格获取 (三级兜底)

```python
# 1. Tick 实时缓存 (最优先)
opt_price = self._tick_price_cache.get(opt_symbol)

# 2. Quote API 实时查询
if opt_price is None:
    opt_price = self.quote_ctx.quote([opt_symbol]).last_done

# 3. Black-Scholes 估算 (兜底)
if opt_price is None:
    opt_price = bs_estimate(current_stock, strike, T, r, sigma)
```

### 8.3 平仓执行

```python
def _close_position(reason):
    # 1. 交易锁保护 (L2)
    # 2. 撤销条件单
    # 3. 验证 broker 持仓
    # 4. 获取 bid/ask 评估滑点
    # 5. 根据 spread 选择下单方式:
    #    - spread > 15% → 限价单 (bid)
    #    - spread ≤ 15% → 市价单
    # 6. 等待成交 (最多 5 次重试)
    # 7. 记录 P&L
    # 8. 通知飞书
    # 9. 更新状态
```

---

## 9. 1DTE 子系统

### 9.1 概述

1DTE 子系统在 13:30 ET 启动，使用次日到期的期权，提供更长的持仓时间和更大的时间价值缓冲。

### 9.2 信号生成器 (OneDTESignalGenerator)

**文件:** `src/signals/generator_1dte.py`

与 0DTE 的差异：

| 参数 | 0DTE | 1DTE |
|------|------|------|
| Gap 阈值 | 0.3% | 0.5% |
| RSI 超买 | 75 | 80 |
| RSI 超卖 | 25 | 20 |
| 确认延迟 | 无 | 1 分钟 |
| 最新开仓时间 | 13:30 | 15:40 |

### 9.3 仓位管理器 (OneDTEPosition)

**文件:** `src/risk/position_1dte.py`

独立的状态机，支持：
- 隔夜持仓逻辑
- 次日恢复交易
- 独立的跟踪止损参数
- 与 0DTE 仓位互斥

### 9.4 1DTE 退出逻辑

与 0DTE 共享大部分退出逻辑，但有以下差异：

- **止损:** 与 0DTE 相同
- **超时:** 使用独立的时间窗口
- **隔夜:** 15:50 未平仓可选择隔夜持有
- **次日:** 次日开盘后继续监控

---

## 10. PA-Strategy v1.1

### 10.1 概述

PA (Price Action) 策略是独立于主突破策略的辅助交易引擎，基于纯粹的价格行为分析。

**文件:** `src/pa_strategy/`

### 10.2 架构

```
PAEngine (核心引擎)
  ├── PAConfig (配置管理)
  ├── PAState (状态管理)
  ├── PASignalDetector (信号检测)
  │     ├── 结构支撑/阻力
  │     ├── 摆动点分析
  │     ├── 回撤确认
  │     ├── 耗尽检测
  │     └── 低成交量模式
  └── PARiskManager (风险管理)
        ├── 仓位计算
        ├── 时间止损
        ├── 跟踪止盈
        └── 保本止损
```

### 10.3 信号类型

| 类型 | 说明 | 入场条件 |
|------|------|----------|
| Main | 主趋势跟随 | 摆动点突破 + 成交量确认 |
| Reversal | 关键位置反转 | 支撑/阻力 + 反转 K 线 |
| Exhaustion | 趋势耗尽 | 连续 K 线 + 成交量萎缩 |
| Low Volume | 低成交量模式 | 成交量 < 均值 × 0.5 + 大实体 |

### 10.4 风控参数

```python
# PA 策略独立风控
risk_per_trade_pct = 0.01  # 每笔风险 1%
max_0dte_trades = 10
max_1dte_trades = 3
max_reversal_per_day = 2
consecutive_loss_reduce = {count: 2, risk_to: 0.005}
max_consecutive_loss_stop = 3

# 时间止损
time_stop_0dte_main = 12  # 分钟
time_stop_0dte_aux = 18
time_stop_1dte_main = 25
time_stop_1dte_aux = 35

# 跟踪止盈
trail_activate_0dte = 0.20  # 20% 激活
trail_drop_0dte = 0.15%     # 回撤 0.15% 触发
breakeven_active_0dte = 0.10 # 盈利 10% 后保本
```

---

## 11. 宏观情绪模块 (WSS v5.2)

### 11.1 概述

WSS (Weighted Sentiment Score) 通过分析 QQQ 权重股的开盘表现，计算市场整体情绪。

### 11.2 计算流程

```
1. 09:30 ET 获取 QQQ 前 20 权重股的开盘快照
2. 计算每只股票的涨跌幅
3. 按权重加权计算 WSS
4. 结合 PCR (Put/Call Ratio) 调整
5. 输出: WSS ∈ [-1, +1]
```

### 11.3 WSS 解读

| 范围 | 含义 | 对信号的影响 |
|------|------|-------------|
| > +0.3 | 强烈看多 | 增强 Call 信号 |
| +0.1 ~ +0.3 | 温和看多 | 轻微增强 |
| -0.1 ~ +0.1 | 中性 | 无影响 |
| -0.3 ~ -0.1 | 温和看空 | 轻微增强 Put |
| < -0.3 | 强烈看空 | 增强 Put 信号 |

### 11.4 PCR 调整

```python
if pcr < pcr_bull_threshold:  # 0.7
    wss += pcr_impact * 0.2   # 看多增强
elif pcr > pcr_bear_threshold:  # 1.2
    wss -= pcr_impact * 0.2   # 看空增强
```

---

## 12. 执行层

### 12.1 架构

```
┌─────────────────────────────────────┐
│         TradeExecutor (执行器)       │
│    src/execution/executor.py        │
├─────────────────────────────────────┤
│  ┌──────────────┐  ┌──────────────┐ │
│  │ AlpacaBroker │  │LongBridgeBroker│ │
│  │  (备用通道)   │  │  (主通道)     │ │
│  └──────────────┘  └──────────────┘ │
│                                      │
│  ┌──────────────────────────────┐   │
│  │      OrderManager (订单管理)   │   │
│  │  - 订单状态追踪               │   │
│  │  - 超时处理                   │   │
│  │  - 部分成交管理               │   │
│  └──────────────────────────────┘   │
└─────────────────────────────────────┘
```

### 12.2 LongBridge Broker

**文件:** `src/execution/longbridge_broker.py`

封装 LongBridge SDK 的交易功能：

```python
class LongBridgeBroker(BrokerBase):
    async def submit_order(order) -> broker_order_id
    async def cancel_order(broker_order_id) -> bool
    async def get_order_status(broker_order_id) -> dict
    async def get_positions() -> list[dict]
    async def get_account() -> dict
```

### 12.3 订单管理

**文件:** `src/execution/order_manager.py`

- 订单状态追踪 (Submitted → Filled / Rejected)
- 超时处理 (未成交自动撤单)
- 部分成交管理
- 滑点统计

### 12.4 条件单管理

系统支持在 LongBridge 创建条件单，用于自动止损止盈：

```python
# 止损条件单
if option_price <= stop_price:
    → 自动触发卖出

# 止盈条件单
if option_price >= take_profit_price:
    → 自动触发卖出
```

**注意:** 条件单与手动平仓互斥，手动平仓前会先撤销条件单。

---

## 13. 数据层

### 13.1 架构

```
src/data/
  ├── sources.py    # 数据源抽象 (LongBridge, Polygon, etc.)
  ├── fetcher.py    # 数据获取器 (带缓存)
  ├── cache.py      # 本地缓存管理
  ├── quality.py    # 数据质量检查
  └── models.py     # 数据模型
```

### 13.2 数据源

| 数据源 | 类型 | 用途 |
|--------|------|------|
| LongBridge SDK | 实时行情 | Tick 价格、K 线、期权链 |
| LongBridge SDK | 历史数据 | 开盘前加载历史 K 线 |
| BS 模型 | 估算 | 期权价格兜底 |

### 13.3 缓存策略

- **Tick 缓存:** `_tick_price_cache`，内存级，实时更新
- **K 线缓存:** `one_min_candles`，内存级，每分钟聚合
- **历史缓存:** 本地文件，每日更新

### 13.4 数据质量

`quality.py` 提供数据质量检查：

- 缺失值检测
- 异常值过滤
- 时间戳连续性验证
- 价格合理性检查

---

## 14. 监控与运维 (Phase 1-4)

### 14.1 Phase 1: 实时监控

**文件:** `src/monitor/`

```
LiveMonitor
  ├── PnL Engine    # 实时盈亏计算
  ├── Alert Engine  # 告警引擎
  ├── Greek Monitor # Greek 敞口监控
  └── Notifier      # 通知发送
```

**功能:**
- 实时 P&L 计算与显示
- 异常告警 (大幅亏损、连接断开等)
- Greek 敞口监控 (Delta, Gamma, Theta, Vega)

### 14.2 Phase 2: 绩效分析

**文件:** `src/performance/`

```
PerformanceAnalyzer
  ├── Metrics Calculator   # 指标计算
  └── Report Generator     # 报告生成
```

**指标:**
- 胜率
- 盈亏比
- 最大回撤
- 夏普比率
- 日/周/月统计

### 14.3 Phase 3: 高级分析

**文件:** `src/replay_analyzer/`

```
ReplayAnalyzer
  ├── Data Loader       # 历史数据加载
  ├── Replay Engine     # 回放引擎
  ├── Trade Analyzer    # 交易分析
  ├── Signal Analyzer   # 信号分析
  ├── Risk Analyzer     # 风险分析
  ├── Market Context    # 市场环境分析
  └── Report Builder    # 报告构建
```

### 14.4 Phase 4: DevOps

**文件:** `src/devops/`

```
DevOps
  ├── Health Checker    # 健康检查
  ├── Backup Manager    # 备份管理
  ├── Log Manager       # 日志管理 (审计日志)
  └── Scheduler         # 定时任务调度
```

---

## 15. 状态持久化与对账

### 15.1 状态文件

| 文件 | 用途 | 更新频率 |
|------|------|----------|
| `state.json` | 当前持仓状态 | 每次状态变化 |
| `records/YYYY-MM-DD.json` | 每日交易记录 | 每次平仓 + 日终 |
| `longbridge_orders.json` | Broker 订单缓存 | 每次同步 |
| `pending_positions.json` | 未平仓待匹配 | 启动时 |

### 15.2 state.json 结构

```json
{
  "position": {
    "opt_symbol": "QQQ260618C520000.US",
    "entry_price": 520.50,
    "entry_opt_price": 3.35,
    "contracts": 2,
    "dir": "call",
    "entry_time": "2026-06-18T10:15:00",
    "max_pnl_pct": 25.5,
    "half_closed": false,
    "stock_peak": 521.20,
    "signal_type": "breakout",
    "stop_status": "active"
  },
  "one_dte_position": { ... },
  "daily_pnl": 150.00,
  "trades_today": [ ... ],
  "events": [ ... ]
}
```

### 15.3 对账流程

#### 启动对账

```
1. 读取 longbridge_orders.json
2. FIFO 配对买卖订单
3. 识别未平仓持仓 → 保存到 pending_positions.json
4. 与 records/ 文件比对，补充缺失记录
```

#### 隔夜对账

```
1. 读取 pending_positions.json (昨日未平仓)
2. 查找今日对应的卖出订单
3. FIFO 配对计算盈亏
4. 更新 pending 记录为已完成
5. 补充到今日交易记录
```

### 15.4 Broker 对账

```python
def _reconcile_trades_from_broker():
    # 1. 读取 longbridge_orders.json
    # 2. 过滤 Filled 状态的订单
    # 3. 按 symbol 分组
    # 4. FIFO 配对买卖
    # 5. 计算每笔的 P&L
    # 6. 保存未平仓到 pending
```

---

## 16. 通知系统

### 16.1 飞书通知

**触发事件:**
- 开仓通知 (含信号详情)
- 平仓通知 (含 P&L)
- 止损/止盈触发
- 每日交易总结
- 系统异常告警

**消息格式:**
```
⏱ 10:15:30
[QQQ Trader]
[X] 平仓: 百分比止盈(+55.2%≥55%)
期权: QQQ260618C520000.US
入场: $3.35 → 平仓: $5.20
🟢 盈利: +55.22% ($370.00)
订单: 12345678
```

### 16.2 每日总结

```
[STAT] 每日交易总结
[X] 2026-06-18
[UP] 交易次数: 5 (做多3 做空2)
[TROPHY] 胜率: 3胜/2负 (60.0%)
[PnL] 累计盈亏: $+1,250.00
[X] 策略: v6.4

--- 交易明细 ---
1. [OK] 做多 QQQ260618C520000.US | 2张 | $3.35→$5.20 | $+370.00 (+55.2%)
   平仓原因: 百分比止盈
2. [FAIL] 做空 QQQ260618P518000.US | 1张 | $2.10→$1.85 | $-250.00 (-11.9%)
   平仓原因: 止损
...
```

---

## 17. 配置参数参考

### 17.1 信号参数 (`signal`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `rsi_period` | 14 | RSI 周期 |
| `rsi_overbought` | 80 | RSI 超买线 |
| `rsi_oversold` | 30 | RSI 超卖线 |
| `lookback` | 2 | 突破回看周期 |
| `vol_mult` | 0.4 | 成交量倍数 |
| `min_body` | 0.00015 | 最小 K 线实体 |
| `max_gap` | 0.005 | 最大缺口 |
| `min_signal_score` | 60 | 最低信号分数 |
| `min_signal_score_call` | 70 | Call 最低分数 |
| `min_signal_score_put` | 50 | Put 最低分数 |
| `pre_breakout_enabled` | false | 预突破开关 |
| `reversal_enhanced_enabled` | true | 增强反转开关 |
| `realtime_trigger_enabled` | true | 实时触发开关 |
| `realtime_cooldown_seconds` | 30 | 实时触发冷却 |

### 17.2 风险参数 (`risk`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `capital` | 100000 | 总资金 |
| `order_pct` | 15% | 基础仓位比例 |
| `sl` | 0.25 | 基础止损 (25%) |
| `tp_partial_pct` | 1.0 | 动态止盈阈值 (100%) |
| `tp_take_profit_pct` | 0.55 | 百分比止盈 (55%) |
| `tp_trail_drop` | 0.3 | 跟踪止盈回撤 (30%) |
| `stock_trail_pct` | 0.003 | 正股跟踪回撤 (0.3%) |
| `daily_limit` | 25 | 每日最大亏损 ($25K) |
| `realtime_stop_loss_pct` | 26 | 实时止损 (26%) |
| `use_price_action_stop` | true | Tick 止损开关 |
| `price_action_tick_stop_pct` | -10 | Tick 止损阈值 |
| `scale_in_enabled` | true | 加仓开关 |
| `flip_cooldown_seconds` | 120 | 方向翻转冷却 |

### 17.3 交易时间 (`trading`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `start_time` | "21:35" | 开始时间 (北京时间) |
| `end_time` | "03:50" | 结束时间 (北京时间) |
| `check_interval` | 5 | 检查间隔 (秒) |
| `post_open_cooldown` | 5 | 开盘后冷却 (分钟) |
| `loss_cooldown` | 1 | 亏损冷却 (分钟) |

---

## 18. 已知问题与改进方向

### 18.1 已知问题

1. **entry_opt_price 异常:** Black-Scholes 兜底可能产生极小价格 (< $0.05)，导致 P&L 计算异常
   - **修复:** v6.4 已添加 `< $0.05` 兜底和 `pnl_pct < 500` 防护

2. **进程重启后状态恢复:** kill -9 不会调用 stop()，可能导致状态丢失
   - **缓解:** 启动时的对账机制 + pending_positions.json

3. **Windows 文件替换:** os.replace() 可能因文件被占用失败
   - **缓解:** 重试机制 + 回退写入

### 18.2 改进方向

1. **信号源优化:** 机器学习模型替代固定阈值
2. **执行优化:** TWAP/VWAP 算法拆分大单
3. **多品种支持:** 扩展到 SPY, IWM 等 ETF
4. **回测框架:** 集成历史回测与参数优化
5. **Web 仪表盘:** 实时监控与参数调整界面
6. **期权链分析:** 自动选择最优行权价

---

## 附录 A: 文件结构

```
qqq-trading-system-main/
├── live_trader.py          # 主引擎 (~8200 行)
├── config_manager.py       # 配置管理
├── settings.json           # 配置文件
├── state.json              # 持久化状态
├── trader_web.py           # Web 仪表盘
├── update_gist.py          # Gist 同步
├── src/
│   ├── data/               # 数据层
│   │   ├── sources.py      # 数据源
│   │   ├── fetcher.py      # 数据获取
│   │   ├── cache.py        # 缓存管理
│   │   ├── quality.py      # 数据质量
│   │   └── models.py       # 数据模型
│   ├── signals/            # 信号层
│   │   └── generator_1dte.py  # 1DTE 信号
│   ├── risk/               # 风控层
│   │   └── position_1dte.py   # 1DTE 仓位
│   ├── execution/          # 执行层
│   │   ├── executor.py     # 执行器
│   │   ├── longbridge_broker.py  # LongBridge 适配
│   │   ├── order_manager.py     # 订单管理
│   │   └── models.py       # 执行模型
│   ├── monitor/            # 监控层
│   │   ├── monitor.py      # 实时监控
│   │   ├── pnl_engine.py   # PnL 引擎
│   │   ├── alert_engine.py # 告警引擎
│   │   ├── greek_monitor.py # Greek 监控
│   │   └── notifier.py     # 通知器
│   ├── performance/        # 绩效层
│   │   ├── analyzer.py     # 分析器
│   │   ├── metrics.py      # 指标计算
│   │   └── report_generator.py  # 报告生成
│   ├── pa_strategy/        # PA 策略
│   │   ├── pa_engine.py    # PA 引擎
│   │   ├── pa_config.py    # PA 配置
│   │   ├── pa_signal.py    # PA 信号
│   │   ├── pa_risk.py      # PA 风控
│   │   └── pa_state.py     # PA 状态
│   ├── replay_analyzer/    # 回放分析
│   │   ├── replay_engine.py
│   │   ├── trade_analyzer.py
│   │   ├── signal_analyzer.py
│   │   ├── risk_analyzer.py
│   │   └── report_builder.py
│   ├── devops/             # 运维层
│   │   ├── health.py       # 健康检查
│   │   ├── backup.py       # 备份管理
│   │   ├── log_manager.py  # 日志管理
│   │   └── scheduler.py    # 定时任务
│   └── premarket_snapshot.py  # 盘前快照
├── records/                # 交易记录
│   └── YYYY-MM-DD.json
├── logs/                   # 日志目录
└── data/                   # 数据目录
    └── qqq_weights.json    # QQQ 权重股
```

---

## 附录 B: 期权代码格式

```
QQQ YYMMDD C/P STRIKE × 1000 .US

示例:
QQQ260618C520000.US
│   │     │ │
│   │     │ └── 行权价 $520.000 (520000/1000)
│   │     └──── Call
│   └────────── 到期日 2026-06-18
└────────────── 标的 QQQ
```

---

## 附录 C: 关键算法

### C.1 Black-Scholes 期权定价 (兜底)

```python
def bs_estimate(S, K, T, r, sigma, is_call=True):
    """
    S: 正股价格
    K: 行权价 (entry_stock ± offset)
    T: 剩余时间 (年化)
    r: 无风险利率 (0.05)
    sigma: 波动率 (0.25)
    """
    d1 = (log(S/K) + (r + sigma²/2)*T) / (sigma * sqrt(T))
    d2 = d1 - sigma * sqrt(T)
    
    if is_call:
        return S * N(d1) - K * exp(-r*T) * N(d2)
    else:
        return K * exp(-r*T) * N(-d2) - S * N(-d1)
```

### C.2 FIFO 配对算法

```python
def fifo_match(buys, sells):
    """
    按先进先出原则配对买卖订单
    计算每对的 P&L
    """
    unmatched = list(buys)
    total_pnl = 0
    
    for sell in sells:
        remaining = sell.qty
        while remaining > 0 and unmatched:
            buy = unmatched[0]
            match_qty = min(remaining, buy.qty)
            pnl = match_qty * (sell.price - buy.price) * 100
            total_pnl += pnl
            buy.qty -= match_qty
            remaining -= match_qty
            if buy.qty <= 0:
                unmatched.pop(0)
    
    return total_pnl
```

---

**文档结束**

*本文档基于 v6.4 代码库自动生成，如有疑问请联系系统维护者。*
