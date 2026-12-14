# 裸K × QQQ 0DTE 期权策略设计文档

> 状态：**已确认 - 开发中**
> 创建时间：2026-05-28
> 确认时间：2026-05-28
> 作者：QQQ-Alpha

---

## 一、策略总览

### 核心思路

将裸K交易的三大要素（K线形态、支撑阻力、市场结构）转化为**信号系统**，
再通过**期权表达层**将信号映射为具体的0DTE期权交易指令。

```
┌─────────────────────────────────────────────────────┐
│                   信号生成层                          │
│  ┌───────────┐  ┌───────────┐  ┌───────────────┐    │
│  │ K线形态识别 │  │ 支撑阻力位 │  │ 市场结构分析   │    │
│  └─────┬─────┘  └─────┬─────┘  └──────┬────────┘    │
│        └──────────────┼───────────────┘              │
│                       ▼                              │
│              信号融合引擎                              │
│         (多因子打分 + 置信度)                          │
└───────────────────┬─────────────────────────────────┘
                    ▼
┌─────────────────────────────────────────────────────┐
│                   期权表达层                          │
│  ┌──────────┐  ┌──────────┐  ┌──────────────┐       │
│  │ 方向判定   │  │ 策略选择  │  │ Greeks管理    │       │
│  │ Call/Put  │  │ 单腿/价差 │  │ Delta/Theta  │       │
│  └──────────┘  └──────────┘  └──────────────┘       │
└───────────────────┬─────────────────────────────────┘
                    ▼
┌─────────────────────────────────────────────────────┐
│                   风控执行层                          │
│  止损 │ 仓位管理 │ 时限风控 │ 滑点控制                 │
└─────────────────────────────────────────────────────┘
```

---

## 二、信号生成层 — 详细设计

### 模块 2.1：K线形态识别器

**输入：** QQQ 1分钟/5分钟 OHLCV 数据
**输出：** 形态信号列表（形态类型、位置、强度评分）

#### 识别的形态清单

| 形态 | 代码 | 看涨/看跌 | 强度权重 |
|------|------|-----------|----------|
| Bullish Pin Bar | `BULL_PIN` | 看涨 | 0.7 |
| Bearish Pin Bar | `BEAR_PIN` | 看跌 | 0.7 |
| Bullish Engulfing | `BULL_ENG` | 看涨 | 0.8 |
| Bearish Engulfing | `BEAR_ENG` | 看跌 | 0.8 |
| Morning Star | `MORN_STAR` | 看涨 | 0.85 |
| Evening Star | `EVE_STAR` | 看跌 | 0.85 |
| Doji at S/R | `DOJI_SR` | 中性→变盘 | 0.5 |
| Three White Soldiers | `THREE_W` | 看涨 | 0.9 |
| Three Black Crows | `THREE_B` | 看跌 | 0.9 |

#### 形态判定逻辑（以Pin Bar为例）

```python
def is_bullish_pin_bar(candle, threshold=0.66):
    """
    判定条件：
    1. 下影线长度 >= 实体长度 × 2
    2. 下影线占整根K线比例 >= threshold (66%)
    3. 上影线极短（< 整根K线的10%）
    """
    body = abs(candle.close - candle.open)
    full_range = candle.high - candle.low
    lower_wick = min(candle.open, candle.close) - candle.low
    upper_wick = candle.high - max(candle.open, candle.close)

    if full_range == 0:
        return False

    return (
        lower_wick >= body * 2
        and lower_wick / full_range >= threshold
        and upper_wick / full_range < 0.10
    )
```

### 模块 2.2：支撑阻力位识别器

**输入：** QQQ 多时间框架OHLCV数据（5min、15min、1H、日线）
**输出：** 关键价位列表（价格、类型、强度、被测试次数）

#### 识别算法

```
算法：聚类+历史测试加权

Step 1: 扫描历史高低点
  - 局部高点：前后N根K线中最高
  - 局部低点：前后N根K线中最低

Step 2: 价格聚类
  - 将相近的价格（阈值内，如±0.1%）归为同一区域
  - 区域中心作为支撑/阻力位

Step 3: 强度评分
  strength = (
      被测试次数 × 0.3
    + 时间框架权重 × 0.3     (日线>1H>15min>5min)
    + 最近测试时效 × 0.2     (越近越强)
    + 拒绝幅度 × 0.2         (反转幅度越大越强)
  )

Step 4: 极性转换标记
  - 被突破的阻力 → 标记为潜在支撑
  - 被跌破的支撑 → 标记为潜在阻力
```

#### 特殊价位（硬编码+动态计算）

```python
SPECIAL_LEVELS = {
    "previous_day_high": True,    # 前日高点
    "previous_day_low": True,     # 前日低点
    "opening_range_high": True,   # 开盘区间高点（前30min）
    "opening_range_low": True,    # 开盘区间低点
    "round_numbers": True,        # 整数关口（如500、505）
    "vwap": True,                 # VWAP（成交量加权均价）
}
```

### 模块 2.3：市场结构分析器

**输入：** QQQ 5分钟/15分钟 OHLCV
**输出：** 当前结构状态（趋势方向、结构转换信号）

