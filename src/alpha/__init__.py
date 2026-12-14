#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Alpha v2 — 蓄力-爆发双引擎架构

核心理念：
  不等待"趋势走出来"，而是捕捉"力量蓄满即将爆发"的那1秒钟。

模块:
  compression_engine    — 价格压缩/成交量枯竭检测（Setup布防）
  trigger_detector       — Tick级加速度触发（Trigger扣动）
  structure_engine       — 结构反转突破检测（PATCH V10.1）
"""

from .compression_engine import CompressionEngine
from .trigger_detector import TriggerDetector
from .structure_engine import StructureBreakoutEngine

__all__ = ["CompressionEngine", "TriggerDetector", "StructureBreakoutEngine"]
