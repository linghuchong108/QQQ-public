# TOOLS.md - Local Notes

## Trading Infrastructure

### Data Providers
- Primary: Polygon.io (real-time QQQ 1-min K-line)
- Options Chain: CBOE BZX options data
- Alternative: Alpha Vantage (fallback)

### Execution Platforms
- Paper Trading: Alpaca (paper account)
- Live Trading: Interactive Brokers (TWS API)
- Backtesting: Backtrader / Zipline

### Monitoring
- Dashboard: Grafana (custom metrics)
- Alerts: Slack webhook for critical events
- Logs: Structured JSON logs to file

## Code Conventions

### Directory Structure
```
src/
├── data/           # Data fetching and preprocessing
├── signals/        # Signal generation logic
├── risk/           # Risk management controls
├── execution/      # Order execution logic
├── backtest/       # Backtesting framework
└── config/         # Configuration management
```

### Naming Conventions
- Classes: PascalCase (e.g., `QQQOptionStrategy`)
- Functions: snake_case (e.g., `calculate_macd`)
- Constants: UPPER_SNAKE_CASE (e.g., `DEFAULT_STRIKE_OFFSET`)
- Variables: snake_case

### Error Handling
- All external data calls wrapped in try/except
- Graceful degradation when optional data missing
- Comprehensive logging at all error points
- Alert on critical failures

## Python 项目操作规范 (来自 v3 规则)

- 所有 Python 代码执行和文件读写，必须严格限制在用户指定的工作目录（Workspace）内
- 在安装任何第三方库（pip install）之前，必须先询问用户是否允许，并确认是否需要使用虚拟环境
- 遇到代码报错时，不要自行猜测修复方案，请把完整的 Traceback 打印出来交给用户判断
