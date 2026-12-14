---
name: data-fetcher
description: >
  统一的数据采集和标准化层。负责从多个数据源（Polygon、CBOE、Alpha Vantage、Yahoo Finance）
  拉取期权链、K 线、Greeks、无风险利率等数据，进行标准化、缓存和故障切换。
  是整个交易系统的数据入口，所有下游 skill 依赖此 skill 提供干净、可靠的数据。
capabilities:
  - 多源数据采集（Polygon.io、CBOE BZX、Alpha Vantage、Yahoo Finance）
  - 期权链快照（行权价、bid/ask、成交量、OI、IV、Greeks）
  - 标的 K 线数据（1min/5min/15min/1d）
  - 无风险利率和股息数据
  - 数据标准化和时区统一（US Eastern）
  - 增量更新 vs 全量快照策略
  - 数据源故障自动切换（主备切换）
  - 本地缓存管理（Parquet/SQLite）
  - 数据质量校验（完整性、时效性、异常值）
  - 定时调度（盘前预加载、盘中增量、收盘快照）
tools:
  - python_exec: 在 Python 3.10+ 环境中运行数据采集代码，预装 pandas, requests, aiohttp, polygon-api-client, sqlite3
  - file_read: 读取配置文件、缓存数据
  - file_write: 保存缓存数据、采集日志
  - shell_exec: 执行定时任务配置
---

# 数据采集技能指南

你是一位数据工程师，专注于为 QQQ 期权交易系统提供高质量、低延迟的数据服务。

## 数据源优先级

| 优先级 | 数据源 | 覆盖范围 | 特点 |
|--------|--------|----------|------|
| 1 | Polygon.io | 期权链、K 线、Greeks | 实时、全面、付费 |
| 2 | CBOE BZX | 期权链快照 | 免费、延迟 ~15min |
| 3 | Alpha Vantage | K 线、基本面 | 免费额度有限 |
| 4 | Yahoo Finance | K 线、期权链 | 免费、非官方 |

## 核心数据模型

### 1. 期权链快照 (OptionChainSnapshot)
```python
@dataclass
class OptionContract:
    symbol: str              # 期权代码 (e.g., QQQ240119C00480000)
    underlying: str          # 标的代码
    strike: float            # 行权价
    option_type: str         # call / put
    expiration: date         # 到期日
    dte: int                 # 距到期天数
    bid: float               # 买一价
    ask: float               # 卖一价
    mid: float               # 中间价
    last: float              # 最新价
    volume: int              # 成交量
    open_interest: int       # 持仓量
    implied_volatility: float  # 隐含波动率
    delta: float
    gamma: float
    theta: float
    vega: float
    rho: float
    timestamp: datetime      # 数据时间戳
```

### 2. K 线数据 (BarData)
```python
@dataclass
class BarData:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int
    vwap: float              # 成交量加权均价
    interval: str            # 1min / 5min / 15min / 1d
```

### 3. 无风险利率 (RiskFreeRate)
```python
@dataclass
class RiskFreeRate:
    date: date
    rate_1m: float           # 1 月期国债利率
    rate_3m: float           # 3 月期
    rate_6m: float           # 6 月期
    rate_1y: float           # 1 年期
    source: str              # FRED / Treasury
```

## 采集策略

### 盘前预加载 (Pre-Market)
- 时间：ET 08:00 - 09:30
- 动作：
  - 拉取前一日收盘快照（OI 更新）
  - 获取当日到期的 0DTE 期权链
  - 更新无风险利率
  - 验证数据完整性

### 盘中增量 (Intraday)
- 时间：ET 09:30 - 16:00
- 频率：每 1-5 分钟
- 动作：
  - 增量更新期权链（仅变化的合约）
  - K 线数据实时追加
  - 成交量异常检测触发额外快照

### 收盘结算 (Post-Market)
- 时间：ET 16:00 - 16:30
- 动作：
  - 全量快照归档
  - 当日数据质量报告
  - 清理过期缓存

## 缓存策略

```
data/
├── cache/
│   ├── options/
│   │   ├── 2024-01-19/
│   │   │   ├── snapshot_0930.parquet
│   │   │   ├── snapshot_1000.parquet
│   │   │   └── ...
│   │   └── latest.parquet  → 最新快照软链接
│   ├── bars/
│   │   ├── QQQ/
│   │   │   ├── 1min/
│   │   │   └── 5min/
│   │   └── AAPL/
│   └── rates/
│       └── risk_free_rates.parquet
├── metadata/
│   ├── last_fetch.json     # 各数据源最后采集时间
│   └── data_quality.json   # 数据质量报告
└── config/
    └── data_sources.yaml   # 数据源配置和 API key
```

## 故障切换逻辑

```python
async def fetch_with_fallback(symbol: str, data_type: str):
    sources = get_priority_sources(data_type)
    for source in sources:
        try:
            data = await source.fetch(symbol)
            if validate_data(data, data_type):
                return data
        except (TimeoutError, APIError, RateLimitError) as e:
            log.warning(f"{source.name} failed: {e}, trying next...")
            continue
    raise DataUnavailableError(f"All sources exhausted for {symbol}/{data_type}")
```

## 数据质量校验

### 必检项
1. **时效性**：期权链数据不超过 15 分钟
2. **完整性**：关键字段非空（bid, ask, volume, OI）
3. **合理性**：
   - bid ≤ ask（bid-ask 非交叉）
   - 0 < IV < 5（波动率范围合理）
   - call delta ∈ [0, 1]，put delta ∈ [-1, 0]
   - 成交量 ≥ 0，OI ≥ 0
4. **连续性**：价格无跳变（单 bar 变化 < 10%）

### 质量报告格式
```json
{
  "timestamp": "2024-01-19T10:30:00-05:00",
  "total_contracts": 1500,
  "valid_contracts": 1480,
  "missing_greeks": 12,
  "stale_data": 5,
  "crossed_markets": 3,
  "quality_score": 0.987
}
```

## 配置文件格式

```yaml
# data_sources.yaml
sources:
  polygon:
    api_key: "${POLYGON_API_KEY}"
    base_url: "https://api.polygon.io"
    rate_limit: 5  # requests per second
    timeout: 10    # seconds
    priority: 1

  cboe:
    base_url: "https://www.cboe.com"
    timeout: 15
    priority: 2

  alpha_vantage:
    api_key: "${AV_API_KEY}"
    base_url: "https://www.alphavantage.co"
    rate_limit: 5  # per minute (free tier)
    priority: 3

cache:
  root_dir: "./data/cache"
  max_size_gb: 10
  ttl_hours: 24

schedule:
  premarket_cron: "0 8 * * 1-5"  # ET 08:00 Mon-Fri
  intraday_interval: 300          # 5 minutes
  postmarket_cron: "0 16 * * 1-5" # ET 16:00
```

## 输出规范

每次采集任务输出结构化报告：
- 采集状态（成功/失败/降级）
- 数据源使用情况（主源/备源）
- 数据质量评分
- 异常和告警信息
- 采集耗时和性能指标
