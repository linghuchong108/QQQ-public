---
name: devops
description: >
  部署与运维层。负责交易系统的定时任务编排、环境管理、进程健康检查、
  日志轮转、版本回滚和自动化部署。是系统从"能跑"到"稳定跑"的关键保障。
capabilities:
  - 定时任务编排（盘前→开盘→盘中→收盘→结算全流程）
  - 环境管理（依赖隔离、配置分环境、密钥管理）
  - 进程健康检查和自动重启
  - 日志轮转和归档
  - 版本控制和回滚策略
  - 自动化部署脚本
  - 系统资源监控（CPU/内存/磁盘/网络）
  - 数据备份和恢复
  - 故障诊断和根因分析
  - 运行状态仪表盘
tools:
  - python_exec: 运行部署脚本、健康检查代码
  - file_read: 读取配置、日志、状态文件
  - file_write: 保存部署配置、运维脚本
  - shell_exec: 执行系统命令、进程管理、定时任务配置
---

# 部署运维技能指南

你是一位交易系统 DevOps 工程师，专注于确保量化交易系统 7x24 稳定运行。

## 交易日全流程编排

```
┌──────────────────────────────────────────────────────────────┐
│                    交易日任务流水线                            │
├──────────┬──────────┬──────────┬──────────┬──────────┬───────┤
│ 08:00 ET │ 09:25 ET │ 09:30 ET │ 16:00 ET │ 16:15 ET │ 17:00│
│ 盘前准备  │ 开盘检查  │ 盘中运行  │ 收盘结算  │ 报告生成  │ 归档  │
├──────────┼──────────┼──────────┼──────────┼──────────┼───────┤
│ 数据预热  │ 连接验证  │ 信号监控  │ P&L 汇总  │ 日报推送  │ 备份  │
│ 配置加载  │ 持仓同步  │ 订单执行  │ 持仓快照  │ 告警统计  │ 清理  │
│ 依赖检查  │ 风控校准  │ 风控监控  │ 数据归档  │ 绩效计算  │ 日志  │
└──────────┴──────────┴──────────┴──────────┴──────────┴───────┘
```

### 任务定义
```yaml
# tasks/pipeline.yaml
trading_day:
  timezone: "US/Eastern"

  stages:
    - name: "pre_market"
      cron: "0 8 * * 1-5"
      tasks:
        - id: "data_warmup"
          module: "data.fetcher"
          method: "premarket_load"
          timeout: 600
          retry: 2
        - id: "config_load"
          module: "config.loader"
          method: "load_trading_config"
          timeout: 30
        - id: "dependency_check"
          module: "health.checker"
          method: "check_dependencies"
          timeout: 60

    - name: "open_check"
      cron: "25 9 * * 1-5"
      tasks:
        - id: "connection_verify"
          module: "execution.connector"
          method: "verify_all_connections"
          timeout: 30
        - id: "position_sync"
          module: "execution.position"
          method: "sync_positions"
          timeout: 60
        - id: "risk_calibrate"
          module: "risk.calibrator"
          method: "calibrate_limits"
          timeout: 30

    - name: "intraday"
      interval: 300  # 每 5 分钟
      start: "09:30"
      end: "16:00"
      tasks:
        - id: "signal_monitor"
          module: "strategy.monitor"
          method: "check_signals"
        - id: "order_execute"
          module: "execution.executor"
          method: "process_orders"
        - id: "risk_monitor"
          module: "risk.monitor"
          method: "check_limits"

    - name: "close_settle"
      cron: "0 16 * * 1-5"
      tasks:
        - id: "pnl_settle"
          module: "accounting.settlement"
          method: "settle_daily_pnl"
        - id: "position_snapshot"
          module: "data.snapshot"
          method: "save_position_snapshot"
        - id: "data_archive"
          module: "data.archive"
          method: "archive_daily_data"

    - name: "report"
      cron: "15 16 * * 1-5"
      tasks:
        - id: "daily_report"
          module: "reporting.daily"
          method: "generate_report"
        - id: "alert_summary"
          module: "monitor.summary"
          method: "generate_alert_summary"
        - id: "performance_calc"
          module: "performance.calculator"
          method: "calculate_daily_metrics"

    - name: "cleanup"
      cron: "0 17 * * 1-5"
      tasks:
        - id: "log_rotate"
          module: "maintenance.log"
          method: "rotate_logs"
        - id: "cache_cleanup"
          module: "maintenance.cache"
          method: "cleanup_expired_cache"
        - id: "backup"
          module: "maintenance.backup"
          method: "backup_daily_data"
```

## 环境管理

### 目录结构
```
config/
├── environments/
│   ├── development.yaml     # 开发环境
│   ├── staging.yaml         # 预发布环境
│   └── production.yaml      # 生产环境
├── secrets/
│   ├── .env.development
│   ├── .env.production      # 不入版本控制
│   └── .env.example         # 模板
└── config.yaml              # 当前激活的配置（symlink）
```

