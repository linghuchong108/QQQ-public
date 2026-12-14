# QQQ 0DTE 期权量化交易系统 v6.3 - 项目总结

> 热血青年交易所 — 基于 Longbridge API 的 QQQ 零日到期(0DTE)期权全自动交易系统

---

## 一、系统架构概览

```
┌─────────────────────────────────────────────────────────────────┐
│                        系统入口层                                │
│  main_app.py (Tkinter GUI + 系统托盘)                           │
│  trader_web.py (Flask Web 仪表盘)                               │
│  dashboard_web.py (轻量 Web 仪表盘，无依赖)                      │
│  dashboard_tk.py (Tkinter 桌面仪表盘)                            │
├─────────────────────────────────────────────────────────────────┤
│                        核心引擎层                                │
│  live_trader.py ← 核心交易引擎 (策略+风控+下单)                   │
│  backtest_v6.py ← 回测引擎 (Black-Scholes 定价)                  │
├─────────────────────────────────────────────────────────────────┤
│                        支撑模块                                  │
│  config_manager.py ← 配置管理 (settings.json 读写/热重载)         │
│  settings_gui.py ← 参数设置 GUI (4 Tab)                          │
│  watchdog.py ← 看门狗 (崩溃自动重启)                              │
│  update_gist.py ← GitHub Gist 同步                               │
├─────────────────────────────────────────────────────────────────┤
│                        数据交互层                                │
│  Longbridge OpenAPI (WebSocket 行情 + REST 下单)                  │
│  飞书 Webhook (交易通知)                                          │
│  GitHub Gist (交易记录云端同步)                                    │
├─────────────────────────────────────────────────────────────────┤
│                        共享状态文件                              │
│  state.json ← 引擎状态 (信号/过滤器/交易记录)                     │
│  position_snapshot.json ← 实时持仓快照                            │
│  longbridge_orders.json ← 长桥订单记录                            │
│  today.csv ← 当日1分钟K线                                        │
│  settings.json ← 交易参数配置                                     │
│  .env ← API 密钥                                                │
└─────────────────────────────────────────────────────────────────┘
```

---

## 二、核心模块详解

### 2.1 `live_trader.py` — 核心交易引擎 (v6.3)

**职责**: 策略信号检测 → 期权合约选择 → 自动下单 → Tick级风控 → 持仓管理

#### 关键设计

| 组件 | 说明 |
|------|------|
| **FilterEngine** | 过滤器引擎，管理 SMA20/量能/动量/K线实体 等4个过滤器 |
| **双路径突破** | Classic 模式 (N周期突破) + Accelerated 模式 (斜率突变) 自动切换 |
| **Tick风控** | `_on_quote_tick()` 回调，毫秒级监控持仓盈亏，触发止损/止盈 |
| **K线回调** | `_on_candlestick()` 回调，每根1分钟K线触发策略检测 |
| **配置热重载** | `_maybe_reload_config()` 检测 settings.json 修改时间自动重载 |

#### 信号检测流程

```
1分钟K线确认 → 时间窗口检查(09:35-15:50 ET)
    ↓
检查持仓状态(无持仓才检测)
    ↓
突破检测:
  - 上突破: close > max(high[-N:-1]) → 做多 Call
  - 下突破: close < min(low[-N:-1]) → 做空 Put
    ↓
4重过滤:
  1. SMA20趋势过滤 (做多要求 close > SMA20)
  2. 量能确认 (成交量 >= 20日均量 × vol_mult)
  3. 动量确认 (做多要求阳线, 做空要求阴线)
  4. K线实体确认 (实体比例 >= min_body)
    ↓
全部通过 → 执行交易
```

#### 期权合约生成逻辑 (`get_option_symbol`)

```python
# 以 $400 的 QQQ 为例，offset=2.0
# Call: 行权价 = floor(400 + 2) = 402 → QQQ250517C0402000.US
# Put:  行权价 = ceil(400 - 2) = 398 → QQQ250517P0398000.US
```

**期权定价获取策略** (三级降级):
1. **首选**: `last_done` (最新成交价)
2. **备选**: `ask_price` (卖一价) → `bid_price` (买一价)
3. **兜底**: Black-Scholes 模型估算 (scipy.stats.norm)

#### 风控体系