#### 状态机定义

```
状态枚举：
  UPTREND     = "uptrend"       # HH + HL
  DOWNTREND   = "downtrend"     # LH + LL
  CONSOLIDATION = "consolidation"  # 无明确方向
  TRANSITION  = "transition"    # 结构转换中

转换规则：
  UPTREND → TRANSITION：价格跌破最近的 HL
  DOWNTREND → TRANSITION：价格突破最近的 LH
  TRANSITION → DOWNTREND：出现新的 LL
  TRANSITION → UPTREND：出现新的 HH
  任意状态 → CONSOLIDATION：连续N根K线高低点无方向
```

#### 高低点标记

```python
def swing_high(candles, index, lookback=5):
    """
    判定swing high：左右各lookback根K线都比当前低
    """
    center = candles[index]
    left = candles[index - lookback : index]
    right = candles[index + 1 : index + lookback + 1]
    return all(c.high < center.high for c in left + right)
```

### 模块 2.4：信号融合引擎

**将三个模块的输出融合为一个交易信号。**

#### 融合规则

```
信号评分 = Σ (模块权重 × 模块评分 × 位置修正)

模块权重：
  - K线形态：0.35
  - 支撑阻力：0.35
  - 市场结构：0.30

位置修正：
  - 信号出现在强支撑/阻力位 → ×1.5
  - 信号出现在无人区（远离S/R） → ×0.3
  - 信号方向与大趋势一致 → ×1.3
  - 信号方向与大趋势相反 → ×0.7
```

#### 信号输出格式

```python
@dataclass
class TradeSignal:
    timestamp: datetime
    direction: str          # "BULLISH" | "BEARISH" | "NEUTRAL"
    strength: float         # 0.0 ~ 1.0
    confidence: float       # 0.0 ~ 1.0
    trigger_price: float    # 触发价格
    stop_loss_price: float  # 建议止损价
    target_price: float     # 建议目标价
    signal_type: str        # "REVERSAL" | "BREAKOUT" | "CONTINUATION"
    timeframe: str          # "5min" | "15min"
    components: dict        # 各模块详细评分
```

---

## 三、期权表达层 — 详细设计

### 核心问题：裸K信号 → 期权交易的映射

#### 3.1 方向判定

```
信号方向 → 期权方向：
  BULLISH → 买入 Call 或 卖出 Put
  BEARISH → 买入 Put 或 卖出 Call
  NEUTRAL → 不交易 或 卖出跨式（高级）
```

#### 3.2 策略选择矩阵

```
┌──────────────┬───────────────┬───────────────────────────────┐
│  信号强度     │  市场波动率    │  策略选择                       │
├──────────────┼───────────────┼───────────────────────────────┤
│  强 (>0.8)   │  高 (IV>25%)  │  价差策略（限制成本）             │
│  强 (>0.8)   │  低 (IV<25%)  │  单腿买方（杠杆最大化）           │
│  中 (0.5-0.8)│  高           │  价差策略 + 小仓位               │
│  中 (0.5-0.8)│  低           │  单腿买方 + 小仓位               │
│  弱 (<0.5)   │  任意         │  不交易                         │
└──────────────┴───────────────┴───────────────────────────────┘
```

#### 3.3 行权价选择

```
行权价选择逻辑（0DTE特化）：

原则：选择Delta在目标范围内的最近行权价

看涨信号（买入Call）：
  - 激进：Delta 0.40~0.50（ATM附近）
  - 稳健：Delta 0.25~0.35（OTM一档）
  - 保守：Delta 0.15~0.20（OTM两档）

看跌信号（买入Put）：
  - 同上，Delta为负值对应

考虑因素：
  - 0DTE期权Theta衰减极快，ATM最严重
  - OTM期权Gamma更大，方向性爆发力强
  - 需在Theta成本和Gamma收益间权衡
```

#### 3.4 到期时间选择

```
0DTE期权到期时间管理：

入场时间窗口（美东时间）：
  - 最佳：9:45 ~ 11:30（开盘趋势明确期）
  - 次佳：13:00 ~ 15:00（午后方向期）
  - 避免：11:30 ~ 13:00（午盘震荡，Theta加速）
  - 高风险：15:00 ~ 16:00（尾盘，Gamma爆炸但需极强风控）

硬性规则：
  - 不持有到期前最后15分钟（除非是明确的趋势跟踪）
  - 单笔持仓不超过30分钟（0DTE特有约束）
```

#### 3.5 期权交易参数模板

```python
@dataclass
class OptionTrade:
    # 基本信息
    underlying: str = "QQQ"
    option_type: str        # "CALL" | "PUT"
    strike: float
    expiry: str             # "0DTE" 日期

    # 方向
    side: str               # "BUY" | "SELL"
    quantity: int

    # 入场条件
    entry_signal: TradeSignal
    entry_price: float      # 期权价格
    entry_time: datetime

    # 风控参数
    max_loss: float         # 最大亏损金额
    stop_loss_pct: float    # 止损百分比（期权价格）
    profit_target_pct: float  # 止盈百分比
    max_hold_minutes: int   # 最大持仓时间

    # Greeks约束
    min_delta: float
    max_delta: float
    min_gamma: float        # 0DTE需要足够Gamma
    max_theta: float        # 限制Theta暴露
```

