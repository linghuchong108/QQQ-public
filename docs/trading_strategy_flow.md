# QQQ 0DTE 交易系统 — 开仓策略与逻辑流程总览

> 版本: v11.0 (含 PA-V1 位置意识补丁)
> 文件: `live_trader.py` ~10500 行

---

## 一、系统架构总览

```
长桥SDK (WebSocket)
    │
    ├── _on_candlestick()      ← 1分钟K线确认回调 (每根完成K线触发)
    │       │
    │       ├── 日初重置 / 预热
    │       ├── 更新K线缓存 + 指标 (VWAP/SMA/RSI/MACD)
    │       ├── FilterEngine.update()         ← 6种滤镜预计算
    │       ├── MicroRegimeDetector.update()  ← 5分钟微状态刷新
    │       ├── SlowTrend检测
    │       │
    │       ├── _check_breakout(bar, t)           → 突破信号 (主路径)
    │       ├── _check_reversal_enhanced(bar, t)  → 增强衰竭反转 (优先)
    │       ├── _check_reversal(bar, t)           → 原版衰竭反转 (兜底)
    │       ├── _check_exhaustion(bar, t)          → 趋势衰竭检测 (P0新增)
    │       ├── _check_1dte_signal(bar)            → 1DTE信号 (13:30后)
    │       ├── pa_engine.on_candlestick()         → PA子策略
    │       └── iron_engine.on_candlestick()       → 趋势铁律子策略
    │
    └── _check_signal_20s()      ← 每5秒高频轮询 (tick驱动)
            │
            ├── 处理异步订单状态
            ├── 前置实时突破 detect_pre_breakout()
            ├── 结构突破引擎 (逆势做多) _structure_engine.detect_bullish_breakout()
            ├── Alpha v2 触发检测 _check_trigger()
            ├── 分批加仓检查 _check_scale_in()
            └── PA-Strategy 定时检查
```

---

## 二、开仓信号路径 (共7条)

### 路径1: 突破信号 — `_check_breakout` (主路径)

**触发方式**: 每根1分钟K线完成后 (`_on_candlestick`)

**逻辑**:
1. 时间窗口检查 (09:30-15:45 ET)
2. 已有持仓 → 跳过
3. 日亏损熔断检查
4. RSI过滤: RSI > overbought(75)或 < oversold(25) → 跳过
5. 趋势市放宽RSI限制
6. 开盘09:30-09:45需连续3根同向K线确认
7. **FilterEngine 6种滤镜**:
   - 预加载滤镜 (SMA20/SMA50/位置/趋势/MACD/VWAP, 6取3)
   - 核心过滤 (量能/动量/实体, 3取2)
8. 动态lookback突破检测 (趋势市3根, 震荡市2根, 中性3根)
9. 价格突破前N根K线高点(CALL)或低点(PUT)
10. 跳空容忍度检查
11. Signal Score计算 → 阈值过滤 → `_execute_trade`

**信号输出**: `{dir, price, sl, tp, pos_mult, regime, signal_type: 'breakout', score, ...}`

---

### 路径2: 衰竭反转信号 — `_check_reversal_enhanced` → `_check_reversal`

**触发方式**: 每根K线完成后, 先试增强版, 未触发则回退原版

**每天只触发1次** (`self.reversal_fired` 标记)

**增强版条件** (v6.4):
1. VWAP关键价位触碰 (价格到VWAP下方/上方)
2. 恐慌情绪极值: 前一根成交量 > 20根均量×2.0, 当前回落至均量以下
3. 反转K线形态 (锤子线/吞没形态)
4. 波动率条件
5. RSI辅助过滤

**原版条件**:
1. 连续3根阴线/阳线
2. 最后一根实体萎缩 (成交量枯竭)
3. SMA20支撑/阻力确认
4. 价格位置评分

---

### 路径3: 趋势衰竭信号 — `_check_exhaustion` (P0新增)

**触发方式**: 每根K线完成后

