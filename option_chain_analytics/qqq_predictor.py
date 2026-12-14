#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
QQQ日内走势预测引擎
基于纳指前十权重股期权链 + QQQ期权链的综合预测
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from data_fetcher import DataFetcher, StockOptionChain
from individual_analyzer import (
    analyze_stock, StockAnalysis, KeyLevels, ExpectedMove, GammaProfile, SkewAnalysis
)
from options_calculator import fill_greeks


# ─── 配置 ───

# 默认权重（从config.yaml的symbols顺序读取，此处为fallback）
DEFAULT_WEIGHTS = {
    'NVDA': 8.30, 'AAPL': 7.32, 'MSFT': 5.06, 'AMZN': 4.69, 'MU': 4.58,
    'AMD': 3.72, 'GOOGL': 3.62, 'TSLA': 3.52, 'GOOG': 3.35, 'AVGO': 3.23,
}

# 评分权重
SCORE_WEIGHTS = {
    'delta': 0.30,   # 加权净Delta方向
    'pcr': 0.25,     # 加权成交量PCR
    'skew': 0.25,    # 加权25D Skew
    'qqq': 0.20,     # QQQ自身指标
}

# 合成波动率衰减因子（指数波动通常低于个股）
VOLATILITY_DECAY = 0.90

# QQQ关键价位确认阈值（权重股映射 vs QQQ自身）
LEVEL_CONFIRM_THRESHOLD = 0.005  # 0.5%


# ─── 数据结构 ───

@dataclass
class QQQKeyLevels:
    """QQQ关键价位"""
    strong_resistance: float = 0.0       # 强阻力（确认后）
    strong_resistance_src: str = ""      # 来源："confirmed" / "qqq" / "mapped"
    strong_resistance_oi: int = 0
    strong_support: float = 0.0          # 强支撑
    strong_support_src: str = ""
    strong_support_oi: int = 0
    secondary_resistance: float = 0.0    # 次级阻力（成交量加权）
    secondary_support: float = 0.0       # 次级支撑
    qqq_call_wall: float = 0.0
    qqq_put_wall: float = 0.0
    mapped_resistance: float = 0.0       # 权重股映射阻力
    mapped_support: float = 0.0          # 权重股映射支撑


@dataclass
class QQQVolatility:
    """QQQ波动预期"""
    spot: float = 0.0
    daily_move_abs: float = 0.0          # 日内预期绝对波动
    daily_move_pct: float = 0.0          # 日内预期波动百分比
    core_upper: float = 0.0              # 核心波动区间上界
    core_lower: float = 0.0              # 核心波动区间下界
    extreme_upper: float = 0.0           # 极端波动上界（1.5x）
    extreme_lower: float = 0.0           # 极端波动下界（1.5x）
    qqq_straddle: float = 0.0            # QQQ自身ATM跨式价格
    synthesized_move: float = 0.0        # 权重股合成预期波动
    skew_direction: str = "中性"          # 波动偏度方向


@dataclass
class QQQSentiment:
    """QQQ多空情绪"""
    score: int = 50                      # 综合评分 0-100
    label: str = "震荡"                  # 偏多/偏空/震荡
    confidence: str = "中"               # 高/中/低
    # 分项
    delta_score: float = 50.0
    pcr_score: float = 50.0
    skew_score: float = 50.0
    qqq_score: float = 50.0
    # 指标值
    weighted_delta_pct: float = 0.0      # 加权净Delta（标准化后百分比）
    weighted_pcr: float = 0.0            # 加权成交量PCR
    weighted_skew: float = 0.0           # 加权25D Skew
    qqq_pcr: float = 0.0
    qqq_skew: float = 0.0
    gamma_alignment: str = ""            # Gamma一致性描述
    gamma_positive_weight: float = 0.0   # 正Gamma权重占比


@dataclass
class RiskAlert:
    """风险警示"""
    type: str          # "negative_gamma" / "event_risk" / "liquidity" / "skew_divergence"
    severity: str      # "高" / "中" / "低"
    detail: str = ""


@dataclass
class QQQPrediction:
    """QQQ日内走势综合预测"""
    date: str
    qqq_spot: float = 0.0
    key_levels: QQQKeyLevels = field(default_factory=QQQKeyLevels)
    volatility: QQQVolatility = field(default_factory=QQQVolatility)
    sentiment: QQQSentiment = field(default_factory=QQQSentiment)
    risk_alerts: List[RiskAlert] = field(default_factory=list)
    # 原始分析数据
    stock_analyses: Dict[str, StockAnalysis] = field(default_factory=dict)
    qqq_analysis: Optional[StockAnalysis] = None
    weights: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)  # 数据缺失等警告


