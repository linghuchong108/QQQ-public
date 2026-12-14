# -*- coding: utf-8 -*-
"""订单系统连通性测试 - LongBridge Paper Trading"""
import os
import sys
import time

# 1. 加载环境变量
ENV_FILE = os.path.join(os.path.dirname(__file__), '.env')
if os.path.exists(ENV_FILE):
    with open(ENV_FILE, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and '=' in line and not line.startswith('#'):
                k, v = line.split('=', 1)
                v = v.strip('"').strip("'")
                if 'LONGPORT' in k:
                    os.environ[k] = v
    print("[OK] .env 已加载")
else:
    print("[FAIL] .env 未找到")
    sys.exit(1)

# 2. 连接 LongBridge
print("\n--- 连接 LongBridge ---")
from longbridge.openapi import Config, QuoteContext, TradeContext

try:
    config = Config.from_apikey_env()
    print(f"  Config: {config}")
    quote_ctx = QuoteContext(config)
    trade_ctx = TradeContext(config)
    print("[OK] 长桥API连接成功")
except Exception as e:
    print(f"[FAIL] 连接失败: {e}")
    sys.exit(1)

# 3. 账户信息
print("\n--- 账户信息 ---")
try:
    assets = trade_ctx.account_balance()
    total_cash = 0.0
    for a in assets:
        cash = float(getattr(a, 'total_cash', 0) or 0)
        currency = str(getattr(a, 'currency', 'USD'))
        total_cash += cash
        print(f"  {currency}: ${cash:,.2f}")
    print(f"  总现金(≈USD): ${total_cash:,.2f}")
except Exception as e:
    print(f"[WARN] 获取账户失败: {e}")

# 4. 当前持仓
print("\n--- 当前持仓 ---")
try:
    positions = trade_ctx.stock_positions()
    has_pos = False
    if positions and hasattr(positions, 'channels'):
        for ch in positions.channels:
            if hasattr(ch, 'positions'):
                for p in ch.positions:
                    qty = int(getattr(p, 'quantity', 0) or 0)
                    if qty > 0:
                        has_pos = True
                        symbol = str(getattr(p, 'symbol', ''))
                        cost = float(getattr(p, 'cost_price', 0) or 0)
                        print(f"  {symbol}: {qty}股, 成本价 ${cost:.2f}")
    if not has_pos:
        print("  (空仓)")
except Exception as e:
    print(f"[WARN] 获取持仓失败: {e}")

# 5. 今日订单
print("\n--- 今日订单 ---")
try:
    orders = trade_ctx.today_orders()
    order_list = list(orders) if orders else []
    if not order_list:
        print("  (无)")
    else:
        for o in order_list[:20]:
            oid = getattr(o, 'order_id', '?')
            sym = getattr(o, 'symbol', '?')
            side = getattr(o, 'side', '?')
            qty = getattr(o, 'quantity', 0)
            status = getattr(o, 'status', '?')
            print(f"  {oid}: {side} {sym} x{qty} [{status}]")
except Exception as e:
    print(f"[WARN] 获取订单失败: {e}")

# 6. QQQ 实时报价
print("\n--- QQQ 实时报价 ---")
try:
    quotes = quote_ctx.quote(['QQQ.US'])
    if quotes and len(quotes) > 0:
        q = quotes[0]
        print(f"  QQQ: last=${q.last_done}, bid=${getattr(q, 'bid', '-')}, ask=${getattr(q, 'ask', '-')}")
        print(f"        vol={getattr(q, 'volume', '-')}, high=${getattr(q, 'high', '-')}, low=${getattr(q, 'low', '-')}")
    else:
        print("  (无数据)")
except Exception as e:
    print(f"[WARN] 获取报价失败: {e}")

# 7. 测试下单（1股 QQQ，市价单，下单后立即查询状态）
print("\n--- 测试下单 ---")
try:
    from decimal import Decimal
    from longbridge.openapi import OrderSide, OrderType, TimeInForceType, OutsideRTH

    resp = trade_ctx.submit_order(
        symbol="QQQ.US",
        order_type=OrderType.MO,       # 市价单
        side=OrderSide.Buy,
        submitted_quantity=Decimal(1),  # 仅1股
        time_in_force=TimeInForceType.Day,
        outside_rth=OutsideRTH.AnyTime,
        remark="test_order_script",
    )
    order_id = str(resp.order_id) if resp else None
    print(f"  下单成功! broker_order_id: {order_id}")

    # 等待1秒后查询状态
    time.sleep(2)
    print("\n--- 查询订单状态 ---")
    orders = trade_ctx.today_orders()
    found = False
    for o in orders:
        oid = str(getattr(o, 'order_id', ''))
        if oid == order_id:
            found = True
            status = str(getattr(o, 'status', '?'))
            filled_qty = int(float(getattr(o, 'executed_quantity', 0) or 0))
            filled_price = float(getattr(o, 'executed_price', 0) or 0)
            print(f"  订单 {oid}: {status}")
            if filled_qty > 0:
                print(f"  成交: {filled_qty}股 @ ${filled_price:.2f}")
            break

    if not found:
        print(f"  [WARN] 未在今日订单中找到 {order_id}")
        # 再查一次
        time.sleep(2)
        orders2 = trade_ctx.today_orders()
        for o in orders2:
            oid = str(getattr(o, 'order_id', ''))
            if oid == order_id:
                status = str(getattr(o, 'status', '?'))
                print(f"  重试找到: {oid} -> {status}")
                break

except Exception as e:
    print(f"[FAIL] 下单失败: {e}")
    import traceback
    traceback.print_exc()

print("\n=== 测试完成 ===")