**检测逻辑**:
1. 连续3根同向K线后出现十字星/长上影/长下影
2. 价格接近VWAP但量能萎缩
3. RSI极端区域但开始回落
4. 放量加速后的缩量十字星

---

### 路径4: 前置实时突破 — `detect_pre_breakout`

**触发方式**: 每5秒tick驱动 (`_check_signal_20s`)

**不同于路径1**: 不等待K线收盘, 使用tick缓存价实时检测突破

**核心逻辑**:
1. 动态lookback (趋势市2根, 震荡市3根, 中性4根)
2. 价格突破参数高低点 + 回踩过滤
3. 每次触发消耗 `pre_breakout_count` (每日上限10次)
4. 冷却期间完全禁止
5. 信号类型标记为 `pre_breakout`

---

### 路径5: 结构突破引擎 (PATCH V10.1 逆势做多专用)

**触发方式**: 每5秒tick驱动, 优先级高于所有其他信号

**检测逻辑**: `StructureBreakoutEngine` (`src/alpha/structure_engine.py`)
1. Higher Low形成 (当前收盘 > 近期低点×1.001)
2. Volatility Contraction (ATR缩放)
3. 缩量回踩 + 突破前高
4. Bollinger带宽收窄
5. confidence ≥ 75 才触发

**特殊性**: 跳过WSS/Trend检查, 直接执行, 是唯一允许逆势做多的通道

---

### 路径6: Alpha v2 蓄力-爆发双引擎

**触发方式**: 每5秒tick驱动 (`_check_trigger`)

**双阶段模型**:
1. **Phase 1 - Setup (蓄力)**: `CompressionEngine` (`src/alpha/compression_engine.py`)
   - 量化ATR收缩 + 成交量枯竭 + Bollinger收窄
   - 输出 `compression_score` (0-100) + `armed` 状态
   - armed时只做Setup, 绝不入场

2. **Phase 2 - Trigger (爆发)**: `TriggerDetector` (`src/alpha/trigger_detector.py`)
   - 基于Tick流的二阶导数(加速度)检测
   - 条件: 价格V2>0, V1连续3次递增, 当前Tick量 > 前5Tick均量×3

3. **Lead_Score 验证**: 需要 `lead_score ≥ 70` 才触发

**防追高**: 内置全日期百分位检查 (`max_entry_percentile: 85%`)

**信号输出**: `{dir, price, sl, tp, pos_mult: 0.5, signal_type: 'alpha_v2_breakout', ...}`

---

### 路径7: PA-Strategy 子策略

**触发方式**: 每根K线完成后 (`pa_engine.on_candlestick`) + 每5秒定时 (`pa_engine.on_timer`)

**模块文件**: `src/pa_strategy/`
- `pa_signal.py` — 信号检测器
- `pa_risk.py` — 出场管理器
- `pa_state.py` — 状态管理

**信号类型**:
1. **主信号 (回踩确认)**: `detect_main_signal()`
   - 趋势回踩关键支撑/阻力后的反弹/回落
   - 影线检查 + 滞涨检查 + 双K线确认
   - 开盘加严 (09:30-09:50 extra confirm)
   - 午盘加严 (12:00-13:00)

2. **加速度引擎**: `detect_acceleration_signal()`
   - 最近5根K线的价格速度二阶导数
   - 速度持续增大时直接触发, 跳过确认型过滤
   - 仓位80%, 时间止损更快

3. **关键位衰竭反转**: `detect_reversal_signal()`
   - VWAP/摆动高低点的衰竭形态

---

## 三、开仓前过滤器 (串联执行)

### 3.1 信号级过滤器 (各路径内部)

