"""
市场环境关联分析 - 与期权日报数据交叉对比
"""
from typing import Dict, List, Any


class MarketContextAnalyzer:
    """市场环境与策略表现关联分析"""

    def analyze(self, trades: List[Dict], sentiment: Dict,
                settings: Dict) -> Dict[str, Any]:
        """分析市场环境与策略表现的关系"""
        return {
            'sentiment_alignment': self._analyze_sentiment_alignment(trades, sentiment),
            'volatility_context': self._analyze_volatility(trades, settings),
            'macro_indicators': self._extract_macro_indicators(sentiment),
        }

    def _analyze_sentiment_alignment(self, trades: List[Dict],
                                      sentiment: Dict) -> Dict:
        """分析策略方向与宏观情绪的一致性"""
        if not sentiment or not trades:
            return {'available': False}

        indicators = sentiment.get('indicators', {})
        sentiment_direction = sentiment.get('sentiment', 'neutral')
        wss = indicators.get('weighted_volume_pcr', 1.0)
        bullish_signals = indicators.get('bullish_signals', 0)
        bearish_signals = indicators.get('bearish_signals', 0)

        # 分析策略方向
        call_trades = [t for t in trades if t.get('dir') == 'call']
        put_trades = [t for t in trades if t.get('dir') == 'put']

        call_pnl = sum(t.get('pnl_usd', 0) for t in call_trades)
        put_pnl = sum(t.get('pnl_usd', 0) for t in put_trades)

        # 判断情绪方向
        if wss < 0.8:
            macro_dir = 'bullish'
        elif wss > 1.2:
            macro_dir = 'bearish'
        else:
            macro_dir = 'neutral'

        # 策略主要方向
        strategy_dir = 'call' if call_pnl > put_pnl else 'put' if put_pnl > call_pnl else 'neutral'

        # 一致性判断
        aligned = (macro_dir == 'bullish' and strategy_dir == 'call') or \
                  (macro_dir == 'bearish' and strategy_dir == 'put')

        return {
            'available': True,
            'macro_sentiment': sentiment_direction,
            'macro_direction': macro_dir,
            'strategy_direction': strategy_dir,
            'aligned': aligned,
            'wss': wss,
            'skew_summary': indicators.get('summary', ''),
            'call_trades': len(call_trades),
            'put_trades': len(put_trades),
            'call_pnl': round(call_pnl, 2),
            'put_pnl': round(put_pnl, 2),
        }

    def _analyze_volatility(self, trades: List[Dict], settings: Dict) -> Dict:
        """波动环境分析"""
        # 从交易中推断波动水平
        avg_pnl_pct = sum(abs(t.get('pnl_pct', 0)) for t in trades) / len(trades) if trades else 0

        # 高波动特征：大盈亏百分比
        high_vol_trades = sum(1 for t in trades if abs(t.get('pnl_pct', 0)) > 20)
        vol_level = 'high' if high_vol_trades > len(trades) * 0.3 else \
                    'low' if avg_pnl_pct < 10 else 'normal'

        return {
            'estimated_volatility': vol_level,
            'avg_abs_pnl_pct': round(avg_pnl_pct, 2),
            'high_vol_trade_ratio': round(high_vol_trades / len(trades) * 100, 1) if trades else 0,
        }

    def _extract_macro_indicators(self, sentiment: Dict) -> Dict:
        """提取宏观指标摘要"""
        if not sentiment:
            return {'available': False}

        indicators = sentiment.get('indicators', {})
        return {
            'available': True,
            'sentiment_label': sentiment.get('sentiment', 'unknown'),
            'pcr': indicators.get('weighted_volume_pcr', None),
            'bullish_signals': indicators.get('bullish_signals', 0),
            'bearish_signals': indicators.get('bearish_signals', 0),
            'skew_bullish_count': indicators.get('skew_bullish_count', 0),
            'delta_bullish': indicators.get('delta_bullish', 0),
            'delta_bearish': indicators.get('delta_bearish', 0),
            'summary': indicators.get('summary', ''),
        }
