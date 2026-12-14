# -*- coding: utf-8 -*-
"""查询订单状态"""
import os, sys, time

env_file = r'D:\qqq-trading-system-main\.env'
with open(env_file, encoding='utf-8') as f:
    for line in f:
        line = line.strip()
        if line and '=' in line and not line.startswith('#'):
            k, v = line.split('=', 1)
            v = v.strip('"').strip("'")
            if 'LONGPORT' in k:
                os.environ[k] = v

from longbridge.openapi import Config, TradeContext
config = Config.from_apikey_env()
trade_ctx = TradeContext(config)

target_id = '1258762535578898432'
for attempt in range(5):
    time.sleep(3)
    orders = trade_ctx.today_orders()
    for o in orders:
        oid = str(getattr(o, 'order_id', ''))
        if oid == target_id:
            status = str(getattr(o, 'status', '?'))
            filled_qty = int(float(getattr(o, 'executed_quantity', 0) or 0))
            filled_price = float(getattr(o, 'executed_price', 0) or 0)
            side = str(getattr(o, 'side', '?'))
            qty = getattr(o, 'quantity', 0)
            print(f'[{attempt+1}] {oid}: {side} {qty}股, status={status}, filled={filled_qty} @ ${filled_price:.2f}')
            break
    else:
        print(f'[{attempt+1}] 订单未找到')
        break
print('最终状态检查完成')
