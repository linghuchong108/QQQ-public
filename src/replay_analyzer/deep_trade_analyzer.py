"""
深度交易分析器 - 对系统内完整记录的交易进行逐笔病理分析
"""
import json
import os
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Tuple


class DeepTradeAnalyzer:
    """系统内交易深度分析"""

    # 诊断规则库
    DIAGNOSTIC_RULES = [
        {
            'id': 'D1',
            'check': lambda ctx: ctx.get('entry_position_pct', 50) > 85 or ctx.get('entry_position_pct', 50) < 15,
            'message': '入场位置极端({entry_position_pct:.0f}%百分位)，建议检查该信号的价格位置过滤是否失效',
            'severity': 'warning'
        },
        {
            'id': 'D2',
            'check': lambda ctx: ctx.get('entry_shadow_body_ratio', 0) > 2 and ctx.get('entry_vol_ratio', 1) < 0.8,
            'message': '入场K线为长影线缩量(影线比{entry_shadow_body_ratio:.1f}, 量比{entry_vol_ratio:.1f})，疑似毛刺',
            'severity': 'warning'
        },
        {
            'id': 'D3',
            'check': lambda ctx: ctx.get('mae_exceeded_stop', False),
            'message': '止损执行存在滑点或延迟(MAE {mae_pct:.1f}% 超过止损线)，需优化订单类型或止损监控频率',
            'severity': 'critical'
        },
        {
            'id': 'D4',
            'check': lambda ctx: ctx.get('mfe_capture_ratio', 1) > 2.0,
            'message': '止盈过早，利润大幅回吐(MFE {mfe_pct:.1f}% vs 实际{actual_pnl_pct:.1f}%)，考虑放宽跟踪止盈',
            'severity': 'warning'
        },
        {
            'id': 'D5',
            'check': lambda ctx: ctx.get('post_exit_reversal_pct', 0) > 0.2,
            'message': '出场后5分钟内价格反向运动{post_exit_reversal_pct:.2f}%，可能是被短期波动震出',
            'severity': 'info'
        },
        {
            'id': 'D6',
            'check': lambda ctx: ctx.get('wss_misaligned', False) and ctx.get('actual_pnl_pct', 0) < 0,
            'message': '逆情绪交易(WSS方向:{wss_dir})且亏损，建议提高反向开仓阈值',
            'severity': 'warning'
        },
        {
            'id': 'D7',
            'check': lambda ctx: ctx.get('zero_score_dimensions'),
            'message': '信号评分中以下维度得0分: {zero_dims}，检查是否过于严格',
            'severity': 'info'
        },
        {
            'id': 'D8',
            'check': lambda ctx: ctx.get('mfe_pct', 0) < 15 and ctx.get('holding_minutes', 0) > 5,
            'message': '持仓期间从未触及止盈激活线(MFE仅{mfe_pct:.1f}%)，行情波动不足',
            'severity': 'info'
        },
    ]

    def __init__(self, base_dir: str, settings: Dict = None):
        self.base_dir = base_dir
        self.settings = settings or {}

    def analyze_trade(self, trade: Dict, klines: List[Dict],
                      orders: List[Dict], sentiment: Dict,
                      state_events: List[Dict]) -> Dict[str, Any]:
        """
        对单笔系统内交易进行深度分析。
        trade: 单笔交易记录
        klines: 当日1分钟K线列表
        orders: 当日订单日志
        sentiment: 宏观情绪数据
        state_events: 状态事件列表
        """
        result = {
            'trade_id': trade.get('opt_symbol', ''),
            'direction': trade.get('dir', ''),
            'signal_type': self._classify_signal(trade.get('reason', '')),
            'opt_symbol': trade.get('opt_symbol', ''),
        }

        # 1. 时间线重建
        result['timeline'] = self._rebuild_timeline(trade, orders, state_events)

        # 2. 入场质量深度分析
        result['entry_analysis'] = self._deep_entry_analysis(trade, klines, sentiment)

        # 3. 持仓过程回放 (MAE/MFE)
        result['holding_analysis'] = self._analyze_holding(trade, klines)

        # 4. 出场质量评估
        result['exit_analysis'] = self._deep_exit_analysis(trade, klines)

        # 5. 策略规则一致性校验
        result['rule_compliance'] = self._check_rule_compliance(trade)

        # 6. 市场环境适应性
        result['market_adaptation'] = self._analyze_market_adaptation(trade, sentiment)

        # 7. 综合评分
        result['health_score'] = self._compute_health_score(result)

        # 8. 诊断建议
        result['diagnostics'] = self._run_diagnostics(result, trade, sentiment)

        # 9. [Alpha v2] 入场百分位
        result['entry_percentile'] = self._calc_entry_percentile(trade, klines)

        # 10. [Alpha v2] MFE/MAE 捕获率
        result['mfe_mae_capture'] = self._calc_mfe_mae_capture(trade, klines)

        return result

    def analyze_system_trades(self, trades: List[Dict], klines: List[Dict],
                               orders: List[Dict], sentiment: Dict,
                               state_events: List[Dict]) -> Dict[str, Any]:
        """分析所有系统内交易"""
        system_trades = [t for t in trades if t.get('_source') != 'broker_reconcile']

        if not system_trades:
            return {
                'total_system_trades': 0,
                'message': '无系统内交易（全部为broker对账）',
                'trades': [],
            }

        results = []
        for trade in system_trades:
            analysis = self.analyze_trade(trade, klines, orders, sentiment, state_events)
            results.append(analysis)

        # 汇总
        health_scores = [r['health_score']['total'] for r in results]
        avg_health = sum(health_scores) / len(health_scores) if health_scores else 0

        # 高频问题汇总
        all_diagnostics = []
        for r in results:
            all_diagnostics.extend(r.get('diagnostics', []))
        issue_freq = {}
        for d in all_diagnostics:
            rid = d['id']
            issue_freq[rid] = issue_freq.get(rid, 0) + 1

        # [Alpha v2] 入场百分位统计
        entry_percentiles = [
            r.get('entry_percentile', {}).get('percentile', 50)
            for r in results if r.get('entry_percentile', {}).get('percentile') is not None
        ]
        avg_entry_percentile = sum(entry_percentiles) / len(entry_percentiles) if entry_percentiles else 0
        entry_pct_warning = avg_entry_percentile > self.settings.get('alpha_v2', {}).get(
            'entry_percentile_warning_threshold', 75.0
        )

        # [Alpha v2] MFE/MAE 捕获率统计
        mfe_captures = [
            r.get('mfe_mae_capture', {}).get('mfe_capture_ratio', 1.0)
            for r in results if r.get('mfe_mae_capture', {}).get('mfe_capture_ratio') is not None
        ]
        avg_mfe_capture = sum(mfe_captures) / len(mfe_captures) if mfe_captures else 0

        # [Alpha v2] 错失机会统计（在klines中扫描）
        missed_opps = self._detect_missed_opportunities(trades, klines)

        return {
            'total_system_trades': len(system_trades),
            'avg_health_score': round(avg_health, 1),
            'health_distribution': {
                'excellent': sum(1 for s in health_scores if s >= 85),
                'good': sum(1 for s in health_scores if 70 <= s < 85),
                'fair': sum(1 for s in health_scores if 50 <= s < 70),
                'poor': sum(1 for s in health_scores if s < 50),
            },
            'frequent_issues': dict(sorted(issue_freq.items(), key=lambda x: -x[1])),
            # [Alpha v2] 入场质量仪表盘
            'entry_quality_dashboard': {
                'avg_entry_percentile': round(avg_entry_percentile, 1),
                'entry_percentile_warning': entry_pct_warning,
                'warning_threshold': self.settings.get('alpha_v2', {}).get(
                    'entry_percentile_warning_threshold', 75.0
                ),
                'avg_mfe_capture_ratio': round(avg_mfe_capture, 2),
                'mfe_capture_warning': avg_mfe_capture > 2.0,
                'missed_opportunities': missed_opps,
            },
            'trades': results,
        }

    def _rebuild_timeline(self, trade: Dict, orders: List[Dict],
                          events: List[Dict]) -> Dict:
        """重建交易时间线"""
        entry_time = trade.get('entry_time')
        exit_time = trade.get('exit_time')
        opt_symbol = trade.get('opt_symbol', '')

        timeline = {
            'T0_signal': None,
            'T1_order_submitted': None,
            'T2_order_filled': None,
            'T3_exit_trigger': None,
            'T4_exit_filled': None,
            'signal_to_fill_sec': None,
            'execution_delay_risk': False,
        }

        # 从订单日志匹配
        matching_orders = [o for o in orders if o.get('symbol') == opt_symbol]
        for o in matching_orders:
            ts = o.get('timestamp', '')
            status = o.get('status', '')
            if 'submitted' in status:
                timeline['T1_order_submitted'] = ts
            elif 'filled' in status:
                timeline['T2_order_filled'] = ts

        # 从事件匹配信号触发时间
        for evt in events:
            msg = evt.get('msg', '')
            if opt_symbol in msg or '信号' in msg:
                if not timeline['T0_signal']:
                    timeline['T0_signal'] = evt.get('time', '')

        # 计算延迟
        if timeline['T0_signal'] and timeline['T2_order_filled']:
            try:
                t0 = self._parse_time(timeline['T0_signal'])
                t2 = self._parse_time(timeline['T2_order_filled'])
                if t0 and t2:
                    delay = (t2 - t0).total_seconds()
                    timeline['signal_to_fill_sec'] = round(delay, 1)
                    timeline['execution_delay_risk'] = delay > 3
            except Exception:
                pass

        return timeline

    def _deep_entry_analysis(self, trade: Dict, klines: List[Dict],
                              sentiment: Dict) -> Dict:
        """入场质量深度分析"""
        entry_price = trade.get('entry_price', 0)
        direction = trade.get('dir', '')
        reason = trade.get('reason', '')

        analysis = {
            'entry_position_pct': None,
            'entry_vs_vwap': None,
            'entry_kline_quality': None,
            'pre_entry_behavior': None,
            'post_entry_path': None,
            'signal_score_detail': None,
        }

        if not klines or entry_price <= 0:
            return analysis

        # 计算日内位置百分位
        all_highs = [k.get('high', 0) for k in klines if k.get('high', 0) > 0]
        all_lows = [k.get('low', 0) for k in klines if k.get('low', 0) > 0]

        if all_highs and all_lows:
            day_high = max(all_highs)
            day_low = min(all_lows)
            if day_high > day_low:
                analysis['entry_position_pct'] = round(
                    (entry_price - day_low) / (day_high - day_low) * 100, 1
                )

        # 入场K线质量
        entry_kline = self._find_kline_at_time(klines, trade.get('entry_time'))
        if entry_kline:
            analysis['entry_kline_quality'] = self._evaluate_kline_quality(entry_kline)

        # 入场前价格行为（前3根K线）
        entry_idx = self._find_kline_index(klines, trade.get('entry_time'))
        if entry_idx is not None and entry_idx >= 3:
            prev_3 = klines[entry_idx-3:entry_idx]
            analysis['pre_entry_behavior'] = self._analyze_price_behavior(prev_3)

        # 入场后价格路径（1/3/5分钟）
        if entry_idx is not None:
            post_klines = klines[entry_idx+1:entry_idx+6]
            if post_klines:
                analysis['post_entry_path'] = {
                    f'+{i+1}min': round(
                        (k.get('close', 0) - entry_price) / entry_price * 100, 3
                    ) if entry_price > 0 else 0
                    for i, k in enumerate(post_klines)
                }

        # 入场与VWAP关系（简化：用当日均价估算）
        if all_highs and all_lows:
            avg_price = (sum(all_highs) + sum(all_lows)) / (len(all_highs) + len(all_lows))
            if avg_price > 0:
                vwap_dev = (entry_price - avg_price) / avg_price * 100
                is_good = (direction == 'call' and vwap_dev < 0) or \
                          (direction == 'put' and vwap_dev > 0)
                analysis['entry_vs_vwap'] = {
                    'deviation_pct': round(vwap_dev, 3),
                    'favorable': is_good,
                }

        # 从reason中提取信号评分
        analysis['signal_score_detail'] = self._extract_signal_score(reason)

        return analysis

    def _analyze_holding(self, trade: Dict, klines: List[Dict]) -> Dict:
        """持仓过程回放：MAE/MFE分析"""
        entry_price = trade.get('entry_price', 0)
        entry_opt = trade.get('entry_opt_price', 0)
        exit_opt = trade.get('exit_price', 0)
        direction = trade.get('dir', '')
        pnl_pct = trade.get('pnl_pct', 0)

        result = {
            'mfe_pct': 0,
            'mae_pct': 0,
            'mfe_time': None,
            'mae_time': None,
            'mfe_vs_actual': None,
            'mae_exceeded_stop': False,
            'holding_minutes': 0,
            'pnl_curve': [],
        }

        if not klines or entry_price <= 0:
            return result

        entry_idx = self._find_kline_index(klines, trade.get('entry_time'))
        exit_idx = self._find_kline_index(klines, trade.get('exit_time'))

        if entry_idx is None:
            return result

        if exit_idx is None:
            exit_idx = min(entry_idx + 30, len(klines) - 1)

        # 逐K线估算期权价格变化
        holding_klines = klines[entry_idx:exit_idx+1]
        result['holding_minutes'] = len(holding_klines)

        mfe = 0
        mae = 0
        mfe_time = None
        mae_time = None

        for i, k in enumerate(holding_klines):
            # 估算期权价格变化（基于正股变化 * 简化delta）
            stock_change_pct = (k.get('close', entry_price) - entry_price) / entry_price * 100
            if direction == 'put':
                stock_change_pct = -stock_change_pct

            # 简化期权盈亏估算（假设delta约0.5，杠杆约5-10倍）
            est_opt_change = stock_change_pct * 5  # 简化杠杆

            if entry_opt > 0:
                est_pnl_pct = est_opt_change
            else:
                est_pnl_pct = 0

            if est_pnl_pct > mfe:
                mfe = est_pnl_pct
                mfe_time = k.get('time', '')
            if est_pnl_pct < mae:
                mae = est_pnl_pct
                mae_time = k.get('time', '')

            result['pnl_curve'].append({
                'time': k.get('time', ''),
                'est_pnl_pct': round(est_pnl_pct, 2),
                'stock_price': k.get('close', 0),
            })

        result['mfe_pct'] = round(mfe, 2)
        result['mae_pct'] = round(mae, 2)
        result['mfe_time'] = mfe_time
        result['mae_time'] = mae_time

        # MFE捕获率
        if mfe > 0 and pnl_pct > 0:
            result['mfe_vs_actual'] = round(mfe / pnl_pct, 2) if pnl_pct > 0 else None

        # MAE是否超过止损线
        sl_pct = self.settings.get('risk', {}).get('sl', 0.25) * 100
        result['mae_exceeded_stop'] = abs(mae) > sl_pct + 5

        return result

    def _deep_exit_analysis(self, trade: Dict, klines: List[Dict]) -> Dict:
        """出场质量评估"""
        exit_reason = trade.get('exit_reason', '')
        exit_time = trade.get('exit_time', '')
        pnl_pct = trade.get('pnl_pct', 0)

        analysis = {
            'exit_type': self._classify_exit_type(exit_reason),
            'exit_reason_detail': exit_reason,
            'post_exit_reversal_pct': None,
            'exit_kline_quality': None,
        }

        # 出场后价格反转检查（出场后5分钟）
        exit_idx = self._find_kline_index(klines, exit_time)
        if exit_idx is not None and exit_idx + 5 < len(klines):
            exit_price = klines[exit_idx].get('close', 0)
            after_5 = klines[exit_idx + 5].get('close', 0)
            if exit_price > 0:
                reversal = (after_5 - exit_price) / exit_price * 100
                analysis['post_exit_reversal_pct'] = round(abs(reversal), 3)

        # 出场K线特征
        exit_kline = self._find_kline_at_time(klines, exit_time)
        if exit_kline:
            analysis['exit_kline_quality'] = self._evaluate_kline_quality(exit_kline)

        return analysis

    def _check_rule_compliance(self, trade: Dict) -> Dict:
        """策略规则一致性校验"""
        exit_reason = trade.get('exit_reason', '')
        pnl_pct = trade.get('pnl_pct', 0)

        checks = {
            'stop_loss_compliant': True,
            'timeout_compliant': True,
            'take_profit_compliant': True,
            'issues': [],
        }

        # 检查止损规则
        if '止损' in exit_reason:
            sl_pct = self.settings.get('risk', {}).get('sl', 0.25) * 100
            if abs(pnl_pct) > sl_pct + 10:
                checks['stop_loss_compliant'] = False
                checks['issues'].append(
                    f'止损滑点过大: 实际{pnl_pct:.1f}% vs 设置{sl_pct:.0f}%'
                )

        # 检查超时规则
        if '超时' in exit_reason:
            # 提取持仓时间
            try:
                time_part = exit_reason.split('min')[0].split('(')[-1]
                minutes = float(time_part)
                s1 = self.settings.get('risk', {}).get('timeout_stage1_bars', 6)
                if minutes < s1 - 1:
                    checks['timeout_compliant'] = False
                    checks['issues'].append(
                        f'超时触发过早: {minutes:.0f}min < 设置{s1}min'
                    )
            except (ValueError, IndexError):
                pass

        return checks

    def _analyze_market_adaptation(self, trade: Dict, sentiment: Dict) -> Dict:
        """市场环境适应性分析"""
        direction = trade.get('dir', '')
        pnl_pct = trade.get('pnl_pct', 0)

        result = {
            'wss_aligned': None,
            'wss_direction': None,
            'pcr_signal': None,
            'volatility_environment': None,
        }

        if not sentiment:
            return result

        indicators = sentiment.get('indicators', {})
        wss = indicators.get('weighted_volume_pcr', 1.0)
        pcr = indicators.get('weighted_volume_pcr', 1.0)

        # WSS方向判断
        if wss < 0.8:
            wss_dir = 'bullish'
        elif wss > 1.2:
            wss_dir = 'bearish'
        else:
            wss_dir = 'neutral'

        result['wss_direction'] = wss_dir
        result['wss_aligned'] = (wss_dir == 'bullish' and direction == 'call') or \
                                 (wss_dir == 'bearish' and direction == 'put')

        # PCR信号
        if pcr < 0.7:
            result['pcr_signal'] = 'bullish'
        elif pcr > 1.2:
            result['pcr_signal'] = 'bearish'
        else:
            result['pcr_signal'] = 'neutral'

        return result

    def _compute_health_score(self, analysis: Dict) -> Dict:
        """计算交易健康度评分（总分100）"""
        scores = {}

        # 1. 入场位置合理性 (20分)
        entry_pos = analysis.get('entry_analysis', {}).get('entry_position_pct')
        if entry_pos is None:
            scores['entry_position'] = 10
        elif 20 <= entry_pos <= 80:
            scores['entry_position'] = 20
        elif 15 <= entry_pos <= 85:
            scores['entry_position'] = 12
        else:
            scores['entry_position'] = 5

        # 2. 入场K线质量 (15分)
        kline_q = analysis.get('entry_analysis', {}).get('entry_kline_quality', {})
        if kline_q:
            kline_score = kline_q.get('score', 50)
            scores['entry_kline'] = round(kline_score / 100 * 15)
        else:
            scores['entry_kline'] = 8  # 无数据给中间分

        # 3. 信号评分一致性 (15分)
        signal_detail = analysis.get('entry_analysis', {}).get('signal_score_detail', {})
        if signal_detail and signal_detail.get('available'):
            avg_dim = signal_detail.get('avg_dimension_score', 50)
            scores['signal_consistency'] = round(avg_dim / 100 * 15)
        else:
            scores['signal_consistency'] = 8

        # 4. MAE控制 (20分)
        mae = abs(analysis.get('holding_analysis', {}).get('mae_pct', 0))
        if mae < 10:
            scores['mae_control'] = 20
        elif mae < 20:
            scores['mae_control'] = 15
        elif mae < 30:
            scores['mae_control'] = 10
        else:
            scores['mae_control'] = 5

        # 5. MFE捕获率 (15分)
        mfe_capture = analysis.get('holding_analysis', {}).get('mfe_vs_actual')
        if mfe_capture is None:
            scores['mfe_capture'] = 8
        elif mfe_capture < 1.5:
            scores['mfe_capture'] = 15
        elif mfe_capture < 2.0:
            scores['mfe_capture'] = 10
        else:
            scores['mfe_capture'] = 5

        # 6. 出场效率 (15分)
        post_reversal = analysis.get('exit_analysis', {}).get('post_exit_reversal_pct')
        if post_reversal is None:
            scores['exit_efficiency'] = 8
        elif post_reversal < 0.1:
            scores['exit_efficiency'] = 15
        elif post_reversal < 0.3:
            scores['exit_efficiency'] = 10
        else:
            scores['exit_efficiency'] = 5

        total = sum(scores.values())
        return {
            'total': total,
            'breakdown': scores,
            'grade': 'A' if total >= 85 else 'B' if total >= 70 else 'C' if total >= 50 else 'D',
        }

    def _run_diagnostics(self, analysis: Dict, trade: Dict,
                          sentiment: Dict) -> List[Dict]:
        """运行诊断规则"""
        results = []
        direction = trade.get('dir', '')
        pnl_pct = trade.get('pnl_pct', 0)
        holding = analysis.get('holding_analysis', {})

        # 构建诊断上下文
        entry_analysis = analysis.get('entry_analysis', {})
        kline_quality = entry_analysis.get('entry_kline_quality') or {}
        ctx = {
            'entry_position_pct': entry_analysis.get('entry_position_pct') or 50,
            'entry_shadow_body_ratio': kline_quality.get('shadow_body_ratio', 0),
            'entry_vol_ratio': kline_quality.get('vol_ratio', 1),
            'mae_exceeded_stop': holding.get('mae_exceeded_stop', False),
            'mae_pct': holding.get('mae_pct', 0),
            'mfe_pct': holding.get('mfe_pct', 0),
            'mfe_vs_actual': holding.get('mfe_vs_actual'),
            'mfe_capture_ratio': holding.get('mfe_vs_actual', 1) or 1,
            'actual_pnl_pct': pnl_pct,
            'post_exit_reversal_pct': analysis.get('exit_analysis', {}).get('post_exit_reversal_pct', 0),
            'holding_minutes': holding.get('holding_minutes', 0),
            'zero_score_dimensions': (entry_analysis.get('signal_score_detail') or {}).get('zero_dimensions', []),
            'zero_dims': ', '.join((entry_analysis.get('signal_score_detail') or {}).get('zero_dimensions', [])),
        }

        # WSS对齐检查
        market = analysis.get('market_adaptation', {})
        ctx['wss_misaligned'] = market.get('wss_aligned') is False
        ctx['wss_dir'] = market.get('wss_direction', 'unknown')

        # 运行规则
        for rule in self.DIAGNOSTIC_RULES:
            try:
                if rule['check'](ctx):
                    msg = rule['message'].format(**ctx)
                    results.append({
                        'id': rule['id'],
                        'message': msg,
                        'severity': rule['severity'],
                    })
            except (KeyError, ZeroDivisionError, TypeError):
                pass

        return results

    # ===== [Alpha v2] 入场质量仪表盘 =====

    def _calc_entry_percentile(self, trade: Dict, klines: List[Dict]) -> Dict:
        """
        计算入场百分位：入场价格在"该笔交易信号发出前10根K线
        最高价与最低价区间"的百分位。

        理想入场应在 40%-60%（中段）；
        若 > 75%，说明系统持续追高，策略失败。
        """
        entry_price = trade.get('entry_price', 0)
        entry_time = trade.get('entry_time')

        if entry_price <= 0 or not klines:
            return {'percentile': None, 'diagnosis': '数据不足'}

        entry_idx = self._find_kline_index(klines, entry_time)
        if entry_idx is None:
            return {'percentile': None, 'diagnosis': '无法定位入场K线'}

        # 取入场前10根K线（不包含当前K线）
        lookback = 10
        start_idx = max(0, entry_idx - lookback)
        pre_klines = klines[start_idx:entry_idx]

        if len(pre_klines) < 2:
            return {'percentile': None, 'diagnosis': f'入场前K线不足({len(pre_klines)}<2)'}

        pre_high = max(k.get('high', 0) for k in pre_klines)
        pre_low = min(k.get('low', 0) for k in pre_klines)

        if pre_high <= pre_low:
            return {'percentile': None, 'diagnosis': '区间无效'}

        percentile = (entry_price - pre_low) / (pre_high - pre_low) * 100.0

        # 诊断
        if percentile > 75:
            diag = '⚠️ 追高入场(>75%) — 买在尾巴'
        elif percentile < 25:
            diag = '⚠️ 追低入场(<25%) — 恐慌接飞刀'
        elif 40 <= percentile <= 60:
            diag = '✅ 理想入场(40-60%)'
        else:
            diag = '⚠️ 边缘入场'

        return {
            'percentile': round(percentile, 1),
            'pre_high': round(pre_high, 2),
            'pre_low': round(pre_low, 2),
            'entry_price': round(entry_price, 2),
            'diagnosis': diag,
            'lookback_bars': len(pre_klines),
        }

    def _calc_mfe_mae_capture(self, trade: Dict, klines: List[Dict]) -> Dict:
        """
        计算 MFE/MAE 捕获率：
        实际止盈点占该笔交易期间最大可能盈利（MFE）的比例。

        若 < 30%，说明入场太晚，吃到的全是鱼尾。
        """
        entry_price = trade.get('entry_price', 0)
        pnl_pct = trade.get('pnl_pct', 0)
        direction = trade.get('dir', '')

        result = {
            'mfe_capture_ratio': None,
            'mfe_pct': 0,
            'actual_pnl_pct': pnl_pct,
            'diagnosis': '数据不足',
        }

        if entry_price <= 0 or not klines:
            return result

        entry_idx = self._find_kline_index(klines, trade.get('entry_time'))
        exit_idx = self._find_kline_index(klines, trade.get('exit_time'))

        if entry_idx is None:
            return result
        if exit_idx is None:
            exit_idx = min(entry_idx + 30, len(klines) - 1)

        holding_klines = klines[entry_idx:exit_idx + 1]
        if len(holding_klines) < 1:
            return result

        # 计算MFE（最大有利偏移）
        mfe_pct = 0
        for k in holding_klines:
            price = k.get('close', entry_price)
            if direction == 'call':
                gain = (price - entry_price) / entry_price * 100
            else:
                gain = (entry_price - price) / entry_price * 100
            if gain > mfe_pct:
                mfe_pct = gain

        result['mfe_pct'] = round(mfe_pct, 2)

        if mfe_pct > 0 and pnl_pct != 0:
            # 捕获率 = 实际盈利 / MFE (正数说明盈利)
            if pnl_pct > 0:
                ratio = pnl_pct / mfe_pct
                result['mfe_capture_ratio'] = round(ratio, 2)
                if ratio > 0.8:
                    result['diagnosis'] = f'✅ 捕获充分({ratio*100:.0f}%)'
                elif ratio > 0.5:
                    result['diagnosis'] = f'⚠️ 捕获一般({ratio*100:.0f}%)'
                elif ratio > 0.3:
                    result['diagnosis'] = f'⚠️ 捕获偏低({ratio*100:.0f}%) — 吃了鱼尾'
                else:
                    result['diagnosis'] = f'❌ 捕获极低({ratio*100:.0f}%) — 入场太晚!!!'
            else:
                result['mfe_capture_ratio'] = None
                result['diagnosis'] = f'亏损交易，MFE={mfe_pct:.1f}%'
        elif mfe_pct <= 0:
            result['diagnosis'] = '无有利偏移（方向完全错误）'

        return result

    def _detect_missed_opportunities(self,
                                      trades: List[Dict],
                                      klines: List[Dict]) -> Dict:
        """
        检测错失机会：当价格在N分钟内涨幅 > 阈值%，但系统未开仓。

        用于动态调整 Compression_Score 阈值。
        若错失过多 → 压缩阈值设得太高，需下调。
        """
        cfg = self.settings.get('alpha_v2', {})
        window_min = cfg.get('missed_opportunity_window_min', 5)
        threshold_pct = cfg.get('missed_opportunity_threshold_pct', 0.003)

        if not klines:
            return {'count': 0, 'detail': '无K线数据'}

        # 获取所有开仓时间
        entry_times = set()
        for t in trades:
            et = t.get('entry_time')
            if et:
                entry_times.add(self._time_to_str(et)[:16] if self._time_to_str(et) else '')

        missed = []
        for i in range(len(klines) - window_min):
            start_price = klines[i].get('close', 0)
            end_price = klines[i + window_min].get('close', 0)
            if start_price <= 0:
                continue

            change = abs(end_price - start_price) / start_price
            if change >= threshold_pct:
                # 检查这个时段内是否有开仓
                start_time = self._time_to_str(klines[i].get('time', ''))
                end_time = self._time_to_str(klines[i + window_min].get('time', ''))

                # 简化：检查起始时间附近是否有开仓
                has_entry = any(
                    et and start_time and et[:14] == start_time[:14]
                    for et in entry_times
                ) if start_time else False

                if not has_entry:
                    direction = 'up' if end_price > start_price else 'down'
                    missed.append({
                        'time': start_time or str(i),
                        'direction': direction,
                        'change_pct': round(change * 100, 3),
                        'start_price': round(start_price, 2),
                        'end_price': round(end_price, 2),
                    })

        return {
            'count': len(missed),
            'window_min': window_min,
            'threshold_pct': threshold_pct,
            'details': missed[:10],  # 最多10条
            'diagnosis': (
                '⚠️ 压缩阈值可能过高' if len(missed) > 5
                else '✅ 压缩阈值合理' if len(missed) <= 2
                else '📊 可接受'
            ),
        }

    # ===== 辅助方法 =====

    def _find_kline_at_time(self, klines: List[Dict], target_time) -> Optional[Dict]:
        """查找指定时间的K线"""
        if not target_time or not klines:
            return None
        target_str = self._time_to_str(target_time)
        for k in klines:
            k_time = self._time_to_str(k.get('time', ''))
            if k_time and target_str and k_time[:16] == target_str[:16]:
                return k
        return None

    def _find_kline_index(self, klines: List[Dict], target_time) -> Optional[int]:
        """查找指定时间的K线索引"""
        if not target_time or not klines:
            return None
        target_str = self._time_to_str(target_time)
        for i, k in enumerate(klines):
            k_time = self._time_to_str(k.get('time', ''))
            if k_time and target_str and k_time[:16] == target_str[:16]:
                return i
        return None

    def _evaluate_kline_quality(self, kline: Dict) -> Dict:
        """评估K线质量"""
        o = kline.get('open', 0)
        h = kline.get('high', 0)
        l = kline.get('low', 0)
        c = kline.get('close', 0)
        vol = kline.get('volume', 0)

        if o <= 0 or h <= 0 or l <= 0 or c <= 0:
            return {'score': 50, 'reason': '数据不足'}

        body = abs(c - o)
        total_range = h - l
        upper_shadow = h - max(o, c)
        lower_shadow = min(o, c) - l

        body_pct = body / o * 100 if o > 0 else 0
        shadow_body_ratio = (upper_shadow + lower_shadow) / body if body > 0 else 999

        # 评分
        score = 60
        issues = []
        highlights = []

        if body_pct > 0.05:
            score += 15
            highlights.append(f'实体{body_pct:.3f}%')
        elif body_pct < 0.02:
            score -= 10
            issues.append(f'实体过小{body_pct:.3f}%')

        if shadow_body_ratio < 1.5:
            score += 10
        elif shadow_body_ratio > 3:
            score -= 15
            issues.append(f'长影线{shadow_body_ratio:.1f}')

        return {
            'score': max(0, min(100, score)),
            'body_pct': round(body_pct, 4),
            'shadow_body_ratio': round(shadow_body_ratio, 2),
            'vol_ratio': round(vol / 1000, 1) if vol > 0 else 0,
            'issues': issues,
            'highlights': highlights,
        }

    def _analyze_price_behavior(self, klines: List[Dict]) -> Dict:
        """分析K线序列的价格行为"""
        if not klines:
            return {}

        bull_count = sum(1 for k in klines if k.get('close', 0) >= k.get('open', 0))
        bear_count = len(klines) - bull_count

        return {
            'bull_candles': bull_count,
            'bear_candles': bear_count,
            'trend': 'bullish' if bull_count > bear_count else 'bearish' if bear_count > bull_count else 'neutral',
        }

    def _extract_signal_score(self, reason: str) -> Dict:
        """从reason中提取信号评分"""
        if not reason:
            return {'available': False}

        # 尝试提取评分
        if '评分' in reason:
            try:
                score_part = reason.split('评分')[1].split(')')[0].split('|')[0].strip()
                score = float(score_part)
                return {
                    'available': True,
                    'total_score': score,
                    'avg_dimension_score': score,
                    'zero_dimensions': [],
                }
            except (ValueError, IndexError):
                pass

        return {'available': False}

    def _classify_signal(self, reason: str) -> str:
        if not reason:
            return 'unknown'
        if '突破' in reason:
            return 'breakout'
        elif '反转' in reason or '衰竭' in reason:
            return 'reversal'
        elif 'PA' in reason or 'pa' in reason.lower():
            return 'pa_strategy'
        return 'other'

    def _classify_exit_type(self, reason: str) -> str:
        if not reason:
            return 'unknown'
        if '快速止盈' in reason:
            return 'fast_take_profit'
        elif '止盈' in reason:
            return 'take_profit'
        elif '止损' in reason:
            return 'stop_loss'
        elif '超时' in reason:
            return 'timeout'
        elif '跟踪' in reason:
            return 'trailing'
        return 'other'

    def _time_to_str(self, t) -> Optional[str]:
        """统一时间格式为字符串"""
        if isinstance(t, datetime):
            return t.strftime('%Y-%m-%d %H:%M:%S')
        return str(t) if t else None

    def _parse_time(self, time_str: str) -> Optional[datetime]:
        """解析时间字符串"""
        for fmt in ['%Y-%m-%d %H:%M:%S', '%H:%M:%S', '%H:%M']:
            try:
                return datetime.strptime(str(time_str), fmt)
            except ValueError:
                continue
        return None
