#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞书卡片报告生成器 v2.0

将分析结果渲染为飞书富文本卡片格式（interactive card）
新增 v2.0 模块：
- 📍 关键价位 + 破位规则
- 🔮 顶部/底部推测区间
- 📋 今日交易执行表
"""

import json
import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

TZ_ET = ZoneInfo("America/New_York")

DIRECTION_EMOJI = {
    'bullish': '🟢',
    'bearish': '🔴',
    'neutral': '🟡',
}

SESSION_LABELS = {
    'open': '09:30 ET 开盘分析',
    'mid_morning': '10:30 ET 盘中分析 I',
    'noon': '12:00 ET 盘中分析 II',
    'close': '16:05 ET 收盘分析',
}


class CardReporter:
    """飞书卡片报告生成器 v2.0"""

    def __init__(self, config: Dict):
        self.config = config
        self.top_20_weights = config.get('top_20_weights', {})

    def build_card(self, result: Dict[str, Any]) -> Dict[str, Any]:
        """
        构建完整飞书卡片（全部模块）

        Args:
            result: analyzer.analyze() 的完整输出

        Returns:
            dict: {"msg_type": "interactive", "content": json_string}
        """
        session = result.get('session', 'open')
        score = result.get('score', {})
        factors = result.get('factors', {})
        plan = result.get('trade_plan', {})
        collected = result.get('collected_data', {})
        qqq_data = collected.get('qqq', {})
        top20_data = collected.get('top_20', {})

        levels = plan.get('levels', {})
        rules = plan.get('rules', {})
        exec_table = plan.get('exec_table', {})

        et_now = datetime.now(TZ_ET).strftime('%Y-%m-%d %H:%M:%S ET')
        title = "📊 QQQ 多因子期权分析报告"
        session_label = SESSION_LABELS.get(session, '盘中分析')

        elements = []

        # ========== 1. 综合方向评分 ==========
        elements.append(self._section_header('🎯 综合方向评分'))
        elements.append(self._build_direction_grid(score, factors, levels))

        # ========== 2. 因子详情 ==========
        elements.append({"tag": "hr"})
        elements.append(self._section_header('📈 因子详情'))
        elements.append(self._build_factor_details(factors))

        # ========== 3. 关键价位 + 破位规则（v2.0 新增） ==========
        elements.append({"tag": "hr"})
        elements.append(self._section_header('📍 关键价位 + 破位规则'))
        elements.extend(self._build_breakout_rules(levels, rules))

        # ========== 4. 顶部/底部推测区间（v2.0 新增） ==========
        elements.append({"tag": "hr"})
        elements.append(self._section_header('🔮 顶部/底部推测区间'))
        elements.extend(self._build_top_bottom_zones(levels, rules, score))

        # ========== 5. 今日交易执行表（v2.0 核心新增） ==========
        elements.append({"tag": "hr"})
        elements.append(self._section_header('📋 今日交易执行表'))
        elements.extend(self._build_exec_table_card(exec_table, levels, score, plan))

        # ========== 6. 仓位建议（优化版） ==========
        elements.append({"tag": "hr"})
        elements.append(self._section_header('💰 仓位建议'))
        elements.extend(self._build_position_card(plan.get('position', {})))

        # ========== 7. 风险警告 ==========
        warnings = plan.get('warnings', [])
        if warnings:
            elements.append({"tag": "hr"})
            elements.append(self._section_header('⚠️ 风险警告'))
            for w in warnings:
                elements.append({
                    "tag": "div",
                    "text": {"tag": "lark_md", "content": w}
                })

        # ========== 8. 前20权重股快照 ==========
        elements.append({"tag": "hr"})
        elements.append(self._section_header('🏷️ 前20权重股快照'))
        elements.extend(self._build_top20_table(top20_data))

        # ========== 底部 ==========
        elements.append({"tag": "hr"})
        elements.append({
            "tag": "note",
            "elements": [{
                "tag": "plain_text",
                "content": f"📌 分析时段: {session_label} | 分析时间: {et_now} | Powered by Multi-Factor Alpha v2.0"
            }]
        })

        # 组装卡片
        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": title},
                "template": "blue",
            },
            "elements": elements,
        }

        return {
            "msg_type": "interactive",
            "content": json.dumps(card, ensure_ascii=False),
        }

    # ======================== 模块渲染函数 ========================

    @staticmethod
    def _section_header(text: str) -> Dict:
        return {
            "tag": "div",
            "text": {"tag": "lark_md", "content": f"**{text}**"}
        }

    def _build_direction_grid(self, score: Dict, factors: Dict,
                              levels: Optional[Dict] = None) -> Dict:
        """方向评分 + 多空分界线"""
        direction = score.get('direction', 'neutral')
        ds = score.get('direction_score', 0)
        conf = score.get('confidence', 0)
        emoji = DIRECTION_EMOJI.get(direction, '🟡')
        direction_str = {'bullish': '偏多', 'bearish': '偏空', 'neutral': '中性'}.get(direction, '中性')
        vol_regime = factors.get('volatility_regime', '中等')

        # 多空分界线（优先使用传入 levels；兼容旧数据从 score['_plan'] 回退）
        pivot = None
        pivot_source = None
        if isinstance(levels, dict):
            pivot = levels.get('pivot')
            pivot_source = levels.get('pivot_source')
        if pivot is None:
            plan = score.get('_plan', {})
            inner = plan.get('levels', {}) if isinstance(plan, dict) else {}
            if isinstance(inner, dict):
                pivot = inner.get('pivot')
                pivot_source = inner.get('pivot_source')

        columns = [
            self._col_item("**方向**", f"{emoji} {direction_str} ({ds:+.3f})"),
            self._col_item("**置信度**", f"{conf:.0%}"),
            self._col_item("**波动率环境**", vol_regime),
        ]
        if pivot:
            pivot_label = f"${pivot}"
            if pivot_source:
                pivot_label += f" ({pivot_source})"
            columns.append(self._col_item("**多空分界线**", pivot_label))
        else:
            columns.append(self._col_item("**多空分界线**", "分界线暂不可用"))

        return {
            "tag": "column_set",
            "flex_mode": "none",
            "background_style": "default",
            "columns": columns,
        }

    def _build_factor_details(self, factors: Dict) -> Dict:
        """因子详情"""
        lines = []
        mp = factors.get('max_pain', {})
        mp_dir = mp.get('direction', 'neutral')
        mp_label = {'bullish': '偏多', 'bearish': '偏空', 'neutral': '中性'}.get(mp_dir, '中性')
        lines.append(f"• **Max Pain**: 偏离 {mp.get('distance_pct', 0):+.2f}% → {mp_label}")

        gex = factors.get('gamma_exposure', {})
        lines.append(f"• **Gamma Exposure**: {gex.get('interpretation', '未知')} (GEX={gex.get('total_gex', 0):+,.0f})")

        dd = factors.get('dealer_delta', {})
        dd_label = '净空头' if dd.get('position') == 'net_short' else ('净多头' if dd.get('position') == 'net_long' else '中性')
        dd_sentiment = '偏多' if dd.get('flow_sentiment') == 'bullish' else '偏空'
        lines.append(f"• **Dealer Delta**: {dd_label} ({dd.get('net_delta', 0):+,.0f}) → {dd_sentiment}")

        tf = factors.get('trend_filter', {})
        tf_label = '上升趋势' if tf.get('trend') == 'bullish' else ('下降趋势' if tf.get('trend') == 'bearish' else '不明')
        tf_strength = tf.get('strength', 'neutral')
        lines.append(f"• **趋势过滤器**: {tf_label} ({tf_strength})")

        bias = factors.get('bias', {})
        if bias:
            lines.append(f"• **标准化Bias**: z={bias.get('z_score', 0):.2f} → {bias.get('interpretation', '中性')}")

        return {
            "tag": "div",
            "text": {"tag": "lark_md", "content": '\n'.join(lines)}
        }

    def _build_breakout_rules(self, levels: Dict, rules: Dict) -> List[Dict]:
        """📍 关键价位 + 破位规则模块"""
        elements = []

        # 多空分界线
        pivot = levels.get('pivot')
        if pivot:
            pivot_source = levels.get('pivot_source')
            tag = f" ({pivot_source})" if pivot_source else ""
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md",
                         "content": f"**🔑 多空分界线: ${pivot}{tag}**\n└ 站上 ${pivot} → 🟢 偏多 | 跌破 ${pivot} → 🔴 偏空"}
            })

        # 参照价位（原有的支撑/阻力）
        r2 = levels.get('resistance_2', 0)
        r1 = levels.get('resistance_1', 0)
        spot = levels.get('spot_price', 0)
        s1 = levels.get('support_1', 0)
        s2 = levels.get('support_2', 0)
        elements.append(self._build_columns([
            {"label": "阻力 R2", "value": f"${r2:.2f}"},
            {"label": "阻力 R1", "value": f"${r1:.2f}"},
            {"label": "现货", "value": f"**${spot:.2f}**"},
            {"label": "支撑 S1", "value": f"${s1:.2f}"},
            {"label": "支撑 S2", "value": f"${s2:.2f}"},
            {"label": "预期移动", "value": f"${levels.get('expected_move', 0):.2f}"},
        ]))

        # 做多规则
        long_rule = rules.get('long')
        if long_rule:
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": "**🟢 做多规则:**\n"
                    f"├ 触发位: {long_rule['trigger']}\n"
                    f"├ 入场价: {long_rule['entry']}\n"
                    f"├ 止损位: {long_rule['stop']} ({long_rule.get('stop_loss_pct', '')})\n"
                    f"├ 目标位: {long_rule['target']} ({long_rule.get('target_return_pct', '')})\n"
                    f"└ 确认: {long_rule['confirmation']}"}
            })

        # 做空规则
        short_rule = rules.get('short')
        if short_rule:
            active = short_rule.get('active', True)
            prefix = "**🔴 做空规则:**\n"
            if not active:
                prefix = f"**🔴 做空规则（当前不活跃）:**\n├ ℹ️ {short_rule.get('reason', '')}\n"
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": prefix
                    + f"├ 触发位: {short_rule['trigger']}\n"
                    + (f"├ 入场价: {short_rule['entry']}\n" if active else '')
                    + f"{'├ 止损位: ' + short_rule['stop'] + ' (' + short_rule.get('stop_loss_pct', '') + ')' if active else ''}\n"
                    + f"{'├ 目标位: ' + short_rule['target'] + ' (' + short_rule.get('target_return_pct', '') + ')' if active else ''}\n"
                    + f"{'└ 确认: ' + short_rule['confirmation'] if active else ''}"}
            })

        # 观望区间
        watch = rules.get('watch_zone', {})
        if watch.get('lower') and watch.get('upper'):
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md",
                         "content": f"**⏸️ 观望区间: ${watch['lower']:.2f} - ${watch['upper']:.2f}**\n└ {watch.get('action', '不开仓，等待方向确认')}"}
            })

        # 优先级
        priority = rules.get('priority', '')
        if priority:
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": f"**📌 优先级: {priority}**"}
            })

        return elements

    def _build_top_bottom_zones(self, levels: Dict, rules: Dict, score: Dict) -> List[Dict]:
        """🔮 顶部/底部推测区间模块"""
        elements = []
        top_zone = levels.get('top_zone', {})
        bottom_zone = levels.get('bottom_zone', {})
        direction = score.get('direction', 'neutral')
        confidence = score.get('confidence', 0)

        if top_zone.get('lower') and top_zone.get('upper'):
            top_pct = round(min(confidence + 0.1, 0.95) * 100)
            top_content = f"**📈 顶部推测区间: ${top_zone['lower']:.2f} - ${top_zone['upper']:.2f}**\n" \
                          f"├ 概率: ~{top_pct}%（基于因子一致性）\n" \
                          f"├ 确认信号:\n"
            for sig in rules.get('top_confirmation', []):
                top_content += f"│  • {sig}\n"
            top_content = top_content.rstrip('\n')
            if confidence > 0.5:
                top_content += f"\n└ 到达后操作: 🔴 减仓多单 / 可考虑开空"
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": top_content}
            })

        if bottom_zone.get('lower') and bottom_zone.get('upper'):
            bottom_pct = round(min(confidence + 0.05, 0.90) * 100)
            bottom_content = f"**📉 底部推测区间: ${bottom_zone['lower']:.2f} - ${bottom_zone['upper']:.2f}**\n" \
                             f"├ 概率: ~{bottom_pct}%（基于因子一致性）\n" \
                             f"├ 确认信号:\n"
            for sig in rules.get('bottom_confirmation', []):
                bottom_content += f"│  • {sig}\n"
            bottom_content = bottom_content.rstrip('\n')
            if confidence > 0.5:
                bottom_content += f"\n└ 到达后操作: 🟢 加仓多单 / 平空"
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": bottom_content}
            })

        return elements

    def _build_exec_table_card(self, exec_table: Dict, levels: Dict,
                               score: Dict, plan: Dict) -> List[Dict]:
        """📋 今日交易执行表模块"""
        elements = []
        long_trade = exec_table.get('long_trade')
        short_trade = exec_table.get('short_trade')
        priority = exec_table.get('priority', '观望')
        direction_score = score.get('direction_score', 0)

        # 表格标题行
        table_header = (f"| 方向 | 触发位 | 入场价 | 止损位 | 目标位 | 仓位 |\n"
                        f"| :---: | :---: | :---: | :---: | :---: | :---: |")

        rows = []
        if long_trade:
            contracts = long_trade.get('contracts', plan.get('position', {}).get('recommended', 2))
            active_tag = '' if long_trade.get('active', True) else ' (待确认)'
            rows.append(
                f"| 🟢 做多 | {long_trade['trigger']} | {long_trade['entry']} | {long_trade['stop']} | {long_trade['target']} | {contracts}张{active_tag} |")

        if short_trade:
            contracts = short_trade.get('contracts', 0)
            active_tag = '' if short_trade.get('active', True) else ' (待确认)'
            rows.append(
                f"| 🔴 做空 | {short_trade['trigger']} | {short_trade['entry']} | {short_trade['stop']} | {short_trade['target']} | {contracts}张{active_tag} |")

        # 无活跃交易时渲染观望行，保证执行表永不为空
        if not rows:
            watch = levels.get('watch_zone', {})
            if watch.get('lower') and watch.get('upper'):
                rows.append(
                    f"| 🟡 观望 | ${watch['lower']:.2f} - ${watch['upper']:.2f} | - | - | - | 0张 |")

        if rows:
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": table_header + '\n' + '\n'.join(rows)}
            })

        # 辅助信息
        notes = []
        notes.append(f"📌 优先级: {priority}（方向评分 {direction_score:+.3f}）")

        if not long_trade and not short_trade:
            watch = levels.get('watch_zone', {})
            if watch.get('lower') and watch.get('upper'):
                notes.append(f"⏸️ 观望区间: ${watch['lower']:.2f} - ${watch['upper']:.2f} → 不开仓，等待突破方向确认")

        add_cond = exec_table.get('add_condition')
        if add_cond:
            notes.append(f"📌 加仓条件: {add_cond}")

        reduce_cond = exec_table.get('reduce_condition')
        if reduce_cond:
            notes.append(f"📌 减仓条件: {reduce_cond}")

        notes.append(f"📌 止损纪律: 触发止损位必须无条件执行")

        elements.append({
            "tag": "div",
            "text": {"tag": "lark_md", "content": '\n'.join(notes)}
        })

        return elements

    def _build_position_card(self, position: Dict) -> List[Dict]:
        """💰 仓位建议模块"""
        elements = []
        scaling = position.get('scaling', {})

        items = [
            {"label": "基础仓位", "value": f"{position.get('base_contracts', 5)} 张"},
            {"label": "置信度调整", "value": f"×{position.get('confidence_mult', 1.0)}"},
            {"label": "IV 调整", "value": f"×{position.get('iv_mult', 1.0)}"},
            {"label": "方向评分调整", "value": f"×{position.get('score_mult', 1.0)}"},
            {"label": "建议仓位", "value": f"**{position.get('recommended', 2)} 张**"},
        ]
        elements.append(self._build_columns(items))

        # 加仓/减仓条件
        add_cond = scaling.get('add_condition', '')
        reduce_cond = scaling.get('reduce_condition', '')
        if add_cond or reduce_cond:
            lines = []
            if add_cond:
                lines.append(f"  {add_cond}")
            if reduce_cond:
                lines.append(f"  {reduce_cond}")
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": '\n'.join(lines)}
            })

        iv_note = position.get('iv_note', '')
        if iv_note:
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": f"ℹ️ {iv_note}"}
            })

        return elements

    def _build_top20_table(self, top20_data: Dict) -> List[Dict]:
        """前20权重股表格"""
        elements = []
        table_header = "| 代码 | 权重 | 价格 | 涨幅 |\n| :---: | :---: | :---: | :---: |"
        table_rows = []
        for ticker, weight in sorted(self.top_20_weights.items(),
                                     key=lambda x: -x[1]):
            info = top20_data.get(ticker, {})
            if not info:
                continue
            price = info.get('price', 0)
            chg = info.get('change_pct', 0)
            chg_str = f"{chg:+.2f}%" if chg != 0 else "0.00%"
            table_rows.append(f"| {ticker} | {weight:.2f}% | ${price:.2f} | {chg_str} |")

        if table_rows:
            elements.append({
                "tag": "div",
                "text": {"tag": "lark_md", "content": table_header + '\n' + '\n'.join(table_rows)}
            })

        return elements

    # ======================== 工具方法 ========================

    @staticmethod
    def _build_columns(items: List[Dict]) -> Dict:
        """构建列布局"""
        columns = []
        for item in items:
            columns.append({
                "tag": "column",
                "vertical_align": "top",
                "elements": [
                    {
                        "tag": "div",
                        "text": {
                            "tag": "lark_md",
                            "content": f"**{item['label']}**\n{item['value']}"
                        }
                    }
                ],
            })
        return {
            "tag": "column_set",
            "flex_mode": "none",
            "background_style": "default",
            "columns": columns,
        }

    @staticmethod
    def _col_item(label: str, value: str) -> Dict:
        return {
            "tag": "column",
            "vertical_align": "top",
            "elements": [
                {"tag": "div", "text": {"tag": "lark_md", "content": f"{label}\n{value}"}}
            ],
        }

    def build_markdown_text(self, result: Dict[str, Any]) -> str:
        """构建纯文本版本（用于 fallback）"""
        score = result.get('score', {})
        plan = result.get('trade_plan', {})
        session = result.get('session', 'open')
        levels = plan.get('levels', {})
        rules = plan.get('rules', {})
        exec_table = plan.get('exec_table', {})

        et_now = datetime.now(TZ_ET).strftime('%Y-%m-%d %H:%M:%S ET')
        lines = [
            f"📊 QQQ 多因子期权分析报告",
            f"{SESSION_LABELS.get(session, '盘中分析')} | {et_now}",
            "",
            "🎯 综合方向评分",
            f"  方向: {DIRECTION_EMOJI.get(score.get('direction'), '🟡')} "
            f"({score.get('direction', 'neutral')}) "
            f"评分: {score.get('direction_score', 0):+.3f}",
            f"  置信度: {score.get('confidence', 0):.0%}",
            "",
            "📈 因子详情",
        ]
        for fname, fscore in score.get('factor_scores', {}).items():
            lines.append(f"  • {fname}: {fscore:+.3f}")

        # 破位规则摘要
        long_rule = rules.get('long')
        if long_rule:
            lines.extend(["", "🟢 做多规则", f"  触发: {long_rule['trigger']}",
                          f"  入场: {long_rule['entry']}  止损: {long_rule['stop']}  目标: {long_rule['target']}"])
        short_rule = rules.get('short')
        if short_rule and short_rule.get('active', True):
            lines.extend(["", "🔴 做空规则", f"  触发: {short_rule['trigger']}",
                          f"  入场: {short_rule['entry']}  止损: {short_rule['stop']}  目标: {short_rule['target']}"])
        watch = rules.get('watch_zone', {})
        if watch.get('lower') and watch.get('upper'):
            lines.extend(["", f"⏸️ 观望: ${watch['lower']:.2f}-${watch['upper']:.2f}"])

        # 顶部/底部
        top = levels.get('top_zone', {})
        bottom = levels.get('bottom_zone', {})
        if top.get('lower') and top.get('upper'):
            lines.extend(["", f"🔺 顶部区间: ${top['lower']:.2f}-${top['upper']:.2f}"])
        if bottom.get('lower') and bottom.get('upper'):
            lines.extend(["", f"🔻 底部区间: ${bottom['lower']:.2f}-${bottom['upper']:.2f}"])

        pos = plan.get('position', {})
        lines.extend(["", "💰 仓位建议",
                      f"  建议仓位: {pos.get('recommended', 2)} 张 (基础{pos.get('base_contracts', 5)}张, "
                      f"置信{pos.get('confidence_mult', 1.0)}, IV{pos.get('iv_mult', 1.0)})"])

        warnings = plan.get('warnings', [])
        if warnings:
            lines.extend(["", "⚠️ 风险警告"])
            lines.extend([f"  {w}" for w in warnings])

        return '\n'.join(lines)