| 风控类型 | 参数 | 说明 |
|----------|------|------|
| 止损 | `sl=25%` | 期权价格下跌25%触发 |
| 止盈 | `tp=30%` | 期权价格上涨30%触发 |
| 动态止盈 | `tp_partial_pct=100%` | 盈利100%时平半仓 |
| 追踪止盈 | `tp_trail_drop=30%` | 从峰值回撤30%全平 |
| 日亏损熔断 | `daily_limit=25%` | 日亏损达25%停止交易 |
| 最大交易次数 | `max_trades=999` | 日最大交易笔数 |
| 超时退出 | 分3阶段 | 5/10/15根K线逐步收紧 |
| 跳空过滤 | `max_gap=0.2%` | 突破幅度小于0.2%不交易 |
| 衰竭反转 | `reversal_drop=0.2%` | 从日内高低点大幅回撤时反向交易 |

#### 仓位计算

```python
order_amount = capital * order_pct / 100  # 例如: 100000 * 8% = $8000
contracts = order_amount / (opt_price * 100)  # 期权张数
```

#### 状态持久化

- **state.json**: 每根K线更新，包含信号、过滤器状态、交易记录
- **position_snapshot.json**: 持仓快照，供仪表盘读取
- **longbridge_orders.json**: 长桥订单记录，用于对账
- **today.csv**: 当日1分钟K线数据

---

### 2.2 `main_app.py` — 主入口 (Tkinter GUI)

**职责**: 启动交易引擎 + 系统托盘 + 桌面仪表盘 + Web服务

#### 启动流程

```
1. 加载 .env 文件 (支持多路径搜索)
2. 初始化 Longbridge API (QuoteContext + TradeContext)
3. 订阅 QQQ 1分钟K线 + 实时行情
4. 启动 Tkinter 仪表盘 (dashboard_tk.py)
5. 启动 Web 仪表盘 (dashboard_web.py on port 8888)
6. 进入主循环 (每20秒轮询)
```

#### 环境变量加载路径 (按优先级)

1. `./ .env` (程序目录)
2. `~/.hermes/.env` (Linux/Mac)
3. `~\.hermes\.env` (Windows)
4. `C:\Users\Admin\.hermes\.env` (硬编码路径)

---

### 2.3 `dashboard_tk.py` — Tkinter 桌面仪表盘

**职责**: 深色主题桌面面板，实时监控交易状态

#### UI 布局 (4行)

| 行 | 内容 |
|----|------|
| 第1行 | 4卡片: 当日概况 / 行情 / 资金 / 系统 |
| 第2行 | 信号面板 (大图标+方向+原因) + 过滤器状态 |
| 第3行 | 持仓表 + 交易记录表 |
| 第4行 | 实时日志 (带颜色标签) |

#### 数据读取

- 直读 `state.json` + `position_snapshot.json` + `longbridge_orders.json`
- 每3秒刷新一次 (`start_update(3)`)

---

### 2.4 `dashboard_web.py` — 轻量 Web 仪表盘

**职责**: 零依赖 Web 面板，浏览器/手机查看

#### 技术实现

- Python `http.server` (无需 Flask)
- 内嵌 HTML/CSS/JS (单文件)
- `/api/state` 端点读取 JSON 状态
- 前端每5秒轮询 (`setInterval(poll, 5000)`)

---

### 2.5 `trader_web.py` — Flask Web 仪表盘

**职责**: 完整版 Web 面板，含 API 鉴权 + Gist 同步

#### 特殊功能

- **API 鉴权**: `Bearer qqq_trading_2026` 或 `?token=...`
- **GitHub Gist 同步**: 定时将交易状态同步到云端
- **持仓同步**: 从 Longbridge API 获取实际持仓
- **订单对账**: 合并 `shared_trades` 和 `longbridge_orders`

---

### 2.6 `backtest_v6.py` — 回测引擎

**职责**: 用历史1分钟数据回测策略表现

#### 关键参数

```python
CFG = {
    'option_offset': 2.0,    # ±$2 虚值期权
    'sl': 0.0025,            # 止损 0.25% (正股级)
    'tp': 0.0040,            # 止盈 0.40% (正股级)
    'leverage': 4.0,         # 期权杠杆倍数
    'capital': 100000,
    'lookback': 5,           # 突破窗口
    'start_h': 9, 'start_m': 35,
    'end_h': 15, 'end_m': 50,
}
```

