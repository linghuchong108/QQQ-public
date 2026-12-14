#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
V5.3 P1-A: 期权情绪读取器
从盘前日报模块生成的 sentiment.json 读取当日情绪标签，
返回多空评分阈值调整建议。
"""
import json
import os
from pathlib import Path


def _app_dir():
    if getattr(__import__('sys'), 'frozen', False):
        return os.path.dirname(__import__('sys').executable)
    return os.path.dirname(os.path.abspath(__file__))


SENTIMENT_FILE = os.path.join(_app_dir(), 'sentiment.json')

# 情绪标签 → 阈值映射
THRESHOLD_MAP = {
    'bullish': {
        'long_threshold': 55,   # 看多时CALL门槛降低（更容易做多）
        'short_threshold': 70,  # 看多时PUT门槛提高（更难做空）
        'description': '看多情绪',
    },
    'bearish': {
        'long_threshold': 70,   # 看空时CALL门槛提高（更难做多）
        'short_threshold': 55,  # 看空时PUT门槛降低（更容易做空）
        'description': '看空情绪',
    },
    'neutral': {
        'long_threshold': 60,   # 中性时使用默认值
        'short_threshold': 50,
        'description': '中性情绪',
    },
    'divergent': {
        'long_threshold': 65,   # 分歧时稍微保守
        'short_threshold': 55,
        'description': '分歧情绪',
    },
}


class SentimentReader:
    """期权情绪读取器"""

    def __init__(self, filepath=None):
        self.filepath = filepath or SENTIMENT_FILE
        self.sentiment = None
        self.indicators = {}
        self.loaded = False

    def load(self):
        """加载当日情绪文件，失败则以neutral运行"""
        try:
            if not os.path.exists(self.filepath):
                self.sentiment = 'neutral'
                self.loaded = True
                return False

            with open(self.filepath, encoding='utf-8') as f:
                data = json.load(f)

            self.sentiment = data.get('sentiment', 'neutral')
            self.indicators = data.get('indicators', {})
            self.loaded = True
            return True
        except Exception as e:
            print(f"  [WARN] 情绪文件加载失败: {e}，使用neutral")
            self.sentiment = 'neutral'
            self.loaded = True
            return False

    def get_threshold_adjustments(self):
        """
        返回多空阈值调整建议。

        Returns:
            dict: {
                'sentiment': str,           # 情绪标签
                'description': str,         # 中文描述
                'long_threshold': int,      # CALL最低评分阈值
                'short_threshold': int,     # PUT最低评分阈值
                'indicators': dict,         # 原始指标数据
            }
        """
        if not self.loaded:
            self.load()

        key = self.sentiment if self.sentiment in THRESHOLD_MAP else 'neutral'
        thresholds = THRESHOLD_MAP[key].copy()
        thresholds['sentiment'] = self.sentiment
        thresholds['indicators'] = self.indicators
        return thresholds

    def get_status(self):
        """返回当前情绪状态（供Web显示）"""
        if not self.loaded:
            self.load()
        adj = self.get_threshold_adjustments()
        return {
            'sentiment': self.sentiment,
            'description': adj['description'],
            'long_threshold': adj['long_threshold'],
            'short_threshold': adj['short_threshold'],
            'indicators': self.indicators,
            'file_exists': os.path.exists(self.filepath),
        }


def export_sentiment(filepath, sentiment, indicators=None):
    """
    将情绪标签写入 sentiment.json（供日报模块调用）。

    Args:
        filepath: 输出文件路径
        sentiment: 情绪标签 'bullish'/'bearish'/'neutral'/'divergent'
        indicators: 原始指标数据 dict
    """
    data = {
        'sentiment': sentiment,
        'indicators': indicators or {},
    }
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"  [OK] 情绪文件已写入: {filepath} ({sentiment})")
