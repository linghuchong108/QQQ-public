# QQQ 0DTE/1DTE 期权日内策略 — 系统设计文档

> 版本: v6.4 | 更新: 2026-05-27 | 作者: QQQ-Alpha

---

## 目录

1. [系统概览](#1-系统概览)
2. [核心架构](#2-核心架构)
3. [信号生成引擎](#3-信号生成引擎)
4. [市场状态自适应](#4-市场状态自适应)
5. [四层过滤系统](#5-四层过滤系统)
6. [信号类型详解](#6-信号类型详解)
7. [风险管理](#7-风险管理)
8. [持仓管理与退出](#8-持仓管理与退出)
9. [执行系统](#9-执行系统)
10. [参数配置](#10-参数配置)
11. [已知问题与改进方向](#11-已知问题与改进方向)

---

## 1. 系统概览

### 1.1 策略定位

| 属性 | 值 |
|------|-----|
| 标的 | QQQ ETF |
| 交易品种 | 0DTE（当日到期）+ 1DTE（次日到期）期权 |
| 策略类型 | 趋势突破 + 衰竭反转 |
| 交易频率 | 日均 5-15 笔 |
| 交易时段 | 09:35 - 15:50 ET（0DTE）/ 13:30 - 15:40 ET（1DTE） |
| 资金规模 | $100,000 |
| 单笔仓位 | 8% 资金（动态调整） |

### 1.2 核心逻辑

```
QQQ 1分钟K线 → 市场状态检测 → 突破/反转信号 → 四层过滤 → 下单 → 动态退出
```

策略包含**两条信号路径**：
1. **突破信号**：价格突破近N根K线高低点，在趋势/中性市场中使用
2. **衰竭反转**：价格从日内高点/低点大幅回撤后反弹，在超跌/超涨时使用

### 1.3 系统组件

```
live_trader.py (5096行)
├── FilterEngine          # 预计算滤镜引擎（SMA/MACD/VWAP/趋势）
├── MicroRegimeDetector   # 5分钟微状态检测器
├── QQQLiveTrader         # 主交易类
│   ├── _on_candlestick() # K线回调（核心信号检测）
│   ├── _check_signal_20s() # 5秒轮询（前置信号+加仓）
│   ├── _check_breakout() # 突破信号
│   ├── _check_reversal() # 原版衰竭反转
│   ├── _check_reversal_enhanced() # 增强版反转
│   ├── _check_exhaustion() # 趋势衰竭
│   ├── _check_1dte_signal() # 1DTE信号
│   ├── detect_pre_breakout() # 前置实时突破
│   ├── _execute_trade()  # 下单执行
│   ├── _check_position() # 持仓监控（5秒轮询）
│   └── _close_position() # 平仓
├── OneDTESignalGenerator # 1DTE信号生成器
└── OneDTEPositionManager # 1DTE持仓管理
```

---

## 2. 核心架构

### 2.1 数据流

```
长桥API → 1分钟K线推送 → _on_candlestick()
                              ↓
                    FilterEngine.update()     ← 预计算所有滤镜状态
                    MicroRegimeDetector.update() ← 微状态检测
                              ↓
                    _check_breakout()         ← 突破信号检测
                    _check_reversal_enhanced() ← 增强反转检测
                    _check_reversal()         ← 原版反转检测
                    _check_exhaustion()       ← 趋势衰竭检测
                    _check_1dte_signal()      ← 1DTE信号检测
                              ↓
                         四层过滤
                              ↓
                         _execute_trade()     ← 下单
                              ↓
                    _check_position()         ← 每5秒持仓监控
                    _realtime_pnl_monitor()   ← 每秒PnL监控线程
```

### 2.2 时间轴

| 时间 (ET) | 事件 |
|-----------|------|
| 09:30 | 开盘，预加载历史K线 |
| 09:35 | 0DTE交易窗口开始 |
| 09:35-09:45 | 开盘前15分钟：需要连续3根同向K线才允许交易 |
| 10:00-15:30 | 正常交易时段 |
| 13:30 | 1DTE交易窗口开始 |
| 15:40 | 1DTE交易窗口结束 |
| 15:50 | 0DTE交易窗口结束 |
| 15:55 | 强制平仓所有0DTE持仓 |
| 16:00 | 收盘 |

### 2.3 K线聚合

系统**直接使用1分钟K线**（不做5分钟聚合）：
- 长桥API推送1分钟已完成K线
- `_on_candlestick()` 只处理 `is_confirmed=True` 的K线
- 5秒轮询 `_check_signal_20s()` 不做信号检测（避免假K线污染），只用于：
  - 前置实时突破信号（基于tick价格）
  - 分批加仓检查
  - 1DTE持仓监控

---

## 3. 信号生成引擎

### 3.1 突破信号 (`_check_breakout`)

**核心逻辑**：价格突破近N根K线的高低点。

```python
# 动态lookback（根据市场状态）
lb = regime_params['lookback']  # 趋势市3根，震荡市2根，中性3根

# 突破检测
upper = max(c['high'] for c in cs[-lb-1:-1])
lower = min(c['low'] for c in cs[-lb-1:-1])

if entry_price > upper and gap_up < max_gap:
    sig_dir = 'call'
elif entry_price < lower and gap_dn < max_gap:
    sig_dir = 'put'
```

**过滤条件**（按顺序）：
1. RSI 不在极端区域（30-70）
2. 时段风控（9:30-9:45 需连续3根同向K线）
3. 动量衰竭检测（高点递减/低点递增拒绝）
4. 量价背离检测（价格高位但量能萎缩拒绝）
5. 动量确认（当前K线同向）
6. 量能确认（成交量 ≥ 均量 × 动态倍数）
7. 实体确认（K线实体 ≥ 动态阈值）
8. VWAP偏离度过滤（价格远离VWAP超过0.3%拒绝）
9. 价格位置过滤（不在日内极高/极低位）
10. 回踩确认（趋势市需要前一根反向K线，连续3根同向可豁免）
11. 预加载滤镜（SMA20/50/VWAP/MACD/趋势/位置，6取N）
12. 冷却检查（亏损后同方向冷却）
13. L1/L2/L3 方向一致性控制

### 3.2 衰竭反转信号 (`_check_reversal`)

**核心逻辑**：价格从日内高点/低点大幅回撤后出现反弹确认。

```
做多条件：
  - 价格从日内最高点下跌 ≥ 2%（reversal_drop）
  - 前一根K线收阳（反弹确认）
  - 前一根K线实体 ≥ 0.1%（reversal_bounce）

做空条件：
  - 价格从日内最低点上涨 ≥ 2%
  - 前一根K线收阴（回调确认）
  - 前一根K线实体 ≥ 0.1%
```

**特点**：每天只触发1次（`reversal_fired`标记）。

### 3.3 增强版反转信号 (`_check_reversal_enhanced`)

在原版基础上增加5个额外条件：
1. **VWAP关键价位触碰**：价格跌到VWAP下方/涨到VWAP上方
2. **恐慌情绪极值**：前一根成交量 > 20根均量×2.0，当前回落至均量以下
3. **反转K线形态**：锤子线/看涨吞没（做多）、上吊线/看跌吞没（做空）
4. **波动率条件**：当前5分钟波动率 ≥ 0.3%
5. **RSI辅助**：RSI < 35（做多）/ RSI > 65（做空）

### 3.4 趋势衰竭信号 (`_check_exhaustion`)

**核心逻辑**：连续3根同向K线后出现十字星/长影线 + RSI极端。

```
做空条件：
  - 连续3根阳线
  - 第4根是十字星（实体 < 振幅×30%）或长上影（上影 > 实体×2）
  - RSI > 70

做多条件：
  - 连续3根阴线
  - 第4根是十字星或长下影
  - RSI < 30
```

### 3.5 前置实时突破信号 (`detect_pre_breakout`)

**核心逻辑**：在5秒轮询中，用tick价格检测突破，无需等待K线收盘。

```
条件：
  - 价格突破近N根已完成K线的高低点
  - tick动量确认（最近3个tick中值 vs 前3个tick中值）
  - RSI不在极端区域（20-80）
  - 成交量爆发（当前K线估计量 > 10根均量 × 1.5）
  - 每日最多5次
  - 仓位减半（pos_mult=0.5）
```

### 3.6 1DTE信号 (`_check_1dte_signal`)

**与0DTE完全一致的四层突破策略**，仅参数差异：
- RSI: >80/<20（比0DTE更宽松）
- Gap: 0.5%（比0DTE更宽松）
- 直接开仓，无需2-bar确认
- 使用次日到期的期权合约

---

## 4. 市场状态自适应

### 4.1 宏观状态 (`FilterEngine.detect_regime`)

基于最近20根K线检测三种状态：

| 状态 | 条件 | 特征 |
|------|------|------|
| **trending** | 趋势强度高 + 方向一致 + 波动放大 | 单边行情 |
| **choppy** | 趋势强度低 + 方向不一致 + 波动收敛 | 震荡行情 |
| **neutral** | 混合状态 | 默认 |

**评分系统**：
```python
trending_score = trend_strength × 0.4 + consistency × 0.3 + range_ratio × 0.3
choppy_score = (1-trend_strength) × 0.4 + (1-consistency) × 0.3 + (1-range_ratio) × 0.3

# ATR波动率辅助
if atr_pct > 0.3%: trending_score += 0.1
elif atr_pct < 0.15%: choppy_score += 0.15
```

### 4.2 动态参数

| 参数 | trending | neutral | choppy |
|------|----------|---------|--------|
| lookback | 3根 | 3根 | 2根 |
| pullback | 需要 | 不需要 | 不需要 |
| vol_mult | 0.7× | 0.8× | 0.6× |
| min_body | 0.02% | 0.03% | 0.01% |
| preloaded_pass | 6取3 | 6取3 | 6取2 |
| gap_mult | 1.5× | 1.0× | 2.0× |
| tp_partial | 100% | 80% | 50% |
| sl_pct | 25% | 25% | 30% |
| timeout | 15min | 10min | 10min |
| pos_mult | 70% | 40% | 80% |

### 4.3 微状态 (`MicroRegimeDetector`)

基于最近5根1分钟K线的快速状态检测：

| 状态 | 条件 |
|------|------|
| **micro_trending** | 价格斜率大 + 波动率冲击 + 成交量冲击 |
| **micro_choppy** | 价格斜率小 + 波动率收缩 |
| **micro_neutral** | 其他 |

**用途**：前置突破信号的lookback选择（micro_trending用2根，其他用3根）。

---

## 5. 四层过滤系统

### 5.1 过滤层级

```
第一层：预加载滤镜（SMA20/50/VWAP/MACD/趋势/位置）→ 6取N
第二层：突破检测（价格突破近N根K线高低点）
第三层：动量确认（当前K线同向）
第四层：核心过滤（量能 + 动量 + 实体）
```

### 5.2 预加载滤镜详情

| 滤镜 | 做多条件 | 做空条件 |
|------|----------|----------|
| **SMA20** | 价格 > SMA20 且 SMA20 上升 | 价格 < SMA20 且 SMA20 下降 |
| **SMA50** | 价格 > SMA50 | 价格 < SMA50 |
| **价格位置** | 当日位置 < 85% | 当日位置 > 15% |
| **趋势** | 最近5根 ≥ 3阳 | 最近5根 ≥ 3阴 |
| **VWAP** | 价格 > VWAP | 价格 < VWAP |
| **MACD** | MACD柱 > 0 | MACD柱 < 0 |

**通过规则**：6个滤镜中至少通过N个（N根据regime动态调整）。

**trending特殊规则**：MACD降级为可选（急涨初期MACD可能还没翻正），5取4。

### 5.3 核心过滤详情

| 过滤 | 条件 |
|------|------|
| **量能** | 当前成交量 ≥ 20根均量 × vol_mult |
| **动量** | 当前K线收阳（做多）/ 收阴（做空） |
| **实体** | K线实体 ≥ min_body |

---

## 6. 信号类型详解

### 6.1 信号类型汇总

| 类型 | 触发条件 | 仓位 | 止损 | 止盈 | 超时 |
|------|----------|------|------|------|------|
| **breakout** | 四层突破过滤全通过 | 100% × pos_mult | 25% | 100%平半仓 | 动态 |
| **pre_breakout** | tick实时突破 + 轻量过滤 | 50% × pos_mult | 25% | 30%平半仓 | 8min |
| **reversal** | 超跌/超涨 + 反弹确认 | 100% × dir_pos_mult | 25% | 100%平半仓 | 动态 |
| **reversal_enhanced** | VWAP+恐慌+K线形态+波动率+RSI | 100% | 15% | 100%平半仓 | 动态 |
| **exhaustion** | 连续3同向+十字星/长影+RSI极端 | 100% × dir_pos_mult | 25% | 100%平半仓 | 动态 |
| **1dte** | 四层突破（参数更宽松） | 100% × pos_mult | 25% | 100%平半仓 | 动态 |

### 6.2 信号优先级

1. 前置突破信号（5秒轮询，最快响应）
2. K线突破信号（每分钟，最可靠）
3. 增强反转信号（K线回调，高胜率）
4. 原版反转信号（增强版未触发时回退）
5. 趋势衰竭信号（独立检测）
6. 1DTE信号（13:30后启用）

---

## 7. 风险管理

### 7.1 止损体系（三层架构）

```
L1: Tick级别止损（最快，实时PnL监控线程，每秒检查）
L2: K线级别止损（_check_position，每5秒检查）
L3: 正股不利波动止损（已禁用）
```

| 止损类型 | 阈值 | 说明 |
|----------|------|------|
| **实时止损** | -26% | tick触发，异步平仓，不阻塞tick回调 |
| **期权止损** | -25%（动态） | trending/neutral=25%, choppy=30% |
| **有效止损** | max(期权止损, 实时止损) | 取两者较大值 |
| **正股止损** | 0.08%-0.12%（已禁用） | 基于正股从峰值回撤 |

### 7.2 止盈体系

| 阶段 | 条件 | 动作 |
|------|------|------|
| **部分止盈** | 盈利 ≥ 动态阈值（50%-100%） | 平仓一半 |
| **正股跟踪止损** | 正股从峰值回撤 ≥ 0.3% | 全平 |
| **期权峰值回撤** | 期权从峰值回撤 ≥ 30% | 全平（备用） |

### 7.3 超时退出

| 阶段 | 条件 | 动作 |
|------|------|------|
| **阶段1** | 持仓 ≥ 8分钟 且 盈利 < 30% | 全平 |
| **阶段2** | 持仓 ≥ 12分钟 且 盈利 < 60% | 全平 |
| **硬超时** | 持仓 ≥ 15分钟 | 全平 |

### 7.4 日级风控

| 控制 | 阈值 | 说明 |
|------|------|------|
| **日亏损熔断** | -25%资金 | 当日亏损达阈值后停止开仓 |
| **强制收盘** | 15:55 ET | 平仓所有0DTE持仓 |

### 7.5 方向一致性控制（L1/L2/L3）

| 层级 | 条件 | 效果 |
|------|------|------|
| **L2 翻转冷却** | 上一笔亏损 + 方向翻转 | 强制等待120秒 |
| **L1 反向强化** | 连续亏2笔同方向 + 开反向 | 预加载滤镜需4/6通过 |
| **L3 同向衰减** | 同方向连亏 | 仓位递减：0.5^n，最低20% |
| **胜率检查** | 最近5笔同方向胜率 < 20% | 拒绝开仓 |

### 7.6 其他风控

| 控制 | 说明 |
|------|------|
| **动量衰竭检测** | 高点递减/低点递增拒绝信号 |
| **量价背离检测** | 价格高位但量能萎缩拒绝 |
| **VWAP偏离度过滤** | 价格远离VWAP超过0.3%拒绝 |
| **时段风控** | 开盘前15分钟需连续3根同向K线 |
| **防重入锁** | 下单等待期间禁止重复开仓 |
| **DTE安全检查** | 确保只交易0DTE期权，非0DTE自动清除 |

---

## 8. 持仓管理与退出

### 8.1 价格获取优先级

```
1. Tick缓存（最实时，来自_on_tick回调）
2. Quote API（实时报价）
3. BS模型估算（备用方案）
4. 简单杠杆估算（最后兜底）
```

### 8.2 平仓逻辑 (`_close_position`)

```
1. 获取bid/ask报价
2. 如果spread > 15%：用限价单（bid价）
   否则：用市价单
3. 等待成交（5次重试，每次3秒）
4. 记录交易结果
5. 更新方向一致性控制状态
```

### 8.3 部分平仓 (`_close_partial`)

```
1. 平仓一半合约
2. 标记half_closed=True
3. 重置正股峰值（剩余仓位的跟踪从当前价开始）
4. 设置half_closed_max_pct（用于期权峰值回撤跟踪）
```

---

## 9. 执行系统

### 9.1 下单流程

```
1. 防重入锁检查
2. 长桥持仓检查（防止重复开仓）
3. 获取账户余额（支持HKD→USD转换）
4. 生成期权合约代码（OTM虚值，offset=$2）
5. 获取期权实时价格
6. 计算张数：资金% × pos_mult / (期权价 × 100)
7. 提交市价买单
8. 等待成交（5次重试，每次3秒）
9. 建立内部持仓状态
10. 验证长桥持仓
11. 订阅期权tick
12. 飞书通知
```

### 9.2 期权合约选择

```
0DTE: get_option_symbol(stock_price, direction, offset=2.0)
  - Call: strike = floor(stock + $2) → OTM虚值Call
  - Put:  strike = ceil(stock - $2)  → OTM虚值Put
  - 到期日: 今天（美东时间）

1DTE: get_option_symbol_1dte(stock_price, direction, offset=3.0)
  - Call: strike = floor(stock + $3) → OTM虚值Call
  - Put:  strike = ceil(stock - $3)  → OTM虚值Put
  - 到期日: 明天（跳过周末）
```

### 9.3 动态资金比例

| 条件 | 下单比例 |
|------|----------|
| 日盈利 ≥ 2% | 5%资金 |
| 日亏损 ≤ -5% | 2%资金 |
| 其他 | 8%资金（默认） |

---

## 10. 参数配置

### 10.1 信号参数 (`settings.json → signal`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| rsi_period | 14 | RSI周期 |
| rsi_overbought | 75 | RSI超买阈值 |
| rsi_oversold | 25 | RSI超卖阈值 |
| lookback | 3 | 突破回看K线数 |
| lookback_accel | 2 | 加速路径回看 |
| vol_mult | 0.8 | 成交量倍数阈值 |
| min_body | 0.0003 | 最小K线实体 |
| max_gap | 0.002 | 最大突破跳空 |
| reversal_drop | 0.002 | 反转跌幅阈值 |
| reversal_bounce | 0.001 | 反弹确认实体 |
| max_vwap_deviation | 0.003 | VWAP偏离阈值 |
| pre_breakout_enabled | true | 前置信号开关 |
| micro_regime_enabled | true | 微状态开关 |
| reversal_enhanced_enabled | true | 增强反转开关 |

### 10.2 风控参数 (`settings.json → risk`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| capital | 100000 | 初始资金 |
| order_pct | 15 | 下单资金百分比 |
| sl | 0.25 | 止损百分比 |
| tp | 0.30 | 止盈百分比 |
| daily_limit | 25 | 日亏损熔断百分比 |
| option_offset | 2.0 | 期权行权价偏移 |
| realtime_stop_loss_pct | 26 | 实时止损阈值 |
| flip_cooldown_seconds | 120 | 翻转冷却秒数 |
| flip_strong_confirm | 4 | 反向强化确认数 |
| dir_loss_pos_decay | 0.5 | 同向衰减因子 |
| dir_loss_min_mult | 0.2 | 同向最低仓位倍数 |
| close_spread_threshold | 15 | 平仓spread阈值% |

### 10.3 超时参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| timeout_stage1_bars | 8 | 阶段1超时（分钟） |
| timeout_stage1_min | 0.30 | 阶段1最低盈利 |
| timeout_stage2_bars | 12 | 阶段2超时 |
| timeout_stage2_min | 0.60 | 阶段2最低盈利 |
| timeout_stage3_bars | 15 | 硬超时 |

---

## 11. 已知问题与改进方向

### 11.1 已知问题

| 问题 | 严重度 | 说明 |
|------|--------|------|
| **0DTE期权spread过大** | 高 | 深度OTM的0DTE期权bid-ask spread可达50-100%，严重侵蚀利润 |
| **BS定价模型偏差** | 高 | 回测用BS模型估算期权价格，与实盘差异大（无vol smile/spread） |
| **信号质量不稳定** | 中 | 不同市场环境下信号质量差异大，震荡市假突破多 |
| **1DTE表现差** | 中 | 1DTE交易285笔仅14.4%胜率，策略可能不适合1DTE |
| **追高风险** | 中 | 突破信号容易在价格已大幅上涨后追入 |
| **2DTE误平仓Bug** | 已修复 | 启动时恢复非0DTE持仓导致误平仓 |

### 11.2 改进方向

**短期（已实现）**：
- ✅ 实时PnL监控（tick级别26%止损）
- ✅ L1/L2/L3方向一致性控制
- ✅ bid-ask spread感知平仓（spread>15%用限价单）
- ✅ 持仓恢复期权价修复
- ✅ DTE安全检查（只交易0DTE）

**中期（待优化）**：
- ⬜ 升级到5分钟K线聚合（减少噪声，更可靠的信号）
- ⬜ 更严格的突破确认（2-bar连续确认）
- ⬜ ADX阈值提高到28-30（只在强趋势中交易）
- ⬜ SMA50 + MACD + VWAP 三重趋势确认
- ⬜ 交易时段优化（避开开盘前15分钟和收盘前30分钟）

**长期（策略转型）**：
- ⬜ 卖方策略（Iron Condor / Credit Spread）— 赚theta
- ⬜ 事件驱动策略（FOMC/CPI等特定时段高胜率）
- ⬜ 直接交易QQQ股票+杠杆 — 无spread问题
- ⬜ 波动率策略（Straddle/Strangle）— 赌vol变化

### 11.3 回测版本对比

| 版本 | 交易 | 胜率 | 总PnL | 日均 | 改动 |
|------|------|------|-------|------|------|
| v4 | 594 | 12.8% | -$134,660 | -$260 | 基线(1min) |
| v5 | 525 | 11.4% | -$124,305 | -$258 | 1DTE对齐+过滤器 |
| v6 | 372 | 14.2% | -$116,430 | -$325 | ATM+方向控制 |
| v7 | 296 | 14.9% | -$118,558 | -$409 | 宽止损+长超时 |
| v8 | 287 | 8.4% | -$124,173 | -$434 | Vol Smile+Spread |
| v9 | 3 | 33.3% | -$6,046 | -$2,015 | 极严过滤 |

**结论**：参数优化有边际收益但无法根本解决问题。核心障碍是0DTE期权的spread成本和时间衰减。

---

## 附录A：关键代码位置

| 功能 | 文件 | 行号 |
|------|------|------|
| FilterEngine | live_trader.py | ~230 |
| MicroRegimeDetector | live_trader.py | ~804 |
| _check_breakout | live_trader.py | ~1830 |
| _check_reversal | live_trader.py | ~2230 |
| _check_reversal_enhanced | live_trader.py | ~2430 |
| _check_exhaustion | live_trader.py | ~2620 |
| detect_pre_breakout | live_trader.py | ~2440 |
| _check_1dte_signal | live_trader.py | ~2900 |
| _execute_trade | live_trader.py | ~3380 |
| _check_position | live_trader.py | ~3880 |
| _close_position | live_trader.py | ~4350 |
| _check_direction_consistency | live_trader.py | ~1035 |
| _record_trade_result | live_trader.py | ~1016 |
| _realtime_pnl_monitor | live_trader.py | ~1456 |
| _submit_close_order | live_trader.py | ~4013 |
| get_option_symbol | live_trader.py | ~163 |
| get_option_dte | live_trader.py | ~208 |

## 附录B：配置文件结构

```
settings.json
├── signal.*          # 信号参数（RSI/lookback/vol_mult等）
├── risk.*            # 风控参数（止损/止盈/资金等）
├── trading.*         # 交易参数（时间窗口/冷却等）
└── feishu.*          # 飞书通知配置
```

配置支持**热重载**：修改 `settings.json` 后自动生效，无需重启。

## 附录C：系统状态文件

| 文件 | 用途 |
|------|------|
| `state.json` | 实时状态（供Web仪表盘读取） |
| `today.csv` | 今日K线数据（供cron监控读取） |
| `records/YYYY-MM-DD.json` | 每日交易记录 |
| `logs/orders_YYYY-MM-DD.log` | 订单日志 |
| `backtest_results/` | 回测结果 |

---

*文档结束。有问题请找 QQQ-Alpha。*
