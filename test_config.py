"""配置管理模块单元测试"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from config_manager import PARAM_TYPES, PARAM_GROUPS, validate_config, DEFAULT_CONFIG

def test_param_types_completeness():
    """验证所有 DEFAULT_CONFIG 中的可调参数都有 PARAM_TYPES 定义"""
    errors = []
    def walk(d, prefix=''):
        for k, v in d.items():
            full = f"{prefix}.{k}" if prefix else k
            if k.startswith('_'):
                continue
            if isinstance(v, dict):
                walk(v, full)
            else:
                if full not in PARAM_TYPES:
                    errors.append(f"缺失定义: {full}")
    walk(DEFAULT_CONFIG)
    if errors:
        print(f"❌ PARAM_TYPES 完整性: {len(errors)} 个缺失")
        for e in errors:
            print(f"   {e}")
    else:
        print("✅ PARAM_TYPES 完整性: 所有参数都有定义")
    return len(errors) == 0

def test_param_types_has_desc():
    """验证所有 PARAM_TYPES 都有 desc 字段"""
    missing = [k for k, v in PARAM_TYPES.items() if not v.get('desc')]
    if missing:
        print(f"⚠️  {len(missing)} 个参数缺少 desc: {', '.join(missing[:5])}...")
    else:
        print("✅ PARAM_TYPES desc: 所有参数都有中文描述")
    return len(missing) == 0

def test_param_groups_coverage():
    """验证 PARAM_GROUPS 覆盖所有 PARAM_TYPES"""
    grouped_keys = set()
    for g in PARAM_GROUPS.values():
        grouped_keys.update(g['keys'])
    ungrouped = set(PARAM_TYPES.keys()) - grouped_keys
    if ungrouped:
        print(f"⚠️  {len(ungrouped)} 个参数未分组: {', '.join(list(ungrouped)[:5])}...")
    else:
        print("✅ PARAM_GROUPS 覆盖: 所有参数都已分组")
    return len(ungrouped) == 0

def test_validate_valid():
    """验证合法参数通过"""
    data = {
        'signal': {'rsi_period': 14, 'rsi_overbought': 75, 'vol_mult': 0.8, 'trend_filter_enabled': True},
        'risk': {'capital': 100000, 'sl': 0.25, 'order_pct': 8},
        'trading': {'start_time': '09:35', 'check_interval': 20},
    }
    errors = validate_config(data)
    assert errors == [], f"合法参数应通过验证，但报错: {errors}"
    print("✅ validate_config: 合法参数通过")

def test_validate_out_of_range():
    """验证超范围参数被拒绝"""
    errors = validate_config({'signal': {'rsi_period': 999}})
    assert len(errors) == 1 and '999' in errors[0], f"应报超范围: {errors}"
    print("✅ validate_config: 超范围参数被拒绝")

def test_validate_wrong_type():
    """验证类型错误被拒绝"""
    errors = validate_config({'signal': {'rsi_period': 'abc'}})
    assert len(errors) == 1 and 'str' in errors[0], f"应报类型错误: {errors}"
    print("✅ validate_config: 类型错误被拒绝")

def test_validate_bool_as_int():
    """验证 bool 不能当 int 用"""
    errors = validate_config({'signal': {'rsi_period': True}})
    assert len(errors) == 1 and 'bool' in errors[0], f"应报bool错误: {errors}"
    print("✅ validate_config: bool不能当int")

def test_validate_int_as_bool():
    """验证 int 不能当 bool 用"""
    errors = validate_config({'signal': {'trend_filter_enabled': 1}})
    assert len(errors) == 1 and ('bool' in errors[0] or '布尔' in errors[0]), f"应报bool错误: {errors}"
    print("✅ validate_config: int不能当bool")

def test_validate_time_format():
    """验证时间格式校验"""
    errors = validate_config({'trading': {'start_time': 'abc'}})
    assert len(errors) == 1 and 'HH:MM' in errors[0], f"应报时间格式错误: {errors}"
    print("✅ validate_config: 时间格式校验通过")

def test_validate_time_valid():
    """验证合法时间通过"""
    errors = validate_config({'trading': {'start_time': '09:35'}})
    assert errors == [], f"合法时间应通过: {errors}"
    print("✅ validate_config: 合法时间通过")

def test_validate_negative_range():
    """验证负数范围"""
    errors = validate_config({'risk': {'hard_stop_pct': -0.25}})
    assert errors == [], f"合法负数应通过: {errors}"
    errors = validate_config({'risk': {'hard_stop_pct': -0.05}})
    assert len(errors) == 1, f"超出负数范围应报错: {errors}"
    print("✅ validate_config: 负数范围校验通过")

def test_validate_nested():
    """验证嵌套参数"""
    errors = validate_config({
        'session_params': {
            'high_session': {'shadow_ratio': 3.0, 'vol_lower_mult': 0.7},
            'mid_session': {'shadow_ratio': 2.0},
        }
    })
    assert errors == [], f"合法嵌套参数应通过: {errors}"
    print("✅ validate_config: 嵌套参数通过")

def test_validate_unknown_keys_pass():
    """验证未知key不报错（向后兼容）"""
    errors = validate_config({'unknown_group': {'unknown_key': 123}})
    assert errors == [], f"未知key应通过: {errors}"
    print("✅ validate_config: 未知key向后兼容")

def test_validate_private_keys_skip():
    """验证 _version 等私有key被跳过"""
    errors = validate_config({'_version': '2.0', '_last_modified': '2026-01-01'})
    assert errors == [], f"私有key应跳过: {errors}"
    print("✅ validate_config: 私有key跳过")

def test_param_types_no_duplicates():
    """验证 PARAM_TYPES 无重复key"""
    keys = list(PARAM_TYPES.keys())
    dupes = [k for k in keys if keys.count(k) > 1]
    dupes = list(set(dupes))
    if dupes:
        print(f"❌ 发现重复key: {dupes}")
    else:
        print("✅ PARAM_TYPES 无重复key")
    return len(dupes) == 0

def test_param_types_ranges():
    """验证 min < max"""
    errors = []
    for key, meta in PARAM_TYPES.items():
        if 'min' in meta and 'max' in meta:
            if meta['min'] > meta['max']:
                errors.append(f"{key}: min({meta['min']}) > max({meta['max']})")
    if errors:
        print(f"❌ 范围错误: {errors}")
    else:
        print("✅ PARAM_TYPES 范围: min < max 全部正确")
    return len(errors) == 0

def test_default_config_in_range():
    """验证 DEFAULT_CONFIG 中的值都在 PARAM_TYPES 定义的范围内"""
    errors = []
    def walk(d, prefix=''):
        for k, v in d.items():
            full = f"{prefix}.{k}" if prefix else k
            if k.startswith('_'):
                continue
            if isinstance(v, dict):
                walk(v, full)
            else:
                meta = PARAM_TYPES.get(full)
                if not meta:
                    continue
                if isinstance(v, bool) and meta.get('type') != 'bool':
                    errors.append(f"{full}: 默认值是bool但类型是{meta['type']}")
                elif meta.get('type') in ('int', 'float') and not isinstance(v, bool):
                    if 'min' in meta and v < meta['min']:
                        errors.append(f"{full}: 默认值{v} < 最小值{meta['min']}")
                    if 'max' in meta and v > meta['max']:
                        errors.append(f"{full}: 默认值{v} > 最大值{meta['max']}")
    walk(DEFAULT_CONFIG)
    if errors:
        print(f"❌ 默认值范围: {len(errors)} 个超范围")
        for e in errors[:5]:
            print(f"   {e}")
    else:
        print("✅ 默认值范围: 全部在PARAM_TYPES范围内")
    return len(errors) == 0

def test_validate_null_rejected():
    """验证 null 值被拒绝"""
    errors = validate_config({'signal': {'rsi_period': None}})
    assert len(errors) == 1 and 'null' in errors[0].lower(), f"应报null错误: {errors}"
    print("OK validate_config: null值被拒绝")

def test_validate_str_type():
    """验证 str 类型校验"""
    errors = validate_config({'feishu': {'open_id': 12345}})
    assert len(errors) == 1 and '字符串' in errors[0], f"应报str类型错误: {errors}"
    errors = validate_config({'feishu': {'open_id': 'ou_abc'}})
    assert errors == [], f"合法str应通过: {errors}"
    print("OK validate_config: str类型校验通过")

if __name__ == '__main__':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    print("=" * 50)
    print("配置管理模块 - 单元测试")
    print("=" * 50)
    results = []
    for name, func in list(globals().items()):
        if name.startswith('test_') and callable(func):
            try:
                r = func()
                results.append((name, r if r is not None else True))
            except Exception as e:
                print(f"❌ {name}: 异常 {e}")
                results.append((name, False))
    print("=" * 50)
    passed = sum(1 for _, r in results if r)
    total = len(results)
    print(f"结果: {passed}/{total} 通过")
    if passed < total:
        print("失败:")
        for name, r in results:
            if not r:
                print(f"  - {name}")
        sys.exit(1)
    else:
        print("🎉 全部通过!")
