"""
逐笔交易分析 - 入场质量、出场质量、执行滑点
"""
from datetime import datetime
from typing import Dict, List, Any, Optional


class TradeAnalyzer:
    """逐笔交易分析"""

    def analyze(self, trades: List[Dict], orders: List[Dict], settings: Dict) -> Dict[str, Any]:
        """
        分析所有交易的入场/出场质量。
        返回结构化分析结果。
        """
        if not trades:
            return {'total': 0, 'trades': [], 'summary': '无交易记录'}

        results = []
        for i, trade in enumerate(trades):
            analysis = self._analyze_single_trade(trade, orders, settings, i)
            results.append(analysis)

        # 汇总统计
        summary = self._compute_summary(results)

        return {
            'total': len(trades),
            'trades': results,
            'summary': summary,
        }

    def _analyze_single_trade(self, trade: Dict, orders: List[Dict],
                              settings: Dict, index: int) -> Dict:
        """分析单笔交易"""
        entry_price = trade.get('entry_price', 0)
        exit_price = trade.get('exit_price', 0)
        entry_opt = trade.get('entry_opt_price', 0)
        exit_opt = exit_price  # exit_price 在 records 中是期权价格
        pnl_pct = trade.get('pnl_pct', 0)
        pnl_usd = trade.get('pnl_usd', 0)
        direction = trade.get('dir', '')
        opt_symbol = trade.get('opt_symbol', '')
        exit_reason = trade.get('exit_reason', '')
        signal_reason = trade.get('reason', '')
        contracts = trade.get('contracts', 0)

        # 入场质量
        entry_quality = self._assess_entry_quality(trade, settings)

        # 出场质量
        exit_quality = self._assess_exit_quality(trade, exit_reason)

        # 滑点估算（从订单日志匹配）
        slippage = self._estimate_slippage(trade, orders)

        return {
            'index': index + 1,
            'time': trade.get('time', ''),
            'direction': direction,
            'signal_type': self._classify_signal(signal_reason),
            'opt_symbol': opt_symbol,
            'contracts': contracts,
            'entry_stock_price': entry_price,
            'entry_opt_price': entry_opt,
            'exit_opt_price': exit_opt,
            'pnl_pct': round(pnl_pct, 2),
            'pnl_usd': round(pnl_usd, 2),
            'exit_reason': exit_reason,
            'signal_reason': signal_reason,
            'entry_quality': entry_quality,
            'exit_quality': exit_quality,
            'slippage': slippage,
            'result': trade.get('result', 'win' if pnl_pct > 0 else 'lose'),
            'source': trade.get('_source', 'unknown'),
        }

    def _assess_entry_quality(self, trade: Dict, settings: Dict) -> Dict:
        """评估入场质量"""
        entry_price = trade.get('entry_price', 0)
        signal_reason = trade.get('reason', '')
        source = trade.get('_source', '')
        pnl_pct = trade.get('pnl_pct', 0)

        quality = {
            'score': 0,  # 0-100
            'issues': [],
            'highlights': [],
        }

        # broker对账交易的特殊评估
        if source == 'broker_reconcile':
            quality['highlights'].append('broker对账交易')
            # 基于盈亏评估入场质量
            if pnl_pct > 20:
                quality['score'] = 80
                quality['highlights'].append(f'盈利{pnl_pct:.1f}%，入场时机优秀')
            elif pnl_pct > 5:
                quality['score'] = 65
                quality['highlights'].append(f'盈利{pnl_pct:.1f}%，入场良好')
            elif pnl_pct > 0:
                quality['score'] = 50
            elif pnl_pct > -15:
                quality['score'] = 35
                quality['issues'].append(f'亏损{pnl_pct:.1f}%')
            else:
                quality['score'] = 20
                quality['issues'].append(f'大幅亏损{pnl_pct:.1f}%，需检查入场逻辑')
            return quality

        # 检查入场信号类型
        if '突破' in signal_reason:
            quality['highlights'].append('突破入场')
        elif '反转' in signal_reason or '衰竭' in signal_reason:
            quality['highlights'].append('反转入场')
        elif '回踩' in signal_reason:
            quality['highlights'].append('回踩入场')

        # 检查是否追高/追低
        if '追高' in signal_reason or '高位' in signal_reason:
            quality['issues'].append('可能存在追高风险')
            quality['score'] -= 15

        quality['score'] = max(0, min(100, 60 + quality['score']))
        return quality

    def _assess_exit_quality(self, trade: Dict, exit_reason: str) -> Dict:
        """评估出场质量"""
        pnl_pct = trade.get('pnl_pct', 0)

        quality = {
            'score': 0,
            'exit_type': 'unknown',
            'issues': [],
            'highlights': [],
        }

        # 分类出场类型
        if '止损' in exit_reason:
            quality['exit_type'] = 'stop_loss'
            quality['score'] = 40
        elif '止盈' in exit_reason or '快速止盈' in exit_reason:
            quality['exit_type'] = 'take_profit'
            quality['score'] = 90
            quality['highlights'].append('止盈出场')
        elif '超时' in exit_reason:
            quality['exit_type'] = 'timeout'
            quality['score'] = 50
            if pnl_pct > 0:
                quality['highlights'].append('超时但盈利')
            else:
                quality['issues'].append('超时亏损出场')
        elif '跟踪' in exit_reason:
            quality['exit_type'] = 'trailing'
            quality['score'] = 75
        elif 'broker对账' in exit_reason:
            quality['exit_type'] = 'broker_reconcile'
            quality['score'] = 60
        elif '阶段超时' in exit_reason:
            quality['exit_type'] = 'stage_timeout'
            quality['score'] = 45
            quality['issues'].append(f'阶段超时: {exit_reason}')
        else:
            quality['exit_type'] = 'other'
            quality['score'] = 55

        return quality

    def _estimate_slippage(self, trade: Dict, orders: List[Dict]) -> Dict:
        """估算执行滑点"""
        opt_symbol = trade.get('opt_symbol', '')
        entry_opt = trade.get('entry_opt_price', 0)

        slippage = {
            'entry_bps': None,
            'exit_bps': None,
            'order_delay_sec': None,
        }

        # 从订单日志中匹配
        matching_orders = [o for o in orders if o.get('symbol') == opt_symbol]

        if matching_orders and entry_opt > 0:
            # 找到第一个买入订单的成交价
            for o in matching_orders:
                if '买入' in o.get('direction', '') or o.get('direction') == 'buy':
                    fill_price_str = o.get('fill_price', '')
                    if fill_price_str:
                        try:
                            # 解析 "成交:36.0张 @1.93" 格式
                            if '@' in fill_price_str:
                                fill_price = float(fill_price_str.split('@')[-1])
                                slippage['entry_bps'] = round(
                                    (fill_price - entry_opt) / entry_opt * 10000, 1
                                )
                        except (ValueError, IndexError):
                            pass
                    break

        return slippage

    def _classify_signal(self, reason: str) -> str:
        """分类信号类型"""
        if not reason:
            return 'unknown'
        if '突破' in reason:
            return 'breakout'
        elif '反转' in reason or '衰竭' in reason:
            return 'reversal'
        elif '回踩' in reason:
            return 'pullback'
        elif '前置' in reason or 'pre_breakout' in reason:
            return 'pre_breakout'
        elif 'PA' in reason or 'pa' in reason.lower():
            return 'pa_strategy'
        elif '1DTE' in reason or '1dte' in reason.lower():
            return '1dte'
        else:
            return 'other'

    def _compute_summary(self, results: List[Dict]) -> Dict:
        """汇总统计"""
        if not results:
            return {}

        total = len(results)
        wins = sum(1 for r in results if r['pnl_pct'] > 0)
        losses = total - wins
        total_pnl = sum(r['pnl_usd'] for r in results)
        win_pnl = [r['pnl_usd'] for r in results if r['pnl_pct'] > 0]
        loss_pnl = [r['pnl_usd'] for r in results if r['pnl_pct'] <= 0]

        avg_win = sum(win_pnl) / len(win_pnl) if win_pnl else 0
        avg_loss = sum(loss_pnl) / len(loss_pnl) if loss_pnl else 0
        profit_factor = abs(avg_win / avg_loss) if avg_loss != 0 else float('inf')

        # 出场类型分布
        exit_types = {}
        for r in results:
            et = r.get('exit_quality', {}).get('exit_type', 'unknown')
            exit_types[et] = exit_types.get(et, 0) + 1

        # 信号类型分布
        signal_types = {}
        for r in results:
            st = r.get('signal_type', 'unknown')
            signal_types[st] = signal_types.get(st, 0) + 1

        # 最大连续亏损
        max_consecutive_loss = 0
        current_loss_streak = 0
        for r in results:
            if r['pnl_pct'] <= 0:
                current_loss_streak += 1
                max_consecutive_loss = max(max_consecutive_loss, current_loss_streak)
            else:
                current_loss_streak = 0

        return {
            'total_trades': total,
            'wins': wins,
            'losses': losses,
            'win_rate': round(wins / total * 100, 1) if total > 0 else 0,
            'total_pnl_usd': round(total_pnl, 2),
            'avg_win_usd': round(avg_win, 2),
            'avg_loss_usd': round(avg_loss, 2),
            'profit_factor': round(profit_factor, 2),
            'max_consecutive_loss': max_consecutive_loss,
            'exit_type_distribution': exit_types,
            'signal_type_distribution': signal_types,
            'best_trade': max(results, key=lambda r: r['pnl_usd']),
            'worst_trade': min(results, key=lambda r: r['pnl_usd']),
        }