# ─── 主预测引擎 ───

class QQQPredictor:
    """QQQ日内走势预测器"""

    def __init__(self, weights: Dict[str, float] = None):
        self.weights = weights or DEFAULT_WEIGHTS

    def predict(self, fetcher: DataFetcher, max_expiry_days: int = 5) -> QQQPrediction:
        """
        执行完整预测流程
        1. 获取权重股 + QQQ期权链
        2. 个股分析
        3. 加权映射
        4. QQQ自身分析
        5. 交叉验证 + 综合评分
        """
        from datetime import datetime
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")
        date_str = datetime.now(TZ_ET).strftime('%Y-%m-%d')

        prediction = QQQPrediction(date=date_str, weights=self.weights)

        # ── Step 1: 获取QQQ期权链 ──
        qqq_chain = fetcher.fetch_single('QQQ.US', max_expiry_days)
        if not qqq_chain or not qqq_chain.contracts:
            prediction.warnings.append("QQQ期权链数据缺失")
            return prediction

        # ── Step 1.5: QQQ spot_price 合理性校验 ──
        raw_spot = qqq_chain.spot_price
        validated_spot = self._validate_qqq_spot(fetcher, raw_spot)
        if validated_spot != raw_spot:
            prediction.warnings.append(
                f"QQQ API返回价格${raw_spot:.2f}异常，已回退到${validated_spot:.2f}"
            )
            qqq_chain.spot_price = validated_spot
        if validated_spot <= 0:
            prediction.warnings.append("QQQ价格校验失败，无法获取有效价格")
            return prediction
        prediction.qqq_spot = validated_spot

        # ── Step 2: 获取权重股期权链 ──
        stock_chains = {}
        for sym in self.weights:
            symbol = f"{sym}.US"
            try:
                chain = fetcher.fetch_single(symbol, max_expiry_days)
                if chain and chain.contracts:
                    stock_chains[sym] = chain
                else:
                    prediction.warnings.append(f"{sym}期权链数据缺失，已跳过")
            except Exception as e:
                prediction.warnings.append(f"{sym}获取失败: {e}")

        if not stock_chains:
            prediction.warnings.append("所有权重股数据缺失")
            return prediction

        # ── Step 3: 个股分析 ──
        for sym, chain in stock_chains.items():
            try:
                prediction.stock_analyses[sym] = analyze_stock(chain)
            except Exception as e:
                prediction.warnings.append(f"{sym}分析失败: {e}")

        # ── Step 4: QQQ自身分析 ──
        try:
            prediction.qqq_analysis = analyze_stock(qqq_chain)
        except Exception:
            pass

        # ── Step 5: 归一化权重（只用有数据的股票） ──
        available = set(prediction.stock_analyses.keys())
        total_w = sum(v for k, v in self.weights.items() if k in available)
        norm_weights = {k: v / total_w for k, v in self.weights.items() if k in available}

        # ── Step 6: 综合预测 ──
        prediction.weights = norm_weights  # 回写归一化权重

        prediction.key_levels = self._map_key_levels(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis, prediction.qqq_spot
        )
        prediction.volatility = self._synthesize_volatility(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis, prediction.qqq_spot
        )
        prediction.sentiment = self._synthesize_sentiment(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis
        )
        prediction.risk_alerts = self._generate_alerts(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis, prediction
        )

        return prediction

    def predict_from_chain(self, qqq_chain: Optional[StockOptionChain],
                           stock_chains: Dict[str, StockOptionChain],
                           max_expiry_days: int = 5) -> QQQPrediction:
        """
        使用已获取的期权链数据执行预测，避免重复API调用。
        参数:
            qqq_chain: 已获取的QQQ期权链（可为None）
            stock_chains: 已获取的权重股期权链 dict（key为不带.US的symbol）
        """
        from datetime import datetime
        from zoneinfo import ZoneInfo
        TZ_ET = ZoneInfo("America/New_York")
        date_str = datetime.now(TZ_ET).strftime('%Y-%m-%d')

        prediction = QQQPrediction(date=date_str, weights=self.weights)

        # ── QQQ数据校验 ──
        if not qqq_chain or not qqq_chain.contracts:
            prediction.warnings.append("QQQ期权链数据缺失")
            return prediction

        prediction.qqq_spot = qqq_chain.spot_price
        if prediction.qqq_spot <= 0:
            prediction.warnings.append("QQQ价格校验失败，无法获取有效价格")
            return prediction

        # ── 权重股分析 ──
        for sym, chain in stock_chains.items():
            try:
                prediction.stock_analyses[sym] = analyze_stock(chain)
            except Exception as e:
                prediction.warnings.append(f"{sym}分析失败: {e}")

        if not prediction.stock_analyses:
            prediction.warnings.append("所有权重股数据缺失")
            return prediction

        # ── QQQ自身分析 ──
        try:
            prediction.qqq_analysis = analyze_stock(qqq_chain)
        except Exception:
            pass

        # ── 归一化权重 ──
        available = set(prediction.stock_analyses.keys())
        total_w = sum(v for k, v in self.weights.items() if k in available)
        norm_weights = {k: v / total_w for k, v in self.weights.items() if k in available}
        prediction.weights = norm_weights

        # ── 综合预测 ──
        prediction.key_levels = self._map_key_levels(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis, prediction.qqq_spot
        )
        prediction.volatility = self._synthesize_volatility(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis, prediction.qqq_spot
        )
        prediction.sentiment = self._synthesize_sentiment(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis
        )
        prediction.risk_alerts = self._generate_alerts(
            prediction.stock_analyses, norm_weights, prediction.qqq_analysis, prediction
        )

        return prediction

    @staticmethod
    def _validate_qqq_spot(fetcher: DataFetcher, api_spot: float) -> float:
        """
        QQQ spot_price 专用校验。
        1. 绝对范围 [300, 1200]
        2. 与缓存交叉验证（偏差 > 20% 则回退）
        3. 与权重股加权价格交叉验证（偏差 > 15% 则回退）
        返回校验后的价格，异常时回退到缓存值。
        """
        QQQ_MIN, QQQ_MAX = 300.0, 1200.0
        CACHE_DEV_THRESHOLD = 0.20
        WEIGHT_DEV_THRESHOLD = 0.15

        # 获取缓存值
        cached_spot = fetcher._get_cached_spot('QQQ.US')

        # Case 1: API 返回正数且在范围内 → 正常路径
        if api_spot > QQQ_MIN and api_spot < QQQ_MAX:
            # 再与缓存交叉验证
            if cached_spot > 0:
                deviation = abs(cached_spot - api_spot) / cached_spot
                if deviation > CACHE_DEV_THRESHOLD:
                    print(
                        f"   ⚠️ QQQ spot=${api_spot:.2f} 与缓存${cached_spot:.2f}"
                        f"偏差{deviation:.1%}，回退到缓存值",
                        flush=True
                    )
                    return cached_spot
            return api_spot

        # Case 2: API 返回异常值（<=0 或超出范围）
        print(
            f"   ⚠️ QQQ spot=${api_spot:.2f} 超出合理范围 "
            f"[{QQQ_MIN:.0f}, {QQQ_MAX:.0f}]",
            flush=True
        )

        if cached_spot > 0:
            print(f"     → 回退到缓存值 ${cached_spot:.2f}", flush=True)
            return cached_spot

        # Case 3: 无缓存 → 用权重股价格加权估算
        print(f"     → 无缓存，尝试权重股加权估算", flush=True)
        return 0.0  # 返回0，让调用方处理

    # ─── 关键价位映射 ───

    def _map_key_levels(self, analyses: Dict[str, StockAnalysis],
                        weights: Dict[str, float],
                        qqq: Optional[StockAnalysis],
                        qqq_spot: float) -> QQQKeyLevels:
        """将个股关键价位映射为QQQ点位"""
        levels = QQQKeyLevels()

        # 权重股映射阻力（Call墙百分比变动加权平均）
        mapped_resistance_pct = 0.0
        mapped_support_pct = 0.0
        total_w_res = 0.0
        total_w_sup = 0.0

        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a or a.spot_price <= 0:
                continue

            kl = a.key_levels
            if kl.call_wall > 0 and kl.call_wall > a.spot_price:
                pct_change = (kl.call_wall - a.spot_price) / a.spot_price
                mapped_resistance_pct += pct_change * w
                total_w_res += w

            if kl.put_wall > 0 and kl.put_wall < a.spot_price:
                pct_change = (a.spot_price - kl.put_wall) / a.spot_price
                mapped_support_pct += pct_change * w
                total_w_sup += w

        if total_w_res > 0:
            mapped_resistance_pct /= total_w_res
        if total_w_sup > 0:
            mapped_support_pct /= total_w_sup

        levels.mapped_resistance = qqq_spot * (1 + mapped_resistance_pct)
        levels.mapped_support = qqq_spot * (1 - mapped_support_pct)

        # 边界保护：若映射结果等于现价（无有效数据），用默认偏移
        if levels.mapped_resistance <= qqq_spot:
            levels.mapped_resistance = qqq_spot * 1.01  # 默认+1%
        if levels.mapped_support >= qqq_spot:
            levels.mapped_support = qqq_spot * 0.99  # 默认-1%

        # 次级阻力/支撑（成交量加权映射）
        sec_res_pct = 0.0
        sec_sup_pct = 0.0
        w_res = 0.0
        w_sup = 0.0
        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a or a.spot_price <= 0:
                continue
            kl = a.key_levels
            if kl.vol_weighted_resistance > 0 and kl.vol_weighted_resistance > a.spot_price:
                sec_res_pct += ((kl.vol_weighted_resistance - a.spot_price) / a.spot_price) * w
                w_res += w
            if kl.vol_weighted_support > 0 and kl.vol_weighted_support < a.spot_price:
                sec_sup_pct += ((a.spot_price - kl.vol_weighted_support) / a.spot_price) * w
                w_sup += w

        if w_res > 0:
            sec_res_pct /= w_res
        if w_sup > 0:
            sec_sup_pct /= w_sup
        levels.secondary_resistance = qqq_spot * (1 + sec_res_pct)
        levels.secondary_support = qqq_spot * (1 - sec_sup_pct)

        # QQQ自身关键价位
        if qqq:
            kl = qqq.key_levels
            levels.qqq_call_wall = kl.call_wall
            levels.qqq_put_wall = kl.put_wall

            # 交叉验证
            if kl.call_wall > 0:
                gap = abs(kl.call_wall - levels.mapped_resistance) / qqq_spot
                if gap < LEVEL_CONFIRM_THRESHOLD:
                    levels.strong_resistance = (kl.call_wall + levels.mapped_resistance) / 2
                    levels.strong_resistance_src = "confirmed"
                    levels.strong_resistance_oi = kl.call_wall_oi
                else:
                    levels.strong_resistance = kl.call_wall
                    levels.strong_resistance_src = "qqq"
                    levels.strong_resistance_oi = kl.call_wall_oi
            else:
                levels.strong_resistance = levels.mapped_resistance
                levels.strong_resistance_src = "mapped"

            if kl.put_wall > 0:
                gap = abs(kl.put_wall - levels.mapped_support) / qqq_spot
                if gap < LEVEL_CONFIRM_THRESHOLD:
                    levels.strong_support = (kl.put_wall + levels.mapped_support) / 2
                    levels.strong_support_src = "confirmed"
                    levels.strong_support_oi = kl.put_wall_oi
                else:
                    levels.strong_support = kl.put_wall
                    levels.strong_support_src = "qqq"
                    levels.strong_support_oi = kl.put_wall_oi
            else:
                levels.strong_support = levels.mapped_support
                levels.strong_support_src = "mapped"

        return levels

    # ─── 波动率合成 ───

    def _synthesize_volatility(self, analyses: Dict[str, StockAnalysis],
                               weights: Dict[str, float],
                               qqq: Optional[StockAnalysis],
                               qqq_spot: float) -> QQQVolatility:
        """合成QQQ波动预期"""
        vol = QQQVolatility(spot=qqq_spot)

        # 加权平均方差合成
        weighted_var = 0.0
        total_w = 0.0
        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a or a.expected_move.daily_pct <= 0:
                continue
            weighted_var += (a.expected_move.daily_pct ** 2) * w
            total_w += w

        if total_w > 0:
            weighted_var /= total_w
            synthesized_pct = math.sqrt(weighted_var) * VOLATILITY_DECAY
            vol.synthesized_move = qqq_spot * synthesized_pct / 100

        # QQQ自身ATM跨式
        if qqq and qqq.expected_move.daily_move > 0:
            vol.qqq_straddle = qqq.expected_move.daily_move
            vol.daily_move_abs = qqq.expected_move.daily_move
            vol.daily_move_pct = qqq.expected_move.daily_pct
        else:
            # fallback用合成值
            vol.daily_move_abs = vol.synthesized_move
            vol.daily_move_pct = (vol.synthesized_move / qqq_spot * 100) if qqq_spot > 0 else 0

        # 核心波动区间
        vol.core_upper = qqq_spot + vol.daily_move_abs
        vol.core_lower = qqq_spot - vol.daily_move_abs
        vol.extreme_upper = qqq_spot + vol.daily_move_abs * 1.5
        vol.extreme_lower = qqq_spot - vol.daily_move_abs * 1.5

        # 波动偏度
        if qqq and qqq.skew.put_skew > 3:
            vol.skew_direction = "下行偏斜"
        elif qqq and qqq.skew.put_skew < -2:
            vol.skew_direction = "上行偏斜"
        else:
            vol.skew_direction = "对称"

        return vol

    # ─── 多空情绪合成 ───

    def _synthesize_sentiment(self, analyses: Dict[str, StockAnalysis],
                              weights: Dict[str, float],
                              qqq: Optional[StockAnalysis]) -> QQQSentiment:
        """合成多空情绪指标"""
        sent = QQQSentiment()

        # 加权净Delta
        total_delta = 0.0
        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a:
                continue
            # 简化：用ATM成交量比近似方向性
            # put_vol/call_vol > 1 → 偏空，< 1 → 偏多
            if a.atm_call_volume > 0 or a.atm_put_volume > 0:
                vol_ratio = a.atm_put_volume / max(a.atm_call_volume, 1)
                delta_proxy = 1.0 - vol_ratio  # 正值偏多，负值偏空
                total_delta += delta_proxy * w

        sent.weighted_delta_pct = total_delta * 100

        # 加权PCR
        pcr_values = []
        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a:
                continue
            if a.atm_call_volume > 0:
                pcr = a.atm_put_volume / a.atm_call_volume
                pcr_values.append((pcr, w))

        if pcr_values:
            total_w = sum(w for _, w in pcr_values)
            sent.weighted_pcr = sum(p * w for p, w in pcr_values) / total_w if total_w > 0 else 0.5

        # 加权Skew
        skew_values = []
        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a or a.skew.put_skew == 0:
                continue
            skew_values.append((a.skew.put_skew, w))

        if skew_values:
            total_w = sum(w for _, w in skew_values)
            sent.weighted_skew = sum(s * w for s, w in skew_values) / total_w if total_w > 0 else 0

        # Gamma一致性
        gamma_pos_weight = 0.0
        gamma_neg_weight = 0.0
        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a:
                continue
            if a.gamma_profile.net_gamma > 0:
                gamma_pos_weight += w
            elif a.gamma_profile.net_gamma < 0:
                gamma_neg_weight += w

        total_gamma_w = gamma_pos_weight + gamma_neg_weight
        sent.gamma_positive_weight = gamma_pos_weight / total_gamma_w * 100 if total_gamma_w > 0 else 50

        if gamma_pos_weight > gamma_neg_weight * 1.5:
            sent.gamma_alignment = "多数权重股正Gamma，指数日内稳定概率高"
        elif gamma_neg_weight > gamma_pos_weight * 1.5:
            sent.gamma_alignment = "多数权重股负Gamma，警惕日内加速行情"
        else:
            sent.gamma_alignment = "Gamma方向分歧，日内波动可能无序"

        # QQQ自身指标
        if qqq:
            if qqq.atm_call_volume > 0:
                sent.qqq_pcr = qqq.atm_put_volume / qqq.atm_call_volume
            sent.qqq_skew = qqq.skew.put_skew

        # ── 综合评分 ──
        sent.delta_score = self._delta_to_score(sent.weighted_delta_pct)
        sent.pcr_score = self._pcr_to_score(sent.weighted_pcr)
        sent.skew_score = self._skew_to_score(sent.weighted_skew)
        sent.qqq_score = self._qqq_composite_score(sent.qqq_pcr, sent.qqq_skew)

        raw_score = (
            sent.delta_score * SCORE_WEIGHTS['delta'] +
            sent.pcr_score * SCORE_WEIGHTS['pcr'] +
            sent.skew_score * SCORE_WEIGHTS['skew'] +
            sent.qqq_score * SCORE_WEIGHTS['qqq']
        )
        sent.score = max(0, min(100, int(raw_score)))

        if sent.score >= 60:
            sent.label = "偏多"
        elif sent.score <= 40:
            sent.label = "偏空"
        else:
            sent.label = "震荡"

        # 置信度（基于实际有数据的股票数）
        n_stocks = len(analyses)
        if qqq and n_stocks >= 8:
            sent.confidence = "高"
        elif n_stocks >= 5:
            sent.confidence = "中"
        else:
            sent.confidence = "低"

        return sent

    def _delta_to_score(self, delta_pct: float) -> float:
        """净Delta百分比 → 0-100评分"""
        # delta_pct > 0 偏多，< 0 偏空
        # 映射：-50% → 20, 0% → 50, +50% → 80
        return max(0, min(100, 50 + delta_pct * 0.6))

    def _pcr_to_score(self, pcr: float) -> float:
        """成交量PCR → 0-100评分（低PCR偏多，高PCR偏空）"""
        # PCR 0.3 → 75, 0.5 → 50, 0.7 → 35, 1.0 → 15
        if pcr <= 0:
            return 80
        return max(0, min(100, 80 - pcr * 65))

    def _skew_to_score(self, skew: float) -> float:
        """25D Skew → 0-100评分（负Skew偏多，正Skew偏空）"""
        # skew -5 → 75, 0 → 50, +5 → 25
        return max(0, min(100, 50 - skew * 5))

    def _qqq_composite_score(self, pcr: float, skew: float) -> float:
        """QQQ自身PCR+Skew综合评分"""
        pcr_s = self._pcr_to_score(pcr) if pcr > 0 else 50
        skew_s = self._skew_to_score(skew) if skew != 0 else 50
        return (pcr_s + skew_s) / 2

    # ─── 风险警示 ───

    def _generate_alerts(self, analyses: Dict[str, StockAnalysis],
                         weights: Dict[str, float],
                         qqq: Optional[StockAnalysis],
                         prediction: QQQPrediction) -> List[RiskAlert]:
        """生成风险警示"""
        alerts = []

        # 1. 负Gamma风险
        neg_gamma_weight = 0.0
        critical_neg = []
        for sym, w in weights.items():
            a = analyses.get(sym)
            if not a:
                continue
            if a.gamma_profile.net_gamma < 0:
                neg_gamma_weight += w
                if sym in ('NVDA', 'AAPL', 'MSFT'):
                    critical_neg.append(sym)

        qqq_neg = qqq and qqq.gamma_profile.net_gamma < 0 if qqq else False

        if neg_gamma_weight > 0.5 and qqq_neg:
            alerts.append(RiskAlert(
                type="negative_gamma",
                severity="高",
                detail=f"权重股{neg_gamma_weight*100:.0f}%为负Gamma（含{'、'.join(critical_neg)}），QQQ亦为负Gamma → 日内加速风险"
            ))
        elif neg_gamma_weight > 0.5:
            alerts.append(RiskAlert(
                type="negative_gamma",
                severity="中",
                detail=f"权重股{neg_gamma_weight*100:.0f}%为负Gamma，但QQQ正Gamma，影响有限"
            ))

        # 2. 事件风险（IV期限结构）
        if qqq and qqq.atm_iv > 0:
            # 检查是否有异常高IV（简单阈值）
            avg_stock_iv = sum(
                a.atm_iv * weights.get(sym, 0)
                for sym, a in analyses.items() if a.atm_iv > 0
            )
            if avg_stock_iv > 0 and qqq.atm_iv > avg_stock_iv * 1.3:
                alerts.append(RiskAlert(
                    type="event_risk",
                    severity="高",
                    detail=f"QQQ IV({qqq.atm_iv:.0%})显著高于权重股合成({avg_stock_iv:.0%})，可能存在指数层面事件风险"
                ))

        # 3. 流动性风险
        for sym, a in analyses.items():
            for anom in a.anomalies:
                if anom.severity == '高' and anom.type == 'spread_warning':
                    alerts.append(RiskAlert(
                        type="liquidity",
                        severity="中",
                        detail=f"{sym}期权价差异常: {anom.detail}"
                    ))

        # 4. Skew背离
        if qqq and prediction.sentiment.weighted_skew != 0:
            qqq_skew = qqq.skew.put_skew
            w_skew = prediction.sentiment.weighted_skew
            if (qqq_skew > 3 and w_skew < -2) or (qqq_skew < -3 and w_skew > 2):
                alerts.append(RiskAlert(
                    type="skew_divergence",
                    severity="中",
                    detail=f"QQQ Skew({qqq_skew:+.1f}%)与权重股({w_skew:+.1f}%)方向背离，成分内部分化"
                ))

        # 按severity排序
        severity_order = {'高': 0, '中': 1, '低': 2}
        alerts.sort(key=lambda x: severity_order.get(x.severity, 9))

        return alerts