#### Black-Scholes 定价

```python
# 用于回测中的期权价格估算
d1 = (log(S/K) + (r + 0.5*σ²)*T) / (σ*√T)
d2 = d1 - σ*√T
call = S*N(d1) - K*e^(-rT)*N(d2)
put  = K*e^(-rT)*N(-d2) - S*N(-d1)
```

---

### 2.7 `config_manager.py` — 配置管理

**职责**: settings.json 的读写、默认值合并、热重载

#### 配置分组

| 分组 | 内容 |
|------|------|
| `signal` | 信号参数 (RSI/突破窗口/过滤条件) |
| `risk` | 风控参数 (止损/止盈/仓位/超时) |
| `trading` | 交易窗口 (时间/间隔/冷却) |
| `feishu` | 飞书通知 (开关/OpenID) |

#### 特性

- **单例模式**: `ConfigManager._instance`
- **默认值合并**: 新字段自动补全，旧值保留
- **原子写入**: 先写 `.tmp` 再 `replace`
- **配置备份**: `config_backups/settings_YYYYMMDD_HHMMSS.json`
- **观察者模式**: 配置变更通知回调

---

### 2.8 `watchdog.py` — 看门狗

**职责**: 自动启动 live_trader.py，崩溃后自动重启

#### 逻辑

```
1. 启动 live_trader.py
2. 捕获所有输出到 logs/trader_YYYYMMDD_HHMMSS.log
3. 进程退出时检查返回码
4. 非零退出 → 等待10秒 → 重启 (最多5次)
5. 正常退出 → 停止
```

---

## 三、策略逻辑详解

### 3.1 双路径突破策略

#### Classic 模式 (默认)

- 检测过去 N 根1分钟K线的最高/最低价
- 价格突破区间时触发信号
- N = `lookback` (默认3)

#### Accelerated 模式

- 检测价格斜率突变
- 响应更敏捷
- N = `lookback_accel` (默认2)

### 3.2 4重过滤器

| 过滤器 | 做多条件 | 做空条件 |
|--------|----------|----------|
| SMA20 | close > SMA20 | close < SMA20 |
| 量能 | volume >= 20日均量 × 0.8 | 同上 |
| 动量 | 阳线 (close >= open) | 阴线 (close <= open) |
| K线实体 | 实体比例 >= 0.03% | 同上 |

### 3.3 衰竭反转策略

检测从日内高低点大幅回撤后的反弹/回调机会:

```
超跌反弹: (session_high - current) / session_high >= 0.2%
          且前一根为阳线且实体 >= 0.1%
          
超涨回调: (current - session_low) / session_low >= 0.2%
          且前一根为阴线且实体 >= 0.1%
```

### 3.4 风控退出条件

| 退出原因 | 触发条件 |
|----------|----------|
| 止损 | 期权亏损 >= 25% |
| 止盈 | 期权盈利 >= 30% |
| 动态止盈 | 盈利 >= 100% 平半仓，峰值回撤 30% 全平 |
| 追踪止损 | 盈利激活后从高点回撤 5% |
| 超时退出 | 持仓超过 5/10/15 根K线 |
| 日熔断 | 日亏损 >= 25% |
| 交易上限 | 日交易 >= max_trades 次 |

---

## 四、数据流与文件交互

### 4.1 数据流向

```
Longbridge API (WebSocket)
    ↓
1分钟K线回调 → _on_candlestick() → FilterEngine.update()
    ↓
信号检测 → _check_breakout() → 4重过滤
    ↓
信号通过 → _execute_trade_inner() → 生成期权合约 → 获取报价
    ↓
Longbridge API (REST) → submit_order() → 下单
    ↓
Tick报价回调 → _on_quote_tick() → 实时PnL计算
    ↓
触发风控 → _close_position() → 平仓
```

### 4.2 共享文件协议

| 文件 | 写入方 | 读取方 | 用途 |
|------|--------|--------|------|
| `state.json` | live_trader.py | dashboard_tk/web | 引擎状态 |
| `position_snapshot.json` | live_trader.py | dashboard_tk/web | 持仓快照 |
| `longbridge_orders.json` | live_trader.py | dashboard_web | 订单对账 |
| `today.csv` | live_trader.py | 外部监控 | 1分钟K线 |
| `settings.json` | settings_gui.py | live_trader.py | 交易参数 |

