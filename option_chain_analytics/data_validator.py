#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据可靠性交叉验证模块
检查分析结果中的逻辑矛盾，防止因数据质量或计算偏差导致的错误结论
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional
from individual_analyzer import StockAnalysis


@dataclass
class ValidationCheck:
    """单项检查结果"""
    check_type: str = ""        # "价位逻辑" / "Skew-PCR一致性" / "IV异常" / "合约完整性" / "Greeks一致性"
    symbol: str = ""
    status: str = ""            # "PASS" / "WARN" / "FAIL"
    detail: str = ""
    severity: str = "低"        # "高" / "中" / "低"
    action: str = ""            # "跳过分析" / "添加警告" / "无"


@dataclass
class DataValidationResult:
    """数据验证完整结果"""
    date: str = ""
    checks: List[ValidationCheck] = field(default_factory=list)
    # 统计
    pass_count: int = 0
    warn_count: int = 0
    fail_count: int = 0
    # 需要跳过的股票
    skipped_stocks: List[str] = field(default_factory=list)
    # 需要添加警告的股票
    warned_stocks: List[str] = field(default_factory=list)
    # 验证摘要
    validation_summary: str = ""


def check_price_logic(analysis: StockAnalysis) -> List[ValidationCheck]:
    """检查价位逻辑"""
    checks = []
    spot = analysis.spot_price
    sym = analysis.symbol

    if spot <= 0:
        checks.append(ValidationCheck(
            check_type="价位逻辑",
            symbol=sym,
            status="FAIL",
            detail=f"{sym} 现价异常: ${spot}",
            severity="高",
            action="跳过分析",
        ))
        return checks

    kl = analysis.key_levels

    # Call墙应该高于现价（阻力）- 降级为WARN而非FAIL
    if kl.call_wall > 0 and kl.call_wall <= spot:
        checks.append(ValidationCheck(
            check_type="价位逻辑",
            symbol=sym,
            status="WARN",
            detail=f"Call墙${kl.call_wall:.0f}低于现价${spot:.0f}，可能是ITM Call被误判为阻力",
            severity="中",
            action="添加警告",
        ))

    # Put墙应该低于现价（支撑）- 降级为WARN而非FAIL
    if kl.put_wall > 0 and kl.put_wall >= spot:
        checks.append(ValidationCheck(
            check_type="价位逻辑",
            symbol=sym,
            status="WARN",
            detail=f"Put墙${kl.put_wall:.0f}高于现价${spot:.0f}，可能是ITM Put被误判为支撑",
            severity="中",
            action="添加警告",
        ))

    # 成交量加权阻力应该高于现价
    if kl.vol_weighted_resistance > 0 and kl.vol_weighted_resistance <= spot:
        checks.append(ValidationCheck(
            check_type="价位逻辑",
            symbol=sym,
            status="WARN",
            detail=f"成交量加权阻力${kl.vol_weighted_resistance:.0f}低于现价${spot:.0f}",
            severity="中",
            action="添加警告",
        ))

    # 成交量加权支撑应该低于现价
    if kl.vol_weighted_support > 0 and kl.vol_weighted_support >= spot:
        checks.append(ValidationCheck(
            check_type="价位逻辑",
            symbol=sym,
            status="WARN",
            detail=f"成交量加权支撑${kl.vol_weighted_support:.0f}高于现价${spot:.0f}",
            severity="中",
            action="添加警告",
        ))

    # 如果没有发现问题，添加PASS
    if not checks:
        checks.append(ValidationCheck(
            check_type="价位逻辑",
            symbol=sym,
            status="PASS",
            detail=f"{sym} 价位逻辑正常",
            severity="低",
            action="无",
        ))

    return checks


def check_skew_pcr_consistency(analysis: StockAnalysis) -> ValidationCheck:
    """检查Skew与PCR一致性"""
    sym = analysis.symbol
    skew = analysis.skew.put_skew
    pcr = analysis.volume_profile.volume_pcr

    # Skew极度追涨但PCR偏防御 → 矛盾
    if skew < -3 and pcr > 1.0:
        return ValidationCheck(
            check_type="Skew-PCR一致性",
            symbol=sym,
            status="WARN",
            detail=f"Skew={skew:+.1f}%显示追涨，但PCR={pcr:.2f}显示防御，指标矛盾。优先相信PCR。",
            severity="中",
            action="添加警告",
        )

    # Skew极度防御但PCR偏进攻 → 矛盾
    if skew > 3 and pcr < 0.8:
        return ValidationCheck(
            check_type="Skew-PCR一致性",
            symbol=sym,
            status="WARN",
            detail=f"Skew={skew:+.1f}%显示防御，但PCR={pcr:.2f}显示进攻，指标矛盾。",
            severity="中",
            action="添加警告",
        )

    return ValidationCheck(
        check_type="Skew-PCR一致性",
        symbol=sym,
        status="PASS",
        detail=f"{sym} Skew={skew:+.1f}%, PCR={pcr:.2f}，方向一致",
        severity="低",
        action="无",
    )


def check_iv_anomaly(analysis: StockAnalysis) -> List[ValidationCheck]:
    """检查IV异常"""
    checks = []
    sym = analysis.symbol
    iv = analysis.atm_iv

    if iv <= 0:
        return checks

    # IV极高
    if iv > 1.5:
        checks.append(ValidationCheck(
            check_type="IV异常",
            symbol=sym,
            status="FAIL",
            detail=f"IV={iv:.0%}异常高（>150%），可能是数据源错误",
            severity="高",
            action="跳过分析",
        ))

    # IV极低
    if iv < 0.10:
        checks.append(ValidationCheck(
            check_type="IV异常",
            symbol=sym,
            status="WARN",
            detail=f"IV={iv:.0%}异常低（<10%），可能是数据源错误",
            severity="中",
            action="添加警告",
        ))

    # IV偏高（事件风险）
    if iv > 0.60:
        checks.append(ValidationCheck(
            check_type="IV异常",
            symbol=sym,
            status="WARN",
            detail=f"IV={iv:.0%}偏高，可能存在重大事件风险",
            severity="中",
            action="添加警告",
        ))

    if not checks:
        checks.append(ValidationCheck(
            check_type="IV异常",
            symbol=sym,
            status="PASS",
            detail=f"{sym} IV={iv:.0%}正常",
            severity="低",
            action="无",
        ))

    return checks


