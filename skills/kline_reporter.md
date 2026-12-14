---
name: kline-reporter
description: >
  1分钟K线数据获取与格式化报告生成。通过长桥API拉取指定日期的QQQ 1分钟K线数据，
  输出结构化分析报告，包含逐小时分段、关键节点标注、统计指标、交易关联分析。
capabilities:
  - 数据获取：通过长桥 history_candlesticks_by_date API 获取任意历史日期的K线
  - 格式化报告：表格化输出，含方向色标
  - 逐小时聚合：按ET小时分桶，计算OHLC+成交量
  - 关键节点识别：自动标注开盘、最高、最低、收盘、放量、异动时刻
  - 交易关联分析：读取当日交易记录，K线叠加订单时间戳
  - 文件持久化：保存为JSON/CSV到 data/klines/ 目录
tools:
  - exec: 运行Python脚本调用长桥API
  - read: 读取 settings.json, .env 文件获取API凭证
  - write: 保存K线数据到 data/klines/ 目录，输出报告
---

# K线数据报告生成技能

## 触发时机

- "把昨日的1分钟K线信息整理发给我"
- "拉取/获取/抓取XX日的K线数据"
- "帮我看看XX日的盘面数据"
- "复盘XX日行情"

## 数据获取

### 标准脚本模板

```python
import os, json
from datetime import date

# 加载环境变量
ENV_FILE_PATH = 'D:/.env'
with open(ENV_FILE_PATH, encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if line and '=' in line and not line.startswith('#'):
            k, v = line.split('=', 1)
            v = v.strip('"').strip("'")
            os.environ[k] = v

from longbridge.openapi import (
    Config, QuoteContext, Period, AdjustType, TradeSessions
)

config = Config.from_apikey_env()
quote_ctx = QuoteContext(config)

# 获取指定日期K线
start = end = date(YYYY, M, D)
candles = quote_ctx.history_candlesticks_by_date(
    "QQQ.US", Period.Min_1, AdjustType.NoAdjust,
    start=start, end=end, trade_sessions=TradeSessions.All
)
```

### 保存格式

```json
[
  {
    "timestamp": "2026-07-08 09:30:00",
    "open": 704.94,
    "high": 706.76,
    "low": 704.35,
    "close": 706.20,
    "volume": 146145
  },
  ...
]
```

保存路径：`data/klines/QQQ_YYYY-MM-DD_full.json`

## 报告生成模板

### 1. 总览统计

```markdown
## 📊 QQQ YYYY-MM-DD 1分钟K线总览

**共 NNN 根K线** | 时间段：ET HH:MM ~ HH:MM (交易时段)

| 指标 | 数值 |
|------|------|
| 开盘 | **$XXX.XX** |
| 收盘 | **$XXX.XX** |
| 最高 | **$XXX.XX** |
| 最低 | **$XXX.XX** |
| 振幅 | **X.XX%** |
| 总成交量 | **X,XXX,XXX** |
```

### 2. 逐小时分段

```python
# 分组逻辑
et_hours = {}
for c in candles:
    ts = str(c['timestamp'])
    h = ts[11:13]  # ET小时
    if h not in et_hours:
        et_hours[h] = {'count': 0, 'opens': [], 'highs': [], 'lows': [], 'closes': [], 'volumes': []}
    et_hours[h]['count'] += 1
    # 累计数据...
```

输出表格：

| 时段(ET) | 区间 | 开盘→收盘 | 最高 | 最低 | 成交量 |
|---------|------|-----------|------|------|--------|
| **09:30-09:59** 🟢 **开盘** | 日内主升 | XXX→XXX | XXX | XXX | X.XXM |
| **10:00-10:59** 🔻 回调 | ... | | | | |
| ... | | | | | |

方向标注规则：
- 🟢 收盘 > 开盘 = 阳线主导
- 🔻 收盘 < 开盘 = 阴线主导
- ➡ 窄幅震荡 = 振幅 < 0.3%

### 3. 关键节点

自动识别并标注：

| 时间(ET) | 事件 | 详情 |
|---------|------|------|
| 09:30 | 🛎️ **开盘** | $XXX.XX, Vol: XXXK |
| HH:MM | 🔥 **当日最高** | $XXX.XX |
| HH:MM | ❄️ **当日最低** | $XXX.XX |
| HH:MM | 📈 **最大阳线** | +X.XX%, Vol: XXXK |
| HH:MM | 📉 **最大阴线** | -X.XX%, Vol: XXXK |
| HH:MM | 💥 **放量异动** | Vol: XXXK (均量的 X.X 倍) |
| HH:MM | 🔚 **收盘** | $XXX.XX |

### 4. 交易关联分析（如有当日交易记录）

读取 `records/YYYY-MM-DD.json`，将交易叠加到K线上：

```markdown
### 交易关联

| 时间(ET) | 方向 | 开仓价 | 平仓价 | P&L | 对应K线 |
|---------|------|--------|--------|-----|---------|
| 09:40 | CALL | $XXX | $XXX | +$X,XXX | 🟢 阳线 @ O:XXX C:XXX |
```

### 5. 技术指标（可选，数据足够时）

```python
# SMA20
sma20 = np.mean(closes[-20:]) if len(closes) >= 20 else None
# VWAP（全天）
vwap = sum(tp_i * vol_i) / sum(vol_i)
# 累计Delta（上涨量 - 下跌量）
```

## 常用分析模式

### 模式A：查看特定区间分钟级走势

提取精确时间范围内的K线：

```python
target_start = "09:35"
target_end = "09:50"
filtered = [c for c in candles 
            if target_start <= str(c['timestamp'])[11:16] <= target_end]
```

### 模式B：计算指定时段的VWAP

```python
def calc_vwap(candles_slice):
    tp_vol = sum(((c['high']+c['low']+c['close'])/3) * c['volume'] for c in candles_slice)
    total_vol = sum(c['volume'] for c in candles_slice)
    return tp_vol / total_vol if total_vol > 0 else 0
```

### 模式C：恢复当日交易时段的模拟回放

```python
# 按K线顺序模拟系统在每根K线完成时的状态
for i, c in enumerate(candles):
    current_price = c['close']
    # 重建系统在该时刻的WSS、VWAP、SMA20等
    # 检查信号是否会被触发
```

## 保存与清理

1. 数据文件保存到 `data/klines/QQQ_YYYY-MM-DD_full.json`
2. 临时Python脚本命名为 `_fetch_klines_temp.py`，使用后删除
3. 报告直接回复用户，不需要额外保存（除非要求）
