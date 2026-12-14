"""
复盘引擎 - 调度分析流程，生成完整复盘报告
"""
import json
import os
from datetime import datetime
from typing import Dict, Any, Optional

from .data_loader import DataLoader
from .trade_analyzer import TradeAnalyzer
from .signal_analyzer import SignalAnalyzer
from .risk_analyzer import RiskAnalyzer
from .market_context import MarketContextAnalyzer
from .performance_metrics import PerformanceMetrics
from .deep_trade_analyzer import DeepTradeAnalyzer
from .report_builder import ReportBuilder
from .feishu_sender import FeishuSender


class ReplayEngine:
    """交易复盘分析引擎"""

    def __init__(self, base_dir: str, settings: Dict = None):
        """
        base_dir: 项目根目录
        settings: 策略配置（可选，默认从 settings.json 加载）
        """
        self.base_dir = base_dir
        self.settings = settings or {}

        # 初始化各模块
        self.data_loader = DataLoader(base_dir)
        self.trade_analyzer = TradeAnalyzer()
        self.signal_analyzer = SignalAnalyzer()
        self.risk_analyzer = RiskAnalyzer()
        self.market_context = MarketContextAnalyzer()
        self.performance_metrics = PerformanceMetrics()
        self.deep_trade_analyzer = DeepTradeAnalyzer(base_dir, settings)
        self.report_builder = ReportBuilder()
        self.feishu_sender = FeishuSender(self.settings, base_dir=base_dir)

    def run(self, target_date: str = None,
            save_report: bool = True,
            send_feishu: bool = True) -> Dict[str, Any]:
        """
        执行完整复盘分析。
        target_date: 'YYYY-MM-DD'，默认为最近一个交易日
        save_report: 是否保存报告到文件
        send_feishu: 是否推送飞书
        返回完整分析结果。
        """
        # 确定分析日期
        if not target_date:
            dates = DataLoader.list_available_dates(self.base_dir)
            if not dates:
                return {'error': '无可用交易数据'}
            target_date = dates[-1]

        print(f"[REPLAY] 开始复盘分析: {target_date}")

        # 1. 加载数据
        data = self.data_loader.load_all(target_date)
        trades = data.get('trades', [])
        orders = data.get('orders', [])
        sentiment = data.get('sentiment', {})
        settings = data.get('settings', self.settings)
        events = data.get('state_events', [])

        if not trades:
            return {'date': target_date, 'error': '当日无交易记录', 'data': data}

        print(f"[REPLAY] 加载 {len(trades)} 笔交易, {len(orders)} 条订单")

        # 2. 逐笔交易分析
        trade_analysis = self.trade_analyzer.analyze(trades, orders, settings)
        print(f"[REPLAY] 交易分析完成: {trade_analysis['summary'].get('total_trades', 0)} 笔")

        # 3. 信号分析
        signal_analysis = self.signal_analyzer.analyze(trades, events, settings)
        print(f"[REPLAY] 信号分析完成")

        # 4. 风控分析
        risk_analysis = self.risk_analyzer.analyze(trades, settings)
        print(f"[REPLAY] 风控分析完成")

        # 5. 市场环境分析
        market_analysis = self.market_context.analyze(trades, sentiment, settings)
        print(f"[REPLAY] 市场环境分析完成")

        # 6. 绩效指标
        # 加载历史日数据用于滚动计算
        historical_daily = self._load_historical_daily(target_date)
        perf_analysis = self.performance_metrics.calculate(
            trades, settings, historical_daily
        )
        print(f"[REPLAY] 绩效指标计算完成")

        # 6.5 深度交易分析（系统内交易）
        klines = data.get('klines', [])
        deep_analysis = self.deep_trade_analyzer.analyze_system_trades(
            trades, klines, orders, sentiment, events
        )
        print(f"[REPLAY] 深度分析完成: {deep_analysis.get('total_system_trades', 0)} 笔系统内交易")

        # 7. 汇总
        full_analysis = {
            'date': target_date,
            'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'trades': trade_analysis,
            'signals': signal_analysis,
            'risk': risk_analysis,
            'market': market_analysis,
            'performance': perf_analysis,
            'deep_analysis': deep_analysis,
            'data_meta': {
                'orders_count': len(orders),
                'events_count': len(events),
                'has_sentiment': bool(sentiment),
            },
        }

        # 8. 生成报告
        markdown = self.report_builder.build_markdown(full_analysis)
        card = self.report_builder.build_summary_card(full_analysis)

        # 9. 保存报告
        report_path = None
        if save_report:
            report_dir = os.path.join(self.base_dir, 'reports')
            os.makedirs(report_dir, exist_ok=True)
            report_path = os.path.join(report_dir, f'replay_{target_date}.md')
            try:
                with open(report_path, 'w', encoding='utf-8') as f:
                    f.write(markdown)
                print(f"[REPLAY] 报告已保存: {report_path}")
            except Exception as e:
                print(f"[REPLAY] 保存报告失败: {e}")
                report_path = None

        # 10. 推送飞书
        if send_feishu and self.feishu_sender.enabled:
            msg = self.feishu_sender.build_feishu_message(card, markdown, report_path)
            full_analysis['feishu_message'] = msg
            # 实际推送
            try:
                self.feishu_sender.send_report(card, markdown, report_path)
                print(f"[REPLAY] 飞书推送完成")
            except Exception as e:
                print(f"[REPLAY] 飞书推送失败: {e}")

        full_analysis['markdown'] = markdown
        full_analysis['card'] = card
        full_analysis['report_path'] = report_path

        print(f"[REPLAY] 复盘分析完成")
        return full_analysis

    def _load_historical_daily(self, target_date: str) -> list:
        """加载历史日数据（用于滚动指标计算）"""
        dates = DataLoader.list_available_dates(self.base_dir)
        historical = []
        for d in dates:
            if d >= target_date:
                continue
            records = self.data_loader._load_records(d)
            if records:
                trades = records.get('trades', [])
                pnl = sum(t.get('pnl_usd', 0) for t in trades)
                historical.append({
                    'date': d,
                    'pnl': pnl,
                    'trades': len(trades),
                    'wins': sum(1 for t in trades if t.get('pnl_pct', 0) > 0),
                })
        return historical

    def run_for_latest(self, **kwargs) -> Dict[str, Any]:
        """运行复盘分析（使用最新交易日）"""
        dates = DataLoader.list_available_dates(self.base_dir)
        if not dates:
            return {'error': '无可用交易数据'}
        return self.run(target_date=dates[-1], **kwargs)


def run_replay(base_dir: str, target_date: str = None, **kwargs) -> Dict:
    """便捷入口"""
    settings_path = os.path.join(base_dir, 'settings.json')
    settings = {}
    if os.path.exists(settings_path):
        with open(settings_path, 'r', encoding='utf-8-sig') as f:
            settings = json.load(f)
    engine = ReplayEngine(base_dir, settings)
    return engine.run(target_date=target_date, **kwargs)