def check_contract_completeness(analysis: StockAnalysis) -> List[ValidationCheck]:
    """检查合约数据完整性"""
    checks = []
    sym = analysis.symbol

    # 从volume_profile获取数据
    total_call_vol = analysis.volume_profile.total_call_volume
    total_put_vol = analysis.volume_profile.total_put_volume

    # 成交量检查
    if total_call_vol == 0 and total_put_vol == 0:
        checks.append(ValidationCheck(
            check_type="合约完整性",
            symbol=sym,
            status="WARN",
            detail=f"{sym} 所有合约成交量为0，流动性极差或数据异常",
            severity="中",
            action="添加警告",
        ))

    if not checks:
        checks.append(ValidationCheck(
            check_type="合约完整性",
            symbol=sym,
            status="PASS",
            detail=f"{sym} 合约数据完整",
            severity="低",
            action="无",
        ))

    return checks


def check_greeks_consistency(analysis: StockAnalysis) -> ValidationCheck:
    """检查Greeks一致性"""
    sym = analysis.symbol

    # 检查Delta范围
    de = analysis.delta_exposure
    if de.call_delta_sum < 0:
        return ValidationCheck(
            check_type="Greeks一致性",
            symbol=sym,
            status="FAIL",
            detail=f"Call Delta总和为负（{de.call_delta_sum:.2f}），计算错误",
            severity="高",
            action="跳过分析",
        )

    if de.put_delta_sum > 0:
        return ValidationCheck(
            check_type="Greeks一致性",
            symbol=sym,
            status="FAIL",
            detail=f"Put Delta总和为正（{de.put_delta_sum:.2f}），计算错误",
            severity="高",
            action="跳过分析",
        )

    return ValidationCheck(
        check_type="Greeks一致性",
        symbol=sym,
        status="PASS",
        detail=f"{sym} Greeks一致性正常",
        severity="低",
        action="无",
    )


def validate_stock(analysis: StockAnalysis) -> List[ValidationCheck]:
    """对单只股票执行所有检查"""
    checks = []

    # 1. 价位逻辑检查
    checks.extend(check_price_logic(analysis))

    # 2. Skew-PCR一致性检查
    checks.append(check_skew_pcr_consistency(analysis))

    # 3. IV异常检查
    checks.extend(check_iv_anomaly(analysis))

    # 4. 合约完整性检查
    checks.extend(check_contract_completeness(analysis))

    # 5. Greeks一致性检查
    checks.append(check_greeks_consistency(analysis))

    return checks


def validate_all(analyses: Dict[str, StockAnalysis], date_str: str) -> DataValidationResult:
    """对所有股票执行数据验证"""
    result = DataValidationResult(date=date_str)

    for sym, analysis in analyses.items():
        checks = validate_stock(analysis)
        result.checks.extend(checks)

    # 统计
    result.pass_count = sum(1 for c in result.checks if c.status == "PASS")
    result.warn_count = sum(1 for c in result.checks if c.status == "WARN")
    result.fail_count = sum(1 for c in result.checks if c.status == "FAIL")

    # 确定需要跳过的股票（任何FAIL都跳过）
    for c in result.checks:
        if c.status == "FAIL" and c.action == "跳过分析":
            if c.symbol not in result.skipped_stocks:
                result.skipped_stocks.append(c.symbol)

    # 确定需要添加警告的股票
    for c in result.checks:
        if c.status == "WARN" and c.action == "添加警告":
            if c.symbol not in result.warned_stocks:
                result.warned_stocks.append(c.symbol)

    # 生成摘要
    result.validation_summary = _build_summary(result)

    return result


def _build_summary(result: DataValidationResult) -> str:
    """构建验证摘要"""
    total_checks = len(result.checks)
    lines = [
        f"【数据质量检查 | {result.date}】",
        f"• 检查项：{total_checks}个",
        f"• 通过：{result.pass_count}",
        f"• 警告：{result.warn_count}",
        f"• 失败：{result.fail_count}",
    ]

    if result.skipped_stocks:
        lines.append(f"• 跳过分析：{', '.join(result.skipped_stocks)}")

    if result.warned_stocks:
        lines.append(f"• 已标记警告：{', '.join(result.warned_stocks)}")

    # 异常详情
    fail_checks = [c for c in result.checks if c.status == "FAIL"]
    warn_checks = [c for c in result.checks if c.status == "WARN"]

    if fail_checks or warn_checks:
        lines.append("")
        lines.append("异常详情：")
        for c in fail_checks:
            lines.append(f"  ❌ [{c.symbol}] {c.detail}")
        for c in warn_checks:
            lines.append(f"  ⚠️ [{c.symbol}] {c.detail}")

    return "\n".join(lines)


def get_valid_analyses(
    all_analyses: Dict[str, StockAnalysis],
    validation: DataValidationResult
) -> Dict[str, StockAnalysis]:
    """过滤掉需要跳过的股票，返回有效分析"""
    valid = {}
    for sym, analysis in all_analyses.items():
        if sym not in validation.skipped_stocks:
            valid[sym] = analysis
    return valid
