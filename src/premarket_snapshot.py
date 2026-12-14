#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
纳指权重股开盘快照 + WSS (Weighted Sentiment Score) 计算模块

功能：
1. 美东 09:30 获取前十大权重股实时快照
2. 获取 QQQ 0DTE 期权链 PCR (Put/Call Ratio)
3. 计算 WSS 指标 [-1, 1]

集成位置：live_trader.py → FilterEngine.calculate_signal_score()
"""

import json
import os
import time
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional, Tuple
from zoneinfo import ZoneInfo

TZ_ET = ZoneInfo("America/New_York")

logger = logging.getLogger(__name__)

# 默认配置
DEFAULT_MACRO_CONFIG = {
    "enabled": True,
    "weight": 0.10,
    "significant_threshold_pct": 0.5,
    "pcr_bull_threshold": 0.7,
    "pcr_bear_threshold": 1.2,
    "pcr_impact": 0.2,
    "concentration_impact": 1.2,
    "wss_extreme": 0.3,
    "fetch_retries": 3,
    "fetch_retry_interval_sec": 30,
}


def load_weight_symbols(weights_file: str = None) -> List[Dict[str, Any]]:
    """
    加载权重股列表。

    Args:
        weights_file: 权重文件路径，默认 data/qqq_weights.json

    Returns:
        [{'symbol': 'AAPL.US', 'name': 'Apple', 'weight': 0.12}, ...]
    """
    if weights_file is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        weights_file = os.path.join(base_dir, "data", "qqq_weights.json")

    if not os.path.exists(weights_file):
        logger.warning(f"⚠️ 权重文件不存在: {weights_file}")
        return []

    try:
        with open(weights_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data.get('weights', [])
    except Exception as e:
        logger.error(f"❌ 加载权重文件失败: {e}")
        return []


def load_market_open_snapshot(
    quote_ctx,
    weight_symbols: List[Dict[str, Any]],
    cfg: Dict[str, Any] = None,
) -> Dict[str, Any]:
    """
    获取开盘快照：权重股实时行情 + QQQ期权链PCR。

    Args:
        quote_ctx: 长桥 QuoteContext 实例
        weight_symbols: 权重股列表 (from load_weight_symbols)
        cfg: macro_sentiment 配置段

    Returns:
        {
            'status': 'success' | 'failed',
            'stock_snapshots': [{'symbol', 'price', 'change_pct', 'volume', 'weight'}],
            'qqq_pcr': float | None,
            'timestamp': datetime,
        }
    """
    cfg = cfg or DEFAULT_MACRO_CONFIG
    max_retries = cfg.get('fetch_retries', 3)
    retry_interval = cfg.get('fetch_retry_interval_sec', 30)

    for attempt in range(max_retries):
        try:
            snapshots = _fetch_stock_snapshots(quote_ctx, weight_symbols)
            if snapshots:
                # 尝试获取 QQQ PCR（可选，失败不影响股票快照）
                qqq_pcr = _fetch_qqq_pcr(quote_ctx)
                return {
                    'status': 'success',
                    'stock_snapshots': snapshots,
                    'qqq_pcr': qqq_pcr,
                    'timestamp': datetime.now(TZ_ET),
                }
        except Exception as e:
            logger.warning(f"⚠️ 快照获取失败 (尝试{attempt+1}/{max_retries}): {e}")

        if attempt < max_retries - 1:
            logger.info(f"⏳ {retry_interval}秒后重试...")
            time.sleep(retry_interval)

    logger.error("❌ 开盘快照获取全部失败")
    return {
        'status': 'failed',
        'stock_snapshots': [],
        'qqq_pcr': None,
        'timestamp': datetime.now(TZ_ET),
    }


def _fetch_stock_snapshots(
    quote_ctx,
    weight_symbols: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    批量获取权重股快照。

    Returns:
        [{'symbol', 'price', 'change_pct', 'volume', 'weight'}, ...]
    """
    if not weight_symbols:
        return []

    symbols = [w['symbol'] for w in weight_symbols]
    weight_map = {w['symbol']: w['weight'] for w in weight_symbols}

    # 长桥API批量获取行情
    quotes = quote_ctx.quote(symbols)
    if not quotes:
        logger.warning("⚠️ 行情API返回空")
        return []

    snapshots = []
    for q in quotes:
        try:
            sym = str(getattr(q, 'symbol', ''))
            last_done = float(getattr(q, 'last_done', 0) or 0)
            prev_close = float(getattr(q, 'prev_close', 0) or 0)
            volume = int(getattr(q, 'volume', 0) or 0)

            if last_done <= 0:
                continue

            change_pct = 0.0
            if prev_close > 0:
                change_pct = (last_done - prev_close) / prev_close * 100

            snapshots.append({
                'symbol': sym,
                'price': last_done,
                'change_pct': change_pct,
                'volume': volume,
                'weight': weight_map.get(sym, 0),
            })
        except Exception as e:
            logger.warning(f"⚠️ 解析{sym}行情失败: {e}")
            continue

    logger.info(f"📊 获取{len(snapshots)}/{len(symbols)}只权重股快照")
    return snapshots