---

## 四、风控执行层 — 详细设计

### 4.1 仓位管理

```
单笔风险上限：
  - 账户总资金的 1% ~ 2%
  - 例：账户 $50,000 → 单笔最大风险 $500 ~ $1,000

仓位计算：
  合约数量 = 单笔风险金额 / (期权价格 × 100)

同时持仓上限：
  - 最多 3 笔（防止过度暴露）
  - 同方向最多 2 笔
```

### 4.2 止损机制

```
三层止损：

1. 期权价格止损（硬止损）
   - 买入后价格下跌 30%~40% → 强制平仓
   - 例：$2.00买入 → 跌到 $1.20~$1.40 止损

2. 标的价格止损（逻辑止损）
   - 裸K信号失效：标的价格反向突破信号K线的极值
   - 例：做多信号后，QQQ跌破Pin Bar低点 → 平仓

3. 时间止损（0DTE特有）
   - 持仓超过 max_hold_minutes → 无条件平仓
   - 距到期 < 15分钟 → 强制平仓（除非是明确趋势）
```

### 4.3 止盈机制

```
阶梯止盈：

第一目标（信号目标价的50%）：
  - 平掉 50% 仓位
  - 剩余仓位止损移至成本价（保本）

第二目标（信号目标价的100%）：
  - 平掉剩余仓位

移动止盈（可选）：
  - 价格超过入场价 50% 后
  - 使用跟踪止损（回撤20%平仓）
```

### 4.4 日度风控

```
日度限制：
  - 日亏损上限：账户的 3%
  - 达到日亏损上限 → 当日停止交易
  - 连续亏损3笔 → 暂停30分钟冷却
  - 连续亏损5笔 → 当日停止交易

日度目标（软性）：
  - 盈利达到账户的 5% → 降低仓位至50%
  - 盈利达到账户的 8% → 停止交易（锁定利润）
```

---

## 五、模块划分与文件结构

```
src/
├── signals/
│   ├── __init__.py
│   ├── candlestick_patterns.py    # K线形态识别器
│   ├── support_resistance.py      # 支撑阻力位识别器
│   ├── market_structure.py        # 市场结构分析器
│   └── signal_fusion.py           # 信号融合引擎
│
├── options/
│   ├── __init__.py
│   ├── signal_to_trade.py         # 信号→期权交易映射
│   ├── greeks_filter.py           # Greeks筛选与管理
│   └── option_pricing.py          # 期权定价辅助
│
├── risk/
│   ├── __init__.py
│   ├── position_sizer.py          # 仓位管理
│   ├── stop_loss.py               # 止损逻辑
│   ├── daily_limits.py            # 日度风控
│   └── risk_manager.py            # 风控总控
│
├── execution/
│   ├── __init__.py
│   ├── order_manager.py           # 订单管理
│   └── paper_executor.py          # 模拟执行（Alpaca）
│
├── data/
│   ├── __init__.py
│   ├── kline_fetcher.py           # K线数据获取
│   └── option_chain.py            # 期权链数据
│
├── backtest/
│   ├── __init__.py
│   ├── backtest_engine.py         # 回测引擎
│   └── performance_stats.py       # 绩效统计
│
└── config/
    ├── __init__.py
    └── strategy_config.py         # 策略参数配置
```

---

## 六、实现优先级

### Phase 1：信号层（先跑通信号）
1. `candlestick_patterns.py` — K线形态识别
2. `support_resistance.py` — 支撑阻力位
3. `market_structure.py` — 市场结构
4. `signal_fusion.py` — 信号融合

### Phase 2：期权映射层
5. `signal_to_trade.py` — 信号→交易映射
6. `greeks_filter.py` — Greeks筛选
7. `strategy_config.py` — 参数配置

### Phase 3：风控层
8. `position_sizer.py` — 仓位管理
9. `stop_loss.py` — 止损逻辑
10. `daily_limits.py` — 日度风控
11. `risk_manager.py` — 风控总控

### Phase 4：执行与回测
12. `kline_fetcher.py` — 数据获取
13. `paper_executor.py` — 模拟执行
14. `backtest_engine.py` — 回测引擎
15. `performance_stats.py` — 绩效统计

---

## 七、已确认决策

| # | 问题 | 决定 |
|---|------|------|
| 1 | 数据源 | 项目目录 `backtest_data/qqq_1m_24_4_26_4_Intraday.csv`，1分钟K线 |
| 2 | 期权链数据 | 回测阶段用Black-Scholes模型合成0DTE期权价格；实盘切换Polygon API |
| 3 | 回测框架 | 自研轻量回测引擎 |
| 4 | 执行平台 | 先做纯回测验证，后续再对接Alpaca paper trading |
| 5 | 波动率数据 | 从历史数据反推隐含波动率 |
| 6 | 资金规模 | 初始资金 $100,000 |
| 7 | 时间框架 | 1分钟K线作为最小粒度 |

---

> 设计已确认，按Phase 1 → Phase 4顺序开发。
