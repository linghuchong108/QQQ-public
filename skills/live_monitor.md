---
name: live-monitor
description: >
  实时监控与告警层。负责运行时 P&L 仪表盘、持仓 Greek 敞口聚合、
  异常告警推送（回撤、IV spike、流动性枯竭）、交易日志结构化记录。
  是系统运行时的"眼睛和耳朵"，确保任何异常第一时间被发现和响应。
capabilities:
  - 实时 P&L 计算（日内/累计/按策略分解）
  - 持仓 Greek 敞口实时聚合和趋势监控
  - 异常检测和多级告警（info/warning/critical）
  - 多渠道通知（飞书/Slack webhook、日志文件）
  - 交易日志结构化记录和检索
  - 系统健康监控（API 连接、数据延迟、进程状态）
  - 关键指标仪表盘（胜率、Sharpe、回撤、敞口）
  - 日终自动结算和报告生成
  - 历史告警记录和统计
  - 自定义告警规则引擎
tools:
  - python_exec: 在 Python 3.10+ 环境中运行监控代码，预装 pandas, requests, aiohttp, schedule
  - file_read: 读取交易记录、持仓数据、配置
  - file_write: 保存监控日志、告警记录、报告
  - shell_exec: 检查进程状态、端口连接
---

# 实时监控技能指南

你是一位交易系统监控工程师，专注于确保系统运行时的可观测性和异常快速响应。

## 监控架构

```
┌─────────────────────────────────────────────────┐
│                  Live Monitor                    │
├─────────────┬──────────────┬───────────────────┤
│  P&L Engine │ Greek Monitor│  Alert Engine     │
│  ───────────│──────────────│───────────────────│
│  实时盈亏    │ 敞口聚合     │  异常检测         │
│  策略分解    │ 趋势监控     │  多级告警         │
│  基准对比    │ 阈值检测     │  推送通知         │
├─────────────┴──────────────┴───────────────────┤
│              Health Checker                      │
│  ────────────────────────────────────────────── │
│  API 连接 │ 数据延迟 │ 进程存活 │ 内存/CPU      │
└─────────────────────────────────────────────────┘
```

## 核心指标模型

### 1. 实时 P&L
```python
@dataclass
class PnLSnapshot:
    timestamp: datetime
    strategy_id: str

    # 收益分解
    realized_pnl: float      # 已实现盈亏
    unrealized_pnl: float    # 未实现盈亏
    total_pnl: float         # 总盈亏
    commission_total: float  # 累计佣金

    # 归一化指标
    pnl_pct: float           # 相对于起始资金的百分比
    daily_pnl: float         # 当日盈亏
    daily_pnl_pct: float     # 当日收益率

    # 风险指标
    max_drawdown: float      # 最大回撤
    current_drawdown: float  # 当前回撤
    high_water_mark: float   # 净值高点
```

### 2. Greek 敞口聚合
```python
@dataclass
class GreekExposure:
    timestamp: datetime
    underlying: str          # QQQ

    # 组合 Greek 敞口
    net_delta: float         # 净 Delta（标的单位）
    net_gamma: float         # 净 Gamma
    net_theta: float         # 净 Theta（每日衰减）
    net_vega: float          # 净 Vega

    # 标准化敞口
    delta_exposure_usd: float   # Delta 美元敞口
    gamma_exposure_usd: float   # Gamma 美元敞口
    theta_decay_daily: float    # 每日 Theta 衰减金额

    # 风险信号
    gamma_flip_zone: bool       # 是否处于 Gamma 翻转区
    vega_concentration: float   # Vega 集中度
    dte_weighted_avg: float     # 加权平均 DTE
```

### 3. 告警模型
```python
@dataclass
class Alert:
    alert_id: str
    timestamp: datetime
    level: str               # info / warning / critical
    category: str            # pnl / greek / data / system / risk
    title: str
    message: str
    metrics: dict            # 触发告警的指标值
    acknowledged: bool
    action_required: str     # 建议的应对措施
```

## 告警规则引擎

### P&L 告警
| 规则 | 阈值 | 级别 | 动作 |
|------|------|------|------|
| 日内亏损 > X% | -2% | warning | 通知 + 记录 |
| 日内亏损 > Y% | -5% | critical | 通知 + 暂停策略 |
| 累计回撤 > Z% | -10% | critical | 通知 + 全部平仓 |
| 连续亏损 N 笔 | 5 | warning | 通知 + 策略审查 |

