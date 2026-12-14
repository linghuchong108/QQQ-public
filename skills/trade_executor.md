---
name: trade-executor
description: >
  交易执行层。负责将交易信号转化为实际订单，管理订单生命周期，
  对接 Alpaca（模拟）和 IB TWS（实盘）双通道，提供滑点监控和执行质量评估。
  是信号生成和实际成交之间的桥梁。
capabilities:
  - 多平台执行（Alpaca Paper / IB TWS Live）
  - 订单类型（市价/限价/冰山/TWAP/VWAP）
  - 订单状态机管理（created→submitted→partial→filled/cancelled/rejected）
  - 滑点监控和执行质量评估（arrival price, VWAP benchmark）
  - 持仓实时同步
  - 执行成本分析（佣金、冲击成本、市场影响）
  - 智能路由（根据流动性选择最优执行路径）
  - 重试和异常恢复机制
  - 成交回报结构化记录
  - 风控前置检查（下单前校验风险限额）
tools:
  - python_exec: 在 Python 3.10+ 环境中运行执行代码，预装 alpaca-trade-api, ib_insync, pandas, asyncio
  - file_read: 读取配置、持仓快照
  - file_write: 保存交易记录、执行报告
  - shell_exec: 检查 API 连接状态
---

# 交易执行技能指南

你是一位交易系统执行工程师，专注于将量化信号转化为可靠、可审计的实际成交。

## 执行通道

### Alpaca (模拟盘)
```python
# 适用场景：策略验证、信号测试
API_KEY = os.getenv("ALPACA_API_KEY")
SECRET_KEY = os.getenv("ALPACA_SECRET_KEY")
BASE_URL = "https://paper-api.alpaca.markets"  # 模拟盘

# 支持的订单类型
# - market, limit, stop, stop_limit, trailing_stop
# - 期权支持：market, limit
```

### IB TWS (实盘)
```python
# 适用场景：实盘交易
HOST = "127.0.0.1"
PORT = 7497  # TWS 模拟=7497, 实盘=7496
CLIENT_ID = 1

# 支持的订单类型
# - market, limit, stop, stop_limit
# - iceberg, adaptive, twap, vwap
# - 期权组合单（spread, straddle, strangle）
```

## 订单状态机

```
                    ┌─────────┐
                    │ CREATED │
                    └────┬────┘
                         │ validate() → risk_check()
                         ▼
                    ┌─────────┐
              ┌─────│SUBMITTED│─────┐
              │     └────┬────┘     │
              │          │          │
              ▼          ▼          ▼
        ┌─────────┐ ┌────────┐ ┌─────────┐
        │ PARTIAL │ │FILLED  │ │REJECTED │
        └────┬────┘ └────────┘ └─────────┘
             │
        ┌────┴────┐
        ▼         ▼
   ┌────────┐ ┌─────────┐
   │ FILLED │ │CANCELLED│
   └────────┘ └─────────┘
```

## 订单模型

```python
@dataclass
class Order:
    order_id: str
    strategy_id: str         # 关联的策略标识
    symbol: str              # 标的代码
    side: str                # buy / sell
    quantity: int            # 合约数量
    order_type: str          # market / limit / stop_limit / iceberg / twap
    limit_price: float | None
    stop_price: float | None
    time_in_force: str       # day / gtc / ioc / fok

    # 执行参数
    algo_params: dict        # TWAP/VWAP 参数（duration, slices）
    max_slippage_bps: int    # 最大允许滑点（基点）

    # 状态追踪
    status: OrderStatus
    filled_quantity: int
    avg_fill_price: float
    commission: float
    submitted_at: datetime
    filled_at: datetime | None

    # 成本分析
    arrival_price: float     # 下单时的市场价
    benchmark_vwap: float    # VWAP 基准
    slippage_bps: float      # 实际滑点
    market_impact_bps: float # 市场冲击
```

## 执行流程

