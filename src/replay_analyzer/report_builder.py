"""
报告生成 - 飞书卡片 + Markdown
"""
from typing import Dict, Any, List
from datetime import datetime


class ReportBuilder:
    """复盘报告生成"""

    # 自动诊断规则库
    DIAGNOSTIC_RULES = [
        {
            'id': 'R1',
            'condition': lambda ctx: ctx.get('chase_high_pct', 0) > 30,
            'message': '追高严重（{chase_high_pct:.0f}%交易入场位置>85%分位），建议检查突破信号的价格位置过滤条件'
        },
        {
            'id': 'R2',
            'condition': lambda ctx: ctx.get('premature_stop_rate', 0) > 40,
            'message': '止损后{premature_stop_rate:.0f}%的价格反转，止损防线可能过紧，建议放宽防线或增加确认K线数'
        },
        {
            'id': 'R3',
            'condition': lambda ctx: any(
                s.get('win_rate', 100) < 30 and s.get('count', 0) > 3
                for s in ctx.get('session_stats', {}).values()
            ),
            'message': '某时段胜率<30%且交易>3次，建议暂停该时段交易或提高阈值'
        },
        {
            'id': 'R4',
            'condition': lambda ctx: ctx.get('high_slippage_pct', 0) > 20,
            'message': '入场滑点>5%的交易占比{high_slippage_pct:.0f}%，期权流动性不足，建议检查合约选择'
        },
        {
            'id': 'R5',
            'condition': lambda ctx: ctx.get('early_tp_pct', 0) > 40,
            'message': '{early_tp_pct:.0f}%的盈利交易MFE/实际盈亏>2.0，止盈过早，建议放宽跟踪止盈回撤参数'
        },
        {
            'id': 'R6',
            'condition': lambda ctx: ctx.get('timeout_pct', 0) > 50,
            'message': '超时强制平仓占比{timeout_pct:.0f}%，持仓时间设置可能过短，建议分时段调整'
        },
        {
            'id': 'R7',
            'condition': lambda ctx: ctx.get('max_consecutive_loss', 0) >= 4,
            'message': '连亏{max_consecutive_loss}次，检查是否逆情绪交易，建议连亏3次即暂停'
        },
    ]

    def build_markdown(self, analysis: Dict[str, Any]) -> str:
        """生成完整Markdown报告"""
        date = analysis.get('date', 'unknown')
        trades = analysis.get('trades', {})
        signals = analysis.get('signals', {})
        risk = analysis.get('risk', {})
        market = analysis.get('market', {})
        perf = analysis.get('performance', {})

        lines = []
        lines.append(f'# QQQ 交易复盘日报 | {date}')
        lines.append('')

        # 一、绩效概览
        lines.append('## 一、绩效概览')
        core = perf.get('core_metrics', {})
        lines.append(f'- **总盈亏**: ${core.get("total_pnl_usd", 0):,.2f}')
        lines.append(f'- **收益率**: {core.get("total_return_pct", 0):.2f}%')
        lines.append(f'- **胜率**: {core.get("win_rate", 0):.1f}%')
        pf = core.get("profit_factor", "N/A")
        lines.append(f'- **盈亏比**: {pf}')
        lines.append(f'- **最大回撤**: ${core.get("max_drawdown_usd", 0):,.2f}')
        lines.append(f'- **总交易数**: {core.get("total_trades", 0)}')
        lines.append(f'- **总合约数**: {core.get("total_contracts", 0)}')
        lines.append('')

        # 二、交易明细
        lines.append('## 二、交易明细')
        trade_list = trades.get('trades', [])
        deep_analysis = analysis.get('deep_analysis', {})
        deep_trades = {t.get('opt_symbol', ''): t for t in deep_analysis.get('trades', [])} if deep_analysis else {}

        if trade_list:
            lines.append('| # | 时间 | 方向 | 信号 | 合约 | 入场价 | 出场价 | 盈亏% | 盈亏$ | 出场原因 | 健康度 |')
            lines.append('|---|------|------|------|------|--------|--------|-------|-------|----------|--------|')
            for t in trade_list:
                flag = '⚠️' if t.get('entry_quality', {}).get('issues') else '✅'
                # 查找深度分析结果
                health = ''
                dt = deep_trades.get(t.get('opt_symbol', ''))
                if dt:
                    hs = dt.get('health_score', {}).get('total', 0)
                    grade = dt.get('health_score', {}).get('grade', '')
                    health = f'{hs}({grade})'
                lines.append(
                    f'| {t["index"]} | {t["time"]} | {t["direction"]} | {t["signal_type"]} | '
                    f'{t["opt_symbol"][:15]} | ${t["entry_opt_price"]:.2f} | '
                    f'${t["exit_opt_price"]:.2f} | {t["pnl_pct"]:+.1f}% | '
                    f'${t["pnl_usd"]:+,.0f} | {t["exit_reason"][:20]} {flag} | {health} |'
                )
        else:
            lines.append('无交易记录')
        lines.append('')

        # 三、信号分析
        lines.append('## 三、信号分析')
        sig_stats = signals.get('signal_stats', {})
        lines.append(f'- **总信号数**: {sig_stats.get("total_signals", 0)}')
        by_type = sig_stats.get('by_type', {})
        if by_type:
            for stype, count in by_type.items():
                lines.append(f'  - {stype}: {count}')

        session_dist = signals.get('session_distribution', {})
        if session_dist:
            lines.append('- **时段分布**:')
            for name, data in session_dist.items():
                if data.get('count', 0) > 0:
                    lines.append(f'  - {name}: {data["count"]}笔, 胜率{data["win_rate"]}%, PnL ${data["pnl"]:+,.0f}')

        rejection = signals.get('rejection_analysis', {})
        if rejection.get('total_rejections', 0) > 0:
            lines.append(f'- **信号拒绝**: {rejection["total_rejections"]}次')
            for reason, count in rejection.get('by_reason', {}).items():
                lines.append(f'  - {reason}: {count}')
        lines.append('')

        # 四、深度分析（系统内交易）
        if deep_analysis and deep_analysis.get('total_system_trades', 0) > 0:
            lines.append('## 四、系统内交易深度分析')
            lines.append(f'- **系统内交易数**: {deep_analysis["total_system_trades"]}')
            lines.append(f'- **平均健康度**: {deep_analysis["avg_health_score"]}/100')
            dist = deep_analysis.get('health_distribution', {})
            lines.append(f'- **健康度分布**: 优秀{dist.get("excellent", 0)} 良好{dist.get("good", 0)} 一般{dist.get("fair", 0)} 差{dist.get("poor", 0)}')

            # 高频问题
            freq_issues = deep_analysis.get('frequent_issues', {})
            if freq_issues:
                lines.append('- **高频问题**:')
                for rid, count in list(freq_issues.items())[:5]:
                    lines.append(f'  - [{rid}] 出现{count}次')

            # 逐笔深度点评
            for dt in deep_analysis.get('trades', []):
                hs = dt.get('health_score', {})
                lines.append(f'\n### {dt["opt_symbol"]} | {dt["direction"]} | 健康度 {hs.get("total", 0)}/100 ({hs.get("grade", "?")})')

                # 入场分析
                entry = dt.get('entry_analysis', {})
                pos_pct = entry.get('entry_position_pct')
                if pos_pct is not None:
                    pos_tag = '⚠️ 追高' if pos_pct > 85 else '⚠️ 追低' if pos_pct < 15 else '✅'
                    lines.append(f'- 入场位置: 日内{pos_pct:.0f}%百分位 {pos_tag}')

                kline_q = entry.get('entry_kline_quality')
                if kline_q:
                    lines.append(f'- K线形态: 评分{kline_q.get("score", "N/A")}, 实体{kline_q.get("body_pct", 0):.3f}%, 影线比{kline_q.get("shadow_body_ratio", 0):.1f}')

                # 持仓分析
                holding = dt.get('holding_analysis', {})
                lines.append(f'- 持仓: {holding.get("holding_minutes", 0)}分钟 | MFE {holding.get("mfe_pct", 0):.1f}% | MAE {holding.get("mae_pct", 0):.1f}%')
                if holding.get('mfe_vs_actual'):
                    lines.append(f'- MFE捕获率: {holding["mfe_vs_actual"]:.1f}x')

                # 出场分析
                exit_a = dt.get('exit_analysis', {})
                lines.append(f'- 出场类型: {exit_a.get("exit_type", "N/A")}')
                if exit_a.get('post_exit_reversal_pct'):
                    lines.append(f'- 出场后反转: {exit_a["post_exit_reversal_pct"]:.2f}%')

                # 诊断
                diagnostics = dt.get('diagnostics', [])
                if diagnostics:
                    for d in diagnostics:
                        lines.append(f'- ⚠️ [{d["id"]}] {d["message"]}')

            lines.append('')

        # 五、风控回顾
        lines.append('## 五、风控回顾')
        sl = risk.get('stop_loss_analysis', {})
        lines.append(f'- **止损触发**: {sl.get("total_stop_loss", 0)}次 ({sl.get("stop_loss_rate", 0):.1f}%)')
        if sl.get('stop_loss_types'):
            for stype, count in sl['stop_loss_types'].items():
                lines.append(f'  - {stype}: {count}')
        lines.append(f'- **超时出场**: {sl.get("timeout_count", 0)}次')
        lines.append(f'- **止盈出场**: {sl.get("take_profit_count", 0)}次')

        streaks = risk.get('streak_analysis', {})
        if streaks:
            lines.append(f'- **最大连亏**: {streaks.get("max_consecutive_loss", 0)}次 (${streaks.get("max_loss_streak_pnl", 0):+,.0f})')
            lines.append(f'- **最大连胜**: {streaks.get("max_consecutive_win", 0)}次 (${streaks.get("max_win_streak_pnl", 0):+,.0f})')

        triggers = risk.get('risk_triggers', {})
        if triggers.get('daily_circuit_breaker'):
            lines.append(f'- **⚠️ 日熔断已触发**: 亏损{triggers["daily_loss_pct"]:.1f}%')
        lines.append('')

        # 五、执行质量
        lines.append('## 六、执行质量')
        if trade_list:
            slippage_data = [t.get('slippage', {}) for t in trade_list if t.get('slippage', {}).get('entry_bps') is not None]
            if slippage_data:
                avg_slip = sum(s['entry_bps'] for s in slippage_data) / len(slippage_data)
                lines.append(f'- **平均入场滑点**: {avg_slip:.1f} bps')
            else:
                lines.append('- 滑点数据不足')
        lines.append('')

        # 六、市场环境关联
        lines.append('## 七、市场环境关联')
        alignment = market.get('sentiment_alignment', {})
        if alignment.get('available'):
            lines.append(f'- **宏观情绪**: {alignment.get("macro_sentiment", "N/A")}')
            lines.append(f'- **策略方向**: {alignment.get("strategy_direction", "N/A")}')
            aligned_text = '✅ 一致' if alignment.get('aligned') else '❌ 不一致'
            lines.append(f'- **情绪匹配**: {aligned_text}')
            lines.append(f'- **WSS**: {alignment.get("wss", "N/A")}')
            if alignment.get('skew_summary'):
                lines.append(f'- **Skew摘要**: {alignment["skew_summary"][:100]}')

        vol = market.get('volatility_context', {})
        if vol:
            lines.append(f'- **波动水平**: {vol.get("estimated_volatility", "N/A")}')
        lines.append('')

        # 七、改进建议
        lines.append('## 八、改进建议')
        diagnostics = self._run_diagnostics(analysis)
        if diagnostics:
            for d in diagnostics:
                lines.append(f'- **[{d["id"]}]** {d["message"]}')
        else:
            lines.append('- 今日无异常，策略执行良好 ✅')
        lines.append('')

        # 八、累计统计
        lines.append('## 九、累计统计')
        rolling = perf.get('rolling_sharpe', {})
        if rolling and rolling.get('available'):
            lines.append(f'- **滚动夏普({rolling["period_days"]}日)**: {rolling["sharpe_ratio"]}')
            lines.append(f'- **日均收益**: {rolling["avg_daily_return_pct"]:.3f}%')

        risk_adj = perf.get('risk_adjusted', {})
        if risk_adj:
            lines.append(f'- **Calmar比率**: {risk_adj.get("calmar_ratio", "N/A")}')
            lines.append(f'- **收益/回撤比**: {risk_adj.get("return_to_drawdown", "N/A")}')

        return '\n'.join(lines)

    def build_summary_card(self, analysis: Dict[str, Any]) -> Dict:
        """生成飞书卡片摘要"""
        date = analysis.get('date', 'unknown')
        perf = analysis.get('performance', {}).get('core_metrics', {})
        diagnostics = self._run_diagnostics(analysis)

        pnl = perf.get('total_pnl_usd', 0)
        pnl_emoji = '📈' if pnl > 0 else '📉' if pnl < 0 else '➡️'

        card = {
            'title': f'📊 QQQ 复盘日报 | {date}',
            'sections': [
                {
                    'title': '绩效概览',
                    'fields': [
                        {'name': '总盈亏', 'value': f'{pnl_emoji} ${pnl:+,.2f}'},
                        {'name': '胜率', 'value': f'{perf.get("win_rate", 0):.1f}%'},
                        {'name': '交易数', 'value': str(perf.get('total_trades', 0))},
                        {'name': '盈亏比', 'value': str(perf.get('profit_factor', 'N/A'))},
                        {'name': '最大回撤', 'value': f'${perf.get("max_drawdown_usd", 0):,.2f}'},
                    ]
                },
            ]
        }

        if diagnostics:
            diag_text = '\n'.join(f'• [{d["id"]}] {d["message"][:50]}' for d in diagnostics[:3])
            card['sections'].append({
                'title': '改进建议',
                'content': diag_text,
            })

        return card

    def _run_diagnostics(self, analysis: Dict) -> List[Dict]:
        """运行自动诊断规则"""
        results = []
        trades = analysis.get('trades', {}).get('trades', [])
        risk = analysis.get('risk', {})
        signals = analysis.get('signals', {})
        perf = analysis.get('performance', {}).get('core_metrics', {})

        # 构建上下文
        ctx = {
            'max_consecutive_loss': risk.get('streak_analysis', {}).get('max_consecutive_loss', 0),
            'timeout_pct': 0,
            'session_stats': signals.get('session_distribution', {}),
        }

        # 计算超时占比
        exit_dist = analysis.get('trades', {}).get('summary', {}).get('exit_type_distribution', {})
        total_trades = perf.get('total_trades', 1)
        timeout_count = exit_dist.get('timeout', 0) + exit_dist.get('stage_timeout', 0)
        ctx['timeout_pct'] = timeout_count / total_trades * 100 if total_trades > 0 else 0

        # 运行规则
        for rule in self.DIAGNOSTIC_RULES:
            try:
                if rule['condition'](ctx):
                    results.append({
                        'id': rule['id'],
                        'message': rule['message'].format(**ctx),
                    })
            except (KeyError, ZeroDivisionError):
                pass

        return results
