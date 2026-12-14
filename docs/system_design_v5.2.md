# QQQ 0DTE/1DTE 期权日内策略 — 系统设计文档

> **版本: v6.5 Enhanced** | 更新: 2026-08-07 | 作者: QQQ-Alpha
> 
> 本次更新基于 2026-08-07 最新代码快照，live_trader.py 增至 10387 行，
> 新增 Alpha v2 蓄力-爆发双引擎、V10.1/V10.4/V10.5/V10.6 补丁链、PA-V1 位置意识补丁、SWEEP-V1 闪崩过滤器。
> 同步记录 2026-08-07 watchdog 单实例锁修复（详见 §24.1）。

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
17. [PA-Strategy 子系统](#17-pa-strategy-子系统) ★新增
18. [TrendIronRule 子系统](#18-trendironrule-子系统) ★新增
19. [执行层模块（Phase 2）](#19-执行层模块phase-2) ★新增
20. [实时监控子系统](#20-实时监控子系统) ★新增
21. [DevOps 运维子系统](#21-devops-运维子系统) ★新增
22. [复盘分析子系统](#22-复盘分析子系统) ★新增
23. [桌面GUI入口](#23-桌面gui入口) ★新增
24. [已知问题与改进方向](#24-已知问题与改进方向)
25. [Alpha v2 蓄力-爆发双引擎](#25-alpha-v2-蓄力-爆发双引擎) ★v7.0新增
26. [V10.x 补丁链（信号增强与过滤器）](#26-v10x-补丁链信号增强与过滤器) ★新增
27. [PA-V1 位置意识补丁](#27-pa-v1-位置意识补丁) ★v11.0新增
28. [SWEEP-V1 闪崩反弹过滤器](#28-sweep-v1-闪崩反弹过滤器) ★新增

---

## 1. 系统概览

### 1.1 策略定位

| 属性 | 值 |
|------|-----|
| 标的 | QQQ ETF |
| 交易品种 | 0DTE（当日到期）+ 1DTE（次日到期）期权 |
| 策略类型 | 双路径突破（Classic/Accelerated）+ 衰竭反转 + 趋势衰竭 + 实时突破 + Alpha v2 蓄力爆发 + 结构突破（逆势） |
| 交易频率 | 日均 5-15 笔 |
| 交易时段 | 09:35 - 15:50 ET（0DTE）/ 13:30 - 15:40 ET（1DTE） |
| 资金规模 | $100,000 |
| 单笔仓位 | 8%-15% 资金（动态调整） |
| 版本标识 | V6.5（含 Alpha v2 / V10.x 补丁链 / PA-V1 / SWEEP-V1） |
| 代码规模 | live_trader.py 10387行 + 8个子系统模块 |

### 1.2 核心逻辑

```
QQQ 1分钟K线 → 市场状态检测 → 双路径突破/反转/衰竭/实时突破信号 → 信号评分 → 四层过滤 → 下单 → 动态退出
```

策略包含**十条信号路径**：
1. **突破信号-Classic** (`_check_breakout`)：LB5回看，0.8x量能，回踩确认
2. **突破信号-Accelerated** (`_check_breakout`)：LB3回看，1.2x量能，近3根回踩
3. **前置实时突破** (`detect_pre_breakout`)：基于tick价格的实时突破检测
4. **实时实时突破V5.3** (`_detect_realtime_breakout`)：tick级别突破，30秒冷却
5. **增强版反转** (`_check_reversal_enhanced`)：VWAP+恐慌情绪+K线形态+波动率+RSI五重确认
6. **趋势衰竭** (`_check_exhaustion`)：连续3根同向K线后出现十字星/长影线
7. **1DTE信号** (`_check_1dte_signal`)：与0DTE相同的四层突破，参数更宽松
8. **结构突破引擎** (`StructureBreakoutEngine`)：V10.1 逆势做多专用通道（HL+波动收缩+缩量回踩）
9. **Alpha v2 蓄力-爆发双引擎** (`CompressionEngine` + `TriggerDetector`)：ATR收缩蓄力 → Tick加速度触发，Lead_Score≥70验证
10. **旁路策略**：PA-Strategy（价格行为）+ TrendIronRule（纯趋势跟随）

### 1.3 系统组件总览

```
live_trader.py (10387行)
├── SDKHealthMonitor          # SDK健康监控（30秒心跳，3次失败→重连）
├── FilterEngine              # 预计算滤镜引擎（SMA/MACD/VWAP/趋势/位置）
├── MicroRegimeDetector       # 5分钟微状态检测器
├── QQQLiveTrader             # 主交易类（~8200行）
│   ├── _on_candlestick()     # K线回调（核心信号检测）
│   ├── _check_signal_20s()   # 5秒轮询（前置信号+加仓+条件单检查+实时突破+结构突破+Alpha v2触发）
│   ├── _check_breakout()     # 突破信号（v6.3双路径Classic/Accelerated）
│   ├── _detect_pre_breakout()    # 前置实时突破（tick级别）
│   ├── _detect_realtime_breakout() # V5.3实时价格突破（tick触发）
│   ├── _check_reversal_enhanced()  # 增强版反转（5重确认）
│   ├── _check_exhaustion()   # 趋势衰竭
│   ├── _check_1dte_signal()  # 1DTE信号
│   ├── _check_trigger()      # [Alpha v2] 蓄力-爆发触发检测（替代实时突破）
│   ├── _execute_trade()      # 下单执行（含全局敞口上限18% + PA-V1位置检查 + SWEEP-V1闪崩过滤）
│   ├── _check_position()     # 持仓监控（5秒轮询，多层退出逻辑）
│   ├── _check_stock_stop_loss()   # v6.4 正股反向止损（高于期权止损优先级）
│   ├── _check_scale_in()     # v6.4 分批加仓（含 V10.6 death spiral lock 保护）
│   ├── _check_rapid_take_profit() # 增强快速止盈（脉冲尖峰+多阶段时间窗口）
│   ├── _realtime_pnl_monitor()  # 实时PnL监控（独立线程，每秒）
│   ├── _submit_condition_orders()  # 提交条件单
│   ├── _check_condition_orders_filled()  # 检查条件单触发
│   ├── _watchdog_thread()    # 看门狗线程
│   ├── _state_writer_loop()  # 状态文件写入（每5秒，含 state.json.bak 备份）
│   ├── _reconcile_trades_from_broker()  # 交易对账（FIFO匹配）
│   ├── _reconcile_overnight_positions() # 隔夜持仓对账
│   ├── _sync_position_from_longbridge()  # 持仓同步
│   ├── _sync_longbridge_orders()  # 同步broker全部订单
│   ├── _notify_feishu()      # 飞书推送
│   └── _sync_gist()          # GitHub Gist同步（供小程序显示）
├── CompressionEngine         # [Alpha v2] 蓄力引擎（ATR收缩+量能枯竭+Bollinger收窄）
├── TriggerDetector           # [Alpha v2] 爆发引擎（Tick二阶导数加速度）
├── StructureBreakoutEngine   # [V10.1] 结构突破引擎（逆势做多专用）
├── PAEngine（旁路）            # PA-Strategy v1.1 引擎
├── IronEngine（旁路）          # TrendIronRule 铁律引擎
├── OneDTESignalGenerator     # 1DTE信号生成器
└── OneDTEPositionManager     # 1DTE持仓管理
```

### 1.4 辅助模块

| 模块 | 文件 | 功能 |
|------|------|------|
| Web仪表盘 | `trader_web.py` | 实时监控页面 + REST API |
| 内置仪表盘 | `dashboard_web.py` | 独立Web仪表盘服务器 |
| 桌面应用 | `main_app.py` (301行) | Tkinter系统托盘GUI入口 |
| 设置界面 | `settings_gui.py` | 配置可视化编辑面板 |
| 日报生成 | `daily_summary.py` | 每日交易统计报告 |
| 周报生成 | `weekly_summary.py` | 每周交易统计报告 |
| 配置管理 | `config_manager.py` (635行) | settings.json读写+验证 |
| Gist同步 | `update_gist.py` | GitHub Gist同步 |
| 看门狗 | `watchdog.py` | 进程监控 |
| 盘前快照 | `src/premarket_snapshot.py` | 盘前市场数据采集 |
| 1DTE信号 | `src/signals/generator_1dte.py` | 1DTE专用信号生成 |
| 1DTE持仓 | `src/risk/position_1dte.py` | 1DTE持仓管理 |
| 情绪分析 | `sentiment_reader.py` | 市场情绪分析（新增） |

### 1.5 新增子系统总览

| 子系统 | 路径 | 行数 | 功能 |
|--------|------|------|------|
| **PA-Strategy** | `src/pa_strategy/` | ~1100 | 价格行为策略（6层退出规则） |
| **TrendIronRule** | `src/trend_iron_rule/` | ~960 | 纯趋势跟随铁律策略 |
| **执行层** | `src/execution/` | ~1000 | 多broker抽象执行层 |
| **监控** | `src/monitor/` | ~790 | 实时监控+告警引擎 |
| **复盘** | `src/replay_analyzer/` | ~1000+ | 盘后深度分析 |
| **运维** | `src/devops/` | ~650 | 健康检查+备份+调度 |
| **数据** | `src/data/` | - | 数据缓存管理 |
| **业绩** | `src/performance/` | - | 业绩分析报告 |

---

## 2. 核心架构

### 2.1 数据流（V6.4完整版）

```
长桥API → 1分钟K线推送 → _on_candlestick()
 ↓
 FilterEngine.update()        ← 预计算所有滤镜状态（SMA/MACD/VWAP/趋势/位置）
 MicroRegimeDetector.update() ← 微状态检测（5根K线）
 ↓
 ┌─ 主策略检测 ────────────────────────────┐
 │ _check_breakout()         ← v6.3双路径突破 │
 │ _check_reversal_enhanced() ← 增强反转      │
 │ _check_exhaustion()       ← 趋势衰竭       │
 │ _check_1dte_signal()      ← 1DTE信号       │
 └───────────────────────────────────────────┘
 ↓
 ┌─ 旁路策略（独立引擎）──────────────────────┐
 │ PAEngine.on_candlestick()  ← 价格行为     │
 │ IronEngine.on_candlestick() ← 铁律趋势    │
 │ SentimentReader            ← 情绪分析     │
 └───────────────────────────────────────────┘
 ↓
 信号评分 (0-100分)            ← calculate_signal_score()
 ↓
 最低分阈值检查               ← min_signal_score / min_signal_score_call / min_signal_score_put
 ↓
 _execute_trade()             ← 下单（含全局敞口18%上限）
 ↓
 _submit_condition_orders()   ← 提交条件单（止损-28% / 止盈+45%）
 ↓
 _check_position()            ← 每5秒持仓监控
   ├── _check_stock_stop_loss()  ← v6.4 正股反向止损
   ├── _check_rapid_take_profit()← 增强快速止盈
   ├── _check_scale_in()         ← v6.4 分批加仓
   └── _check_condition_orders_filled() ← 条件单触发检查
 _realtime_pnl_monitor()      ← 每秒PnL监控线程（独立线程）
```

### 2.2 5秒轮询数据流（V6.4增强版）

```
_check_signal_20s() (每5秒)
 ├── detect_pre_breakout()        ← 前置实时突破（基于tick价格）
 ├── _detect_realtime_breakout()  ← V5.3实时突破（30秒冷却）
 ├── _check_scale_in()            ← v6.4 分批加仓检查
 ├── _check_1dte_position()       ← 1DTE持仓监控
 ├── PAEngine.on_timer()          ← PA策略定时检查
 └── _check_condition_orders_filled() ← 条件单触发检查
```

### 2.3 时间轴

| 时间 (ET) | 事件 |
|-----------|------|
| 09:00 | 盘前快照采集（宏观情绪数据） |
| 09:30 | 开盘，WSS背景线程启动权重股快照获取 |
| 09:30 | 初始化API连接，订阅K线推送，预加载200根1分钟K线 |
| 09:35 | 0DTE交易窗口开始 |
| 09:35-09:45 | 开盘前15分钟：需要连续3根同向K线才允许交易 |
| 10:00-15:30 | 正常交易时段 |
| 13:30 | 1DTE交易窗口开始 |
| 13:59 | 0DTE强制平仓（PA策略） |
| 15:40 | 1DTE交易窗口结束 |
| 15:50 | 0DTE交易窗口结束 + 铁律/PA强制平仓 |
| 15:55 | 强制平仓所有0DTE持仓 |
| 16:00 | 收盘，保存状态，生成日报 |

### 2.4 K线聚合

系统**直接使用1分钟K线**（不做5分钟聚合）：
- 长桥API推送1分钟已完成K线
- `_on_candlestick()` 只处理 `is_confirmed=True` 的K线
- 5秒轮询 `_check_signal_20s()` 不做K线信号检测（避免假K线污染），只用于：
  - 前置实时突破信号（基于tick价格）
  - V5.3实时突破信号（30秒冷却）
  - 分批加仓检查
  - PA策略定时检查
  - 条件单触发检查

### 2.5 双路径突破（v6.2新增）

**Classic路径**（默认）：
- LB5回看（5根K线高低点）
- 量能乘数 0.8x（较宽松）
- 需要回踩确认（pullback）

**Accelerated路径**（快速市场自动切换）：
- LB3回看（3根K线高低点）
- 量能乘数 1.2x（更严格）
- 近3根回踩确认
- 在趋势市和波动放大时自动启用

---

## 3. 信号生成引擎

### 3.1 突破信号 (`_check_breakout`) — v6.3增强

**核心逻辑**：价格突破近N根K线的高低点，支持双路径自动切换。

```python
# Classic路径
lb = 5, vol_mult = 0.8, pullback_required = True

# Accelerated路径（快速市场自动启用）
lb = 3, vol_mult = 1.2, pullback_required = True, pullback_lookback = 3

# 突破检测
upper = max(c['high'] for c in cs[-lb-1:-1])
lower = min(c['low'] for c in cs[-lb-1:-1])

if entry_price > upper and gap_up < max_gap:
    sig_dir = 'call'
elif entry_price < lower and gap_dn < max_gap:
    sig_dir = 'put'
```

**v6.3 动态过滤**（按顺序）：
1. 时间窗口检查（09:35-15:50 ET）
2. 无持仓检查（内部状态 + 长桥API双重验证）
3. 日亏损熔断检查
4. RSI不在极端区域（30-75）
5. 时段风控（9:30-9:45 需连续3根同向K线）
6. 市场状态检测（决定Classic/Accelerated路径切换）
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
18. WSS趋势过滤（宏观情绪与信号方向一致性）

### 3.2 前置实时突破信号 (`detect_pre_breakout`)

**核心逻辑**：在5秒轮询中，用tick价格检测突破，无需等待K线收盘。

```
条件：
  - 价格突破近N根已完成K线的高低点
  - tick动量确认（最近3个tick中值 vs 前3个tick中值）
  - RSI不在极端区域（20-80）
  - 成交量爆发（当前K线估计量 > 10根均量 × 1.5）
  - WSS趋势过滤
  - 每日最多5次
  - 仓位减半（pos_mult=0.5）
```

### 3.3 V5.3实时价格突破 (`_detect_realtime_breakout`) ★新增

**核心逻辑**：tick级别触发，无需等待K线收盘。30秒冷却per方向。

```
条件：
  - 价格突破已完成K线的高低点区间
  - 30秒同方向冷却
  - 最小触发gap过滤（0.08%）
  - WSS趋势过滤
  - RSI不在极端（>80 / <20）
  - 动量确认
  - 半仓开仓
```

### 3.4 增强版反转信号 (`_check_reversal_enhanced`)

5个额外条件：
1. **VWAP关键价位触碰**：价格跌到VWAP下方/涨到VWAP上方
2. **恐慌情绪极值**：前一根成交量 > 20根均量×2.0，当前回落至均量以下
3. **反转K线形态**：锤子线/看涨吞没（做多）、上吊线/看跌吞没（做空）
4. **波动率条件**：当前5分钟波动率 ≥ 0.3%
5. **RSI辅助**：RSI < 35（做多）/ RSI > 65（做空）

### 3.5 趋势衰竭信号 (`_check_exhaustion`)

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
| **stock_sl** ★ | **0.12%** | **0.10%** | **0.08%** |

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
| **realtime_breakout** ★ | V5.3 tick触发 + 30s冷却 | 50% | 25% | 30%平半仓 | 8min |
| **reversal** | 超跌/超涨 + 反弹确认 | 100% × dir_pos_mult | 25% | 100%平半仓 | 动态 |
| **reversal_enhanced** | VWAP+恐慌+K线形态+波动率+RSI | 100% | 15% | 100%平半仓 | 动态 |
| **exhaustion** | 连续3同向+十字星/长影+RSI极端 | 100% × dir_pos_mult | 25% | 100%平半仓 | 动态 |
| **1dte** | 四层突破（参数更宽松） | 100% × pos_mult | 25% | 100%平半仓 | 动态 |

### 7.2 信号优先级

1. V5.3实时价格突破信号（tick级别，最快响应）
2. 前置突破信号（5秒轮询，tick级别）
3. K线突破信号（每分钟，最可靠）
4. 增强反转信号（K线回调，高胜率）
5. 趋势衰竭信号（独立检测）
6. 1DTE信号（13:30后启用）

---

## 8. 风险管理

### 8.1 止损体系（四层架构 + 条件单）

```
L0: 条件单止损（broker端，最快，-28%触发）
L1: Tick级别止损（实时PnL监控线程，每秒检查，-30%触发）
L2: 正股反向止损（v6.4，高于期权止损优先级）
L3: K线级别止损（_check_position，每5秒检查，动态阈值）
```

| 止损类型 | 阈值 | 说明 |
|----------|------|------|
| **条件单止损** | -28% | MIT条件单，broker端自动触发 |
| **实时止损** | -30% | tick触发，异步平仓，不阻塞tick回调 |
| **正股反向止损** ★ | trending:0.12%, neutral:0.10%, choppy:0.08% | v6.4新增，优先级高于期权止损 |
| **期权止损** | -25%（动态） | trending/neutral=25%, choppy=30% |
| **有效止损** | max(期权止损, 实时止损) | 取两者较大值 |

### 8.2 止盈体系

| 阶段 | 条件 | 动作 |
|------|------|------|
| **条件单止盈** | +45% | MIT条件单，broker端自动触发 |
| **部分止盈** | 盈利 ≥ 动态阈值（50%-100%） | 平仓一半 |
| **增强快速止盈** ★ | 脉冲尖峰≥30%(1min) / 多阶段窗口(25%/20%/15% at 0-2/2-4/4-6min) | 全平/平半 |
| **正股跟踪止损** | 正股从峰值回撤 ≥ 0.3% | 全平 |
| **期权峰值回撤** | 期权从峰值回撤 ≥ 30% | 全平（备用） |
| **半仓峰值回撤** ★ | 半仓后期权从峰值回撤≥标准 | 剩余半仓全平 |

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
| **全局敞口上限** ★ | 18%资金 | v6.4新增，单笔下单前检查 |
| **强制收盘** | 15:55 ET | 平仓所有0DTE持仓 |
| **16:00强制平仓** ★ | 16:00 ET | 00分强制close所有残留持仓 |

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

### 8.7 分批加仓（v6.4新增）

```python
条件：
  - 在主信号入场后5分钟内
  - 价格有利变动 ≥ 0.1%
  - 方向一致性检查通过
  - 重新验证突破条件
  - 默认追加3%资金
```

### 8.8 其他风控

| 控制 | 说明 |
|------|------|
| **动量衰竭检测** | 高点递减/低点递增拒绝信号 |
| **量价背离检测** | 价格高位但量能萎缩拒绝 |
| **VWAP偏离度过滤** | 价格远离VWAP超过阈值拒绝 |
| **时段风控** | 开盘前15分钟需连续3根同向K线 |
| **防重入锁** | 下单等待期间禁止重复开仓（L1交易锁+L2仓位锁） |
| **DTE安全检查** | 确保只交易0DTE/1DTE期权，过期自动清除 |
| **长桥持仓双重验证** | 开仓前检查长桥实际持仓，防止重复开仓 |
| **单笔损失硬上限** ★ | v6.4新增，防止单次交易损失过大 |

---

## 9. 持仓管理与退出

### 9.1 价格获取优先级

```
1. Tick缓存（最实时，来自_on_tick回调）
2. Quote API（实时报价）
3. BS模型估算（备用方案，使用scipy.stats.norm）
4. 简单杠杆估算（最后兜底，delta=0.5）
```

### 9.2 v6.4 持仓监控完整流程 (`_check_position`)

```
每5秒执行：
 ├── 16:00 ET强制平仓检查
 ├── 长桥持仓同步（从broker拉实际持仓）
 ├── 条件单触发检查
 ├── 定期持仓验证（每60秒 broker ↔ 内部 数量对账）
 ├── 退出逻辑（按优先级）：
 │   ├── 正股反向止损（v6.4，最高优先级）
 │   ├── 快速止盈（脉冲尖峰+多阶段时间窗口）
 │   ├── 基于时间的超时止盈
 │   ├── 硬超时退出
 │   ├── 百分比止盈
 │   ├── 半仓平仓（部分止盈+重置跟踪基准）
 │   ├── 正股跟踪止损
 │   └── 半仓峰值回撤全平
 └── PnL百分比报价二次验证（防止tick缓存过期误触发）
```

### 9.3 平仓逻辑 (`_close_position`)

```
1. L2仓位锁获取
2. 长桥持仓预验证
3. 获取bid/ask报价
4. 如果spread > 15%：用限价单（bid价）
   否则：用市价单
5. 提交平仓单
6. 等待成交（5次重试，每次3秒）
7. 撤销未触发的条件单
8. 记录交易结果
9. 更新方向一致性控制状态
10. 飞书通知
11. LiveMonitor通知
```

### 9.4 部分平仓 (`_close_partial`)

```
1. 平仓一半合约
2. 标记half_closed=True
3. 重置正股峰值（剩余仓位的跟踪从当前价开始）
4. 设置half_closed_max_pct（用于期权峰值回撤跟踪）
5. 撤销条件单（剩余仓位重新提交）
```

### 9.5 条件单平仓 (`_record_condition_close`)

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
1. L2仓位锁检查
2. 长桥持仓检查（防止重复开仓）+ 全局敞口上限18%检查 ★
3. 获取账户余额（支持HKD→USD转换）
4. 生成期权合约代码（OTM虚值，offset=$2）
5. 获取期权实时价格
6. 计算张数：资金% × pos_mult / (期权价 × 100) → 向下取整
7. 单笔损失硬上限检查 ★
8. 提交市价买单
9. 等待成交（8次重试）★
10. 建立内部持仓状态
11. 验证长桥持仓（调用_verify_position）★
12. 订阅期权tick
13. 提交条件单（止损-28% / 止盈+45%）
14. 飞书通知
15. 记录到订单日志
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
| **WSS-Loader** ★ | 后台加载权重股快照+计算WSS | 一次性，09:30启动 |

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
    # 自动修正入场价格

def _check_longbridge_position(self):
    # 检查长桥实际持仓数量（10秒缓存）
```

### 11.7 交易对账（增强版）

```python
def _reconcile_trades_from_broker(self):
    # 从broker获取今日订单
    # 与本地记录FIFO匹配
    # 补充缺失的交易记录

def _reconcile_overnight_positions(self, today_trades):
    # 处理隔夜持仓（1DTE）
    # 如果昨天开的仓今天才平 → 补充记录
    # 挂起持仓跨日追踪

def _sync_longbridge_orders(self):
    # 拉取broker今日全部订单
    # 保存到 longbridge_orders.json
    # 供复盘分析使用
```

### 11.8 SDK超时保护 ★

```python
def _sdk_call_with_timeout(func, *args, timeout=10):
    # 使用ThreadPoolExecutor包装SDK调用
    # 10秒超时，防止LongBridge SDK阻塞导致系统挂起
```

---

## 12. 宏观情绪指标

### 12.1 WSS (Weighted Sentiment Score)

V5.2引入的宏观情绪指标，范围[-1, 1]：
- WSS > 0：宏观看多（有利于CALL）
- WSS < 0：宏观看空（有利于PUT）
- WSS = None：数据缺失（使用中性值）

### 12.2 WSS后台线程 ★

```python
def _load_wss_background(self):
    # 在单独线程中等待至09:30 ET
    # 获取QQQ权重成分股实时快照
    # 计算加权情绪评分(WSS)
    # 更新到 self._wss 供信号评分使用
```

### 12.3 评分影响

```python
# 宏观情绪评分（10分）
if get_macro_score is not None:
    macro_raw = get_macro_score(sig_dir, wss)
    macro_score = int(macro_raw * 10)  # 0~10分
else:
    macro_raw = 0.5
    macro_score = 5  # 模块不可用时中性
```

### 12.4 配置参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| macro_sentiment.enabled | true | 启用宏观情绪指标 |
| macro_sentiment.weight | 0.10 | 宏观情绪权重 |
| macro_sentiment.significant_threshold_pct | 0.5 | 显著涨跌幅阈值(%) |
| macro_sentiment.pcr_bull_threshold | 0.8 | PCR看涨阈值 |
| macro_sentiment.pcr_bear_threshold | 1.2 | PCR看跌阈值 |

---

## 13. 条件单系统

### 13.1 条件单提交

```python
def _submit_condition_orders(self):
    # 止损MIT条件单: entry_price * (1 - 0.28)
    # 止盈MIT条件单: entry_price * (1 + 0.45)
    # 使用长桥API submit_condition_order()
    # 记录条件单ID供后续检查和取消
```

### 13.2 条件单检查

```python
def _check_condition_orders_filled(self):
    # 每5秒在_check_signal_20s中调用
    # 查询条件单状态（New→Unfilled, Filled/Dealt/Done→已触发）
    # 触发后自动调用_record_condition_close()
```

---

## 14. 参数配置

### 14.1 配置文件

所有参数存储在 `settings.json` 中，通过 `config_manager.py` 管理。支持：
- JSON格式，可读可写
- 热更新（运行时可修改）
- 验证（类型检查+范围检查）
- 版本备份（`config_backups/`）

### 14.2 主要参数块

| 配置块 | 说明 |
|--------|------|
| `breakout` | 突破信号参数（lookback, vol_mult, gap, rsi等） |
| `reversal` | 反转信号参数（drop_pct, bounce_pct等） |
| `exhaustion` | 衰竭信号参数 |
| `pre_breakout` | 前置突破参数 |
| `realtime_breakout` ★ | V5.3实时突破参数 |
| `risk` | 风控参数（止损/止盈/超时/仓位） |
| `position` | 持仓管理参数 |
| `condition_orders` | 条件单参数（止损-28%/止盈+45%） |
| `macro_sentiment` | 宏观情绪参数 |
| `execution` | 执行参数 |
| `monitor` ★ | 实时监控参数 |
| `alert_engine` ★ | 告警规则参数 |
| `notifier` ★ | 通知渠道参数（飞书/Slack） |
| `pa_strategy` ★ | PA策略参数 |
| `trend_iron_rule` ★ | 铁律策略参数 |
| `devops` ★ | 运维参数（备份/健康检查） |
| `web` | Web仪表盘参数 |
| `daily_summary` | 日报参数 |
| `feishu` | 飞书推送参数 |

---

## 15. Web仪表盘

### 15.1 双仪表盘架构 ★

| 仪表盘 | 技术 | 端口 | 说明 |
|--------|------|------|------|
| **trader_web.py** | Flask | 可配置 | 传统REST API + Web页面 |
| **dashboard_web.py** ★ | Flask | 8080 | 独立Web仪表盘服务器 |
| **main_app.py** ★ | Tkinter | 本地GUI | 桌面系统托盘应用 |

### 15.2 trader_web.py API端点

| 端点 | 方法 | 说明 |
|------|------|------|
| `/` | GET | 仪表盘主页面 |
| `/api/state` | GET | 系统状态JSON |
| `/api/events` | GET | 事件日志流 |
| `/api/trades` | GET | 今日交易列表 |
| `/api/config` | GET/POST | 配置读写 |
| `/api/pnl` | GET | 实时PnL数据 |
| `/api/orders` | GET | 订单列表 |
| `/api/positions` | GET | 持仓列表 |
| `/api/market` | GET | 市场数据 |
| `/api/summary` | GET | 日内摘要 |
| `/api/reports/daily` | GET | 日报数据 |
| `/api/reports/weekly` | GET | 周报数据 |

---

## 16. Cron定时任务

| 时间 (ET) | 任务 | 说明 |
|-----------|------|------|
| 09:00 | 盘前快照 | 采集宏观情绪数据 |
| 09:30 | WSS加载 | 后台线程获取权重股快照 |
| 15:55 | 强制平仓提醒 | 0DTE持仓提醒 |
| 16:00 | 收盘处理 | 保存状态，生成日报，同步Gist |
| 16:05 | 收盘后 | 对账+报告推送 |
| 盘后 | 复盘子代理 ★ | 运行ReplayEngine全量复盘 |

---

## 17. PA-Strategy 子系统 ★新增

### 17.1 模块概览

| 文件 | 行数 | 功能 |
|------|------|------|
| `pa_engine.py` | 360 | PA-Strategy v1.1 核心引擎 |
| `pa_config.py` | 116 | 策略配置（属性式访问） |
| `pa_state.py` | 89 | 状态管理+JSON持久化 |
| `pa_risk.py` | 89 | 6层退出规则管理 |
| `pa_signal.py` | ~540 | K线信号检测器 |

### 17.2 PAEngine

```python
class PAEngine:
    def __init__(self, raw_cfg, trader):
        # 接收QQQLiveTrader引用
        # 使用trader.trade_ctx下单，trader.quote_ctx报价
        # 使用trader.actual_capital和trader.current_price
    
    def on_candlestick(self, candle, et_min):
        # 从_on_candlestick回调
        # 每日重置 → 持仓退出检测 → 信号检测（如空仓）
    
    def on_timer(self, et_min):
        # 从_check_signal_20s 20秒定时器回调
        # 基于实时期权报价评估退出
```

### 17.3 信号检测器 (PASignalDetector)

基于纯价格行为的信号检测，无技术指标：

| 信号类型 | 条件 |
|----------|------|
| **趋势突破** | 价格突破摆动点高/低 + 趋势方向确认 |
| **回踩确认** | 价格回到关键位后反弹/回落 |
| **反转信号** | 关键位触碰 + K线反转形态 |

**市场结构识别**：uptrend / downtrend / ranging（基于摆动点结构）

**关键价位**：VWAP、开盘价、摆动高低点、区间高低点

### 17.4 6层退出规则 (PARiskManager)

按优先级依次检查，首次匹配即执行：

| # | 规则 | 说明 |
|---|------|------|
| 1 | **防线止损** | Call: 收盘价跌破入场K线最低价。Put: 收盘价突破入场K线最高价 |
| 2 | **保本止损** | 盈利≥10%后激活，回撤至≤0.5%则平仓 |
| 3 | **跟踪止盈** | 盈利≥20%激活跟踪，从峰值回撤≥0.15%则平仓 |
| 4 | **时间止损** | 水下超过12/18分钟(0DTE)或25/35分钟(1DTE)则平仓 |
| 5 | **0DTE强制平仓** | 13:59 ET强制平0DTE |
| 6 | **收盘强制平仓** | 15:50 ET强制平所有 |

### 17.5 配置关键参数

| 参数 | 0DTE | 1DTE |
|------|------|------|
| 交易窗口 | 09:35-13:59 | 14:00-15:50 |
| 期权offset | $3.0 | $4.0 |
| ask加价 | 15% | 12% |
| 每笔风险 | 1%资金 | 1%资金 |
| 最大交易数 | 4笔/日 | 3笔/日 |
| 日亏损熔断 | 5% | 5% |
| 连亏减仓 | 2笔→0.5% | 同 |
| 最大连亏停止 | 4笔 | 同 |

---

## 18. TrendIronRule 子系统 ★新增

### 18.1 模块概览

| 文件 | 行数 | 功能 |
|------|------|------|
| `iron_engine.py` | ~800 | 纯价格行为趋势跟随核心引擎 |
| `iron_config.py` | 55 | 配置数据类（分层结构） |
| `iron_state.py` | 97 | 状态管理（含暂停逻辑） |

### 18.2 IronEngine 核心逻辑

```
每根K线 → on_candlestick():
  1. 日重置检测
  2. 追加K线到环形缓冲（保留200根）
  3. 更新VWAP（典型价格累计）
  4. 检测摆动点（前后对称2根确认，上限20个）
  5. 更新趋势方向（HH/HL→上涨, LH/LL→下跌，需≥2分确认）
  6. 更新关键位（摆动极值+VWAP+支阻互换）
  7. 已持仓 → 管理止损/止盈/跟踪
  8. 空仓且交易窗口内 → 检测入场
  9. 保存状态
```

### 18.3 入场信号（纯K线形态）

| 信号 | 看涨条件 | 看跌条件 |
|------|----------|----------|
| **锤子线/流星线** | 下影线 ≥ 实体×2 | 上影线 ≥ 实体×2 |
| **吞没形态** | 阴线后阳线吞没 | 阳线后阴线吞没 |
| **连续同向** | 连续2根阳线 | 连续2根阴线 |

所有信号需满足：
- 趋势方向对齐（上涨不做空，下跌不做多）
- 价格在关键位附近（容差0.1%）
- 成交量 > 20根均量×80%
- 盈亏比 ≥ 2:1

### 18.4 退出机制

| 退出类型 | 条件 |
|----------|------|
| **结构止损** | 价格反向突破信号K线极值 |
| **盈亏比止盈** | 盈利达到入场风险的2倍 |
| **峰值跟踪止损** | 从最高点回撤>15%或入场风险的1.5倍 |
| **收盘强制平仓** | 15:50 ET |

### 18.5 风控特点

- 每笔风险：1%资金
- 盈亏比：2:1
- 日亏损熔断：5%
- 连亏2笔：暂停30分钟
- 日交易上限：10笔
- 纯价格行为，无MACD/RSI等传统指标

---

## 19. 执行层模块（Phase 2） ★新增

### 19.1 模块概览

| 文件 | 行数 | 功能 |
|------|------|------|
| `models.py` | 137 | 订单/成交/执行结果数据模型 |
| `order_manager.py` | 172 | 订单生命周期状态机 |
| `executor.py` | 460 | 多broker统一执行器 |
| `longbridge_broker.py` | 229 | 长桥SDK适配器 |

### 19.2 订单状态机 (OrderManager)

```
CREATED → VALIDATED → SUBMITTED → PARTIAL → FILLED
                                      ↓
                                 CANCELLED/REJECTED/EXPIRED/ERROR
```

- **合法状态转换白名单**（非法转换拒绝+记录错误）
- 自动计算VWAP成交均价
- 事件驱动回调（`on('FILLED', callback)`）
- 超时自动过期（默认300秒）
- 统计接口：填充率、平均滑点、总佣金

### 19.3 多Broker架构 (TradeExecutor)

```python
class TradeExecutor:
    # 支持的broker通道
    _brokers = {
        'alpaca': AlpacaBroker,       # 纸交易
        'interactive_brokers': IBBroker,  # 实盘
        'longbridge': LongBridgeBroker,   # 长桥证券
    }
    
    def execute(order, channel=None):
        # 8步执行管线：
        # 1. 前置验证（symbol/qty/price/slippage≤500bps）
        # 2. 注册到OrderManager
        # 3. 记录到达价格
        # 4. 选择broker通道
        # 5. 提交订单→获取broker_order_id
        # 6. 轮询成交（1秒间隔，30秒超时）
        # 7. 计算滑点
        # 8. 记录交易历史→返回ExecutionResult
```

### 19.4 智能算法选择

| 订单量 | 算法 |
|--------|------|
| ≤10张 | 市价单(Market) |
| ≤50张 | 限价单(Limit) |
| 价差大 | TWAP |
| 否则 | 冰山单(Iceberg) |

---

## 20. 实时监控子系统 ★新增

### 20.1 模块概览

| 文件 | 行数 | 功能 |
|------|------|------|
| `monitor.py` | 161 | LiveMonitor主控（统筹所有监控子系统） |
| `pnl_engine.py` | 161 | 实时PnL计算（含持仓加权均价） |
| `greek_monitor.py` | 142 | Greeks敞口监控（Delta/Gamma/Theta/Vega） |
| `alert_engine.py` | 210 | 规则告警引擎（冷却+去重+限速） |
| `notifier.py` | 113 | 多渠道通知（飞书/Slack/日志） |

### 20.2 LiveMonitor 架构

```
LiveMonitor
├── PnLEngine          ← 已实现/未实现PnL + equity曲线 + 回撤 + 策略归因
├── GreekMonitor       ← Delta/Gamma/Theta/Vega敞口 + 阈值检查 + 趋势追踪
├── AlertEngine        ← 6条默认告警规则 + 冷却/去重/限速 + 自定义规则注册
└── Notifiers          ← 飞书/Slack/日志三通道推送
```

**每30秒评估周期**：
1. 拍PnL快照
2. 计算Greeks敞口
3. 检查阈值
4. 构建上下文 → 运行告警规则
5. 推送触发告警到所有通知渠道

### 20.3 默认告警规则（6条）

| 规则ID | 类别 | 级别 | 触发条件 |
|--------|------|------|----------|
| `pnl_daily_loss` | PNL | WARNING | 日PnL < -2% |
| `pnl_daily_loss_critical` | PNL | CRITICAL | 日PnL < -5% |
| `pnl_drawdown` | PNL | CRITICAL | 回撤 > 10% |
| `greeks_delta` | GREEK | WARNING | |Delta USD| > 50,000 |
| `data_stale` | DATA | WARNING | 数据超过15分钟未更新 |
| `system_disconnect` | SYSTEM | CRITICAL | API断开连接 |

### 20.4 PnL引擎 (PnLEngine)

- **持仓加权均价**：加仓时自动平均计算
- **已实现P&L**：卖出时按100×期权乘数计算
- **未实现P&L**：逐笔mark-to-market
- **策略归因**：per-strategy P&L分解
- **日内自动重置**：午夜自动清零daily值
- **回撤计算**：从high-water mark追踪

### 20.5 Greeks监控 (GreekMonitor)

默认敞口上限：
- Delta: $50,000
- Gamma: $5,000
- Theta: -$500/天
- Vega: $10,000
- 集中度: 80%

### 20.6 日报生成

```python
def generate_daily_report():
    # P&L概览表
    # 持仓敞口（含emoji状态标记）
    # 告警统计
    # 策略归因
    # 格式化为Markdown表格
```

---

## 21. DevOps 运维子系统 ★新增

### 21.1 模块概览

| 文件 | 行数 | 功能 |
|------|------|------|
| `health.py` | 180 | 系统健康检查器（API/内存/磁盘/线程） |
| `scheduler.py` | 199 | 定时任务调度器（cron风格） |
| `backup.py` | 175 | 配置自动备份+保留策略 |
| `log_manager.py` | 91 | 日志轮转+清理 |

### 21.2 健康检查 (HealthChecker)

```python
class HealthChecker:
    # 检查项目：
    # - API连通性（ping + 延迟）
    # - 内存使用（阈值告警）
    # - 磁盘空间（低于阈值告警）
    # - 线程状态（异常线程检测）
    # - 数据延迟（最新tick时间戳检查）
    # 返回：健康得分0-100 + 各维度详情
```

### 21.3 自动备份 (BackupManager)

```
备份策略：
- 配置文件：每次修改自动备份
- 状态文件：每个交易日结束备份
- 保留策略：日备保留7天，周备保留4周
- 备份目录：backups/daily/, backups/weekly/
```

### 21.4 日志管理 (LogManager)

```
日志轮转：
- 按日期分文件
- 保留最近30天
- 自动压缩归档
- 超出保留期的自动清理
```

---

## 22. 复盘分析子系统 ★新增

### 22.1 模块概览

| 文件 | 行数 | 功能 |
|------|------|------|
| `replay_engine.py` | 155 | 10步复盘管线编排器 |
| `trade_analyzer.py` | 230 | 逐笔交易基础分析 |
| `deep_trade_analyzer.py` | 596 | 8步深度病理分析 |
| `data_loader.py` | - | 多源数据加载 |
| `signal_analyzer.py` | - | 信号质量分析 |
| `risk_analyzer.py` | - | 风控合规分析 |
| `market_context.py` | - | 市场环境分析 |
| `performance.py` | - | 业绩指标计算 |
| `report_builder.py` | - | Markdown报告生成 |
| `feishu_sender.py` | - | 飞书报告推送 |

### 22.2 ReplayEngine 10步管线

```
run(target_date):
  1. 加载当日全部数据（交易/订单/K线/情绪/状态事件）
  2. 逐笔交易分析（入场/离场质量+滑点）
  3. 信号分析
  4. 风控合规分析
  5. 市场环境分析
  6. 业绩指标（含历史滚动数据）
  7. 深度交易分析（仅系统触发交易）
  8. 生成Markdown报告+摘要卡片
  9. 保存到 reports/ 目录
  10. 飞书推送（如启用）
```

### 22.3 深度交易分析 (DeepTradeAnalyzer)

**8步诊断流程**：
1. **时间线重建**：信号→提交→成交→退出→平仓成交，含信号到成交延迟
2. **深度入场分析**：日内位置百分位、vs VWAP、入场K线质量、入场前价格行为（3根）、入场后价格路径（1/3/5分钟）、信号评分提取
3. **持仓分析(MAE/MFE)**：逐K线P&L估算、最大有利/不利偏移、MFE捕获率
4. **深度离场分析**：离场类型分类、离场后5分钟反转检查、离场K线质量
5. **规则合规检查**：止损是否在容差内、超时是否过早触发
6. **市场适应度**：WSS对齐度、PCR信号评估
7. **健康评分**(0-100)：入场位置(20)+K线质量(15)+信号一致性(15)+MAE控制(20)+MFE捕获(15)+离场效率(15)，评级A/B/C/D
8. **8条诊断规则执行**：

| 规则 | 现象 | 建议 |
|------|------|------|
| D1 | 入场位置极端(>85%或<15%分位) | 追高/抄底风险 |
| D2 | 长影线+低量K线 | 噪音/尖刺风险 |
| D3 | MAE超止损 | 滑点/延迟问题 |
| D4 | 盈利捕获比>2x MFE | 过早止盈、大量回吐 |
| D5 | 离场后5分钟反转>0.2% | 被震出 |
| D6 | 逆情绪交易+亏损 | 应提高反转阈值 |
| D7 | 信号评分为零 | 过滤过严 |
| D8 | MFE从未触及止盈线 | 波动率不足 |

### 22.4 逐笔交易分析 (TradeAnalyzer)

- **入场质量评分**(0-100)：含问题/亮点注释
- **离场类型识别**：止损/止盈/超时/跟踪/阶段超时/broker对账/其他
- **滑点估算**：与订单日志的bps偏差
- **来源标记**：broker_reconcile vs system
- **信号分类**：breakout/reversal/pullback/pre_breakout/pa_strategy/1dte/other
- **汇总统计**：胜率、盈亏比、总P&L、最大连亏、离场类型分布、信号类型分布、最佳/最差交易

---

## 23. 桌面GUI入口 ★新增

### 23.1 main_app.py

基于Tkinter的桌面应用，替代纯命令行运行：

```
TradingApp (Tkinter GUI)
├── KeyDialog          ← 首次运行API密钥配置
├── 系统托盘图标       ← 最小化到托盘（pystray）
├── 引擎状态显示       ← 🟢运行中 / 🟡启动中 / 🔴异常
├── 启动/停止按钮      ← 控制交易引擎
├── 设置面板           ← 调用settings_gui.py
├── Web仪表盘          ← 自动打开 dashboard_web.py (端口8080)
└── 实时时钟           ← 每秒刷新
```

**特性**：
- 首次运行自动弹出API密钥配置窗口
- 最小化到系统托盘
- 2秒后自动启动引擎
- 实时状态显示

### 23.2 仪表盘 (dashboard_web.py) ★

独立的Flask Web仪表盘，端口8080：
- 直读 `state.json` / `position_snapshot.json`
- 无需 trader_web.Engine（已去除中间层）
- 自动在浏览器中打开

---

## 24. 已知问题与改进方向

### 24.1 已解决问题（v6.4 → v6.5）

| 问题 | 解决方案 | 版本 |
|------|----------|------|
| 单一突破路径在震荡市表现不佳 | 双路径Classic/Accelerated自动切换 | v6.2 |
| 正股反向移动时止损延迟 | 正股反向止损（高于期权止损优先级） | v6.4 |
| 缺少分批加仓机制 | 5分钟内有利变动加仓 | v6.4 |
| 快速止盈不够精细 | 脉冲尖峰+多阶段时间窗口 | v6.4 |
| 缺少broker持仓对账 | FIFO匹配+隔夜持仓追踪 | v6.4 |
| 全局敞口无上限 | 下单前18%资金硬上限 | v6.4 |
| SDK调用无超时保护 | ThreadPoolExecutor 10秒超时 | v6.4 |
| 缺少实时监控告警 | LiveMonitor + AlertEngine | v6.4 |
| 缺少盘后分析 | ReplayEngine 10步复盘管线 | v6.4 |
| 缺少运维自动化 | DevOps模块（健康检查+备份+调度） | v6.4 |
| 纯命令行操作不便 | Tkinter GUI + 系统托盘 + Web仪表盘 | v6.4 |
| 逆势做多缺通道 | 结构突破引擎（V10.1，HL+波动收缩+缩量回踩，conf≥75） | v6.5 |
| 追高/追低入场 | PA-V1 位置百分位否决 + SWEEP-V1 闪崩过滤 | v6.5 |
| 浮动亏损螺旋加仓 | V10.6 Death Spiral Lock（同向浮亏阻塞新开仓） | v6.5 |
| 低波动日信号被锁死 | ATR 0.2% 硬拒保留（设计如此），动态阈值方案评估中 | v6.5 |
| **watchdog 误判未运行 → 误删 state.json** | **检测改为锁文件PID+tasklist验证，删除 del state.json，增加 state.json.bak 备份/恢复** | **v6.5 (2026-08-07)** |

### 24.2 待改进方向

| 优先级 | 项目 | 说明 |
|--------|------|------|
| P0 | PA-Strategy/TrendIronRule旁路集成 | 目前独立引擎，未与主策略统一信号队列和资金池 |
| P0 | 执行层模块完全替换内联代码 | TradeExecutor等新模块已实现但主策略仍使用内联执行代码 |
| P1 | 实时监控子系统完整接入 | LiveMonitor已实现但主策略数据管道未完全打通 |
| P1 | 参数自动优化 | 基于ReplayEngine的历史数据自动调参 |
| P1 | ATR动态阈值（4.3方案） | 低波动日0.2%硬拒导致全天零成交，需基于波动率百分位动态调整（决策：先观察3个交易日） |
| P2 | 信号质量快车道（4.5方案） | Lead_Score>80 + setup>70 时绕过部分过滤器（保留ATR检查） |
| P2 | 波动率曲面数据 | 接入期权链数据完善Greeks计算 |
| P2 | 机器学习辅助过滤 | 利用深度分析数据训练信号质量分类器 |
| P2 | 多品种扩展 | 当前仅QQQ，可扩展SPY/IWM |
| P3 | CI/CD测试管线 | 回测自动化+部署前验证 |
| P3 | 云端部署 | 容器化+Docker Compose一键部署 |
| P3 | 上午窗口保护机制（4.4方案） | 09:05起每5分钟检查API就绪，确保09:30前完成启动 |

---

## 附录A: live_trader.py 方法清单（V6.4完整版）

### QQQLiveTrader 类方法（按功能分组）

```
===== 初始化 =====
__init__()

===== 生命周期 =====
start()
stop()
_run_event_loop()
_on_tick()
_on_candlestick()
_check_signal_20s()

===== SDK管理 =====
_init_api()
_check_api_alive()
_reconnect_api()
_sdk_call_with_timeout()          ★新增

===== K线处理 =====
_preload_klines()

===== 信号检测 =====
_check_breakout()
_detect_pre_breakout()
_detect_pre_breakout_inner()
_detect_realtime_breakout()        ★v6.4新增
_detect_realtime_breakout_inner()   ★v6.4新增
_check_reversal()
_check_reversal_enhanced()
_check_reversal_enhanced_inner()
_check_exhaustion()
_check_exhaustion_inner()
_check_1dte_signal()

===== 信号评分 =====
calculate_signal_score()

===== 持仓管理 =====
_get_current_option_price()
_get_option_price_bs()
_check_position()                  ★v6.4增强
_check_stock_stop_loss()           ★v6.4新增
_check_rapid_take_profit()         ★v6.4增强
_check_scale_in()                  ★v6.4新增
_verify_pnl_with_quote()           ★v6.4新增
_sync_verify_position()            ★v6.4新增

===== 订单执行 =====
_execute_trade()
_execute_trade_inner()             ★v6.4增强（8次重试+敞口检查）
_submit_close_order()              ★v6.4新增
_close_position()
_close_partial()
_record_condition_close()
_submit_condition_orders()
_check_condition_orders_filled()
_log_order()                       ★v6.4新增
_verify_position()                 ★v6.4新增

===== 持仓同步 =====
_sync_position_from_longbridge()   ★v6.4增强
_check_longbridge_position()       ★v6.4新增
_startup_position_sync()

===== 交易对账 =====
_reconcile_trades_from_broker()    ★v6.4增强
_reconcile_overnight_positions()   ★v6.4新增
_sync_longbridge_orders()          ★v6.4新增
_count_broker_trades()             ★v6.4新增
_save_pending_records()            ★v6.4新增
_save_pending_from_reconcile()     ★v6.4新增
_reconcile_and_save()              ★v6.4新增
_save_daily_records()              ★v6.4新增

===== PnL监控 =====
_realtime_pnl_monitor()

===== 风控 =====
_check_daily_loss_limit()
_check_direction_consistency()

===== 期权合约 =====
get_option_symbol()
get_option_symbol_1dte()

===== 系统稳定 =====
_watchdog_thread()
_state_writer_loop()
_write_crash_state()
_save_state()
_load_state()

===== 宏观情绪 =====
_load_wss_background()             ★v6.4新增

===== 通知 =====
_notify_feishu()
_sync_gist()                       ★v6.4新增

===== Phase 1-4 桥接 =====
_phase1_generate_daily_report()    ★v6.4新增
_phase1_get_monitor_status()       ★v6.4新增
_phase1_cleanup_cache()            ★v6.4新增
_phase3_update_greeks()            ★v6.4新增
_phase4_get_system_status()        ★v6.4新增
_phase4_audit()                    ★v6.4新增

===== 日报 =====
_print_summary()
_send_daily_summary()
_add_event()
```

---

## 附录B: 新增模块依赖图

```
live_trader.py (QQQLiveTrader)
├── src/devops/          → HealthChecker, LogManager
├── src/execution/       → TradeExecutor, LongBridgeBroker, Order
├── src/data/            → DataFetcher
├── src/monitor/         → LiveMonitor → PnLEngine + GreekMonitor + AlertEngine
├── src/performance/     → PerformanceAnalyzer, ReportGenerator
├── src/pa_strategy/     → PAEngine → PASignalDetector + PARiskManager
├── src/trend_iron_rule/ → IronEngine → IronConfig + IronState
├── sentiment_reader.py  → SentimentReader
├── dashboard_web.py     → 独立Web仪表盘（端口8080）
├── trader_web.py        → 传统Web仪表盘 + REST API
├── main_app.py          → Tkinter桌面GUI入口
└── config_manager.py    → 统一配置管理

复盘子系统（离线/盘后）：
src/replay_analyzer/     → ReplayEngine
    ├── TradeAnalyzer    → 逐笔交易分析
    ├── DeepTradeAnalyzer→ 8步深度诊断
    ├── SignalAnalyzer   → 信号质量分析
    ├── RiskAnalyzer     → 风控合规分析
    ├── MarketContextAnalyzer → 市场环境分析
    ├── PerformanceMetrics    → 业绩指标
    ├── ReportBuilder    → Markdown报告
    └── FeishuSender     → 飞书推送
```

---

## 25. Alpha v2 蓄力-爆发双引擎 ★v7.0新增

### 25.1 模块概览

| 文件 | 行数 | 功能 |
|------|------|------|
| `src/alpha/compression_engine.py` | ~200 | 蓄力引擎（Setup） |
| `src/alpha/trigger_detector.py` | ~280 | 爆发引擎（Trigger） |
| `src/alpha/structure_engine.py` | ~90 | 结构突破引擎（逆势做多） |

### 25.2 双阶段模型

```
Phase 1 - Setup (蓄力): CompressionEngine
  ├── ATR收缩量化（ATR_10 / ATR_50）
  ├── 成交量枯竭（量能 < 均量×阈值）
  ├── Bollinger带宽收窄
  └── 输出 compression_score (0-100) + armed 状态
      （armed 时只做 Setup，绝不入场）

Phase 2 - Trigger (爆发): TriggerDetector
  ├── Tick流二阶导数（加速度）检测
  ├── 条件: 价格V2>0, V1连续3次递增, 当前Tick量 > 前5Tick均量×3
  └── 输出 trigger 事件 + confidence

Lead_Score 验证（每5秒评估）:
  ├── 压缩度评分 + VWAP偏离 + 加速度 + 流动性 四维合成
  └── lead_score ≥ 70 才允许触发执行
```

### 25.3 触发执行

```python
def _check_trigger(self):
    # 5秒轮询中调用，替代 _detect_realtime_breakout
    1. 检查 CompressionEngine 是否 armed
    2. 检查 TriggerDetector 是否触发
    3. Lead_Score ≥ lead_score_min(70) 验证
    4. 防追高: 全日期百分位 ≤ max_entry_percentile(85%)
    5. 通过 → 执行信号 (signal_type: 'alpha_v2_breakout', pos_mult: 0.5)
```

### 25.4 信号特征

| 属性 | 值 |
|------|-----|
| 触发方式 | 每5秒tick驱动（不等待K线收盘） |
| 仓位 | 0.5 × pos_mult（半仓） |
| 信号类型 | `alpha_v2_breakout` |
| 失败日志 | `[Alpha v2] Trigger激活但Lead_Score不足` / `[Alpha v2] 防追高拒绝` |

---

## 26. V10.x 补丁链（信号增强与过滤器） ★新增

### 26.1 PATCH V10.1 — 结构突破引擎 + 动能衰竭 + 方向偏见

**Module 3: 动能衰竭检测**（防止地板追空）
```python
# 底部结构衰竭信号: 连续下跌后动能耗尽
# 检测到 → 拒绝做空（[PATCH V10.1][X] 动能衰竭拒绝做空）
```

**Module 4: 结构突破引擎**（逆势做多专用通道）
```python
# 优先级高于所有其他信号，每5秒tick驱动
# StructureBreakoutEngine.detect_bullish_breakout()
# 1. Higher Low形成 (当前收盘 > 近期低点×1.001)
# 2. Volatility Contraction (ATR缩放)
# 3. 缩量回踩 + 突破前高
# 4. Bollinger带宽收窄
# 5. confidence ≥ 75 才触发
# 跳过WSS/Trend检查，直接执行（唯一允许逆势做多的通道）
```

**Module 5: 方向偏见自适应过滤器**
```python
# 根据市场方向偏见动态调整信号评分门槛
# 偏见不一致时拒绝: [PATCH V10.1][X] 方向偏见过滤拒绝
```

### 26.2 V10.4 PATCH — VWAP偏离度 + WSS分歧减仓 + 预热期

**PATCH A: 废弃价格百分位+WSS硬封锁**
```python
# 预信号过滤器（替代旧的价格百分位/WSS硬封锁）:
# 1. VWAP偏离度: |价格-VWAP| > max_dev(默认) → 拒绝
# 2. 逆势检查: 做多时价格 < VWAP → 拒绝 ([V10.4][X] 预信号CALL拒绝: 逆势)
# 3. WSS分歧减仓: WSS极度看空时 CALL 仓位压至30%
# 4. PA覆盖: 连续阳线+放量时允许半仓开仓 ([V10.4][?] PA覆盖WSS)
```

**PATCH B: 合约价区刚性过滤** (`_validate_strike_zone`)
```python
# 强制只开仓OTM区间合约，早盘(09:30-10:00 ET)放宽PUT上限
# 0DTE: PUT OTM ∈ [0.5, 4.5早期/4.0正常], CALL OTM ∈ [0.5, 4.5早期/4.0正常]
```

**PATCH C: 预热期**（09:25-09:30 ET）
```python
# 预热完成前不触发任何信号
# [V10.4] 预热完成，500根K线就绪，信号检测已激活
```

### 26.3 V10.5 PATCH — 结构破坏熔断（最高优先级）

```python
# 置于WSS判断之前，预信号与实时触发双通道:
# 1. PUT冻结: 下跌结构已破坏(HL+vwap+grind) → 禁止做空
# 2. 结构破坏覆盖: 半仓试多CALL ([V10.5][!] 结构破坏覆盖)
```

### 26.4 V10.6 PATCH — Death Spiral Lock + 行权价收紧

```python
# 1. Death spiral lock: 同方向持仓浮动亏损时，阻塞新开仓
#    ([V10.6][X] Death spiral lock: existing {} pos floating {:.1f}%, block new {} entry)
# 2. 加仓保护: 浮动亏损时禁止加仓
# 3. PUT OTM 上限收紧至 3.0（原4.5早期/4.0正常过松）
# 4. CALL OTM 上限收紧至 3.0
```

---

## 27. PA-V1 位置意识补丁 ★v11.0新增

| 指令 | 优先级 | 位置 | 逻辑 | 预期效果 |
|------|--------|------|------|---------|
| #1 位置百分位 | P0 | `_execute_trade_inner` | 30根窗口 + 全日百分位否决权 | 禁止尖底做空/尖顶做多 |
| #2 闪崩过滤器 | P0 | `_execute_trade_inner` | 极端K线(>0.3%)后需收复50% | 避免恐慌最低点开仓 |
| #3 ATR动态偏移 | P1 | `get_option_symbol`调用前 | offset=clamp(1.5, ATR×0.6, 4.0) | 动态选择OTM距离 |
| #4 开盘衰减 | P1 | `_execute_trade_inner` | 09:30-09:45 ET pos_mult×0.5 | 开盘波动期降风险 |

### 27.1 位置百分位检查（#1）

```python
# 30根窗口百分位 + 全日百分位双重否决
# CALL > 90%(30根)/85%(全日) → 拒绝（追高）
# CALL > 80%(30根)/70%(全日) → 减仓至30%
# PUT  < 10%(30根)/15%(全日) → 拒绝（追低）
# PUT  < 20%(30根)/30%(全日) → 减仓至30%
# 日志: [PA-V1][X] 追高拒绝 / [PA-V1][W] 追高减仓 / [PA-V1][OK]
```

### 27.2 闪崩反弹过滤器（#2）

```python
# 极端K线(实体>0.3%)保护:
# 闪崩做空: 需收复50%实体  |  脉冲做多: 需回踩50%实体
# 日志: [SWEEP-V1][X] 闪崩做空拒绝
```

### 27.3 ATR动态行权价偏移（#3）

```python
# 替换固定offset $2.0:
# offset = clamp(1.5, ATR_10×0.6, 4.0)
# 低波动日 → 更近行权价; 高波动日 → 更远行权价
```

---

## 28. SWEEP-V1 闪崩反弹过滤器 ★新增

保护极端K线后的错误开仓：

| 场景 | 条件 | 动作 |
|------|------|------|
| 闪崩做空 | 极端阴线(实体>0.3%)后直接做空 | 需收复50%实体才允许 |
| 脉冲做多 | 极端阳线(实体>0.3%)后追多 | 需回踩50%实体才允许 |

```python
# 在 _execute_trade_inner 中串联执行（PA-V1 #2 的独立实现）
# 日志前缀: [SWEEP-V1][X]
```

---

> **变更记录**
> - v5.2 (2026-05-10): 初始详细设计文档
> - v5.3 (2026-06-06): 增加宏观情绪指标、v6.5更新日志
> - v6.4 (2026-07-05): 全面更新基于最新代码快照（live_trader.py 6485→9278行），新增PA-Strategy、TrendIronRule、执行层、监控、运维、复盘、桌面GUI等6+个子系统章节
> - v6.5 (2026-08-07): 基于最新代码快照（live_trader.py 9278→10387行），新增Alpha v2双引擎、V10.x补丁链、PA-V1、SWEEP-V1章节；同步记录watchdog单实例锁修复
