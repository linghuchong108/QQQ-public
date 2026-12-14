# QQQ-Alpha v7.0 实盘优化方案

> 版本: v7.0 | 日期: 2026-08-07 | 作者: QQQ-Alpha (基于 2026-07-07 ~ 2026-08-07 实盘审计)
> 前置: v6.5 系统设计文档 + 113 笔实盘交易统计 + 代码核查

---

## 0. 审计结论回顾

| 指标 | 结果 | 评价 |
|------|------|------|
| 交易数 | 113 笔 | 足够初步判断 |
| 胜率 | 38.9% | 偏低 |
| 盈亏比 | 1.67 | 优秀 |
| 净利润 | +$24,825 | 正 Alpha |
| 期望值 | +0.039 单位风险/笔 | 正期望 |

**系统定性**: 低胜率高赔率系统(趋势跟随/突破类), 不是高胜率均值回归。
**核心矛盾**: 有正 Alpha, 但 Alpha 质量被 ①信号混合 ②方向偏置 ③执行重复 ④统计缺失 掩盖。

---

## 1. 模块降权/冻结建议(基于 113 笔反推)

### 1.1 第一嫌疑: 实时突破 (realtime_breakout)

| 证据 | 数值 |
|------|------|
| 日志信号占比 | 56/96 = 58% |
| 亏损日信号构成 | 7/7、7/8 均仅此信号 |
| 代码特征 | tick 级触发、不等 K 线收盘、0.08% 最小幅度、半仓 |
| 风险 | 震荡日反复触发、追高杀低、0DTE 时间损耗 |

**建议**: 降权或冻结, 优先强化过滤(见 §7 任务清单 T1)。

### 1.2 第二嫌疑: CALL 突破

| 证据 | 数值 |
|------|------|
| CALL 整体胜率 | 33.3% |
| CALL 盈利 | +$6,669 (仅占 27%) |
| PUT 胜率 | 44.1% (+10.8pt) |
| PUT 盈利 | +$18,156 (占 73%) |

**建议**: 引入方向动态偏置(见 §4), CALL 门槛上调。

### 1.3 第三嫌疑: 开盘窗口 (09:30-09:45)

- 09:35 启动, 开盘噪声最大; PA-V1 开盘衰减(pos_mult×0.5)已部分缓解
- 建议: 评估是否推迟至 09:45 或维持衰减

### 1.4 隔夜持仓: 直接禁止

- 5 笔隔夜, 胜率 0%
- 0DTE/1DTE 不适合隔夜风险
- 建议: 15:50 强制清仓 + 仅允许 1DTE 满足严格条件时留仓(见 §7 T2)

---

## 2. Signal Attribution 数据结构(归因持久化)

### 2.1 目标

每笔交易持久化完整归因字段, 使后续可按策略/方向/regime/时段统计 Alpha。

### 2.2 数据结构

```json
{
  "trade_id": "20260807_104230_QQQ260807C715000",
  "timestamp_et": "2026-08-07T10:42:30-04:00",
  "symbol": "QQQ260807C715000.US",
  "direction": "call",
  "signal_type": "realtime_breakout",
  "signal_score": 72,
  "regime": "neutral",
  "micro_regime": "micro_trending",
  "entry_price": 715.12,
  "entry_opt_price": 1.85,
  "contract_delta": 0.52,
  "iv": 0.35,
  "vwap_distance_pct": 0.08,
  "atr_pct": 0.06,
  "exit_reason": "hard_timeout",
  "exit_opt_price": 1.60,
  "pnl_pct": -13.5,
  "pnl_usd": -250.0,
  "source": "internal",
  "strategy_weight": 1.0
}
```

### 2.3 落地位置(代码)

| 位置 | 修改 |
|------|------|
| `_execute_trade_inner` 开仓 | 从 sig 提取 signal_type/score/regime/micro_regime, 写入 position 字典(已存在 signal_type/reason, 补 score/regime) |
| `_save_daily_records` | **已完成(2026-08-07)**: signal_lookup 优先从主策略 trades_today 构建, PA 引擎兜底, broker 对账记录自动补 entry_signal_type + detail(reason/score/regime) |
| 重启后生效 | 当前实例 PID=24420 需重启加载新代码 |

### 2.4 归因统计脚本

