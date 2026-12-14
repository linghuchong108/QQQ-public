#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
QQQ 多因子期权分析 — 入口点

启动方式（与 live_trader.py 保持一致）：
  1. 从 D:/.env 加载 LongBridge 凭据
  2. 使用 Config.from_apikey_env() 初始化 SDK
  3. 通过 LongBridgeDataProvider 获取实时行情 + 期权链 + Greeks

模式：
  once       一次分析（默认），指定 --session
  scheduler  启动定时调度器（09:30, 10:30, 12:00, 16:05 ET）
  mock       使用 Mock 数据测试（无需 SDK 连接）
"""

import argparse
import io
import json
import logging
import os
import sys
import time as time_module
from datetime import datetime
from zoneinfo import ZoneInfo

# ├── 路径修正
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

# ├── UTF-8 输出兼容（Windows GBK 终端）
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

# ├── 时区
TZ_ET = ZoneInfo("America/New_York")

# ├── .env 常量（与 live_trader.py 一致）
ENV_FILE_PATH = 'D:/.env'

# ────────────────────────────────────────────── #
#  延迟导入（模块级导入会在被封装时触发）
# ────────────────────────────────────────────── #


def _load_env():
    """加载 .env 到环境变量（与 live_trader.py 同一逻辑）"""
    if os.path.exists(ENV_FILE_PATH):
        with open(ENV_FILE_PATH, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and '=' in line and not line.startswith('#'):
                    k, v = line.split('=', 1)
                    v = v.strip('"').strip("'")
                    if 'LONGPORT' in k or 'MINIMAX' in k:
                        os.environ[k] = v
        print(f"[ENV]  已加载: {ENV_FILE_PATH}")
        return True
    else:
        print(f"[WARN] .env 不存在: {ENV_FILE_PATH}")
        return False


def _create_provider(mode: str):
    """创建数据提供者

    Args:
        mode: 'mock' | 'longbridge'

    Returns:
        (provider_instance, is_mock)
    """
    if mode == 'mock':
        return None, True  # DataCollector 内部自动使用 mock

    # ── LongBridge 模式 ──
    from src.multi_factor_analysis.longbridge_provider import LongBridgeDataProvider
    provider = LongBridgeDataProvider()

    if not provider.connect():
        print("[FAIL] LongBridge 连接失败，回退 Mock 模式")
        return None, True

    print(f"[OK]   LongBridge 连接成功")
    return provider, False


def _init_logging(config: dict):
    """初始化日志"""
    log_cfg = config.get('logging', {})
    level = getattr(logging, log_cfg.get('level', 'INFO').upper(), logging.INFO)
    log_file = log_cfg.get('file', '')

    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        d = os.path.dirname(log_file)
        if d:
            os.makedirs(d, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding='utf-8'))

    logging.basicConfig(
        level=level,
        format=log_cfg.get('format', '%(asctime)s [%(levelname)s] %(name)s: %(message)s'),
        handlers=handlers,
    )


# ────────────────────────────────────────────── #
#  运行模式
# ────────────────────────────────────────────── #

def run_once(config: dict, session: str = 'open', provider=None):
    """执行一次分析"""
    from src.multi_factor_analysis.analyzer import MultiFactorAnalyzer

    et_now = datetime.now(TZ_ET).strftime('%H:%M:%S ET')
    session_labels = {
        'open': '开盘分析', 'mid_morning': '盘中分析 I',
        'noon': '盘中分析 II', 'close': '收盘分析',
    }
    label = session_labels.get(session, session)

    print(f"\n{'=' * 56}")
    print(f"  QQQ 多因子分析  |  {label}  |  {et_now}")
    print(f"{'=' * 56}")

    analyzer = MultiFactorAnalyzer(config, data_provider=provider)
    result = analyzer.analyze(session)

    score = result.get('score', {})
    plan = result.get('trade_plan', {})
    factors = result.get('factors', {})

    # ── 输出摘要 ──
    direction = score.get('direction', 'neutral')
    ds = score.get('direction_score', 0)
    conf = score.get('confidence', 0)
    dir_emoji = {'bullish': 'LONG', 'bearish': 'SHORT', 'neutral': 'NEUTRAL'}.get(direction, '?')

    print(f"\n  DIRECTION  {dir_emoji}  (score={ds:+.3f}, conf={conf:.0%})")
    print(f"  --------------------------------------------------")
    for fname, fscore in score.get('factor_scores', {}).items():
        print(f"    {fname:20s}  {fscore:+.3f}")

    levels = plan.get('levels', {})
    if levels:
        print(f"\n  LEVELS")
        print(f"    R2={levels.get('resistance_2', 0):.2f}  "
              f"R1={levels.get('resistance_1', 0):.2f}  "
              f"Spot={levels.get('spot_price', 0):.2f}")
        print(f"    S1={levels.get('support_1', 0):.2f}  "
              f"S2={levels.get('support_2', 0):.2f}  ", end='')
        if levels.get('gamma_flip'):
            print(f"Flip={levels['gamma_flip']:.2f}", end='')
        if levels.get('max_pain'):
            print(f"  MaxPain={levels['max_pain']:.2f}", end='')
        print()

    pos = plan.get('position', {})
    print(f"\n  POSITION  {pos.get('recommended', '?')} contracts  "
          f"(base={pos.get('base_contracts', 5)})")

    warnings = plan.get('warnings', [])
    if warnings:
        print(f"\n  WARNINGS")
        for w in warnings:
            print(f"    {w}")

    if result.get('error'):
        print(f"\n  ERROR: {result['error']}")

    print(f"{'=' * 56}\n")

    # ── 飞书推送（富文本卡片） ──
    if config.get('feishu', {}).get('enabled', False):
        try:
            from src.replay_analyzer.feishu_sender import FeishuSender
            feishu_sender = FeishuSender(config)
            card_payload = analyzer.build_card(result)
            feishu_sender.send_card_payload(card_payload)
            print("[FEISHU] 卡片消息推送成功")
        except Exception as e:
            print(f"[WARN] 飞书推送失败: {e}")

    return result


def run_scheduler(config: dict, provider=None):
    """启动定时调度器"""
    from src.multi_factor_analysis.scheduler import AnalysisScheduler

    # ── 延迟初始化 FeishuSender ──
    feishu_sender = None
    if config.get('feishu', {}).get('enabled', False):
        try:
            from src.replay_analyzer.feishu_sender import FeishuSender
            feishu_sender = FeishuSender(config)
            print("[FEISHU] 飞书推送已启用")
        except Exception as e:
            print(f"[WARN] FeishuSender 初始化失败: {e}")

    scheduler = AnalysisScheduler(
        config,
        data_provider=provider,
        feishu_sender=feishu_sender,
    )
    scheduler.start()

    triggers = config.get('triggers', [])
    print(f"\n{'=' * 56}")
    print(f"  SCHEDULER  STARTED  (ET timezone)")
    for t in triggers:
        print(f"    {t['time']} ET  ->  {t['label']}")
    print(f"{'=' * 56}")
    print(f"  Press Ctrl+C to stop")
    print()

    try:
        while True:
            time_module.sleep(10)
    except KeyboardInterrupt:
        print("\n[STOP] 调度器停止")
        scheduler.stop()


# ────────────────────────────────────────────── #
#  主入口
# ────────────────────────────────────────────── #

def main():
    parser = argparse.ArgumentParser(
        description='QQQ 多因子期权分析模块',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  py main.py --session open              # 单次开盘分析（Mock）
  py main.py --mode longbridge           # 单次分析（生产数据）
  py main.py --mode longbridge --session noon  # 午盘分析（生产数据）
  py main.py --mode scheduler            # 启动定时调度器
  py main.py --mode mock --session close # Mock 收盘分析
        """,
    )
    parser.add_argument('--mode', type=str, default='mock',
                        choices=['mock', 'longbridge', 'scheduler'],
                        help='运行模式（默认 mock，生产用 longbridge 或 scheduler）')
    parser.add_argument('--session', type=str, default='open',
                        choices=['open', 'mid_morning', 'noon', 'close'],
                        help='分析时段（默认 open）')
    parser.add_argument('--output', type=str, default=None,
                        help='保存结果到 JSON 文件')
    parser.add_argument('--config', type=str, default=None,
                        help='自定义配置文件路径（默认使用内嵌配置）')
    args = parser.parse_args()

    # ── 加载配置 ──
    if args.config and os.path.exists(args.config):
        try:
            import yaml
            with open(args.config, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
        except ImportError:
            print("[WARN] PyYAML 未安装，使用内嵌默认配置")
            config = _default_config()
    else:
        config = _default_config()

    _init_logging(config)

    # ── 创建数据提供者 ──
    if args.mode == 'mock':
        provider = None  # DataCollector 用 mock
        is_mock = True
        print("[MODE]  Mock 数据（测试/开发）")
    elif args.mode == 'scheduler':
        provider = None
        is_mock = True
        # scheduler 模式下尝试连接 LongBridge
        _load_env()
        try:
            from src.multi_factor_analysis.longbridge_provider import LongBridgeDataProvider
            p = LongBridgeDataProvider()
            if p.connect():
                provider = p
                is_mock = False
                print("[MODE]  Scheduler + LongBridge（生产数据）")
            else:
                print("[MODE]  Scheduler + Mock（回退）")
        except Exception:
            print("[MODE]  Scheduler + Mock（回退）")
    else:  # longbridge
        _load_env()
        provider, is_mock = _create_provider('longbridge')
        if is_mock:
            print("[MODE]  LongBridge 连接失败，使用 Mock")
        else:
            print("[MODE]  LongBridge（生产数据）")

    # ── 运行 ──
    if args.mode == 'scheduler':
        run_scheduler(config, provider)
    else:
        result = run_once(config, args.session, provider)
        if args.output:
            with open(args.output, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False, indent=2, default=str)
            print(f"[SAVE] 结果已保存: {args.output}")


# ────────────────────────────────────────────── #
#  默认配置（内嵌，无需 yaml 依赖）
# ────────────────────────────────────────────── #

def _default_config() -> dict:
    return {
        "enabled": True,
        "triggers": [
            {"session": "open", "time": "09:30", "label": "\u5f00\u76d8\u5206\u6790"},
            {"session": "mid_morning", "time": "10:30", "label": "\u76d8\u4e2d\u5206\u6790 I"},
            {"session": "noon", "time": "12:00", "label": "\u76d8\u4e2d\u5206\u6790 II"},
            {"session": "close", "time": "16:05", "label": "\u6536\u76d8\u5206\u6790"},
        ],
        "weights": {
            "max_pain": 0.30,
            "gamma_exposure": 0.30,
            "dealer_delta": 0.20,
            "trend_filter": 0.20,
        },
        "top_20_weights": {
            "NVDA": 8.01, "AAPL": 7.26, "MU": 4.78, "MSFT": 4.49,
            "AMZN": 4.14, "AMD": 3.94, "GOOGL": 3.26, "TSLA": 3.19,
            "META": 3.11, "GOOG": 3.04, "AVGO": 2.97, "WMT": 2.41,
            "INTC": 2.39, "AMAT": 2.07, "CSCO": 2.07, "LRCX": 1.90,
            "COST": 1.76, "NFLX": 1.34, "KLAC": 1.31, "PLTR": 1.26,
        },
        "data_source": {
            "provider": "longbridge",
            "timeout_seconds": 30,
            "rate_limit": 60,
            "retries": 3,
        },
        "results_dir": "data/analysis_results",
        "feishu": {
            "enabled": True,
            "open_id": "ou_ebdece547f87fda315e77c91c21f39ed",
            "card_template": "multi_factor_analysis",
        },
        "trading_rules": {
            "breakout": {
                "long_trigger_offset": 0.30,
                "short_trigger_offset": 0.30,
                "long_stop_offset": 0.70,
                "short_stop_offset": 0.70,
                "target_offset": 0.50,
                "trigger_buffer": 0.50,
            },
            "top_bottom": {
                "top_lower_offset": 1.20,
                "top_upper_offset": 1.80,
                "bottom_lower_offset": 1.80,
                "bottom_upper_offset": 1.20,
                "confirmation_threshold": 0.65,
            },
            "position_scaling": {
                "breakout_confirmation": 2,
                "volume_multiplier": 1.5,
                "top_reduce_pct": 0.5,
                "bottom_add_pct": 0.5,
            },
        },
        "holidays": [
            "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03",
            "2026-05-25", "2026-07-03", "2026-09-07", "2026-11-26",
            "2026-12-25",
        ],
        "logging": {
            "level": "INFO",
            "file": "logs/multi_factor_analysis.log",
            "format": "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        },
    }


if __name__ == '__main__':
    main()
