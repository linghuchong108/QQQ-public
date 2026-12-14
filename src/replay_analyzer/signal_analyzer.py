"""
信号质量分析 - 信号分布、时段统计、拒绝原因分布
"""
from typing import Dict, List, Any, Optional
from collections import Counter


class SignalAnalyzer:
    """信号质量分析"""

    # 美东时段划分（分钟数）
    SESSIONS = {
        'HIGH': (570, 630),    # 09:30-10:30
        'MID': (630, 720),     # 10:30-12:00
        'LUNCH': (720, 810),   # 12:00-13:30
        'GOLD': (810, 960),    # 13:30-16:00
    }

    def analyze(self, trades: List[Dict], state_events: List[Dict],
                settings: Dict) -> Dict[str, Any]:
        """分析信号质量"""
        result = {
            'signal_stats': self._compute_signal_stats(trades),
            'session_distribution': self._compute_session_distribution(trades),
            'rejection_analysis': self._analyze_rejections(state_events),
            'score_analysis': self._analyze_scores(trades),
            'filter_analysis': self._analyze_filter_failures(state_events),
        }
        return result

    def _compute_signal_stats(self, trades: List[Dict]) -> Dict:
        """信号触发/通过/成交统计"""
        signal_types = Counter()
        for t in trades:
            reason = t.get('reason', '')
            signal_type = self._classify_signal(reason)
            signal_types[signal_type] += 1

        return {
            'total_signals': len(trades),
            'by_type': dict(signal_types),
            'execution_rate': 100.0,  # 已成交的都是100%
        }

    def _compute_session_distribution(self, trades: List[Dict]) -> Dict:
        """按美东时段统计信号分布"""
        sessions = {name: {'count': 0, 'wins': 0, 'losses': 0, 'pnl': 0}
                    for name in self.SESSIONS}

        for t in trades:
            time_str = t.get('time', '')
            if not time_str:
                continue
            try:
                parts = time_str.split(':')
                hour = int(parts[0])
                minute = int(parts[1]) if len(parts) > 1 else 0
                # 注意：trades中的time可能是北京时间（21:35-04:00）
                # 也可能是美东时间，需要根据实际情况判断
                et_minutes = hour * 60 + minute

                # 简单映射到时段
                session = self._map_to_session(et_minutes, time_str)
                if session:
                    sessions[session]['count'] += 1
                    pnl = t.get('pnl_pct', 0)
                    sessions[session]['pnl'] += t.get('pnl_usd', 0)
                    if pnl > 0:
                        sessions[session]['wins'] += 1
                    else:
                        sessions[session]['losses'] += 1
            except (ValueError, IndexError):
                pass

        # 计算各时段胜率
        for name, data in sessions.items():
            total = data['wins'] + data['losses']
            data['win_rate'] = round(data['wins'] / total * 100, 1) if total > 0 else 0

        return sessions

    def _map_to_session(self, et_minutes: int, time_str: str) -> Optional[str]:
        """将时间映射到交易时段"""
        # 处理北京时间（21:35-04:00 对应美东 09:35-16:00）
        # 北京时间 21:30 = 美东 09:30 (夏令时)
        hour = int(time_str.split(':')[0])

        # 北京时间 21-23 对应美东 09-11
        if 21 <= hour <= 23:
            et_h = hour - 12
            et_m = int(time_str.split(':')[1]) if ':' in time_str else 0
            et_minutes = et_h * 60 + et_m
        # 北京时间 00-04 对应美东 12-16
        elif 0 <= hour <= 4:
            et_h = hour + 12
            et_m = int(time_str.split(':')[1]) if ':' in time_str else 0
            et_minutes = et_h * 60 + et_m
        else:
            return None

        for name, (start, end) in self.SESSIONS.items():
            if start <= et_minutes <= end:
                return name
        return None

    def _analyze_rejections(self, events: List[Dict]) -> Dict:
        """分析信号拒绝原因"""
        rejection_reasons = Counter()
        for evt in events:
            msg = evt.get('msg', '')
            tag = evt.get('tag', '')
            if tag == 'signal' and ('拒绝' in msg or '不足' in msg or '暂停' in msg):
                # 提取拒绝原因
                if '评分不足' in msg:
                    rejection_reasons['评分不足'] += 1
                elif '方向暂停' in msg:
                    rejection_reasons['方向暂停(日亏损)'] += 1
                elif '冷却' in msg:
                    rejection_reasons['冷却中'] += 1
                elif '滤镜' in msg or '过滤' in msg:
                    rejection_reasons['滤镜不通过'] += 1
                else:
                    rejection_reasons['其他'] += 1

        return {
            'total_rejections': sum(rejection_reasons.values()),
            'by_reason': dict(rejection_reasons.most_common(10)),
        }

    def _analyze_scores(self, trades: List[Dict]) -> Dict:
        """分析信号评分分布"""
        # 从trades中提取评分信息（如果有）
        scores = []
        for t in trades:
            reason = t.get('reason', '')
            # 尝试从reason中提取评分
            if '评分' in reason:
                try:
                    score_str = reason.split('评分')[1].split(')')[0].split('|')[0].strip()
                    score = float(score_str)
                    scores.append(score)
                except (ValueError, IndexError):
                    pass

        if not scores:
            return {'available': False, 'message': '无评分数据'}

        return {
            'available': True,
            'count': len(scores),
            'avg_score': round(sum(scores) / len(scores), 1),
            'min_score': min(scores),
            'max_score': max(scores),
        }

    def _analyze_filter_failures(self, events: List[Dict]) -> Dict:
        """分析滤镜失败分布"""
        filter_failures = Counter()
        for evt in events:
            msg = evt.get('msg', '')
            tag = evt.get('tag', '')
            if tag == 'signal' and '滤' in msg:
                # 提取具体滤镜名称
                for filter_name in ['SMA20', 'SMA50', 'VWAP', 'MACD', 'RSI',
                                     '量能', '动量', '实体', '趋势', '价格位置']:
                    if filter_name in msg or filter_name.lower() in msg.lower():
                        filter_failures[filter_name] += 1

        return {
            'total_failures': sum(filter_failures.values()),
            'by_filter': dict(filter_failures.most_common(10)),
        }

    @staticmethod
    def _classify_signal(reason: str) -> str:
        if not reason:
            return 'unknown'
        if '突破' in reason:
            return 'breakout'
        elif '反转' in reason or '衰竭' in reason:
            return 'reversal'
        elif '回踩' in reason:
            return 'pullback'
        elif 'PA' in reason:
            return 'pa_strategy'
        elif '1DTE' in reason:
            return '1dte'
        return 'other'
