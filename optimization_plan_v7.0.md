# Alpha 结构审计 v7.0 — 优化执行蓝图

> 审计日期：2026-07-05
> 状态：执行中
> 目标：从"后视镜驾驶"升级为"蓄力-爆发"双引擎架构

---

## 第一部分：核心病理诊断

### 1. Signal Score 结构性过拟合
`calculate_signal_score()` 6大因子（量能/动量/VWAP/MACD/趋势/SMA）在趋势行情中100%共线性。
高分即共识，共识即尾部风险。

### 2. 前置突破有名无实
`detect_pre_breakout` / `_detect_realtime_breakout` 仍检测"已完成K线高低点突破"，
用Tick数据执行Lagging Logic。

### 3. 缺失"蓄力-爆发"物理模型
`MicroRegimeDetector` 仅 Trend/Choppy，无 Compression 量化。

---

## 第二部分：外科手术式执行清单

### 阶段一：新建核心Alpha模块
- [x] `src/alpha/__init__.py`
- [ ] `src/alpha/compression_engine.py` — 压缩引擎
- [ ] `src/alpha/trigger_detector.py` — 微观触发器

### 阶段二：重构信号评分体系
- [ ] 新增 `Lead_Score`（领先评分）— 独立于 Confirm_Score
- [ ] `_evaluate_setup()` — 每分钟计算 Compression + VWAP + Acceleration + Liquidity
- [ ] `_check_trigger()` — 每Tick/5s调用，结合Lead_Score决定执行

### 阶段三：重写Pullback分类
- [ ] Type A: 健康回踩（缩量回踩VWAP/50%分位）
- [ ] Type B: 猎杀止损（流动性猎杀后收回）
- [ ] Type C: 衰竭回踩（放量长下影→拒绝入场）
- [ ] `_classify_pullback()` 函数

### 阶段四：复盘系统增强
- [ ] Entry Percentile（入场百分位）
- [ ] Missed Opportunity（错失机会统计）
- [ ] MFE/MAE 捕获率

### 阶段五：参数配置
- [ ] `alpha_v2` 配置块写入 config_manager.py
- [ ] `fallback_mode: "legacy"` 一键回滚

---

## 第三部分：风险隔离策略

1. 新逻辑仓位 = 原逻辑 × 50%（强制半仓）
2. 保留 Legacy 对照组（`_check_breakout` 不变）
3. `fallback_mode` 支持一键回滚
4. 运行2周后对比 Entry Percentile 指标：

| 指标 | Legacy | Alpha v2 | 判定 |
|------|--------|----------|------|
| Entry Percentile | 75%+ | <55% | ✅ 成功 |
| Win Rate | 基准 | ≥基准-5% | ✅ 可接受 |

---

## 最后判断
不引入任何ML模型，仅使用**价格结构（Compression）+ 微观动力学（Acceleration）**。
执行后系统将不再等待"趋势走出来"，而是捕捉"力量蓄满即将爆发"的那1秒钟。
