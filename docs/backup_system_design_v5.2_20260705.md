# QQQ 0DTE/1DTE 期权日内策略 — 系统设计文档

> **版本: v5.3 Enhanced** | 更新: 2026-06-06 | 作者: QQQ-Alpha

---

## 目录

1. [系统概览](#1-系统概览)
2. [核心架构](#2-核心架构)
3. [信号生成引擎](#3-信号生成引擎)
4. [市场状态自适应](#4-市场状态自适应)
5. [信号评分系统](#5-信号评分系统)
6. [四层过滤系统](#6-四层过滤系统)
7. [信号类型详解](#7-信号类型详解)
8. [风险管理](#8-风险管理)
9. [持仓管理与退出](#9-持仓管理与退出)
10. [执行系统](#10-执行系统)
11. [系统监控与稳定性](#11-系统监控与稳定性)
12. [宏观情绪指标](#12-宏观情绪指标)
13. [条件单系统](#13-条件单系统)
14. [参数配置](#14-参数配置)
15. [Web仪表盘](#15-web仪表盘)
16. [Cron定时任务](#16-cron定时任务)
17. [已知问题与改进方向](#17-已知问题与改进方向)

---

## 1. 系统概览

### 1.1 策略定位

| 属性 | 值 |
|------|-----|
| 标的 | QQQ ETF |
| 交易品种 | 0DTE（当日到期）+ 1DTE（次日到期）期权 |
| 策略类型 | 趋势突破 + 衰竭反转 + 趋势衰竭 |
| 交易频率 | 日均 5-15 笔 |
| 交易时段 | 09:35 - 15:50 ET（0DTE）/ 13:30 - 15:40 ET（1DTE） |
| 资金规模 | $100,000 |
| 单笔仓位 | 8%-15% 资金（动态调整） |
| 版本标识 | V5.2 |

### 1.2 核心逻辑

```
QQQ 1分钟K线 → 市场状态检测 → 突破/反转/衰竭信号 → 信号评分 → 四层过滤 → 下单 → 动态退出
```

策略包含**六条信号路径**：
1. **突破信号** (`_check_breakout`)：价格突破近N根K线高低点，在趋势/中性市场中使用
2. **衰竭反转** (`_check_reversal`)：价格从日内高点/低点大幅回撤后反弹
3. **增强版反转** (`_check_reversal_enhanced`)：VWAP+恐慌情绪+K线形态+波动率+RSI五重确认
4. **趋势衰竭** (`_check_exhaustion`)：连续3根同向K线后出现十字星/长影线
5. **前置实时突破** (`detect_pre_breakout`)：基于tick价格的实时突破检测
6. **1DTE信号** (`_check_1dte_signal`)：与0DTE相同的四层突破，参数更宽松

### 1.3 系统组件总览

```
live_trader.py (6485行)
├── SDKHealthMonitor          # SDK健康监控（30秒心跳，3次失败→重连）
├── FilterEngine              # 预计算滤镜引擎（SMA/MACD/VWAP/趋势/位置）
├── MicroRegimeDetector       # 5分钟微状态检测器
├── QQQLiveTrader             # 主交易类（5354行）
│   ├── _on_candlestick()     # K线回调（核心信号检测）
│   ├── _check_signal_20s()   # 5秒轮询（前置信号+加仓+条件单检查）
│   ├── _check_breakout()     # 突破信号（v6.3动态过滤）
│   ├── _check_reversal()     # 原版衰竭反转
│   ├── _check_reversal_enhanced()  # 增强版反转（5重确认）
│   ├── _check_exhaustion()   # 趋势衰竭
│   ├── detect_pre_breakout() # 前置实时突破（tick级别）
│   ├── _check_1dte_signal()  # 1DTE信号
│   ├── _execute_trade()      # 下单执行
│   ├── _check_position()     # 持仓监控（5秒轮询）
│   ├── _realtime_pnl_monitor()  # 实时PnL监控（独立线程，每秒）
│   ├── _submit_condition_orders()  # 提交条件单
│   ├── _check_condition_orders_filled()  # 检查条件单触发
│   ├── _watchdog_thread()    # 看门狗线程
│   ├── _state_writer_loop()  # 状态文件写入（每5秒）
│   ├── _reconcile_trades_from_broker()  # 交易对账
│   └── _sync_position_from_longbridge()  # 持仓同步
├── OneDTESignalGenerator     # 1DTE信号生成器
└── OneDTEPositionManager     # 1DTE持仓管理
```

### 1.4 辅助模块

| 模块 | 文件 | 功能 |
|------|------|------|
| Web仪表盘 | `trader_web.py` (101KB) | 实时监控页面 + REST API |
| 日报生成 | `daily_summary.py` (21KB) | 每日交易统计报告 |
| 周报生成 | `weekly_summary.py` (17KB) | 每周交易统计报告 |
| 配置管理 | `config_manager.py` (19KB) | settings.json读写+验证 |
| 应用入口 | `main_app.py` (13KB) | 系统启动入口 |
| Gist同步 | `update_gist.py` (10KB) | GitHub Gist同步 |
| 看门狗 | `watchdog.py` (2KB) | 进程监控 |
| 盘前快照 | `src/premarket_snapshot.py` | 盘前市场数据采集 |
| 1DTE信号 | `src/signals/generator_1dte.py` | 1DTE专用信号生成 |
| 1DTE持仓 | `src/risk/position_1dte.py` | 1DTE持仓管理 |

---

## 2. 核心架构

### 2.1 数据流

```
长桥API → 1分钟K线推送 → _on_candlestick()
 ↓
 FilterEngine.update()        ← 预计算所有滤镜状态（SMA/MACD/VWAP/趋势/位置）
 MicroRegimeDetector.update() ← 微状态检测（5根K线）
 ↓
 _check_breakout()            ← 突破信号检测（v6.3动态过滤）
 _check_reversal_enhanced()   ← 增强反转检测（5重确认）
 _check_reversal()            ← 原版反转检测
 _check_exhaustion()          ← 趋势衰竭检测
 _check_1dte_signal()         ← 1DTE信号检测
 ↓
 信号评分 (0-100分)            ← calculate_signal_score()
 ↓
 最低分阈值检查               ← min_signal_score / min_signal_score_call / min_signal_score_put
 ↓
 _execute_trade()             ← 下单
 ↓
 _submit_condition_orders()   ← 提交条件单（止损-28% / 止盈+45%）
 ↓
 _check_position()            ← 每5秒持仓监控
 _realtime_pnl_monitor()      ← 每秒PnL监控线程（独立线程）
 _check_condition_orders_filled() ← 每5秒检查条件单触发
```

### 2.2 5秒轮询数据流

```
_check_signal_20s() (每5秒)
 ├── detect_pre_breakout()    ← 前置实时突破（基于tick价格）
 ├── _check_scale_in()        ← 分批加仓检查
 ├── _check_1dte_position()   ← 1DTE持仓监控
 └── _check_condition_orders_filled() ← 条件单触发检查
```

### 2.3 时间轴

| 时间 (ET) | 事件 |
|-----------|------|
| 09:00 | 盘前快照采集（宏观情绪数据） |
| 09:30 | 开盘，预加载历史K线（200根1分钟） |
| 09:30 | 初始化API连接，订阅K线推送 |
| 09:35 | 0DTE交易窗口开始 |
| 09:35-09:45 | 开盘前15分钟：需要连续3根同向K线才允许交易 |
| 10:00-15:30 | 正常交易时段 |
| 13:30 | 1DTE交易窗口开始 |
| 15:40 | 1DTE交易窗口结束 |
| 15:50 | 0DTE交易窗口结束 |
| 15:55 | 强制平仓所有0DTE持仓 |
| 16:00 | 收盘，保存状态 |

### 2.4 K线聚合

系统**直接使用1分钟K线**（不做5分钟聚合）：
- 长桥API推送1分钟已完成K线
- `_on_candlestick()` 只处理 `is_confirmed=True` 的K线
- 5秒轮询 `_check_signal_20s()` 不做信号检测（避免假K线污染），只用于：
  - 前置实时突破信号（基于tick价格）
  - 分批加仓检查
  - 1DTE持仓监控
  - 条件单触发检查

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
1. 时间窗口检查（09:35-15:50 ET）
2. 无持仓检查（内部状态 + 长桥API双重验证）
3. 日亏损熔断检查
4. RSI不在极端区域（30-75）
5. 时段风控（9:30-9:45 需连续3根同向K线）
6. 市场状态检测（动态lookback）
7. 动量衰竭检测（高点递减/低点递增拒绝）
8. 量价背离检测（价格高位但量能萎缩拒绝）
9. 长上影线/长下影线拒绝
10. 量能确认（成交量 ≥ 均量 × 动态倍数）
11. 实体确认（K线实体 ≥ 动态阈值）
12. VWAP偏离度过滤（价格远离VWAP超过阈值拒绝）
13. 价格位置过滤（不在日内极高/极低位）
14. 预加载滤镜（SMA20/50/VWAP/MACD/趋势/位置，6取N）
15. 信号评分（最低分阈值检查）
16. 冷却检查（亏损后同方向冷却）
17. 方向一致性控制（L1/L2/L3）

### 3.2 衰竭反转信号 (`_check_reversal`)

**核心逻辑**：价格从日内高点/低点大幅回撤后出现反弹确认。

```
做多条件：
  - 价格从日内最高点下跌 ≥ 0.2%（reversal_drop）
  - 前一根K线收阳（反弹确认）
  - 前一根K线实体 ≥ 0.1%（reversal_bounce）

做空条件：
  - 价格从日内最低点上涨 ≥ 0.2%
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
- 时间窗口：13:30-15:40 ET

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
trending_score = trend_strength * 0.4 + consistency * 0.3 + range_ratio * 0.3
choppy_score = (1-trend_strength) * 0.4 + (1-consistency) * 0.3 + (1-range_ratio) * 0.3

# ATR波动率辅助
if atr_pct > 0.3%: trending_score += 0.1
elif atr_pct < 0.15%: choppy_score += 0.15
```

**检测维度**：
1. 波动幅度：当前5根 vs 前15根平均
2. 方向一致性：最近20根中同向比例
3. 趋势强度：价格连续创新高/低的次数（简化ADX）
4. ATR波动率：10根ATR占价格百分比
5. 价格位置：当前价格在20根范围中的位置

### 4.2 动态参数

| 参数 | trending | neutral | choppy |
|------|----------|---------|--------|
| lookback | 3根 | 3根 | 2根 |
| pullback | 需要 | 不需要 | 不需要 |
| vol_mult | 0.5× | 0.5× | 0.5× |
| min_body | 0.02% | 0.03% | 0.01% |
| preloaded_pass | 6取3 | 6取3 | 6取2 |
| gap_mult | 1.5× | 1.0× | 2.0× |
| tp_partial | 100% | 80% | 50% |
| sl_pct | 25% | 25% | 30% |
| timeout | 10min | 10min | 10min |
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

## 5. 信号评分系统

### 5.1 评分维度 (V5.2 含宏观情绪)

| 维度 | 分值 | 计算方式 |
|------|------|----------|
| 预加载滤镜通过数 | 27分 | bonus_count/6 × 27 |
| 量能强度 | 18分 | 实际量/阈值量, 上限2x |
| 动量确认 | 14分 | 阳/阴线 + 实体大小 |
| 趋势一致性 | 13分 | SMA20方向 + 近5根K线趋势 |
| VWAP确认 | 9分 | 价格与VWAP关系 |
| MACD确认 | 9分 | MACD柱方向 |
| 宏观情绪 | 10分 | 权重股WSS，数据缺失时中性5分 |
| **总计** | **100分** | |

### 5.2 最低分阈值

| 场景 | 阈值 | 说明 |
|------|------|------|
| 默认 | 60分 | `min_signal_score` |
| 做多(CALL) | 70分 | `min_signal_score_call`（宏观看空时提高） |
| 做空(PUT) | 50分 | `min_signal_score_put`（宏观看空时降低） |

### 5.3 评分示例

```
信号: PUT方向
预加载: 4/6 = 18分
量能: 1.5x = 13分
动量: 阴线+大实体 = 14分
趋势: SMA20下方 = 9分
VWAP: 价格<VWAP = 9分
MACD: MACD柱<0 = 9分
宏观: WSS=-0.3 → 0.7 = 7分
总计: 79分 ≥ 50分 → 通过
```

---

## 6. 四层过滤系统

### 6.1 过滤层级

```
第一层：预加载滤镜（SMA20/50/VWAP/MACD/趋势/位置）→ 6取N
第二层：突破检测（价格突破近N根K线高低点）
第三层：动量确认（当前K线同向）
第四层：核心过滤（量能 + 动量 + 实体）
```

### 6.2 预加载滤镜详情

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

### 6.3 核心过滤详情

| 过滤 | 条件 |
|------|------|
| **量能** | 当前成交量 ≥ 20根均量 × vol_mult |
| **动量** | 当前K线收阳（做多）/ 收阴（做空） |
| **实体** | K线实体 ≥ min_body |

---

## 7. 信号类型详解

### 7.1 信号类型汇总

| 类型 | 触发条件 | 仓位 | 止损 | 止盈 | 超时 |
|------|----------|------|------|------|------|
| **breakout** | 四层突破过滤全通过 + 评分达标 | 100% × pos_mult | 25% | 100%平半仓 | 动态 |
| **pre_breakout** | tick实时突破 + 轻量过滤 | 50% × pos_mult | 25% | 30%平半仓 | 8min |
| **reversal** | 超跌/超涨 + 反弹确认 | 100% × dir_pos_mult | 25% | 100%平半仓 | 动态 |
| **reversal_enhanced** | VWAP+恐慌+K线形态+波动率+RSI | 100% | 15% | 100%平半仓 | 动态 |
| **exhaustion** | 连续3同向+十字星/长影+RSI极端 | 100% × dir_pos_mult | 25% | 100%平半仓 | 动态 |
| **1dte** | 四层突破（参数更宽松） | 100% × pos_mult | 25% | 100%平半仓 | 动态 |

### 7.2 信号优先级

1. 前置突破信号（5秒轮询，最快响应）
2. K线突破信号（每分钟，最可靠）
3. 增强反转信号（K线回调，高胜率）
4. 原版反转信号（增强版未触发时回退）
5. 趋势衰竭信号（独立检测）
6. 1DTE信号（13:30后启用）

---

## 8. 风险管理

### 8.1 止损体系（三层架构 + 条件单）

```
L0: 条件单止损（broker端，最快，-28%触发）
L1: Tick级别止损（实时PnL监控线程，每秒检查，-30%触发）
L2: K线级别止损（_check_position，每5秒检查，动态阈值）
```

| 止损类型 | 阈值 | 说明 |
|----------|------|------|
| **条件单止损** | -28% | MIT条件单，broker端自动触发 |
| **实时止损** | -30% | tick触发，异步平仓，不阻塞tick回调 |
| **期权止损** | -25%（动态） | trending/neutral=25%, choppy=30% |
| **有效止损** | max(期权止损, 实时止损) | 取两者较大值 |

### 8.2 止盈体系

| 阶段 | 条件 | 动作 |
|------|------|------|
| **条件单止盈** | +45% | MIT条件单，broker端自动触发 |
| **部分止盈** | 盈利 ≥ 动态阈值（50%-100%） | 平仓一半 |
| **正股跟踪止损** | 正股从峰值回撤 ≥ 0.3% | 全平 |
| **期权峰值回撤** | 期权从峰值回撤 ≥ 30% | 全平（备用） |

### 8.3 超时退出

| 阶段 | 条件 | 动作 |
|------|------|------|
| **阶段1** | 持仓 ≥ 8分钟 且 盈利 < 30% | 全平 |
| **阶段2** | 持仓 ≥ 12分钟 且 盈利 < 60% | 全平 |
| **硬超时** | 持仓 ≥ 15分钟 | 全平 |

### 8.4 日级风控

| 控制 | 阈值 | 说明 |
|------|------|------|
| **日亏损熔断** | -25%资金 | 当日亏损达阈值后停止开仓 |
| **强制收盘** | 15:55 ET | 平仓所有0DTE持仓 |

### 8.5 方向一致性控制（L1/L2/L3）

| 层级 | 条件 | 效果 |
|------|------|------|
| **L2 翻转冷却** | 上一笔亏损 + 方向翻转 | 强制等待120秒 |
| **L1 反向强化** | 连续亏2笔同方向 + 开反向 | 预加载滤镜需4/6通过 |
| **L3 同向衰减** | 同方向连亏 | 仓位递减：0.5^n，最低20% |
| **胜率检查** | 最近5笔同方向胜率 < 20% | 拒绝开仓 |

### 8.6 动态资金比例

| 条件 | 下单比例 |
|------|----------|
| 日盈利 ≥ 2% | 5%资金 |
| 日亏损 ≤ -5% | 2%资金 |
| 其他 | 8%-15%资金（默认） |

### 8.7 其他风控

| 控制 | 说明 |
|------|------|
| **动量衰竭检测** | 高点递减/低点递增拒绝信号 |
| **量价背离检测** | 价格高位但量能萎缩拒绝 |
| **VWAP偏离度过滤** | 价格远离VWAP超过阈值拒绝 |
| **时段风控** | 开盘前15分钟需连续3根同向K线 |
| **防重入锁** | 下单等待期间禁止重复开仓 |
| **DTE安全检查** | 确保只交易0DTE/1DTE期权，过期自动清除 |
| **长桥持仓双重验证** | 开仓前检查长桥实际持仓，防止重复开仓 |

---

## 9. 持仓管理与退出

### 9.1 价格获取优先级

```
1. Tick缓存（最实时，来自_on_tick回调）
2. Quote API（实时报价）
3. BS模型估算（备用方案，使用scipy.stats.norm）
4. 简单杠杆估算（最后兜底，delta=0.5）
```

### 9.2 平仓逻辑 (`_close_position`)

```
1. 获取bid/ask报价
2. 如果spread > 15%：用限价单（bid价）
   否则：用市价单
3. 等待成交（5次重试，每次3秒）
4. 撤销未触发的条件单
5. 记录交易结果
6. 更新方向一致性控制状态
7. 飞书通知
```

### 9.3 部分平仓 (`_close_partial`)

```
1. 平仓一半合约
2. 标记half_closed=True
3. 重置正股峰值（剩余仓位的跟踪从当前价开始）
4. 设置half_closed_max_pct（用于期权峰值回撤跟踪）
5. 撤销条件单（剩余仓位重新提交）
```

### 9.4 条件单平仓 (`_record_condition_close`)

```
1. 检查条件单状态（Filled/Dealt/Done）
2. 根据触发类型（止损/止盈）记录结果
3. 计算盈亏
4. 保存交易记录
5. 清除内部持仓状态
6. 飞书通知
```

---

## 10. 执行系统

### 10.1 下单流程 (`_execute_trade_inner`)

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
12. 提交条件单（止损-28% / 止盈+45%）
13. 飞书通知
```

### 10.2 期权合约选择

```
0DTE: get_option_symbol(stock_price, direction, offset=2.0)
  - Call: strike = floor(stock + $2) → OTM虚值Call
  - Put: strike = ceil(stock - $2) → OTM虚值Put
  - 到期日: 今天（美东时间）

1DTE: get_option_symbol_1dte(stock_price, direction, offset=3.0)
  - Call: strike = floor(stock + $3) → OTM虚值Call
  - Put: strike = ceil(stock - $3) → OTM虚值Put
  - 到期日: 明天（跳过周末）
```

### 10.3 订单日志

所有提交的订单都会记录到 `logs/orders_YYYY-MM-DD.log`，包含：
- 订单ID
- 期权合约代码
- 方向（call/put）
- 张数
- 状态（submitted/filled/cancelled）

---

## 11. 系统监控与稳定性

### 11.1 线程管理

系统运行时启动以下守护线程：

| 线程 | 功能 | 重启策略 |
|------|------|----------|
| **StateWriter** | 每5秒写入state.json | 自动重启，最多5次 |
| **PnL-Monitor** | 每秒检查实时PnL | 自动重启，最多5次 |
| **Watchdog** | 每30秒检查系统健康 | 自动重启，最多5次 |
| **SDK-Health** | 每30秒ping API连接 | 自动重启，最多5次 |

### 11.2 SDK健康监控 (`SDKHealthMonitor`)

```python
class SDKHealthMonitor:
    def __init__(self, quote_ctx, trade_ctx, check_interval=30):
        # 每30秒ping一次API
        # 连续3次失败 → 触发重连
        # 重连失败 → 写入crash state
```

### 11.3 API重连机制

```python
def _reconnect_api(self, max_retries=10):
    # 指数退避：1s, 2s, 4s, 8s, ... 最大60s
    # 重试10次
    # 成功后：重新订阅K线 + 恢复持仓状态
    # 失败后：写入crash state，系统停止
```

### 11.4 看门狗线程 (`_watchdog_thread`)

```
每30秒检查：
1. 主循环心跳（_last_main_loop_heartbeat）
   - 超过60秒无心跳 → 强制写入状态
2. 状态文件写入检查（_last_state_save）
   - 超过30秒未写入 → 强制写入
3. API连接检查（_check_api_alive）
   - 失败 → 尝试重连
4. 线程存活检查（_check_threads）
   - 死亡线程 → 自动重启
```

### 11.5 崩溃恢复

```python
def _write_crash_state(self, error_msg):
    # 写入state.json：
    # - running: false
    # - connected: false
    # - crash: error_msg
    # - crash_time: timestamp
    # 供Web仪表盘和健康检查端点读取
```

### 11.6 持仓同步

```python
def _startup_position_sync(self):
    # 启动时强制同步持仓
    # 1. 读取state.json中的position
    # 2. 调用longbridge API获取实际持仓
    # 3. 如果有持仓但无内部状态 → 恢复持仓
    # 4. 如果有内部状态但无实际持仓 → 清除内部状态
    # 5. 恢复peak值（max_pnl_pct, stock_peak, half_closed）

def _sync_position_from_longbridge(self):
    # 从longbridge同步持仓到内部状态
    # 支持0DTE和1DTE
    # 自动识别期权合约方向（call/put）
```

### 11.7 交易对账

```python
def _reconcile_trades_from_broker(self):
    # 从broker获取今日订单
    # 与本地记录对比
    # 补充缺失的交易记录

def _reconcile_overnight_positions(self, today_trades):
    # 处理隔夜持仓（1DTE）
    # 如果昨天开的仓今天才平 → 补充记录
```

---

## 12. 宏观情绪指标

### 12.1 WSS (Weighted Sentiment Score)

V5.2引入的宏观情绪指标，范围[-1, 1]：
- WSS > 0：宏观看多（有利于CALL）
- WSS < 0：宏观看空（有利于PUT）
- WSS = None：数据缺失（使用中性值）

### 12.2 评分影响

```python
# 宏观情绪评分（10分）
if get_macro_score is not None:
    macro_raw = get_macro_score(sig_dir, wss)
    macro_score = int(macro_raw * 10)  # 0~10分
else:
    macro_raw = 0.5
    macro_score = 5  # 模块不可用时中性
```

### 12.3 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| macro_sentiment.enabled | true | 启用宏观情绪指标 |
| macro_sentiment.weight | 0.10 | 宏观情绪权重 |
| macro_sentiment.significant_threshold_pct | 0.5 | 显著涨跌幅阈值(%) |
| macro_sentiment.pcr_bull_threshold | 0.8 | PCR看涨阈值（v6.5: 0.7→0.8） |
| macro_sentiment.pcr_bear_threshold | 1.0 | PCR看跌阈值（v6.5: 1.2→1.0） |
| macro_sentiment.pcr_impact | 0.2 | PCR修正幅度 |
| macro_sentiment.wss_extreme | 0.4 | WSS极端值阈值（v6.5: 0.3→0.4） |

---

## 13. 条件单系统

### 13.1 概述

V5.2新增条件单（MIT - Market If Touched）系统，在broker端自动执行止损止盈：

```
开仓后自动提交：
  - 止损条件单: entry_price × 0.72 = -28%
  - 止盈条件单: entry_price × 1.45 = +45%
```

### 13.2 条件单生命周期

```
开仓 → _submit_condition_orders() → 条件单提交到broker
  ↓
每5秒检查 → _check_condition_orders_filled()
  ↓
触发 → _record_condition_close() → 记录交易 → 清除持仓
  ↓
平仓前 → _cancel_condition_orders() → 撤销未触发的条件单
```

### 13.3 条件单与软件止损的关系

| 层级 | 触发方式 | 阈值 | 优先级 |
|------|----------|------|--------|
| L0 条件单 | broker端自动 | -28% / +45% | 最高 |
| L1 实时止损 | 软件每秒检查 | -30% | 次高 |
| L2 期权止损 | 软件每5秒检查 | -25%（动态） | 最低 |

条件单作为"最后防线"，即使软件崩溃也能在broker端执行止损。

---

## 14. 参数配置

### 14.1 信号参数 (`settings.json → signal`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| symbol | QQQ.US | 交易标的 |
| rsi_period | 14 | RSI周期 |
| rsi_overbought | 75 | RSI超买阈值 |
| rsi_oversold | 25 | RSI超卖阈值 |
| lookback | 3 | 突破回看K线数 |
| lookback_accel | 2 | 加速路径回看 |
| vol_mult | 0.5 | 成交量倍数阈值 |
| min_body | 0.0003 | 最小K线实体 |
| max_gap | 0.002 | 最大突破跳空 |
| reversal_drop | 0.002 | 反转跌幅阈值 |
| reversal_bounce | 0.001 | 反弹确认实体 |
| max_vwap_deviation | 0.003 | VWAP偏离阈值 |
| min_signal_score | 60 | 最低信号评分 |
| min_signal_score_call | 70 | CALL最低评分 |
| min_signal_score_put | 50 | PUT最低评分 |
| trend_filter_enabled | true | 趋势方向过滤开关 |
| pre_breakout_enabled | true | 前置信号开关 |
| pre_breakout_lookback_trending | 2 | 预信号LB-趋势 |
| pre_breakout_lookback_default | 3 | 预信号LB-默认 |
| pre_breakout_vol_mult | 0.8 | 预信号量能倍数 |
| pre_breakout_max_gap | 0.002 | 预信号最大跳空 |
| pre_breakout_max_daily | 5 | 预信号每日最大次数 |
| micro_regime_enabled | true | 微状态开关 |
| reversal_enhanced_enabled | true | 增强反转开关 |

### 14.2 风控参数 (`settings.json → risk`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| capital | 100000 | 初始资金 |
| order_pct | 15 | 下单资金百分比 |
| sl | 0.25 | 止损百分比 |
| tp | 0.30 | 止盈百分比 |
| daily_limit | 25 | 日亏损熔断百分比 |
| max_trades | 999 | 日最大交易次数 |
| contract_multiplier | 100 | 合约乘数 |
| option_offset | 2.0 | 期权行权价偏移 |
| tp_partial_pct | 1.00 | 部分止盈阈值 |
| tp_trail_drop | 0.30 | 峰值回撤平仓阈值 |
| stock_trail_pct | 0.003 | 正股跟踪止损 |
| trail_activate | 0.10 | 跟踪止损激活阈值 |
| trail_drop | 0.05 | 跟踪止损回撤阈值 |
| realtime_stop_loss_pct | 30 | 实时止损阈值（v6.5: 26→30） |
| flip_cooldown_seconds | 120 | 翻转冷却秒数 |
| flip_strong_confirm | 4 | 反向强化确认数 |
| dir_loss_pos_decay | 0.5 | 同向衰减因子 |
| dir_loss_min_mult | 0.2 | 同向最低仓位倍数 |
| close_spread_threshold | 15 | 平仓spread阈值% |
| scale_in_enabled | true | 启用分批入场 |
| scale_in_pct | 3.0 | 加仓比例 |
| scale_in_threshold | 0.001 | 加仓阈值 |
| dynamic_order_pct_enabled | true | 启用动态仓位 |
| order_pct_win | 5.0 | 盈利时仓位 |
| order_pct_loss | 2.0 | 亏损时仓位 |

### 14.3 超时参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| timeout_stage1_bars | 8 | 阶段1超时（分钟） |
| timeout_stage1_min | 0.30 | 阶段1最低盈利 |
| timeout_stage2_bars | 12 | 阶段2超时 |
| timeout_stage2_min | 0.60 | 阶段2最低盈利 |
| timeout_stage3_bars | 15 | 硬超时 |

### 14.4 交易参数 (`settings.json → trading`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| start_time | 09:35 | 开盘时间(ET) |
| end_time | 15:50 | 收盘时间(ET) |
| check_interval | 5 | 检测间隔(秒) |
| post_open_cooldown | 5 | 开盘冷却(分钟) |
| loss_cooldown | 1 | 亏损冷却次数 |

### 14.5 配置热重载

配置支持**热重载**：修改 `settings.json` 后自动生效，无需重启。

```python
def _maybe_reload_config(self):
    # 检查settings.json的mtime
    # 如果有变化 → 重新加载
    # 更新FilterEngine和MicroRegimeDetector的配置
```

Web仪表盘也支持通过API修改配置：
- `GET /api/config` — 读取当前配置
- `PUT /api/config` — 保存配置（自动备份）
- `GET /api/config/schema` — 获取参数元数据
- `POST /api/config/reload` — 热重载配置

---

## 15. Web仪表盘

### 15.1 功能概述

`trader_web.py` 提供实时监控Web界面，运行在端口8888。

### 15.2 API端点

| 端点 | 方法 | 功能 |
|------|------|------|
| `/` | GET | 主监控页面 |
| `/health` | GET | 健康检查（200/503） |
| `/api/state` | GET | 实时状态JSON |
| `/api/history` | GET | 历史K线数据 |
| `/api/config` | GET/PUT | 配置读写 |
| `/api/config/schema` | GET | 参数元数据 |
| `/api/config/reload` | POST | 热重载配置 |
| `/api/heartbeat` | GET | 系统心跳检查 |
| `/api/system` | GET | 系统监控面板 |
| `/api/longbridge_orders` | GET | 长桥订单同步 |

### 15.3 状态数据

state.json包含以下信息：
- `connected` — API连接状态
- `running` — 系统运行状态
- `current_price` — QQQ当前价格
- `position` — 当前持仓详情
- `trades_today` — 今日交易记录
- `daily_pnl` — 今日盈亏
- `filter_status` — 滤镜状态
- `current_signal` — 当前信号
- `session_high/low` — 日内高低点
- `candle_count` — K线数量
- `events` — 系统事件（最近30条）
- `heartbeat` — 心跳时间戳
- `uptime_seconds` — 运行时长
- `threads` — 线程状态

---

## 16. Cron定时任务

### 16.1 任务列表

| 任务 | 时间 | 功能 |
|------|------|------|
| QQQ期权OI开盘快照 | 21:30 UTC+8 (周一-五) | 采集期权OI数据 |
| 纳指前十期权日报 | 21:31 UTC+8 (周一-五) | 纳指前十期权链分析+飞书推送 |
| 纳指前十期权盘后日报 | 04:05 UTC+8 (周二-六) | 盘后期权链分析+飞书推送 |
| 日报周报 | 05:30 UTC+8 (周二-六) | 每日交易总结+周报 |

### 16.2 技能模板

期权分析任务使用 `skills/nasdaq_daily_deep_strategist.md` 模板，包含：
- 宏观情绪矛盾识别
- 个股角色分类
- QQQ关键价位合成
- 当日/次日交易策略生成

---

## 17. 已知问题与改进方向

### 17.1 已知问题

| 问题 | 严重度 | 说明 |
|------|--------|------|
| **0DTE期权spread过大** | 高 | 深度OTM的0DTE期权bid-ask spread可达50-100%，严重侵蚀利润 |
| **BS定价模型偏差** | 高 | 备用定价用BS模型估算，与实盘差异大（无vol smile/spread） |
| **信号质量不稳定** | 中 | 不同市场环境下信号质量差异大，震荡市假突破多 |
| **1DTE表现待验证** | 中 | 1DTE策略需要更多实盘数据验证 |
| **追高风险** | 中 | 突破信号容易在价格已大幅上涨后追入 |

### 17.2 V5.2已实现功能

- ✅ 实时PnL监控（tick级别30%止损）
- ✅ 条件单系统（broker端止损止盈）
- ✅ L1/L2/L3方向一致性控制
- ✅ bid-ask spread感知平仓（spread>15%用限价单）
- ✅ 持仓恢复期权价修复
- ✅ DTE安全检查（只交易0DTE/1DTE）
- ✅ 宏观情绪指标（WSS）
- ✅ 信号评分系统（0-100分）
- ✅ 系统监控（心跳/线程/健康检查）
- ✅ 配置热重载
- ✅ 交易对账（broker同步）
- ✅ 隔夜持仓处理

### 17.3 改进方向

**短期（待优化）**：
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

---

## 附录A：关键代码位置

| 功能 | 文件 | 行号 |
|------|------|------|
| SDKHealthMonitor | live_trader.py | ~93 |
| FilterEngine | live_trader.py | ~335 |
| MicroRegimeDetector | live_trader.py | ~1033 |
| QQQLiveTrader.__init__ | live_trader.py | ~1131 |
| _calc_rsi | live_trader.py | ~1181 |
| _init_vars | live_trader.py | ~1218 |
| _record_trade_result | live_trader.py | ~1287 |
| _check_direction_consistency | live_trader.py | ~1307 |
| _save_state | live_trader.py | ~1377 |
| _init_api | live_trader.py | ~1443 |
| _preload_history | live_trader.py | ~1473 |
| _startup_position_sync | live_trader.py | ~1629 |
| _restore_peak_from_state | live_trader.py | ~1799 |
| _check_api_alive | live_trader.py | ~1838 |
| _reconnect_api | live_trader.py | ~1851 |
| _resubscribe | live_trader.py | ~1882 |
| _write_crash_state | live_trader.py | ~1894 |
| _check_threads | live_trader.py | ~1913 |
| _restart_thread | live_trader.py | ~1929 |
| get_thread_status | live_trader.py | ~1957 |
| _state_writer_loop | live_trader.py | ~1972 |
| _watchdog_thread | live_trader.py | ~1981 |
| _submit_condition_orders | live_trader.py | ~2024 |
| _cancel_condition_orders | live_trader.py | ~2055 |
| _check_condition_orders_filled | live_trader.py | ~2070 |
| _record_condition_close | live_trader.py | ~2099 |
| start | live_trader.py | ~2128 |
| stop | live_trader.py | ~2277 |
| _subscribe_option_ticks | live_trader.py | ~2293 |
| _on_tick | live_trader.py | ~2342 |
| _get_tick_price | live_trader.py | ~2457 |
| _get_option_bid_ask | live_trader.py | ~2466 |
| _realtime_pnl_monitor | live_trader.py | ~2489 |
| _on_candlestick | live_trader.py | ~2549 |
| _check_signal_20s | live_trader.py | ~2703 |
| _update_filters_current | live_trader.py | ~2780 |
| _check_breakout | live_trader.py | ~2810 |
| _check_reversal | live_trader.py | ~3190 |
| _in_0dte_window | live_trader.py | ~3322 |
| detect_pre_breakout | live_trader.py | ~3338 |
| _check_reversal_enhanced | live_trader.py | ~3453 |
| _check_exhaustion | live_trader.py | ~3586 |
| _check_stock_stop_loss | live_trader.py | ~3691 |
| _check_scale_in | live_trader.py | ~3725 |
| _get_dynamic_order_pct | live_trader.py | ~3828 |
| _check_1dte_signal | live_trader.py | ~3852 |
| _open_1dte_position | live_trader.py | ~3989 |
| _check_1dte_position | live_trader.py | ~4156 |
| _close_1dte_partial | live_trader.py | ~4324 |
| _close_1dte_position | live_trader.py | ~4378 |
| _check_longbridge_position | live_trader.py | ~4447 |
| _execute_trade | live_trader.py | ~4479 |
| _execute_trade_inner | live_trader.py | ~4491 |
| _log_order | live_trader.py | ~4767 |
| _verify_position | live_trader.py | ~4785 |
| _sync_position_from_longbridge | live_trader.py | ~4832 |
| _check_position | live_trader.py | ~4896 |
| _sync_verify_position | live_trader.py | ~5106 |
| _close_partial | live_trader.py | ~5159 |
| _submit_close_order | live_trader.py | ~5247 |
| _close_position | live_trader.py | ~5368 |
| _load_wss_background | live_trader.py | ~5464 |
| _notify_feishu | live_trader.py | ~5515 |
| _sync_gist | live_trader.py | ~5575 |
| _print_summary | live_trader.py | ~5587 |
| _send_daily_summary | live_trader.py | ~5601 |
| _sync_longbridge_orders | live_trader.py | ~5707 |
| _count_broker_trades | live_trader.py | ~5774 |
| _save_pending_records | live_trader.py | ~5788 |
| _save_pending_from_reconcile | live_trader.py | ~5866 |
| _reconcile_and_save | live_trader.py | ~5900 |
| _reconcile_trades_from_broker | live_trader.py | ~6037 |
| _reconcile_overnight_positions | live_trader.py | ~6218 |
| _save_daily_records | live_trader.py | ~6344 |

## 附录B：配置文件结构

```
settings.json
├── signal.*           # 信号参数（RSI/lookback/vol_mult等）
├── risk.*             # 风控参数（止损/止盈/资金等）
├── trading.*          # 交易参数（时间窗口/冷却等）
├── feishu.*           # 飞书通知配置
└── macro_sentiment.*  # 宏观情绪参数
```

## 附录C：系统状态文件

| 文件 | 用途 |
|------|------|
| `state.json` | 实时状态（供Web仪表盘读取） |
| `records/YYYY-MM-DD.json` | 每日交易记录 |
| `logs/orders_YYYY-MM-DD.log` | 订单日志 |
| `longbridge_orders.json` | 长桥订单同步 |
| `data/qqq_weights.json` | 权重股配置 |

## 附录D：项目目录结构

```
D:\qqq-trading-system-main\
├── live_trader.py              # 核心交易引擎（6485行）
├── trader_web.py               # Web仪表盘（101KB）
├── daily_summary.py            # 日报生成
├── weekly_summary.py           # 周报生成
├── config_manager.py           # 配置管理
├── main_app.py                 # 应用入口
├── update_gist.py              # Gist同步
├── watchdog.py                 # 进程监控
├── settings.json               # 策略参数配置
├── state.json                  # 运行时状态
├── .env                        # 环境变量
├── requirements.txt            # Python依赖
├── start.bat / stop.bat / restart.bat  # 控制脚本
├── src/
│   ├── premarket_snapshot.py   # 盘前快照
│   ├── signals/generator_1dte.py  # 1DTE信号
│   └── risk/position_1dte.py   # 1DTE持仓
├── skills/                     # AI技能模板（11个）
├── option_chain_analytics/     # 期权链分析系统
├── records/                    # 交易记录（JSON）
├── data/                       # 数据文件
├── logs/                       # 日志文件
├── memory/                     # AI记忆文件
├── docs/                       # 文档
└── rules/                      # 规则文件
```

---

*文档结束。有问题请找 *


---

## v6.5 更新日志 (2026-06-26)

### 修改总览

| 优先级 | 修改项 | 变更 |
|--------|--------|------|
| P0 | 时区统一 | `start_time`/`end_time` 统一存储美东时间(ET) |
| P0 | 止损层级 | L1(25%) → 条件单(28%) → 实时监控(30%) |
| P1 | 宏观情绪 | pcr_bull 0.7→0.8, pcr_bear 1.2→1.0, wss_extreme 0.3→0.4 |
| P2 | 前置信号 | 新增 `pre_breakout_gold_only`，限制GOLD时段 |
| P2 | 冷却豁免 | 新增 `gold_session_cooldown_exempt`，GOLD时段自动清除 |
| P2 | 快速止盈 | 新增 `rapid_tp_pct`，支持页面配置 |

### 新增配置项

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `signal.pre_breakout_gold_only` | bool | True | 前置信号仅GOLD时段(13:00+ ET)触发 |
| `risk.gold_session_cooldown_exempt` | bool | True | GOLD时段自动清除冷却计时器 |
| `risk.rapid_tp_pct` | float | 25 | 快速止盈涨幅阈值(%)，2分钟内触发 |