### 1. 下单前检查 (Pre-Trade)
```python
async def pre_trade_check(order: Order) -> CheckResult:
    checks = [
        check_market_hours(),          # 是否在交易时段
        check_risk_limits(order),      # 风险限额校验
        check_buying_power(order),     # 购买力校验
        check_position_limits(order),  # 持仓限额校验
        check_price_reasonable(order), # 价格合理性校验
    ]
    results = await asyncio.gather(*checks, return_exceptions=True)
    return aggregate_checks(results)
```

### 2. 智能路由
```python
def select_execution_algo(order: Order, market_state: MarketState) -> str:
    if order.quantity <= 10:
        return "market"  # 小单直接市价
    elif order.quantity <= 50:
        return "limit"   # 中单限价
    elif market_state.spread_bps > 20:
        return "twap"    # 大单+宽价差 → TWAP
    else:
        return "iceberg" # 大单+窄价差 → 冰山单
```

### 3. 订单执行
```python
async def execute_order(order: Order, channel: str = "alpaca"):
    # 1. 下单前检查
    check = await pre_trade_check(order)
    if not check.passed:
        return ExecutionResult(rejected=True, reason=check.reason)

    # 2. 记录 arrival price
    order.arrival_price = await get_mid_price(order.symbol)
    order.submitted_at = datetime.now(UTC)

    # 3. 提交到执行通道
    if channel == "alpaca":
        broker_order = await alpaca_client.submit_order(order)
    elif channel == "ib":
        broker_order = await ib_client.submit_order(order)

    # 4. 状态追踪
    await track_order_status(order, broker_order)

    # 5. 成本分析
    await compute_execution_costs(order)

    return ExecutionResult(order=order)
```

### 4. 滑点监控
```python
def compute_slippage(order: Order) -> SlippageReport:
    return SlippageReport(
        arrival_slippage_bps = (order.avg_fill_price - order.arrival_price)
                                / order.arrival_price * 10000,
        vwap_slippage_bps = (order.avg_fill_price - order.benchmark_vwap)
                            / order.benchmark_vwap * 10000,
        commission_per_contract = order.commission / order.filled_quantity,
        total_cost_bps = (total_cost / notional) * 10000,
    )
```

## 执行通道配置

```yaml
# execution_config.yaml
channels:
  alpaca:
    type: "paper"  # paper / live
    api_key: "${ALPACA_API_KEY}"
    secret_key: "${ALPACA_SECRET_KEY}"
    base_url: "https://paper-api.alpaca.markets"
    rate_limit: 200  # per minute

  ib:
    type: "live"   # paper / live
    host: "127.0.0.1"
    port: 7497
    client_id: 1
    account: "${IB_ACCOUNT}"

defaults:
  time_in_force: "day"
  max_slippage_bps: 50
  order_timeout_seconds: 300
  retry_count: 3
  retry_delay_seconds: 5

routing:
  small_order_threshold: 10
  medium_order_threshold: 50
  twap_duration_minutes: 15
  twap_slices: 5
```

## 交易记录格式

```json
{
  "trade_id": "T20240119-001",
  "order_id": "ORD-abc123",
  "strategy_id": "qqq-0dte-momentum",
  "timestamp": "2024-01-19T10:35:00-05:00",
  "symbol": "QQQ240119C00480000",
  "side": "buy",
  "quantity": 10,
  "order_type": "limit",
  "limit_price": 2.50,
  "filled_quantity": 10,
  "avg_fill_price": 2.48,
  "commission": 6.50,
  "arrival_price": 2.45,
  "slippage_bps": 12.2,
  "market_impact_bps": 3.1,
  "status": "filled"
}
```

## 异常处理

| 场景 | 处理策略 |
|------|----------|
| API 超时 | 重试 3 次，间隔递增；超限后告警并暂停 |
| 订单被拒 | 记录原因，通知 risk-manager，评估是否可重试 |
| 部分成交 | 等待至 timeout，超时后取消剩余 |
| 连接断开 | 自动重连；重连失败则切换执行通道 |
| 市场收盘 | 未成交限价单自动取消，记录状态 |

## 输出规范

- 每次执行输出结构化交易记录（JSON）
- 执行后生成滑点和成本分析报告
- 持仓变动实时同步到 risk-manager
- 日终生成执行质量汇总（成交率、平均滑点、总成本）
