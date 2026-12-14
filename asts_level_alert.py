#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ASTS 价位告警守护进程 (接入飞书告警通道)
=============================================
盘中用 LongBridge LV1 实时行情轮询 ASTS.US 价格，触及作战方案关键价位时
通过飞书私聊推送告警（与 live_trader 同款 FEISHU_APP_ID/SECRET + open_id 通道）。

默认触发价位 (来自 reports/ASTS_2026-09-18_65_battleplan.md):
  - 65.5  多头攻65: 4h收上65.5确认 → 入场观察 (65.5~66.5)
  - 59.8  空头B: 60破位追空触发
可用 --level "价:方向:标签" 追加/覆盖 (方向: above/below)

用法:
  python asts_level_alert.py                  # 默认 65.5/59.8, 仅美股盘中
  python asts_level_alert.py --premarket      # 允许盘前(04:00 ET起)
  python asts_level_alert.py --all-hours      # 24h 轮询
  python asts_level_alert.py --interval 15    # 轮询间隔(默认10s)
  python asts_level_alert.py --test           # 发测试飞书消息后退出
  python asts_level_alert.py --once           # 单次检查(不循环)
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, date
from zoneinfo import ZoneInfo

_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

from src.multi_factor_analysis.longbridge_provider import LongBridgeDataProvider

TZ_ET = ZoneInfo('America/New_York')
TZ_CN = ZoneInfo('Asia/Shanghai')
ENV_FILE_PATH = 'D:/.env'
OPEN_ID = 'ou_ebdece547f87fda315e77c91c21f39ed'  # Boss 飞书 open_id
APP_TAG = '[ASTS Alert]'

# 默认触发价位: (price, side, label)
DEFAULT_LEVELS = [
    (65.5, 'above', '多头攻65 | 站上65.5(入场观察区) → 回踩66进, 损63.2, 目标68/70'),
    (59.8, 'below', '空头B | 跌破59.8(60破位) → 追空, 损61.5, 目标57/55/50'),
]
REARM_GAP_RATIO = 0.004   # 0.4%: 回落/反抽超过此值才重新武装(防抖)
MIN_REARM_GAP = 0.25      # 最小绝对 gap ($)

RTH_START = 9 * 60 + 25   # 09:25 ET (含开盘缓冲)
RTH_END = 16 * 60 + 5     # 16:05 ET
PRE_START = 4 * 60        # 04:00 ET (盘前)


# ────────────────────────────────────────────── #
#  飞书通知 (与 live_trader._notify_feishu 同通道)
# ────────────────────────────────────────────── #

class FeishuNotifier:
    """复用 live_trader 的飞书凭据与发送方式"""

    def __init__(self, tag: str = APP_TAG):
        self.tag = tag

    def send(self, msg: str) -> bool:
        try:
            import requests
            ts = datetime.now().strftime('%H:%M:%S')
            app_id = app_secret = None
            for env_path in (ENV_FILE_PATH,
                             os.path.join(_ROOT, '.env')):
                if not os.path.exists(env_path):
                    continue
                for line in open(env_path, encoding='utf-8'):
                    line = line.strip()
                    if line.startswith('FEISHU_APP_ID'):
                        app_id = line.split('=', 1)[1].strip()
                    elif line.startswith('FEISHU_APP_SECRET'):
                        app_secret = line.split('=', 1)[1].strip()
            if not app_id or not app_secret:
                print(f'[WARN] 飞书凭据未配置 (checked D:/.env, {_ROOT}/.env)')
                return False

            token_resp = requests.post(
                'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
                json={'app_id': app_id, 'app_secret': app_secret}, timeout=10)
            td = token_resp.json()
            if td.get('code') != 0:
                print(f'[WARN] 飞书token失败: {td}')
                return False
            token = td['tenant_access_token']

            payload = {
                'receive_id': OPEN_ID,
                'msg_type': 'text',
                'content': json.dumps({'text': f"{self.tag} ⏱{ts}\n{msg}"}),
            }
            resp = requests.post(
                'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
                headers={'Authorization': f'Bearer {token}',
                         'Content-Type': 'application/json'},
                json=payload, timeout=10)
            result = resp.json()
            if result.get('code') == 0:
                print('[OK] 飞书推送成功')
                return True
            print(f'[WARN] 飞书推送失败: {result}')
            return False
        except Exception as e:
            print(f'[WARN] 飞书通知异常: {e}')
            return False


# ────────────────────────────────────────────── #
#  告警逻辑
# ────────────────────────────────────────────── #