---

## 五、关键发现与潜在问题

### 5.1 代码重复

- `main_app.py` 和 `live_trader.py` 都包含 `QQQLiveTrader` 类
- `trader_web.py` 又包含独立的 `Engine` 类
- 三个模块的 CONFIG 参数需要同步维护

### 5.2 期权定价降级逻辑

`live_trader.py` 中的 BS 模型估算代码存在变量引用问题:
- `current_stock`, `strike_price`, `sig_dir` 在函数作用域中可能未定义
- 这是一个潜在的 Bug

### 5.3 时间处理

- 使用 `zoneinfo.ZoneInfo("America/New_York")` 自动处理 EDT/EST
- 但 `main_app.py` 中仍使用简化的 `timezone(timedelta(hours=-4))`
- 建议统一使用 `ZoneInfo`

### 5.4 配置热重载

- `_maybe_reload_config()` 基于文件 mtime 检测
- 但 `CONFIG` 是全局 dict，热重载时 `clear()` + `update()` 可能导致并发问题
- 建议在交易引擎主循环中调用，避免竞态条件

### 5.5 防重入锁

- `_trading_lock` 用于防止重复开仓
- 但在 `_execute_trade_inner()` 中使用 try/finally 释放
- 如果 `traceback.print_exc()` 之后没有正确释放锁，可能导致卡死

### 5.6 环境变量路径

- `.env` 文件搜索路径包含硬编码的 `C:\Users\Admin\.hermes\.env`
- 在不同机器上运行时可能找不到密钥

---

## 六、调试与运维指南

### 6.1 常见问题排查

| 问题 | 排查步骤 |
|------|----------|
| API 连接失败 | 检查 `.env` 文件是否存在且包含正确的密钥 |
| 无信号 | 检查过滤器状态 (dashboard 中查看) |
| 下单失败 | 检查 `longbridge_orders.json` 中的错误信息 |
| 持仓不更新 | 检查 `position_snapshot.json` 是否被正确写入 |
| 配置不生效 | 检查 `settings.json` 格式是否正确，查看日志中的热重载消息 |

### 6.2 日志位置

- `logs/trader_YYYYMMDD_HHMMSS.log` — 看门狗捕获的交易日志
- 控制台输出 — 直接查看

### 6.3 启动方式

```bash
# 主入口 (推荐)
python main_app.py

# 仅交易引擎
python live_trader.py

# 看门狗 (自动重启)
python watchdog.py

# 设置界面
python settings_gui.py
```

### 6.4 回测

```bash
python backtest_v6.py
# 需要: data/QQQ_1min_*.csv 文件
# 输出: records.json
```

---

## 七、技术栈总结

| 层级 | 技术 |
|------|------|
| 语言 | Python 3.8+ |
| 交易API | Longbridge OpenAPI (WebSocket + REST) |
| GUI | Tkinter + pystray |
| Web | Flask / http.server |
| 数学 | NumPy, SciPy (BS模型) |
| 配置 | JSON + 自定义 ConfigManager |
| 通知 | 飞书 Webhook |
| 打包 | PyInstaller |
| 依赖 | numpy, longbridge, pystray, Pillow, requests, scipy, tzdata, pyinstaller |

---

## 八、版本演进

| 版本 | 主要变更 |
|------|----------|
| v6.0 | 双向突破策略 + 4重过滤器 |
| v6.1 | ±$2 虚值期权 + BS定价 |
| v6.2 | 双路径突破 (Classic/Accelerated) |
| v6.3 | Tick级实时风控增强 |

---

## 九、后续开发建议

1. **统一交易引擎**: 将 `live_trader.py` 作为唯一引擎，`main_app.py` 和 `trader_web.py` 仅作为前端
2. **修复 BS 模型变量引用**: 确保 `current_stock`, `strike_price`, `sig_dir` 在作用域内
3. **统一时间处理**: 全部使用 `ZoneInfo` 而非简化的 `timedelta`
4. **配置热重载加锁**: 使用 `threading.Lock` 保护 CONFIG 更新
5. **增加模拟交易模式**: 不连接真实 API，用模拟数据测试策略
6. **单元测试**: 为 FilterEngine 和信号检测逻辑编写测试
7. **日志改进**: 使用 Python logging 模块替代 print
8. **参数验证**: 在 GUI 中增加更严格的范围检查
