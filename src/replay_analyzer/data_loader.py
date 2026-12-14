"""
数据加载器 - 读取交易记录、K线、期权链、信号日志等
构建统一时间线供各分析模块使用
"""
import json
import os
from datetime import datetime, date
from typing import Dict, List, Optional, Any


class DataLoader:
    """统一数据加载与对齐"""

    def __init__(self, base_dir: str):
        self.base_dir = base_dir
        self.records_dir = os.path.join(base_dir, 'records')
        self.logs_dir = os.path.join(base_dir, 'logs')
        self.data_dir = os.path.join(base_dir, 'data')
        self.cache_dir = os.path.join(base_dir, 'option_chain_analytics', 'cache')

    def load_all(self, target_date: str) -> Dict[str, Any]:
        """
        加载指定交易日的所有数据。
        target_date: 'YYYY-MM-DD' 格式
        返回统一数据结构。
        """
        result = {
            'date': target_date,
            'trades': [],
            'orders': [],
            'state_events': [],
            'sentiment': {},
            'settings': {},
            'records_meta': {},
            'errors': [],
        }

        # 1. 交易记录
        trades_data = self._load_records(target_date)
        if trades_data:
            result['trades'] = trades_data.get('trades', [])
            result['records_meta'] = {
                'total': trades_data.get('total', 0),
                'wins': trades_data.get('wins', 0),
                'pnl': trades_data.get('pnl', 0),
            }

        # 2. 订单日志
        result['orders'] = self._load_orders(target_date)

        # 3. 状态事件（从 state.json 或 pa_state.json）
        result['state_events'] = self._load_state_events()

        # 4. 宏观情绪
        result['sentiment'] = self._load_sentiment()

        # 5. 策略配置
        result['settings'] = self._load_settings()

        # 6. K线数据（从 option_chain_analytics cache 或 intraday）
        result['klines'] = self._load_klines(target_date)

        # 7. 长桥订单
        result['longbridge_orders'] = self._load_longbridge_orders()

        return result

    def _load_records(self, target_date: str) -> Optional[Dict]:
        """加载 records/YYYY-MM-DD.json"""
        path = os.path.join(self.records_dir, f'{target_date}.json')
        if not os.path.exists(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            return {'error': str(e), 'trades': []}

    def _load_orders(self, target_date: str) -> List[Dict]:
        """加载 logs/orders_YYYY-MM-DD.log"""
        path = os.path.join(self.logs_dir, f'orders_{target_date}.log')
        if not os.path.exists(path):
            return []
        orders = []
        try:
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    parts = [p.strip() for p in line.split('|')]
                    if len(parts) >= 6:
                        orders.append({
                            'timestamp': parts[0],
                            'order_id': parts[1],
                            'symbol': parts[2],
                            'direction': parts[3],
                            'quantity': parts[4],
                            'status': parts[5],
                            'fill_price': parts[6] if len(parts) > 6 else None,
                        })
            return orders
        except Exception:
            return []

    def _load_state_events(self) -> List[Dict]:
        """从 state.json 读取事件列表"""
        path = os.path.join(self.base_dir, 'state.json')
        if not os.path.exists(path):
            return []
        try:
            with open(path, 'r', encoding='utf-8') as f:
                state = json.load(f)
            return state.get('events', [])
        except Exception:
            return []

    def _load_sentiment(self) -> Dict:
        """加载 sentiment.json"""
        path = os.path.join(self.base_dir, 'sentiment.json')
        if not os.path.exists(path):
            return {}
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {}

    def _load_settings(self) -> Dict:
        """加载 settings.json"""
        path = os.path.join(self.base_dir, 'settings.json')
        if not os.path.exists(path):
            return {}
        try:
            with open(path, 'r', encoding='utf-8-sig') as f:
                return json.load(f)
        except Exception:
            return {}

    def _load_klines(self, target_date: str) -> List[Dict]:
        """加载K线数据（尝试多个来源）"""
        # 1. 优先从 data/klines/ 目录加载（live_trader盘后保存）
        kline_dir = os.path.join(self.data_dir, 'klines')
        for prefix in ['QQQ', 'QQQ.US']:
            kline_file = os.path.join(kline_dir, f'{prefix}_{target_date}.json')
            if os.path.exists(kline_file):
                try:
                    with open(kline_file, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    if isinstance(data, list) and len(data) > 0:
                        # 过滤出目标日期的K线
                        filtered = [k for k in data if target_date in str(k.get('time', ''))]
                        return filtered if filtered else data
                except Exception:
                    pass

        # 2. 从 today.csv 加载（v5系统实时写入的K线）
        today_csv = os.path.join(self.base_dir, 'today.csv')
        if os.path.exists(today_csv):
            try:
                import csv
                klines = []
                with open(today_csv, 'r', encoding='utf-8') as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        ts = row.get('timestamp', '')
                        if target_date in ts:
                            klines.append({
                                'time': ts,
                                'open': float(row.get('open', 0)),
                                'high': float(row.get('high', 0)),
                                'low': float(row.get('low', 0)),
                                'close': float(row.get('close', 0)),
                                'volume': int(row.get('volume', 0)),
                                'turnover': float(row.get('turnover', 0)),
                            })
                if klines:
                    return klines
            except Exception:
                pass

        # 3. 尝试 intraday 目录
        intraday_dir = os.path.join(self.data_dir, 'intraday')
        if os.path.isdir(intraday_dir):
            for fname in os.listdir(intraday_dir):
                if target_date.replace('-', '') in fname and fname.endswith('.json'):
                    path = os.path.join(intraday_dir, fname)
                    try:
                        with open(path, 'r', encoding='utf-8') as f:
                            data = json.load(f)
                        if isinstance(data, list):
                            return data
                        elif isinstance(data, dict) and 'klines' in data:
                            return data['klines']
                    except Exception:
                        pass

        # 4. 从 option_chain_analytics cache 提取 spot_price
        cache_file = os.path.join(self.cache_dir, f'QQQ_{target_date.replace("-", "")}.json')
        if os.path.exists(cache_file):
            try:
                with open(cache_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                return [{'type': 'spot', 'price': data.get('spot_price', 0)}]
            except Exception:
                pass

        return []

    def _load_longbridge_orders(self) -> List[Dict]:
        """加载 longbridge_orders.json"""
        path = os.path.join(self.base_dir, 'longbridge_orders.json')
        if not os.path.exists(path):
            return []
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return data.get('orders', [])
        except Exception:
            return []

    @staticmethod
    def list_available_dates(base_dir: str) -> List[str]:
        """列出所有可用的交易日"""
        records_dir = os.path.join(base_dir, 'records')
        if not os.path.isdir(records_dir):
            return []
        dates = []
        for fname in sorted(os.listdir(records_dir)):
            if fname.endswith('.json'):
                d = fname.replace('.json', '')
                try:
                    datetime.strptime(d, '%Y-%m-%d')
                    dates.append(d)
                except ValueError:
                    pass
        return dates