| 过滤器 | 覆盖路径 | 说明 |
|--------|---------|------|
| 时间窗口 | 全部 | 09:30-15:45 ET (0DTE), 13:30后允许1DTE |
| 已有持仓 | 全部 | 不允许同时开多笔 |
| 长桥持仓同步 | 全部 | 双重确认broker端无持仓 |
| 日亏损熔断 | 全部 | daily_pnl < capital × daily_limit% → 全天熔断 |
| RSI过买/过卖 | 突破路径 | RSI>75/RSI<25 → 跳过 |
| 方向一致性 | 突破路径 | WSS+Trend双重检查方向 |
| 冷却锁 | 前置突破 | 连续亏损后暂停 |
| 预热期 | 全部 | 09:25-09:30 ET不触发任何信号 |

### 3.2 执行级过滤器 (`_execute_trade_inner` 串联)

```
进入 _execute_trade_inner(sig)
    │
    ├── [V10.6] Death Spiral Lock     ← 同方向浮动亏损时阻塞新开仓
    │
    ├── [PA-V1] 位置百分位检查          ← 30根窗口 + 全日百分位
    │   ├── CALL > 90%(30根)/85%(全日) → ❌ 拒绝
    │   ├── CALL > 80%(30根)/70%(全日) → ⚠减仓至30%
    │   ├── PUT  < 10%(30根)/15%(全日) → ❌ 拒绝
    │   └── PUT  < 20%(30根)/30%(全日) → ⚠减仓至30%
    │
    ├── [SWEEP-V1] 闪崩反弹过滤器       ← 极端K线(实体>0.3%)保护
    │   ├── 闪崩做空: 需收复50%实体
    │   └── 脉冲做多: 需回踩50%实体
    │
    ├── 已有持仓检查 (长桥API双重确认)
    │
    ├── 全局仓位上限 (global_max_exposure_pct: 18%)
    │
    ├── 账户余额获取 → 计算可用资金
    │
    ├── [PA-V1] ATR动态行权价偏移       ← 替换固定偏移
    │   └── offset = clamp(1.5, ATR_10×0.6, 4.0)
    │
    ├── 期权合约代码生成 (get_option_symbol)
    │
    ├── 期权价格获取 + 有效性检查
    │
    ├── [V10.1] 合约价区刚性过滤        ← _validate_strike_zone()
    │
    ├── [PA-V1] 开盘时间衰减            ← 09:30-09:45 → pos_mult ×0.5
    │
    ├── 合约张数计算 (_calculate_capped_quantity)
    │   └── 基于动态资金比例 + regime倍率
    │
    ├── [DIAG OPT] 单笔最大亏损硬上限    ← max_trade_loss_pct: 1.5%
    │
    └── 提交订单 → 异步等待成交
```

---

## 四、期权合约选择逻辑

### 0DTE 合约选择 (`get_option_symbol`)

```
行权价计算:
  CALL: strike = ceil(stock_price + offset), 确保OTM
  PUT:  strike = floor(stock_price - offset), 确保OTM

offset:
  [旧] 固定 $2.0 (config: option_offset)
  [新] PA-V1 ATR动态: max(1.5, min(4.0, ATR_10×0.6))

到期日: 美东当天 (0DTE)
格式: QQQ{YYMMDD}{C/P}{strike×1000:06d}.US
```

### 1DTE 合约选择 (`get_option_symbol_1dte`)

```
offset: $3.0 (比0DTE更宽)
到期日: 次日 (跳过周末)
```

---

## 五、仓位管理

### 合约张数公式

```
contracts = _calculate_capped_quantity(
    opt_price,
    order_pct / 100,       # dynamic_pct × pos_mult
    direction,              # 'call' / 'put'
    strike_price,
    spot_price
)

其中:
  dynamic_pct     = _get_dynamic_order_pct() (基于时间+状态)
  pos_mult        = sig['pos_mult']
                      ├── 趋势市: 1.0
                      ├── 震荡市: 0.8
                      ├── 中性市: 0.4
                      ├── PA-V1追高减仓: ×0.3
                      ├── PA-V1开盘衰减: ×0.5
                      ├── Alpha v2: 0.5
                      └── 加速度模式: 0.8
```

### 资金比例控制