def _fetch_qqq_pcr(quote_ctx) -> Optional[float]:
    """
    获取QQQ 0DTE期权链 PCR (Put总成交量 / Call总成交量)。

    Returns:
        PCR值 (float) 或 None（获取失败时）
    """
    try:
        # 获取QQQ期权到期日列表
        expiry_resp = quote_ctx.option_chain_expiry_date_list("QQQ.US")
        # API直接返回list[date]，不是对象
        expiry_dates = expiry_resp if isinstance(expiry_resp, list) else getattr(expiry_resp, 'dates', None)
        if not expiry_dates:
            logger.warning("⚠️ QQQ期权到期日列表为空")
            return None

        # 取最近到期日（0DTE或最近的）
        today_et = datetime.now(TZ_ET).date()
        target_date = None
        for d in sorted(expiry_dates):
            if d >= today_et:
                target_date = d
                break
        if target_date is None:
            target_date = expiry_dates[0]

        # 获取期权链
        chain = quote_ctx.option_chain_info_by_date("QQQ.US", target_date)
        if not chain:
            logger.warning("⚠️ QQQ期权链为空")
            return None

        # 收集所有期权合约代码
        all_symbols = []
        for strike_info in chain:
            if hasattr(strike_info, 'call_symbol') and strike_info.call_symbol:
                all_symbols.append(str(strike_info.call_symbol))
            if hasattr(strike_info, 'put_symbol') and strike_info.put_symbol:
                all_symbols.append(str(strike_info.put_symbol))

        if not all_symbols:
            return None

        # 批量获取期权行情（分批，每批最多50个）
        batch_size = 50
        call_vol_total = 0
        put_vol_total = 0

        for i in range(0, len(all_symbols), batch_size):
            batch = all_symbols[i:i + batch_size]
            try:
                opt_quotes = quote_ctx.quote(batch)
                for oq in opt_quotes:
                    sym = str(getattr(oq, 'symbol', ''))
                    vol = int(getattr(oq, 'volume', 0) or 0)
                    if sym.endswith('.US'):
                        # 期权代码格式: QQQ260605C00500000.US
                        code = sym.replace('.US', '')
                        # 找到C或P来判断方向
                        for idx, ch in enumerate(code):
                            if ch in ('C', 'P') and idx > 5:
                                if ch == 'C':
                                    call_vol_total += vol
                                else:
                                    put_vol_total += vol
                                break
            except Exception as e:
                logger.warning(f"⚠️ 期权行情批次{i//batch_size}获取失败: {e}")
                continue

        if call_vol_total > 0:
            pcr = put_vol_total / call_vol_total
            logger.info(f"📊 QQQ PCR: {pcr:.2f} (Put:{put_vol_total:,} / Call:{call_vol_total:,})")
            return pcr
        else:
            logger.warning("⚠️ Call成交量为0，无法计算PCR")
            return None

    except Exception as e:
        logger.warning(f"⚠️ QQQ PCR获取失败: {e}")
        return None


