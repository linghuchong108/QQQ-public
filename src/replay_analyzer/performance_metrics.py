"""
绩效指标计算 - 夏普、回撤、胜率、盈亏比等
"""
import math
from typing import Dict, List, Any
from datetime import datetime


class PerformanceMetrics:
    """绩效指标计算"""

    def calculate(self, trades: List[Dict], settings: Dict,
                  historical_daily: List[Dict] = None) -> Dict[str, Any]:
        """计算完整绩效指标"""
        if not trades:
            return {'total': 0, 'summary': '无交易记录'}

        return {
            'core_metrics': self._compute_core_metrics(trades, settings),
            'by_signal_type': self._compute_by_signal_type(trades),
            'by_direction': self._compute_by_direction(trades),
            'rolling_sharpe': self._compute_rolling_sharpe(historical_daily) if historical_daily else None,
            'risk_adjusted': self._compute_risk_adjusted(trades, settings),
        }

    def _compute_core_metrics(self, trades: List[Dict], settings: Dict) -> Dict:
        """核心绩效指标"""
        capital = settings.get('risk', {}).get('capital', 100000)
        total = len(trades)
        wins = [t for t in trades if t.get('pnl_pct', 0) > 0]
        losses = [t for t in trades if t.get('pnl_pct', 0) <= 0]

        total_pnl = sum(t.get('pnl_usd', 0) for t in trades)
        total_return_pct = total_pnl / capital * 100 if capital > 0 else 0

        win_rate = len(wins) / total * 100 if total > 0 else 0
        avg_win = sum(t.get('pnl_usd', 0) for t in wins) / len(wins) if wins else 0
        avg_loss = sum(t.get('pnl_usd', 0) for t in losses) / len(losses) if losses else 0
        profit_factor = abs(avg_win / avg_loss) if avg_loss != 0 else float('inf')

        # 最大回撤（日内）
        max_dd = self._compute_max_drawdown(trades)

        # 期望值
        expectancy = (win_rate / 100 * avg_win) + ((1 - win_rate / 100) * avg_loss)

        return {
            'total_trades': total,
            'wins': len(wins),
            'losses': len(losses),
            'win_rate': round(win_rate, 1),
            'total_pnl_usd': round(total_pnl, 2),
            'total_return_pct': round(total_return_pct, 2),
            'avg_win_usd': round(avg_win, 2),
            'avg_loss_usd': round(avg_loss, 2),
            'profit_factor': round(profit_factor, 2) if profit_factor != float('inf') else 'INF',
            'expectancy_usd': round(expectancy, 2),
            'max_drawdown_usd': round(max_dd, 2),
            'best_trade_usd': round(max(t.get('pnl_usd', 0) for t in trades), 2),
            'worst_trade_usd': round(min(t.get('pnl_usd', 0) for t in trades), 2),
            'total_contracts': sum(t.get('contracts', 0) for t in trades),
        }

    def _compute_max_drawdown(self, trades: List[Dict]) -> float:
        """计算最大回撤"""
        cumulative = 0
        peak = 0
        max_dd = 0
        for t in trades:
            cumulative += t.get('pnl_usd', 0)
            peak = max(peak, cumulative)
            dd = peak - cumulative
            max_dd = max(max_dd, dd)
        return max_dd

    def _compute_by_signal_type(self, trades: List[Dict]) -> Dict:
        """按信号类型分组统计"""
        groups = {}
        for t in trades:
            reason = t.get('reason', '')
            sig_type = self._classify_signal(reason)
            if sig_type not in groups:
                groups[sig_type] = {'count': 0, 'wins': 0, 'pnl': 0, 'contracts': 0}
            groups[sig_type]['count'] += 1
            groups[sig_type]['pnl'] += t.get('pnl_usd', 0)
            groups[sig_type]['contracts'] += t.get('contracts', 0)
            if t.get('pnl_pct', 0) > 0:
                groups[sig_type]['wins'] += 1

        # 计算胜率
        for g in groups.values():
            g['win_rate'] = round(g['wins'] / g['count'] * 100, 1) if g['count'] > 0 else 0
            g['pnl'] = round(g['pnl'], 2)

        return groups

    def _compute_by_direction(self, trades: List[Dict]) -> Dict:
        """按方向分组统计"""
        groups = {'call': {'count': 0, 'wins': 0, 'pnl': 0},
                  'put': {'count': 0, 'wins': 0, 'pnl': 0}}
        for t in trades:
            d = t.get('dir', 'unknown')
            if d not in groups:
                groups[d] = {'count': 0, 'wins': 0, 'pnl': 0}
            groups[d]['count'] += 1
            groups[d]['pnl'] += t.get('pnl_usd', 0)
            if t.get('pnl_pct', 0) > 0:
                groups[d]['wins'] += 1

        for g in groups.values():
            g['win_rate'] = round(g['wins'] / g['count'] * 100, 1) if g['count'] > 0 else 0
            g['pnl'] = round(g['pnl'], 2)

        return groups

    def _compute_rolling_sharpe(self, daily_records: List[Dict]) -> Dict:
        """滚动夏普比率（最近20个交易日）"""
        if not daily_records or len(daily_records) < 5:
            return {'available': False, 'message': '交易日不足'}

        recent = daily_records[-20:]
        returns = [d.get('pnl', 0) / 100000 for d in recent]  # 简化收益率

        avg_return = sum(returns) / len(returns)
        variance = sum((r - avg_return) ** 2 for r in returns) / len(returns)
        std_dev = math.sqrt(variance) if variance > 0 else 0

        # 年化夏普（假设252个交易日）
        sharpe = (avg_return * 252) / (std_dev * math.sqrt(252)) if std_dev > 0 else 0

        return {
            'available': True,
            'period_days': len(recent),
            'sharpe_ratio': round(sharpe, 2),
            'avg_daily_return_pct': round(avg_return * 100, 3),
            'daily_std_dev_pct': round(std_dev * 100, 3),
        }

    def _compute_risk_adjusted(self, trades: List[Dict], settings: Dict) -> Dict:
        """风险调整后指标"""
        capital = settings.get('risk', {}).get('capital', 100000)
        total_pnl = sum(t.get('pnl_usd', 0) for t in trades)
        max_dd = self._compute_max_drawdown(trades)

        # Calmar ratio = 年化收益 / 最大回撤
        annual_return = total_pnl / capital * 252  # 简化年化
        calmar = annual_return / (max_dd / capital) if max_dd > 0 else float('inf')

        # 收益/风险比
        avg_win = sum(t.get('pnl_usd', 0) for t in trades if t.get('pnl_pct', 0) > 0)
        avg_loss = abs(sum(t.get('pnl_usd', 0) for t in trades if t.get('pnl_pct', 0) <= 0))
        gain_loss_ratio = avg_win / avg_loss if avg_loss > 0 else float('inf')

        return {
            'calmar_ratio': round(calmar, 2) if calmar != float('inf') else 'INF',
            'gain_loss_ratio': round(gain_loss_ratio, 2) if gain_loss_ratio != float('inf') else 'INF',
            'return_to_drawdown': round(total_pnl / max_dd, 2) if max_dd > 0 else 'INF',
        }

    @staticmethod
    def _classify_signal(reason: str) -> str:
        if not reason:
            return 'unknown'
        if '突破' in reason:
            return 'breakout'
        elif '反转' in reason or '衰竭' in reason:
            return 'reversal'
        elif 'PA' in reason:
            return 'pa_strategy'
        elif '1DTE' in reason:
            return '1dte'
        return 'other'