| 维度 | 上限 | 说明 |
|------|------|------|
| 全局暴露 | 18% 净值 | global_max_exposure_pct |
| 单笔亏损 | 1.5% 净值 | max_trade_loss_pct → 硬上限预检 |
| 日亏损熔断 | 根据配置 | daily_limit |

---

## 六、市场状态检测 (Regime 自适应)

### FilterEngine Regime (主状态)
```
基于 SMA20/SMA50 排列 + MACD + 波动率 + 成交量
输出: 'uptrend' / 'downtrend' / 'choppy' / 'neutral'
影响: lookback长度, 量能倍率, 仓位倍率, 止损宽度
```

### MicroRegimeDetector (5分钟微状态)
```
基于最近5根K线的:
  - 价格斜率 (方向强度)
  - 波动率冲击 (当前5根ATR / 前15根ATR)
  - 成交量冲击 (当前5根均量 / 前20根均量)
输出: 'micro_trending' / 'micro_volatile' / 'micro_neutral'
影响: 前置突破的lookback选择
```

### SlowTrend (慢趋势, V5.3.1)
```
检测慢涨/慢跌行情 → 切换专用突破逻辑
```

---

## 七、PA-V1 补丁汇总 (v11.0 新增)

| 指令 | 优先级 | 位置 | 逻辑 | 预期效果 |
|------|--------|------|------|---------|
| #1 位置百分位 | P0 | `_execute_trade_inner` | 30根窗口 + 全日百分位否决权 | 禁止尖底做空/尖顶做多 |
| #2 闪崩过滤器 | P0 | `_execute_trade_inner` | 极端K线(>0.3%)后需收复50% | 避免恐慌最低点开仓 |
| #3 ATR动态偏移 | P1 | `get_option_symbol`调用前 | offset=clamp(1.5, ATR×0.6, 4.0) | 动态选择OTM距离 |
| #4 开盘衰减 | P1 | `_execute_trade_inner` | 09:30-09:45 ET pos_mult×0.5 | 开盘波动期降风险 |

---

## 八、交易时间线 (ET)

```
04:00       盘前交易开始 (长桥API数据可用)
     │
     │  Pre-heat Warmup: 只缓存K线, 不触发任何信号
     │
09:25-09:30  预热 → _warmup_complete
     │
09:30        开盘 — 信号检测激活
     │  [PA-V1] 开盘衰减 09:30-09:45, pos_mult×0.5
     │  [突破路径] 09:30-09:45 需连续3根同向K线确认
     │
09:30-15:45  完整0DTE交易窗口
     │     ├── 09:30-09:50 开盘加严 (PA策略extra confirm)
     │     ├── 10:00-12:00 GOLD时段 (历史最佳)
     │     ├── 12:00-13:00 午盘加严 (PA策略extra confirm)
     │     ├── 13:30+      1DTE信号启用
     │     └── 15:20+      强制平仓窗口
     │
15:45        0DTE信号停止
16:00        收盘
16:00-20:00  盘后交易
```

---

## 九、日志标记体系

所有新增过滤器使用统一日志前缀:

| 前缀 | 来源 | 示例 |
|------|------|------|
| `[PA-V1][X]` | 位置百分位/闪崩过滤器/ATR/开盘 | `[PA-V1][X] 追高拒绝: 百分位 92%>90%` |
| `[PA-V1][W]` | 位置百分位减仓 | `[PA-V1][W] 追高减仓: 百分位 82%>80%` |
| `[PA-V1][OK]` | 检查通过 | `[PA-V1][OK] 全日百分位 55%` |
| `[SWEEP-V1][X]` | 闪崩过滤器拒绝 | `[SWEEP-V1][X] 闪崩做空拒绝` |
| `[PATCH V10.1][X]` | 价区过滤/结构突破 | `[PATCH V10.1][X] 价区过滤拒绝` |
| `[Alpha v2]` | 蓄力-爆发引擎 | `[Alpha v2] 做多触发!` |
