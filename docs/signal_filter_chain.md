# 信号过滤器链路文档

> 本文档描述了 `live_trader.py` 中所有信号过滤器及其执行顺序。
> 每次新增/修改过滤器后需更新此文档。

---

## 信号路径总览

当前有 **3条** 信号生成路径，各自有独立的过滤器链：

```
Tick回调
  │
  ├─ 路径A: _detect_pre_breakout_inner (前置信号)
  │    每50ms tick检查 → 前置突破检测 → 过滤器链A → 执行
  │
  ├─ 路径B: _detect_realtime_breakout_inner (实时触发)
  │    每50ms tick检查 → 实时突破检测 → 过滤器链B → 执行
  │
K线完成回调
  │
  └─ 路径C: _check_breakout → _check_reversal_enhanced → _check_exhaustion
        每根1min K线完成 → 常规突破检测 → 过滤器链C → 执行
```

---

## 路径A：预突破信号过滤器链 (`_detect_pre_breakout_inner`)

```
触发条件：tick价格突破已完成K线形成的区间 [lower, upper]

序号 过滤器              位置(L#)  逻辑                          return条件
──── ────────────────── ──────── ──────────────────────────── ───────────
 1  冷却检查            ~L5485    cooldown_remaining > 0      同方向冷却
 2  区间突破判定        ~L5491    price > upper (call)        未突破
                                  price < lower (put)
 3  VWAP偏离度 [V10.4]  ~L5517    abs(price-VWAP)/VWAP > 0.5% 偏离过大
 4  VWAP方向 [V10.4]    ~L5527    call时price<VWAP (逆势)     逆势
                                  put时price>VWAP (逆势)
 5  结构破坏熔断 [V10.5] ~L5542   HL+站VWAP+震荡上行           是PUT→冻结
                                                                是CALL→强制半仓
 6  WSS分歧减仓 [V10.4]  ~L5556   WSS<-0.3检测PA Override      →仓位系数0.5/0.3
                                  WSS<-0.5无覆盖                →仓位系数0.3
 7  动量方向            ~L5606    最近3tick vs 前3tick中值     逆向动量
 8  RSI极值             ~L5616    RSI > 80 (call)             超买/超卖
                                  RSI < 20 (put)
 9  成交量爆发          ~L5625    cur_vol < avg_vol × 0.8     缩量
 ── 构建信号 → 执行     ~L5638    pos_mult含WSS/结构覆盖系数
```

---

## 路径B：实时触发过滤器链 (`_detect_realtime_breakout_inner`)

```
序号 过滤器              位置(L#)  逻辑                          return条件
──── ────────────────── ──────── ──────────────────────────── ───────────
 1   window检查         ~L5714    _in_0dte_window()            不在交易窗口
 2   区间突破判定        ~L5730    price突破最近N根K线区间       未突破
 3   最小触发幅度        ~L5741    actual_gap < 0.08%           波动噪声
 4   结构破坏熔断 [V10.5] ~L5748   HL+站VWAP+震荡上行           是PUT→冻结
                                                                 是CALL→强制半仓
 5   WSS分歧减仓 [V10.4] ~L5766   WSS<-0.3检测PA Override      →仓位系数0.5/0.3
                                   WSS<-0.5无覆盖               →仓位系数0.3
 6   冷却检查            ~L5812    同方向30秒冷却               冷却中
 7   RSI极值             ~L5818    RSI > 80 or RSI < 20        极端RSI
 8   动量方向            ~L5823    当前bar close vs open       逆向
 ── 构建信号 → 执行     ~L5830
```

---

## 路径C：K线完成信号链

### C1: `_check_breakout` (常规突破)

通过 `FilterEngine.check_preloaded_filters()` 检查多层滤镜：

```
FilterEngine.check_preloaded_filters(dir)  → 6选4通过制

 滤镜                 逻辑
───── ─────────────────────────────────────────────
 SMA20   call需 price > sma20 && sma20上升
         put需  price < sma20 && sma20下降
 SMA50   call需 price > sma50
         put需  price < sma50
 价格位置  (regime自适应, V10.4后trending=1.0/1.0完全放行)
 趋势     最近5根中≥3根同向
 VWAP    call需 price > VWAP
         put需  price < VWAP
 MACD    call需 hist > 0
         put需  hist < 0
         (trending regime下MACD降级为不计分)

trending regime: 6取5 → 至少过4
其他regime: 6取6 → 至少过4
```

### C2: `_check_reversal_enhanced` (增强衰竭反转)

检测条件：
- 当前bar上影线/下影线极长（shadow/body > 阈值）
- 成交量放大（>均量的1.5倍）
- MACD动能背离

### C3: `_check_exhaustion` (动能衰竭)

检测条件：
- 连续同向K线后出现反方向实体
- 缩量（<均量的0.7倍）
- RSI进入极端区域

---

## 全局过滤器（独立于信号路径）

```
过滤器                位置        影响范围
───────              ────────   ─────────────────
WSS宏观情绪          全局变量    所有信号路径的WSS分歧减仓
信号评分系统          L~670      signal_score < min_signal_score时拒绝
市场状态自适应        L~1273     MicroRegimeDetector调整lookback等参数
冷却/锁              信号锁      _signal_lock避免并发检测
日亏损熔断            L~1300     日亏损>20%熔断
方向亏损计数          L~1340     单方向>3次连亏暂停
```

---

## 版本与过滤器对照表

| 版本 | 新增过滤器 | 废弃/修改 |
|------|-----------|----------|
| v6.2 | FilterEngine, 价格位置, SMA20/50, VWAP, MACD | — |
| v6.4 | MicroRegimeDetector, 预突破信号 | — |
| V10.1 | 价区过滤, 张数上限, 动能衰竭 | — |
| V10.4 | **VWAP偏离度** (替代价格百分位), **WSS分歧减仓** (替代硬封锁), 预热模式, 早盘价区放宽 | 价格百分位(弃用), WSS硬封锁(弃用) |
| V10.5 | **结构破坏熔断** (含HigherLow+VWAP+Grind检测) | — |

---

## 维护原则

1. **优先级排序**：新过滤器的插入位置决定其优先级。越早检查=优先级越高。
2. **每条路径独立更新**：在路径A/B中插入新过滤器时，务必同时在路径C检查是否需要。
3. **配置项单调性**：新阈值参数需要在三个地方同时添加：
   - `live_trader.py` 的 `_DEFAULT_CONFIG`
   - `settings.json`
   - `config_manager.py` 的 `PARAM_TYPES`（如果需要GUI可调）
4. **弃用标记**：废弃的过滤器保留注释但不再执行，标记为 `(弃用)`，便于6个月后清理。