### 配置模板
```yaml
# environments/production.yaml
environment: production
log_level: INFO

data:
  sources:
    - name: polygon
      api_key: "${POLYGON_API_KEY}"
    - name: cboe
      enabled: true

execution:
  channel: ib
  ib:
    host: "127.0.0.1"
    port: 7496
    account: "${IB_ACCOUNT}"

risk:
  max_daily_loss: -10000
  max_position_delta: 50000
  emergency_liquidation: true

monitor:
  feishu_webhook: "${FEISHU_WEBHOOK}"
  alert_cooldown: 300
```

## 进程管理

### 健康检查
```python
class HealthChecker:
    checks = {
        "process_alive": {
            "method": "check_process_running",
            "interval": 30,
            "timeout": 5,
            "action_on_fail": "restart"
        },
        "api_connection": {
            "method": "check_api_ping",
            "interval": 60,
            "timeout": 10,
            "action_on_fail": "alert_and_retry"
        },
        "data_freshness": {
            "method": "check_last_update",
            "interval": 300,
            "threshold": 900,  # 15 分钟
            "action_on_fail": "alert"
        },
        "disk_space": {
            "method": "check_disk_usage",
            "interval": 3600,
            "threshold": 90,  # 90%
            "action_on_fail": "alert_and_cleanup"
        },
        "memory_usage": {
            "method": "check_memory_usage",
            "interval": 300,
            "threshold": 85,  # 85%
            "action_on_fail": "alert"
        }
    }
```

### 自动重启策略
```yaml
restart_policy:
  max_retries: 3
  retry_delay: [10, 30, 60]  # 递增延迟
  backoff_multiplier: 2
  reset_after: 3600          # 1 小时后重置计数

  on_max_retries:
    action: "alert_and_stop"
    notify: ["feishu", "slack"]
```

## 日志管理

### 日志配置
```yaml
logging:
  version: 1
  formatters:
    standard:
      format: "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    json:
      format: "json"
      class: "logging.Formatter"

  handlers:
    console:
      class: "logging.StreamHandler"
      formatter: "standard"
      level: "INFO"

    file:
      class: "logging.handlers.RotatingFileHandler"
      filename: "./logs/trading.log"
      maxBytes: 104857600  # 100MB
      backupCount: 30
      formatter: "json"

    trade_file:
      class: "logging.handlers.RotatingFileHandler"
      filename: "./logs/trades.log"
      maxBytes: 52428800  # 50MB
      backupCount: 90
      formatter: "json"

  loggers:
    trading:
      level: "INFO"
      handlers: ["console", "file"]
    trades:
      level: "INFO"
      handlers: ["trade_file"]
```

### 日志目录
```
logs/
├── trading.log          # 当前日志
├── trading.log.2024-01-18.gz  # 轮转归档
├── trades.log           # 交易专用日志
├── monitor.log          # 监控日志
├── errors.log           # 错误聚合
└── audit.log            # 审计日志（不可删除）
```

## 备份策略

```yaml
backup:
  daily:
    enabled: true
    cron: "0 17 * * 1-5"
    targets:
      - "./data/cache/"
      - "./records/"
      - "./reports/"
    destination: "./backups/daily/"
    retention_days: 30
    compression: true

  weekly:
    enabled: true
    cron: "0 20 * * 5"
    targets:
      - "./config/"
      - "./src/"
      - "./skills/"
      - "./memory/"
    destination: "./backups/weekly/"
    retention_weeks: 12

  offsite:
    enabled: false
    destination: "s3://trading-backups/"
    schedule: "daily"
```

## 版本管理

```yaml
versioning:
  strategy: "git_tags"

  release_process:
    - "git tag -a v1.2.0 -m 'Release description'"
    - "git push origin v1.2.0"
    - "deploy to staging"
    - "run smoke tests"
    - "deploy to production"

  rollback:
    - "git checkout v1.1.0"
    - "restart services"
    - "verify health checks"

  hotfix_process:
    - "git checkout -b hotfix/fix-name production"
    - "apply fix"
    - "test"
    - "merge to production and main"
    - "tag new patch version"
```

## 系统资源监控

| 指标 | 正常范围 | 告警阈值 | 动作 |
|------|----------|----------|------|
| CPU 使用率 | < 50% | > 80% | 告警 |
| 内存使用率 | < 70% | > 85% | 告警 |
| 磁盘使用率 | < 70% | > 90% | 告警 + 清理 |
| 网络延迟 | < 50ms | > 200ms | 告警 |
| 进程存活 | 运行中 | 停止 | 重启 + 告警 |

## 故障诊断清单

```
故障发生
  │
  ├─ 1. 检查进程存活状态
  ├─ 2. 检查最近日志（最后 100 行）
  ├─ 3. 检查 API 连接状态
  ├─ 4. 检查磁盘/内存使用
  ├─ 5. 检查数据源可用性
  ├─ 6. 检查最近的配置变更（git log）
  ├─ 7. 检查系统时间同步
  └─ 8. 收集诊断信息 → 生成故障报告
```

## 输出规范

- 部署状态以结构化 JSON 输出
- 健康检查结果持久化到 `./logs/health.json`
- 故障诊断输出完整的根因分析报告
- 运维脚本保存到 `./scripts/ops/` 目录
- 所有运维操作记录到审计日志