def calculate_wss(
    stock_snapshots: List[Dict[str, Any]],
    qqq_pcr: Optional[float] = None,
    cfg: Dict[str, Any] = None,
) -> float:
    """
    计算 Weighted Sentiment Score (WSS)。

    Args:
        stock_snapshots: [{'symbol', 'price', 'change_pct', 'volume', 'weight'}, ...]
        qqq_pcr: Put/Call Ratio (可选)
        cfg: macro_sentiment 配置段

    Returns:
        WSS 值 [-1.0, 1.0]
    """
    cfg = cfg or DEFAULT_MACRO_CONFIG

    if not stock_snapshots:
        return 0.0

    # 剔除权重为0的股票
    valid = [s for s in stock_snapshots if s.get('weight', 0) > 0]
    if not valid:
        return 0.0

    # ===== Step 1: 加权涨跌幅 =====
    total_weight = sum(s['weight'] for s in valid)
    if total_weight <= 0:
        return 0.0

    # 权重归一化（处理部分股票缺失的情况）
    weighted_return = sum(
        s['change_pct'] * s['weight'] / total_weight
        for s in valid
    )

    # ===== Step 2: 方向强度映射 =====
    threshold = cfg.get('significant_threshold_pct', 0.5)
    strength = max(-1.0, min(1.0, weighted_return / threshold))

    # ===== Step 3: QQQ PCR 修正 =====
    if qqq_pcr is not None:
        pcr_bull = cfg.get('pcr_bull_threshold', 0.7)
        pcr_bear = cfg.get('pcr_bear_threshold', 1.2)
        pcr_impact = cfg.get('pcr_impact', 0.2)

        if qqq_pcr < pcr_bull:
            strength += pcr_impact  # 看涨情绪偏强
            logger.info(f"  📈 PCR修正: {qqq_pcr:.2f}<{pcr_bull} → strength+{pcr_impact}")
        elif qqq_pcr > pcr_bear:
            strength -= pcr_impact  # 看跌情绪偏强
            logger.info(f"  📉 PCR修正: {qqq_pcr:.2f}>{pcr_bear} → strength-{pcr_impact}")

    # ===== Step 4: 涨跌集中度调整 =====
    up_count = sum(1 for s in valid if s['change_pct'] > 0)
    up_ratio = up_count / len(valid)
    concentration = cfg.get('concentration_impact', 1.2)

    if up_ratio > 0.7:
        strength *= concentration  # 普涨，方向更极端
        logger.info(f"  📊 集中度修正: {up_ratio:.0%}普涨 → strength×{concentration}")
    elif up_ratio < 0.3:
        strength *= concentration  # 普跌，方向更极端
        logger.info(f"  📊 集中度修正: {up_ratio:.0%}普跌 → strength×{concentration}")

    # ===== Step 5: 最终输出 =====
    wss = max(-1.0, min(1.0, strength))

    logger.info(f"🎯 WSS计算: 加权涨跌={weighted_return:+.2f}% → strength={strength:+.3f} → WSS={wss:+.3f}")
    return wss


def get_macro_score(direction: str, wss: Optional[float], cfg: Dict[str, Any] = None) -> float:
    """
    根据WSS计算宏观情绪维度得分 (0~1)。

    Args:
        direction: 'call' 或 'put'
        wss: Weighted Sentiment Score [-1, 1]，None表示数据缺失
        cfg: macro_sentiment 配置段

    Returns:
        得分 0.0~1.0 (0.5=中性)
    """
    cfg = cfg or DEFAULT_MACRO_CONFIG

    if wss is None:
        return 0.5  # 数据缺失，返回中性

    extreme = cfg.get('wss_extreme', 0.3)

    if direction == 'call':
        if wss > extreme:
            return 1.0
        elif wss < -extreme:
            return 0.0
        else:
            return 0.5
    else:  # put
        if wss < -extreme:
            return 1.0
        elif wss > extreme:
            return 0.0
        else:
            return 0.5


def format_snapshot_report(snapshot: Dict[str, Any]) -> str:
    """格式化快照报告（供飞书推送）"""
    if snapshot.get('status') != 'success':
        return "📊 开盘快照: 获取失败"

    lines = ["📊 纳指权重股开盘快照", ""]

    for s in snapshot.get('stock_snapshots', []):
        icon = "🟢" if s['change_pct'] > 0 else ("🔴" if s['change_pct'] < 0 else "⚪")
        name = s['symbol'].replace('.US', '')
        lines.append(f"{icon} {name}: ${s['price']:.2f} ({s['change_pct']:+.2f}%) 权重{s['weight']*100:.1f}%")

    pcr = snapshot.get('qqq_pcr')
    if pcr is not None:
        pcr_icon = "🟢" if pcr < 0.7 else ("🔴" if pcr > 1.2 else "⚪")
        lines.append(f"\n{pcr_icon} QQQ PCR: {pcr:.2f}")

    ts = snapshot.get('timestamp')
    if ts:
        lines.append(f"\n⏱️ {ts.strftime('%H:%M:%S ET')}")

    return "\n".join(lines)
