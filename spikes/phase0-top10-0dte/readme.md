# Phase 0 Spike — Top10 0DTE 期权链采集限流实测

日期: 2026-08-13 ET | 目录: `spikes/phase0-top10-0dte/`

## Verdict: PARTIAL

**Question:** 生产方案（复用 `LongBridgeDataProvider.get_option_chain()`：现货±50带 + `calc_indexes` 批量 Greeks + 单到期日）采集 Top10 权重股期权链，一轮耗时多少？是否会触发 301607 限流？盘中一天 4 轮是否可行？

## Evidence

### 耗时（正常路径）
- 每只股票约 **1.8~3.1s**（含现货报价 + 到期日列表 + 链信息 + 2~4 批 Greeks）
- Top10 一轮合计 **~21s**，无重试时 4 轮/天约 **1.4 分钟** ✅ 耗时完全不是问题

### 限流（关键发现）
- **301607 = 每分钟期权合约请求总量上限**，实测窗口容量约 **440~520 合约/分钟**
- 每只股票现货±50带 ≈ 28~40 个 strike ≈ **56~80 合约**
- 等待 65s 清空窗口后逐只采集，实测：
  - 第 1~6 只（NVDA/AAPL/MU/MSFT/AMZN/AMD）：Greeks 完整性 **90~100%**
  - 第 7 只（GOOGL）：降至 **75%**
  - 第 8 只起（TSLA/META/GOOG）：**0%** — 全部批次 301607 失败

### 生产 Bug（必须修）
`longbridge_provider._batch_get_greeks()` 内部 catch 301607 后 **静默继续**，方法不抛错、返回空 Greeks。调用方看到"OK"但数据是空的。
→ 现有 QQQ 多因子盘中采集同样走此路径，**QQQ 自身 Greeks 在高负载时段也可能静默丢失**。

### 0DTE 可用性（存疑）
实测所有 10 只 `option_chain_expiry_date_list` 最近到期日均为 **2026-08-07**（非当日），0DTE 路径未验证成功。疑似：模拟/沙箱环境 或 LV1 权限不含当日到期合约。**生产环境需专项确认。**

## What worked
- 采集耗时极低（~2s/只），限流瓶颈不在请求次数而在**每分钟合约总量**
- `get_option_chain` 结构可用，现货±50带返回的 strike 数合理

## What failed / surprised
- 每分钟合约上限远低于预期（~500 合约），10 只全量一轮必然超限
- `_batch_get_greeks` 静默吞异常 → "假 OK" 掩盖数据丢失，这是比限流本身更危险的问题

## Recommendation
1. **必须修复** `_batch_get_greeks`：301607 时 sleep 60s 重试（老系统 `data_fetcher.py` 已有此模式，可复用），失败要冒泡或显式标记
2. **Top10 采集方案二选一**：
   - A. 分组错峰：Top10 分 2 组（5+5），组间间隔 ≥60s，一轮约 90s — 改动最小
   - B. 关键 Strike 精简：每只只拉 ATM±2% + Call/Put Wall + Max Pain + Gamma Flip 附近（10~20 strike），10 只 ≈ 200~400 合约，一分钟内完成 — 更优，符合提案"Level 2"思路
3. **0DTE 需专项确认**：在真实生产环境（非沙箱）验证当日到期合约可取性；若 LongBridge 不含 0DTE 个股链，需回退"最近到期日"或换数据源
4. 现有 4 时段调度（09:30/10:30/12:00/16:05 ET）间隔 ≥1h，窗口天然重置，**无需新增盘中触发点**

## 文件
- `spike_top10_0dte.py` — 首轮实测（耗时/到期日/合约数）
- `spike_verify_data_loss.py` — 补充验证（Greeks 完整性量化）
- `result.json` / `verify_result.json` — 原始数据