class LevelWatcher:
    """价位告警状态机: 触发后需回落/反抽超过 gap 才重新武装"""

    def __init__(self, levels, notifier, log_fn=None):
        self.notifier = notifier
        self.log = log_fn or (lambda s: None)
        self.levels = []
        for price, side, label in levels:
            self.levels.append({
                'price': float(price),
                'side': side,
                'label': label,
                'fired': False,
                'has_prev': False,
                'prev': None,
            })

    def _gap(self, price: float) -> float:
        return max(MIN_REARM_GAP, price * REARM_GAP_RATIO)

    def on_price(self, price: float, change_pct: float = None,
                 extra: str = '') -> None:
        """每轮行情驱动: 返回时内部已处理触发"""
        for lv in self.levels:
            p, side = lv['price'], lv['side']
            prev = lv['prev']
            crossed = False

            if side == 'above':
                if price >= p:
                    if not lv['fired']:
                        if (not lv['has_prev']) or prev is None or prev < p:
                            crossed = True
                # 重新武装: 跌回 p-gap 以下
                if lv['fired'] and price <= p - self._gap(p):
                    lv['fired'] = False
                    self.log(f'[rearm] ${p} (above) 重新武装')
            else:  # below
                if price <= p:
                    if not lv['fired']:
                        if (not lv['has_prev']) or prev is None or prev > p:
                            crossed = True
                if lv['fired'] and price >= p + self._gap(p):
                    lv['fired'] = False
                    self.log(f'[rearm] ${p} (below) 重新武装')

            if crossed:
                lv['fired'] = True
                chg = f' ({change_pct:+.2f}%)' if change_pct is not None else ''
                msg = (f"ASTS {side2sym(side)}${p:.1f} 触发!\n"
                       f"现价 ${price:.2f}{chg}\n{lv['label']}")
                if extra:
                    msg += f"\n{extra}"
                self.log(f'[FIRE] {msg}')
                self.notifier.send(msg)
            lv['prev'] = price
            lv['has_prev'] = True


def side2sym(side: str) -> str:
    return '▲ 站上 ' if side == 'above' else '▼ 跌破 '


def parse_levels(args_levels) -> list:
    """解析 CLI 追加价位: 价:方向:标签"""
    levels = list(DEFAULT_LEVELS)
    for spec in args_levels or []:
        parts = spec.split(':', 2)
        if len(parts) < 2:
            print(f'[WARN] 忽略非法 --level: {spec} (需 价:above|below:标签)')
            continue
        price = float(parts[0])
        side = parts[1].strip().lower()
        label = parts[2] if len(parts) > 2 and parts[2].strip() else f'触及 ${price}'
        levels.append((price, side, label))
    return levels


def in_session_window(now_et, premarket: bool, all_hours: bool) -> bool:
    if all_hours:
        return True
    if now_et.weekday() >= 5:  # 周末
        return False
    minutes = now_et.hour * 60 + now_et.minute
    start = PRE_START if premarket else RTH_START
    return start <= minutes <= RTH_END


# ────────────────────────────────────────────── #
#  主流程
# ────────────────────────────────────────────── #

def main():
    ap = argparse.ArgumentParser(description='ASTS 价位告警 (飞书推送)')
    ap.add_argument('--symbol', default='ASTS.US')
    ap.add_argument('--interval', type=int, default=10, help='轮询间隔秒(默认10)')
    ap.add_argument('--level', action='append', metavar='价:above|below:标签',
                    help='追加告警价位(可多次)')
    ap.add_argument('--premarket', action='store_true', help='允许盘前(04:00 ET起)')
    ap.add_argument('--all-hours', action='store_true', help='24h 轮询(默认仅盘中)')
    ap.add_argument('--test', action='store_true', help='发测试消息后退出')
    ap.add_argument('--once', action='store_true', help='单次检查后退出')
    args = ap.parse_args()

    levels = parse_levels(args.level)
    notifier = FeishuNotifier(APP_TAG)

    # 日志
    log_path = os.path.join(_ROOT, 'logs', 'asts_level_alert.log')
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    log_file = open(log_path, 'a', encoding='utf-8')

    def log(s):
        line = f"[{datetime.now(TZ_CN):%Y-%m-%d %H:%M:%S}] {s}"
        print(line)
        log_file.write(line + '\n')
        log_file.flush()

    if args.test:
        ok = notifier.send('测试告警: ASTS 价位告警守护进程已就绪 '
                           f'(65.5/59.8 监控中, interval={args.interval}s)')
        log(f'[TEST] 发送结果={ok}')
        log_file.close()
        sys.exit(0 if ok else 1)

    log(f'[START] {args.symbol} 告警进程启动 | levels='
        + ', '.join(f'${p}{"^" if s=="above" else "v"}' for p, s, _ in levels)
        + f' | interval={args.interval}s | mode='
        + ('24h' if args.all_hours else '盘中(+盘前)' if args.premarket else '盘中'))

    watcher = LevelWatcher(levels, notifier, log_fn=log)
    provider = LongBridgeDataProvider()
    if not provider.connect():
        log('[FAIL] LongBridge 连接失败, 5s 后重试...')
        time.sleep(5)

    last_quote = {}
    while True:
        try:
            if not provider.connected:
                if not provider.connect():
                    time.sleep(5)
                    continue
            now_et = datetime.now(TZ_ET)
            if not in_session_window(now_et, args.premarket, args.all_hours):
                time.sleep(30)
                continue

            quote = provider.get_quote(args.symbol)
            price = quote.get('price', 0)
            if price and price > 0:
                watcher.on_price(
                    price,
                    change_pct=quote.get('change_pct'),
                    extra=f"日内 {quote.get('low', '-')}~{quote.get('high', '-')}")
                last_quote = quote
            elif last_quote:
                log('[WARN] 行情为空(休市?), 沿用上一价 '
                    f"${last_quote.get('price')}")
            if args.once:
                break
            time.sleep(args.interval)
        except KeyboardInterrupt:
            log('[STOP] 手动停止')
            break
        except Exception as e:
            log(f'[ERR] {e} — 5s 后重试')
            time.sleep(5)

    log('[EXIT] 进程退出')
    log_file.close()


if __name__ == '__main__':
    main()
