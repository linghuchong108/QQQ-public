---
name: patch-deployer
description: >
  量化交易系统补丁部署流程。将用户提供的伪代码规格转化为精确的代码修改，
  在多处散点执行编辑，语法验证，git提交与推送。
capabilities:
  - 规格解析：将用户伪代码映射到实际代码的精确锚点
  - 多点编辑：在单个10K+行文件的多处位置执行非重叠编辑
  - 变量作用域追踪：确保新代码中的局部变量不与现有变量冲突
  - 配置联动：同步修改 settings.json（如有新参数）
  - 语法验证：使用 py_compile 验证修改后的语法
  - Git管理：自动生成结构化commit message，提交并推送
  - 回滚准备：推送前确认提交hash，便于回滚
tools:
  - read: 读取 live_trader.py, settings.json, config_manager.py 获取当前逻辑
  - edit: 在精确锚点执行替换/插入
  - exec: 运行语法检查、git命令
---

# 补丁部署技能指南

## 触发时机

当用户以结构化规格（伪代码、diff、完整函数）要求修改系统逻辑时激活。

## 部署流程

### Phase 0：规格解析

用户提供的规格通常包含：

1. **逻辑描述**："当X发生时，做Y"
2. **伪代码**：完整的Python函数或代码块
3. **位置指引**："在 _apply_trend_bias_filter 中插入"
4. **参数说明**："添加 foo_bar 配置项，默认0.5"

你的任务：**将用户的"逻辑位置"映射到代码的实际位置**。

常见映射：

| 用户说的 | 实际代码位置 |
|---------|------------|
| `_apply_trend_bias_filter` | 这个函数不存在。实际WSS逻辑内联在 `_detect_pre_breakout_inner` 和 `_detect_realtime_breakout_inner` |
| "信号检测逻辑" | 可能是 `_check_breakout`, `_detect_pre_breakout_inner`, `_detect_realtime_breakout_inner` 之一 |
| "风控检查" | `_check_position`, `_realtime_pnl_monitor` |
| "配置项" | `settings.json` + `live_trader.py` 的 `_DEFAULT_CONFIG` + 可能 `config_manager.py` 的 `PARAM_TYPES` |

⚠️ **关键规则**：**永远不要假设用户说的函数名就是实际存在的函数名**。必须先用 grep 确认。

### Phase 1：定位锚点

```powershell
# 1. 确认函数/逻辑位置
Select-String "live_trader.py" -Pattern "函数名|关键变量" | Select-Object LineNumber, Line

# 2. 读取上下文（前后至少30行）
$line = <目标行号>
$content = Get-Content "live_trader.py"
$content[($line-30)..($line+30)]
```

### Phase 2：编辑策略决策

根据修改类型选择策略：

| 修改类型 | 策略 | 风险 |
|---------|------|------|
| 新逻辑插入（追加） | 找现有代码块结尾，插入新块 | 🟢 低 |
| 逻辑替换（覆盖） | `edit` 工具精确替换 oldText | 🟡 中 |
| 参数/阈值修改 | 直接改 settings.json（无需改代码） | 🟢 低 |
| 多位置重复逻辑 | 创建共享方法 + 两处调用 | 🔴 高（别漏一处） |

**高风险模式——需要特别注意：**

1. **平行路径补丁**：预突破和实时触发两条路径往往需要相同的补丁。每次都必须检查：
   - `_detect_pre_breakout_inner` 改了没有？
   - `_detect_realtime_breakout_inner` 改了没有？
   - 如果涉及1DTE，`_check_1dte_signal` 改了没有？

2. **变量作用域**：Python内部函数可以访问外部变量。插入新代码时：
   - 检查是否有同名变量已存在
   - 避免覆盖外部循环的变量（如 `cs`, `bar`, `price`）
   - 使用 `_pos_mult_override`, `_skip_wss` 等带下划线的临时变量名

3. **插入顺序**：多个过滤器按优先级排列。新过滤器的插入位置决定了它的优先级：
   - 越早插入 = 优先级越高（先检查）
   - `return` 时机：前面的过滤器可以直接 return，后面的则滚不到

### Phase 3：执行编辑

使用 `edit` 工具的精确替换：

```python
edit(path="live_trader.py", edits=[
    {
        "oldText": "...现有代码块...",
        "newText": "...新代码块..."
    }
])
```

**编辑规则：**
- `oldText` 必须唯一匹配（多匹配会失败）
- 相邻修改合并为一次 `edit` 调用
- 每次 `edit` 后立即语法检查，不要堆积

### Phase 4：语法验证

```powershell
python -c "import py_compile; py_compile.compile('live_trader.py', doraise=True); print('OK')"
```

注意：Python的 `py_compile` 在 GBK 编码终端下可能因 Unicode 字符报错。这是显示问题，真正的语法错误会有 `SyntaxError` 或 `IndentationError`。

常见语法错误：
- `IndentationError: unexpected indent` → 缩进层级不对
- `SyntaxError: invalid syntax` → 通常是缺括号或引号
- `NameError` → 引用了未定义的变量（py_compile不会捕获，只能在运行时报错）

### Phase 5：settings.json 联动

检查补丁是否引入了新配置项：

1. 如果有 `self.cfg.get('new_param', default)` → 需要在 settings.json 中添加
2. 如果修改了阈值（如 `max_vwap_deviation`）→ 检查 settings.json 中已有此值
3. 如果用户要求 GUI 可调 → 还需修改 `config_manager.py` 的 `PARAM_TYPES`

### Phase 6：Git 提交与推送

```powershell
cd "D:\qqq-trading-system-main"

# 查看修改
git diff --stat

# 只暂存相关文件（注意排除 __pycache__、data/、*.log）
git add live_trader.py settings.json

# commit message 格式
git commit -m "vX.Y: 简短的补丁标题

详细说明（可选）：
- 修改1：原因
- 修改2：原因
"

# 推送（首次需设 upstream）
git push --set-upstream origin <branch>
# 后续
git push
```

**commit message 规范：**
- 第一行：版本号 + 一句话标题
- 空一行
- 条列出每个非平凡修改
- 注明影响范围（哪个文件、哪个函数）

### Phase 7（可选）：回滚准备

推送成功后，记录：
```powershell
git log --oneline -3
```
以便用户需要回滚时提供hash。

## 特殊场景处理

### 场景A：用户提供的是"脑补"函数名

当用户说 "在 `_apply_trend_bias_filter` 中插入" 但该函数不存在时：
1. 不要直接按字面创建该函数（除非用户明确要求新建）
2. 找到实际承载该逻辑的代码位置
3. 在回复中说明："你在补丁中提到的 X 函数在实际代码中是内联在 Y 和 Z 两个位置的，已在两处都做了修改"

### 场景B：补丁影响多个平行路径

创建一个共享辅助方法，然后在各路径中调用：
```python
def _check_something(self, ...):
    """共享方法，在预突破和实时触发中调用"""
    ...

# 路径1
if self._check_something(...):
    return

# 路径2  
if self._check_something(...):
    return
```

### 场景C：补丁与现有逻辑冲突

如果新补丁与某个已有过滤器的逻辑矛盾：
1. 明确标注优先级（如 V10.5 PATCH 置于 V10.4 之前）
2. 使用 `_skip_wss` 标记跳过旧逻辑
3. 在代码中保留注释说明优先级规则
