#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
动态交易计划生成器 v2.0

根据综合评分 + 各因子信息，生成：
- 关键价位（支撑/阻力/Gamma Flip/Max Pain）
- 破位规则（做多触发/做空触发/止损位/目标位）
- 顶部/底部推测区间
- 完整交易执行表
- 仓位建议（含置信度和 IV 调整）
- 风险警告
"""

import logging
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 固定张数模式基础值
BASE_CONTRACTS = 5


class CriticalLevelsCalculator:
    """关键价位计算器 v2.0

    计算：
    - 多空分界线
    - 做多/做空触发位
    - 做多/做空止损位
    - 做多/做空目标位
    - 顶部/底部推测区间
    """

    def __init__(self, config: Dict):
        """
        Args:
            config: 完整配置（含 trading_rules 段）
        """
        rules = config.get('trading_rules', {})
        self.breakout = rules.get('breakout', {})
        self.top_bottom = rules.get('top_bottom', {})

    def calculate(self, spot: float, expected_move: float,
                  gamma_flip: Optional[float] = None,
                  max_pain: Optional[float] = None,
                  vwap: Optional[float] = None,
                  direction_score: float = 0.0) -> Dict[str, Any]:
        """
        计算所有关键价位

        Args:
            spot: 当前现货价格
            expected_move: 预期波动幅度（美元）
            gamma_flip: Gamma Flip 价格（可选）
            max_pain: Max Pain 价格（可选）
            vwap: VWAP（可选）
            direction_score: 方向评分（用于确定做多/做空优先级）

        Returns:
            dict: 包含所有关键价位的完整字典
        """
        if spot <= 0:
            spot = 685.0
        if expected_move <= 0:
            expected_move = 4.0

        # 读取配置偏移系数
        lo = self.breakout.get('long_trigger_offset', 0.30)
        so = self.breakout.get('short_trigger_offset', 0.30)
        lso = self.breakout.get('long_stop_offset', 0.70)
        sso = self.breakout.get('short_stop_offset', 0.70)
        to = self.breakout.get('target_offset', 0.50)
        buf = self.breakout.get('trigger_buffer', 0.50)

        tlo = self.top_bottom.get('top_lower_offset', 1.20)
        tuo = self.top_bottom.get('top_upper_offset', 1.80)
        blo = self.top_bottom.get('bottom_lower_offset', 1.80)
        buo = self.top_bottom.get('bottom_upper_offset', 1.20)

        # 1. 多空分界线 = Gamma Flip（优先，需贴近现货）→ VWAP → 现货
        #    远离现货的 Gamma Flip 无分界线意义（如深 OTM 集中时），需回退
        pivot_dist_mult = self.breakout.get('pivot_distance_mult', 1.5)
        pivot_max_dist = max(expected_move * pivot_dist_mult, 3.0)
        pivot = None
        pivot_source = None
        if gamma_flip and abs(gamma_flip - spot) <= pivot_max_dist:
            pivot = gamma_flip
            pivot_source = 'Gamma Flip'
        elif vwap and abs(vwap - spot) <= pivot_max_dist:
            pivot = vwap
            pivot_source = 'VWAP'
        else:
            pivot = spot
            pivot_source = '现货'
        pivot = round(pivot, 2)

        # 2. 做多触发位 = 现货 - 预期移动 × offset（向上突破做多）
        long_trigger = round(spot - expected_move * lo, 2)

        # 3. 做空触发位 = 现货 + 预期移动 × offset（向下突破做空）
        short_trigger = round(spot + expected_move * so, 2)

        # 确保做多触发位 < 做空触发位
        if long_trigger >= short_trigger:
            long_trigger = round(spot - expected_move * (lo + 0.1), 2)
            short_trigger = round(spot + expected_move * (so + 0.1), 2)

        # 4. 做多止损位 = 现货 - 预期移动 × offset（跌破止损）
        long_stop = round(spot - expected_move * lso, 2)

        # 5. 做空止损位 = 现货 + 预期移动 × offset（突破止损）
        short_stop = round(spot + expected_move * sso, 2)

        # 6. 做多目标位 = 现货 + 预期移动 × offset
        long_target = round(spot + expected_move * to, 2)

        # 7. 做空目标位 = 现货 - 预期移动 × offset
        short_target = round(spot - expected_move * to, 2)

        # 8. 做多入场价 = 触发位 + 缓冲
        long_entry = round(long_trigger + buf, 2)

        # 9. 做空入场价 = 触发位 - 缓冲
        short_entry = round(short_trigger - buf, 2)

        # 10. 顶部推测区间
        top_lower = round(spot + expected_move * tlo, 2)
        top_upper = round(spot + expected_move * tuo, 2)
        top_zone = {'lower': top_lower, 'upper': top_upper}

        # 11. 底部推测区间
        bottom_lower = round(spot - expected_move * blo, 2)
        bottom_upper = round(spot - expected_move * buo, 2)
        bottom_zone = {'lower': bottom_lower, 'upper': bottom_upper}

        # 12. 观望区间（多空触发位之间的区域）
        watch_zone = {'lower': long_trigger, 'upper': short_trigger}

        # 13. 参照价位（原有的 R/S 级别）
        resistance_2 = round(spot + expected_move * 1.0, 2)
        resistance_1 = round(spot + expected_move * 0.5, 2)
        support_1 = round(spot - expected_move * 0.5, 2)
        support_2 = round(spot - expected_move * 1.0, 2)

        return {
            # 多空分界线
            'pivot': pivot,
            'pivot_source': pivot_source,
            # 做多规则
            'long_trigger': long_trigger,
            'long_entry': long_entry,
            'long_stop': long_stop,
            'long_target': long_target,
            # 做空规则
            'short_trigger': short_trigger,
            'short_entry': short_entry,
            'short_stop': short_stop,
            'short_target': short_target,
            # 观望区间
            'watch_zone': watch_zone,
            # 顶部/底部推测
            'top_zone': top_zone,
            'bottom_zone': bottom_zone,
            # 参照价位（向后兼容）
            'resistance_2': resistance_2,
            'resistance_1': resistance_1,
            'spot_price': round(spot, 2),
            'support_1': support_1,
            'support_2': support_2,
            'gamma_flip': gamma_flip and round(gamma_flip, 2),
            'max_pain': max_pain and round(max_pain, 2),
            # 预期移动
            'expected_move': round(expected_move, 2),
        }


class BreakoutRuleEngine:
    """破位规则引擎 v2.0

    根据关键价位和方向评分生成：
    - 做多/做空交易规则（触发/入场/止损/目标）
    - 顶部/底部确认信号
    - 加仓/减仓条件
    """

    def __init__(self, config: Dict):
        self.config = config
        scaling = config.get('trading_rules', {}).get('position_scaling', {})
        self.breakout_add = scaling.get('breakout_confirmation', 2)
        self.volume_mult = scaling.get('volume_multiplier', 1.5)
        self.top_reduce_pct = scaling.get('top_reduce_pct', 0.5)
        self.bottom_add_pct = scaling.get('bottom_add_pct', 0.5)

    def generate_rules(self, levels: Dict, direction: str,
                       direction_score: float, confidence: float) -> Dict[str, Any]:
        """
        生成完整破位规则

        Args:
            levels: CriticalLevelsCalculator.calculate() 输出
            direction: bullish / bearish / neutral
            direction_score: 方向评分（-1.0 ~ +1.0）
            confidence: 置信度

        Returns:
            dict: long/short/watch_zone/top_confirmation/bottom_confirmation
        """
        rules = {
            'long': None,
            'short': None,
            'watch_zone': None,
            'top_confirmation': [],
            'bottom_confirmation': [],
            'priority': '观望',
        }

        # 做多规则（方向评分 > 0.1 或 confidence > 0.5）
        if direction_score > 0.1 or (direction == 'bullish' and confidence > 0.4):
            rules['long'] = {
                'trigger': f"价格向上突破 ${levels['long_trigger']}",
                'entry': f"${levels['long_entry']}",
                'stop': f"${levels['long_stop']}",
                'target': f"${levels['long_target']}",
                'stop_loss_pct': self._calc_pct(levels['long_entry'], levels['long_stop']),
                'target_return_pct': self._calc_pct(levels['long_entry'], levels['long_target']),
                'confirmation': "15分钟K线收盘站稳触发位上方",
                'add_condition': f"突破 ${levels['long_target']} 且放量 → +{self.breakout_add}张",
                'reduce_condition': f"到达顶部区间 ${levels['top_zone']['lower']}-${levels['top_zone']['upper']} → 减仓",
            }

        # 做空规则（方向评分 < -0.1 或 confidence > 0.5）
        if direction_score < -0.1 or (direction == 'bearish' and confidence > 0.4):
            rules['short'] = {
                'trigger': f"价格向下跌破 ${levels['short_trigger']}",
                'entry': f"${levels['short_entry']}",
                'stop': f"${levels['short_stop']}",
                'target': f"${levels['short_target']}",
                'stop_loss_pct': self._calc_pct(levels['short_entry'], levels['short_stop']),
                'target_return_pct': self._calc_pct(levels['short_entry'], levels['short_target']),
                'confirmation': "15分钟K线收盘跌破触发位下方",
                'add_condition': f"跌破 ${levels['short_target']} 且放量 → +{self.breakout_add}张",
                'reduce_condition': f"到达底部区间 ${levels['bottom_zone']['lower']}-${levels['bottom_zone']['upper']} → 减仓",
            }

        # 观望区间
        watch = levels.get('watch_zone', {})
        rules['watch_zone'] = {
            'lower': watch.get('lower', 0),
            'upper': watch.get('upper', 0),
            'action': '不开仓，等待突破方向确认',
        }

        # 优先级
        if rules['long'] and rules['short']:
            if direction_score > 0:
                rules['priority'] = '做多优先'
                # 如果偏多，做空仓位标记为0
                rules['short']['active'] = False
                rules['short']['reason'] = f"方向评分偏多({direction_score:+.3f})，仅当评分转偏空时考虑做空"
            else:
                rules['priority'] = '做空优先'
                rules['long']['active'] = False
                rules['long']['reason'] = f"方向评分偏空({direction_score:+.3f})，仅当评分转偏多时考虑做多"
        elif rules['long']:
            rules['priority'] = '做多优先'
        elif rules['short']:
            rules['priority'] = '做空优先'
        else:
            rules['priority'] = '观望优先'

        # 顶部确认信号
        rules['top_confirmation'] = [
            "价格进入顶部推测区间",
            "出现放量滞涨（量增价平/价跌）",
            "15分钟K线出现长上影线或看跌吞没形态",
            "RSI出现顶背离（价格新高但RSI未新高）",
        ]

        # 底部确认信号
        rules['bottom_confirmation'] = [
            "价格进入底部推测区间",
            "出现放量反弹（量增价涨）",
            "15分钟K线出现长下影线或看涨吞没形态",
            "RSI出现底背离（价格新低但RSI未新低）",
        ]

        return rules

    @staticmethod
    def _calc_pct(entry: float, level: float) -> str:
        """计算百分比变化"""
        if not entry or entry <= 0:
            return '0.00%'
        pct = (level - entry) / entry * 100
        return f"{pct:+.2f}%"


class TradePlanGenerator:
    """动态交易计划生成器 v2.0"""

    def __init__(self, config: Dict = None):
        self.config = config or {}
        self.levels_calc = CriticalLevelsCalculator(self.config)
        self.rule_engine = BreakoutRuleEngine(self.config)

    def generate(self, score_result: Dict[str, Any], factors: Dict[str, Any],
                 expected_move: float = 5.0, spot_price: float = 0.0) -> Dict[str, Any]:
        """
        生成交易计划

        Args:
            score_result: MultiFactorScorer 输出
            factors: 所有因子原始数据（含 volatility 信息）
            expected_move: 预期波动幅度（美元）
            spot_price: 当前现货价格

        Returns:
            dict: 包含 v2.0 全部字段的完整交易计划
        """
        direction = score_result.get('direction', 'neutral')
        confidence = score_result.get('confidence', 0.0)
        direction_score = score_result.get('direction_score', 0.0)

        if spot_price <= 0:
            spot_price = 685.0

        # 提取因子数据
        gamma_flip = factors.get('gamma_exposure', {}).get('flip_price')
        max_pain_val = factors.get('max_pain', {}).get('max_pain')
        qqq_price = factors.get('collected_data', {}).get('qqq', {}).get('price', {}) or {}
        vwap = qqq_price.get('vwap', None) if isinstance(qqq_price, dict) else None
        # 从 kline 中推算 VWAP（若无直接 VWAP 值）
        if vwap is None:
            gex = factors.get('gamma_exposure', {})
            vwap = gex.get('vwap', None)

        # 1. 关键价位计算（v2.0）
        levels = self.levels_calc.calculate(
            spot=spot_price,
            expected_move=expected_move,
            gamma_flip=gamma_flip,
            max_pain=max_pain_val,
            vwap=vwap,
            direction_score=direction_score,
        )

        # 2. 破位规则生成（v2.0）
        rules = self.rule_engine.generate_rules(
            levels, direction, direction_score, confidence,
        )

        # 3. 整体方向
        overall = self._describe_direction(direction, direction_score)

        # 4. 触发条件（向后兼容）
        triggers = self._generate_triggers(direction, confidence, factors, levels, rules)

        # 5. 仓位建议（含加码条件）
        iv_percentile = factors.get('iv_percentile', 50)
        position = self._calculate_position_v2(
            confidence, iv_percentile, direction_score, levels, rules,
        )

        # 6. 交易执行表（核心新增）
        exec_table = self._build_exec_table(rules, position, direction_score, direction)

        # 7. 风险警告
        warnings = self._generate_warnings(factors, levels, rules)

        return {
            'overall': overall,
            'triggers': triggers,
            'levels': levels,
            'position': position,
            'warnings': warnings,
            'rules': rules,
            'exec_table': exec_table,
            'direction': direction,
            'confidence': confidence,
        }

    def _build_exec_table(self, rules: Dict, position: Dict,
                          direction_score: float, direction: str) -> Dict:
        """构建交易执行表"""
        long_rule = rules.get('long')
        short_rule = rules.get('short')
        priority = rules.get('priority', '观望')

        # 做多交易行
        long_trade = None
        if long_rule:
            long_trade = {
                'direction': '做多',
                'emoji': '🟢',
                'trigger': long_rule['trigger'],
                'entry': long_rule['entry'],
                'stop': long_rule['stop'],
                'target': long_rule['target'],
                'active': long_rule.get('active', True),
                'reason': long_rule.get('reason', ''),
                'contracts': position.get('recommended', 2),
                'stop_loss_pct': long_rule['stop_loss_pct'],
                'target_return_pct': long_rule['target_return_pct'],
            }

        # 做空交易行
        short_trade = None
        if short_rule:
            short_trade = {
                'direction': '做空',
                'emoji': '🔴',
                'trigger': short_rule['trigger'],
                'entry': short_rule['entry'],
                'stop': short_rule['stop'],
                'target': short_rule['target'],
                'active': short_rule.get('active', True),
                'reason': short_rule.get('reason', ''),
                'contracts': 0 if not short_rule.get('active', True) else position.get('recommended', 2),
                'stop_loss_pct': short_rule['stop_loss_pct'],
                'target_return_pct': short_rule['target_return_pct'],
            }

        return {
            'long_trade': long_trade,
            'short_trade': short_trade,
            'priority': priority,
            'priority_note': f"方向评分 {direction_score:+.3f} → {priority}",
            'scaling_add': rules.get('long', {}).get('add_condition') if rules.get('long') else
                           (rules.get('short', {}).get('add_condition') if rules.get('short') else None),
            'top_zone': rules.get('top_confirmation', []),
            'bottom_zone': rules.get('bottom_confirmation', []),
            'add_condition': long_rule['add_condition'] if long_rule else
                             (short_rule['add_condition'] if short_rule else ''),
            'reduce_condition': long_rule['reduce_condition'] if long_rule else
                                (short_rule['reduce_condition'] if short_rule else ''),
        }

    @staticmethod
    def _describe_direction(direction: str, score: float) -> str:
        mapping = {
            'bullish': '🟢 偏多',
            'bearish': '🔴 偏空',
            'neutral': '🟡 中性（观望）',
        }
        base = mapping.get(direction, '🟡 中性')
        strength = ''
        if abs(score) > 0.6:
            strength = '（强烈）'
        elif abs(score) > 0.3:
            strength = '（中等）'
        return f'{base} {strength}'

    @staticmethod
    def _generate_triggers(direction: str, confidence: float,
                           factors: Dict, levels: Dict,
                           rules: Dict) -> List[str]:
        """生成触发条件"""
        triggers = []

        # v2.0 核心触发条件
        if rules.get('long'):
            triggers.append(f"🟢 做多触发：{rules['long']['trigger']} → 入场{rules['long']['entry']}")
            triggers.append(f"    止损{rules['long']['stop']} / 目标{rules['long']['target']}")
        if rules.get('short'):
            triggers.append(f"🔴 做空触发：{rules['short']['trigger']} → 入场{rules['short']['entry']}")
            triggers.append(f"    止损{rules['short']['stop']} / 目标{rules['short']['target']}")

        watch = rules.get('watch_zone', {})
        if watch.get('lower') and watch.get('upper'):
            triggers.append(f"⏸️ 观望区间：${watch['lower']}-${watch['upper']}，不开仓等待突破")

        # 顶部/底部信号
        top = levels.get('top_zone', {})
        bottom = levels.get('bottom_zone', {})
        if top.get('lower') and top.get('upper'):
            triggers.append(f"🔺 顶部区间：${top['lower']}-${top['upper']} → 减仓/开空信号")
        if bottom.get('lower') and bottom.get('upper'):
            triggers.append(f"🔻 底部区间：${bottom['lower']}-${bottom['upper']} → 加仓/平空信号")

        if not triggers:
            triggers.append('等待两个以上因子确认方向后再入场')

        return triggers

    @staticmethod
    def _calculate_position_v2(confidence: float, iv_percentile: float,
                                direction_score: float, levels: Dict,
                                rules: Dict) -> Dict[str, Any]:
        """量化仓位建议 v2.0（含加码/减码条件）"""
        confidence_mult = 0.5 + confidence * 0.5  # 0.5 ~ 1.0

        # IV 调整
        if iv_percentile > 80:
            iv_mult = 0.5
            iv_note = '高IV，减仓50%'
        elif iv_percentile > 60:
            iv_mult = 0.75
            iv_note = 'IV偏高，减仓25%'
        else:
            iv_mult = 1.0
            iv_note = 'IV正常'

        # 方向评分调整：强势方向适当加仓
        score_mult = 1.0 + min(abs(direction_score) * 0.5, 0.5)

        recommended = max(1, int(BASE_CONTRACTS * confidence_mult * iv_mult * score_mult))

        # 加码条件
        scaling = {}
        long_rule = rules.get('long')
        if long_rule:
            scaling['add_condition'] = long_rule['add_condition']
            scaling['reduce_condition'] = long_rule['reduce_condition']
            scaling['add_contracts'] = 2

        return {
            'base_contracts': BASE_CONTRACTS,
            'confidence_mult': round(confidence_mult, 2),
            'iv_mult': iv_mult,
            'score_mult': round(score_mult, 2),
            'recommended': recommended,
            'iv_note': iv_note,
            'scaling': scaling,
            'note': f'IV百分位 {iv_percentile}% → {iv_note}',
        }

    @staticmethod
    def _generate_warnings(factors: Dict, levels: Dict, rules: Dict) -> List[str]:
        """生成风险警告 v2.0"""
        warnings = []

        # 事件风险
        if factors.get('event_risk'):
            warnings.append('⚠️ 今日有重大经济数据发布')

        # Gamma 环境
        gex_mode = factors.get('gamma_exposure', {}).get('mode', 'unknown')
        if gex_mode == 'trending':
            total_gex = factors.get('gamma_exposure', {}).get('total_gex', 0) or 0
            if abs(total_gex) > 500_000:
                warnings.append(f'⚠️ 强负Gamma环境 (GEX={total_gex:,.0f})，趋势可能加速')

        # Gamma Squeeze
        if factors.get('dealer_delta', {}).get('gamma_squeeze_risk'):
            warnings.append('⚠️ Gamma Squeeze 风险较高，做市商对冲压力大')

        # Max Pain 偏离
        mp = factors.get('max_pain', {})
        if mp and abs(mp.get('distance_pct', 0) or 0) > 3:
            warnings.append(f'ℹ️ Max Pain 偏离 {mp["distance_pct"]:+.2f}%，注意到期日引力')

        # 做多/做空止损规则提醒
        if rules.get('long'):
            warnings.append(f'🟢 做多止损纪律: 跌破 ${levels["long_stop"]} 必须无条件止损')
        if rules.get('short'):
            warnings.append(f'🔴 做空止损纪律: 突破 ${levels["short_stop"]} 必须无条件止损')

        if not warnings:
            warnings.append('✅ 暂无重大风险信号')

        return warnings