新建 `scripts/attribution_report.py`:
- 读 records/*.json → 按 signal_type 分组: 笔数/胜率/PF/PnL/平均盈亏
- 按 direction × signal_type 交叉: 找出赚钱的 20% Alpha
- 按 regime/micro_regime 分组: 找出环境依赖
- 按时段(开盘/黄金/午盘/尾盘)分组

---

## 3. Alpha Ensemble Engine(策略权重动态化)

### 3.1 目标

不再所有信号等权, 而是基于滚动业绩给每个 Alpha 动态权重。

### 3.2 设计

```python
class AlphaEnsembleEngine:
    """基于滚动窗口 Bayesian 业绩给每个信号类型动态权重"""
    def __init__(self, window=100):
        self.window = window          # 滚动窗口
        self.alpha_stats = {}         # signal_type -> {n, wins, pnl, pf}
        self.weights = {}             # signal_type -> weight

    def update(self, trade):          # 每笔成交后更新
        st = trade['signal_type']
        s = self.alpha_stats.setdefault(st, {'n':0,'w':0,'pnl':0.0})
        s['n'] += 1
        s['w'] += 1 if trade['pnl_usd'] > 0 else 0
        s['pnl'] += trade['pnl_usd']

    def compute_weights(self):
        # Bayesian 收缩: 样本少时向 1.0 收缩, 样本足时信任实盘
        for st, s in self.alpha_stats.items():
            n = s['n']
            wr = s['w'] / n if n else 0
            pf = (s['pnl'] / (abs(min(0, s['pnl'])) + 1e-9)) if s['pnl'] < 0 else 2.0
            # 权重 = 胜率偏离 × 样本置信度
            shrink = n / (n + 20)     # 样本不足时收缩
            self.weights[st] = 1.0 + (wr - 0.40) * 2.0 * shrink

    def get_weight(self, signal_type):
        return self.weights.get(signal_type, 1.0)   # 未知信号默认 1.0
```

### 3.3 权重应用

- 仓位 = base × pos_mult × alpha_weight
- 权重 < 0.7 → 降仓 30%; 权重 > 1.3 → 加仓
- 权重 < 0.3 且样本 ≥ 30 → 冻结该信号类型(需人工解冻)

---

## 4. CALL/PUT 动态偏置模型

### 4.1 现状

- CALL 门槛 70 / PUT 门槛 50(固定)
- 实盘显示 PUT 显著优于 CALL

### 4.2 设计: Market Bias 动态阈值

```python
def get_dynamic_thresholds(self):
    """基于市场环境动态调整 CALL/PUT 信号门槛"""
    bias = self._compute_market_bias()   # -1(空) ~ +1(多)

    # 基础阈值
    base_call = 70
    base_put = 50

    # 牛市偏置: 降低 CALL 门槛、提高 PUT 门槛
    # 熊市偏置: 提高 CALL 门槛、降低 PUT 门槛
    if bias > 0.3:      # Bull
        call_th = base_call - 5    # 65
        put_th  = base_put + 10    # 60
    elif bias < -0.3:   # Bear
        call_th = base_call + 5    # 75
        put_th  = base_put - 0     # 50
    else:               # Neutral
        call_th = base_call
        put_th  = base_put
    return {'call': call_th, 'put': put_th}
```

### 4.3 Market Bias 输入(多因子)

| 因子 | 权重 | 数据源 |
|------|------|--------|
| QQQ 趋势 (SMA20/50 排列) | 0.3 | 现有 FilterEngine |
| SPY 相对强弱 | 0.15 | 新增: 订阅 SPY K线 |
| VIX 水平/斜率 | 0.2 | 新增: VIX 数据源 |
| Dealer Gamma 信号 | 0.2 | Gamma Regime(见 §5) |
| 市场宽度 (Breadth) | 0.15 | 新增: 权重股涨跌比 |

---

## 5. Gamma Regime 接入方案

### 5.1 目标

识别 Dealer 对冲行为驱动的市场状态(Gamma 压制/放大), 用于:
- 过滤逆 Gamma 方向信号
- 动态调整止盈止损
- 输入 Market Bias

### 5.2 数据源(现有基础)

- `data/analysis_results/*_open.json` 已有 gamma_exposure 计算(total_gex / gex_profile / flip_price)
- 已有因子: max_pain, dealer_delta(净空头 → 看涨对冲压力), gamma_squeeze_risk

### 5.3 落地

```python
def _compute_gamma_regime(self):
    """从期权链数据计算 Gamma Regime"""
    # 1. 拉取当前期权链 (已有 option_chain_analytics 模块)
    # 2. 计算 GEX per strike (已有逻辑, 复用在 analysis_results)
    # 3. Regime 分类:
    #    - gamma_positive (dealer 买低卖高 → 压制波动)
    #    - gamma_negative (dealer 追涨杀跌 → 放大波动)
    # 4. 输出: regime + flip_price + gex_strength
    # 5. 应用:
    #    - gamma_negative 且 QQQ 接近 flip → 禁止追高/追低(过滤突破信号)
    #    - gamma_positive → 放宽反转信号
    pass
```

### 5.4 实施步骤

1. 复用 `option_chain_analytics/` 模块拉取链数据
2. 将 gamma_exposure 计算接入实时(每 5 分钟刷新)
3. 接入 Market Bias(权重 0.2)与信号过滤链

---

## 6. 交易频率控制(Daily Alpha Budget)

### 6.1 现状

- 113 笔/20 交易日 = 5.6 笔/天
- 盈利日: 7/17 13笔 +$20,615, 7/20 14笔 +$9,870
- 亏损日: 7/09 12笔 -$7,156 → Overtrading

### 6.2 设计

| Regime | 日预算 |
|--------|--------|
| 强趋势 | 8 笔 |
| 正常 | 5 笔 |
| 震荡 | 3 笔 |

- 预算消耗完后当日停止开新仓(保留持仓管理)
- 每笔消耗预算 = 1 × alpha_weight(权重高的策略占更多预算, 倒逼质量)

---

## 7. OpenClaw 改造任务清单

| ID | 优先级 | 任务 | 文件 | 工作量 |
|----|--------|------|------|--------|
| **T0** | P0 | 信号归因持久化: signal_lookup 优先主策略 trades_today | `live_trader.py` `_save_daily_records` | ✅ **已完成 2026-08-07**(待重启生效) |
| **T1** | P0 | 实时突破过滤强化: 增加 VWAP 偏离度 + PA-V1 位置百分位 + 成交量确认 | `live_trader.py` `_detect_realtime_breakout_inner` | 2h |
| **T2** | P0 | 隔夜持仓禁令: 15:50 强清 + 1DTE 留仓需 (gamma_neutral + VIX 稳 + QQQ>VWAP + profit>20%) | `live_trader.py` 平仓逻辑 | 1.5h |
| **T3** | P1 | 归因统计脚本: `scripts/attribution_report.py` (按策略/方向/regime/时段统计 Alpha) | 新建 | 2h |
| **T4** | P1 | Daily Alpha Budget: 按 regime 限日开仓数 | `live_trader.py` 开仓入口 | 1h |
| **T5** | P1 | Alpha Ensemble Engine: 滚动 100 笔 Bayesian 权重 | 新建 `src/alpha/ensemble_engine.py` | 3h |
| **T6** | P1 | CALL/PUT 动态偏置: Market Bias 多因子阈值 | `live_trader.py` 评分门槛 | 2h |
| **T7** | P2 | Gamma Regime: 期权链 GEX 实时计算 + 过滤接入 | 复用 `option_chain_analytics` | 4h |
| **T8** | P2 | SPY/VIX/Breadth 数据源接入 | `src/data/` | 3h |
| **T9** | P2 | 历史数据回溯补全: 30 天 trader 日志 → 归因(仅 3 日可还原, 覆盖率有限) | 脚本(已试跑) | 2h |

### 执行顺序建议

```
Phase 1 (本周): T0(重启生效) → T1 → T2 → T3
  → 目标: 止血 + 归因可见
Phase 2 (下周): T4 → T5 → T6
  → 目标: 权重动态化 + 频率控制
Phase 3 (后续): T7 → T8 → T9
  → 目标: 环境感知
```

---

## 8. 验收标准

| 阶段 | 指标 | 目标 |
|------|------|------|
| Phase 1 后 | 实时突破信号占比 | < 40% |
| Phase 1 后 | 归因可统计率 | > 90%(entry_signal_type 非空) |
| Phase 2 后 | 胜率 | > 42% |
| Phase 2 后 | 盈亏比 | ≥ 1.7 |
| Phase 2 后 | 日均交易 | 3-5 笔 |
| Phase 3 后 | CALL/PUT 盈利占比 | 接近均衡或按偏置 |

---

## 9. 一句话总结

当前系统已证明有正 Alpha, 问题不是"没有 Alpha", 而是 **Alpha 被混合、偏置、重复和不可见**。
v7.0 的核心不是继续加信号, 而是: **归因(看见) → 加权(聚焦) → 偏置(顺应市场) → 频率控制(去噪)**, 找出赚钱的 20% Alpha, 关闭亏钱的 80% 噪声。
