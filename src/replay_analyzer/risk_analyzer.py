"""
风控分析 - 止损效率、持仓时间分布、回撤序列
"""
from typing import Dict, List, Any
from collections import Counter


class RiskAnalyzer:
    """风控分析"""

    def analyze(self, trades: List[Dict], settings: Dict) -> Dict[str, Any]:
        """分析风控执行质量"""
        if not trades:
            return {'total': 0, 'summary': '无交易记录'}

        return {
            'stop_loss_analysis': self._analyze_stop_loss(trades),
            'holding_time_distribution': self._analyze_holding_time(trades),
            'streak_analysis': self._analyze_streaks(trades),
            'drawdown_analysis': self._analyze_drawdown(trades),
            'risk_triggers': self._analyze_risk_triggers(trades, settings),
        }

    def _analyze_stop_loss(self, trades: List[Dict]) -> Dict:
        """止损效率分析"""
        stop_loss_trades = [t for t in trades if '止损' in t.get('exit_reason', '')]
        timeout_trades = [t for t in trades if '超时' in t.get('exit_reason', '')]
        tp_trades = [t for t in trades if '止盈' in t.get('exit_reason', '')]
        trailing_trades = [t for t in trades if '跟踪' in t.get('exit_reason', '')]

        # 止损类型分布
        sl_types = Counter()
        for t in stop_loss_trades:
            reason = t.get('exit_reason', '')
            if 'Tick' in reason or 'tick' in reason:
                sl_types['tick实时止损'] += 1
            elif '正股' in reason:
                sl_types['正股止损'] += 1
            elif '条件单' in reason:
                sl_types['条件单止损'] += 1
            elif '兜底' in reason:
                sl_types['兜底止损'] += 1
            else:
                sl_types['标准止损'] += 1

        # 止损后价格走势（如果有后续交易可以推断）
        post_sl_analysis = self._analyze_post_stop_loss(trades)

        return {
            'total_stop_loss': len(stop_loss_trades),
            'stop_loss_rate': round(len(stop_loss_trades) / len(trades) * 100, 1) if trades else 0,
            'stop_loss_types': dict(sl_types),
            'avg_stop_loss_pct': round(
                sum(abs(t.get('pnl_pct', 0)) for t in stop_loss_trades) / len(stop_loss_trades), 2
            ) if stop_loss_trades else 0,
            'post_stop_loss': post_sl_analysis,
            'timeout_count': len(timeout_trades),
            'take_profit_count': len(tp_trades),
            'trailing_count': len(trailing_trades),
        }

    def _analyze_post_stop_loss(self, trades: List[Dict]) -> Dict:
        """分析止损后价格走势（简化版：看后续交易方向）"""
        # 如果止损后下一笔同方向交易盈利，说明止损可能过早
        premature_stops = 0
        for i in range(len(trades) - 1):
            curr = trades[i]
            next_t = trades[i + 1]
            if '止损' in curr.get('exit_reason', ''):
                # 止损后下一笔同方向盈利
                if (curr.get('dir') == next_t.get('dir') and
                        next_t.get('pnl_pct', 0) > 0):
                    premature_stops += 1

        total_stops = sum(1 for t in trades if '止损' in t.get('exit_reason', ''))
        return {
            'potentially_premature': premature_stops,
            'premature_rate': round(premature_stops / total_stops * 100, 1) if total_stops > 0 else 0,
        }

    def _analyze_holding_time(self, trades: List[Dict]) -> Dict:
        """持仓时间分布"""
        holding_times = []
        for t in trades:
            # 尝试从reason中提取持仓时间
            reason = t.get('exit_reason', '')
            if 'min' in reason:
                try:
                    # 解析 "阶段超时(8min盈利1.0%<30%)" 格式
                    time_part = reason.split('min')[0].split('(')[-1]
                    minutes = float(time_part)
                    holding_times.append(minutes)
                except (ValueError, IndexError):
                    pass

        if not holding_times:
            return {'available': False, 'message': '无持仓时间数据'}

        return {
            'available': True,
            'count': len(holding_times),
            'avg_minutes': round(sum(holding_times) / len(holding_times), 1),
            'min_minutes': min(holding_times),
            'max_minutes': max(holding_times),
            'distribution': {
                'under_2min': sum(1 for t in holding_times if t < 2),
        '2_5min': sum(1 for t in holding_times if 2 <= t < 5),
        '5_10min': sum(1 for t in holding_times if 5 <= t < 10),
        'over_10min': sum(1 for t in holding_times if t >= 10),
            }
        }

    def _analyze_streaks(self, trades: List[Dict]) -> Dict:
        """连续盈亏序列分析"""
        if not trades:
            return {}

        # 连续亏损
        max_loss_streak = 0
        current_loss_streak = 0
        max_loss_streak_pnl = 0
        current_loss_pnl = 0

        # 连续盈利
        max_win_streak = 0
        current_win_streak = 0
        max_win_streak_pnl = 0
        current_win_pnl = 0

        for t in trades:
            pnl = t.get('pnl_usd', 0)
            pnl_pct = t.get('pnl_pct', 0)

            if pnl_pct <= 0:
                current_loss_streak += 1
                current_loss_pnl += pnl
                current_win_streak = 0
                current_win_pnl = 0
                if current_loss_streak > max_loss_streak:
                    max_loss_streak = current_loss_streak
                    max_loss_streak_pnl = current_loss_pnl
            else:
                current_win_streak += 1
                current_win_pnl += pnl
                current_loss_streak = 0
                current_loss_pnl = 0
                if current_win_streak > max_win_streak:
                    max_win_streak = current_win_streak
                    max_win_streak_pnl = current_win_pnl

        return {
            'max_consecutive_loss': max_loss_streak,
            'max_loss_streak_pnl': round(max_loss_streak_pnl, 2),
            'max_consecutive_win': max_win_streak,
            'max_win_streak_pnl': round(max_win_streak_pnl, 2),
        }

    def _analyze_drawdown(self, trades: List[Dict]) -> Dict:
        """日内回撤分析"""
        cumulative_pnl = 0
        peak_pnl = 0
        max_drawdown = 0
        max_drawdown_pct = 0
        drawdown_points = []

        for t in trades:
            pnl = t.get('pnl_usd', 0)
            cumulative_pnl += pnl
            peak_pnl = max(peak_pnl, cumulative_pnl)
            drawdown = peak_pnl - cumulative_pnl
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                drawdown_points.append({
                    'time': t.get('time', ''),
                    'drawdown_usd': round(drawdown, 2),
                    'cumulative_pnl': round(cumulative_pnl, 2),
                })

        return {
            'max_drawdown_usd': round(max_drawdown, 2),
            'final_cumulative_pnl': round(cumulative_pnl, 2),
            'peak_pnl': round(peak_pnl, 2),
            'drawdown_points': drawdown_points[-5:] if drawdown_points else [],
        }

    def _analyze_risk_triggers(self, trades: List[Dict], settings: Dict) -> Dict:
        """风控触发记录"""
        risk = settings.get('risk', {})
        daily_limit = risk.get('daily_limit', 25)
        capital = risk.get('capital', 100000)

        total_pnl = sum(t.get('pnl_usd', 0) for t in trades)
        pnl_pct_of_capital = total_pnl / capital * 100 if capital > 0 else 0

        triggers = {
            'daily_circuit_breaker': pnl_pct_of_capital <= -daily_limit,
            'daily_loss_pct': round(pnl_pct_of_capital, 2),
            'daily_limit_pct': daily_limit,
            'consecutive_loss_cooldown': False,
        }

        # 检查是否触发连亏冷却
        consecutive = 0
        for t in trades:
            if t.get('pnl_pct', 0) <= 0:
                consecutive += 1
                if consecutive >= 3:
                    triggers['consecutive_loss_cooldown'] = True
                    break
            else:
                consecutive = 0

        return triggers