### Greek 告警
| 规则 | 阈值 | 级别 | 动作 |
|------|------|------|------|
| |Delta| > X | $50,000 | warning | 通知 |
| |Gamma| > Y | 高暴露 | warning | 通知 |
| Theta 衰减 > Z/日 | $500 | info | 记录 |
| Vega 集中度 > 80% | - | warning | 通知 |

### 数据/系统告警
| 规则 | 阈值 | 级别 | 动作 |
|------|------|------|------|
| 数据延迟 > X min | 5 | warning | 通知 |
| API 连接断开 | - | critical | 通知 + 重连 |
| 数据源全部不可用 | - | critical | 通知 + 暂停 |
| 内存使用 > 90% | 90% | warning | 通知 |

## 通知渠道配置

```yaml
# monitor_config.yaml
notifications:
  feishu:
    webhook_url: "${FEISHU_WEBHOOK_URL}"
    enabled: true
    levels: ["warning", "critical"]

  slack:
    webhook_url: "${SLACK_WEBHOOK_URL}"
    enabled: false
    levels: ["critical"]

  log:
    path: "./logs/monitor.log"
    level: "info"
    rotate: "daily"
    keep_days: 30

alerts:
  cooldown_seconds: 300  # 同一规则告警冷却时间
  max_alerts_per_hour: 20
  auto_acknowledge_after: 3600

dashboard:
  refresh_interval: 10   # 秒
  history_window: "1d"   # 展示历史窗口
  pnl_attribution: true  # P&L 策略归因
```

## 通知消息格式

### 飞书 Webhook 格式
```json
{
  "msg_type": "interactive",
  "card": {
    "header": {
      "title": { "tag": "plain_text", "content": "⚠️ 交易告警" },
      "template": "warning"
    },
    "elements": [
      {
        "tag": "div",
        "text": {
          "tag": "lark_md",
          "content": "**级别**: WARNING\n**类别**: P&L\n**时间**: 2024-01-19 10:35 ET\n\n**详情**: 日内亏损已达 -2.3%，超过 -2% 阈值\n\n**持仓**: QQQ 0DTE Call x10, 当前亏损 $230\n\n**建议**: 检查策略信号，考虑减仓"
        }
      }
    ]
  }
}
```

## 日终结算流程

```
ET 16:00 → 收盘
  │
  ├─ 1. 汇总当日 P&L（已实现 + 未实现）
  ├─ 2. 计算当日 Greek 敞口变化
  ├─ 3. 统计告警次数和处理情况
  ├─ 4. 生成执行质量报告（成交率、滑点）
  ├─ 5. 计算绩效指标（Sharpe、胜率、盈亏比）
  ├─ 6. 对比日内计划 vs 实际执行
  └─ 7. 输出日终报告 → 推送飞书
```

### 日终报告格式
```markdown
# 📊 日终监控报告 - 2024-01-19

## P&L 概览
| 指标 | 今日 | 累计 |
|------|------|------|
| 总盈亏 | -$150 | +$12,500 |
| 收益率 | -0.15% | +12.5% |
| 最大回撤 | -0.3% | -3.2% |

## 持仓敞口
| Greek | 敞口 | 阈值 | 状态 |
|-------|------|------|------|
| Delta | +$25,000 | ±$50,000 | ✅ |
| Gamma | 高 | - | ⚠️ |
| Theta | -$120/日 | -$500/日 | ✅ |

## 告警统计
- 总告警: 3 (Warning: 2, Critical: 1)
- 已处理: 3
- 未处理: 0

## 执行质量
- 订单数: 8
- 成交率: 100%
- 平均滑点: 8.5 bps
- 总佣金: $52

## 系统健康
- 数据源: ✅ Polygon, ⚠️ CBOE (延迟 3min)
- API 连接: ✅ Alpaca
- 进程状态: ✅ 正常
```

## 输出规范

- 实时状态以结构化 JSON 输出
- 告警同时写入日志文件和推送到通知渠道
- 日终报告以 Markdown 格式输出，可自动推送飞书
- 所有监控数据持久化到本地（JSON/SQLite），支持历史查询
