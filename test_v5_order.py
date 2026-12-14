"""
测试 LongBridge V5 下单接口
- 测试API连接
- 查询账户信息
- 查询持仓
- 测试下单（模拟盘）
- 分析返回的错误信息
"""
import os
import sys
import traceback
from decimal import Decimal

# 加载环境变量
ENV_FILE_PATH = 'D:/.env'
if os.path.exists(ENV_FILE_PATH):
    with open(ENV_FILE_PATH, encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and '=' in line and not line.startswith('#'):
                k, v = line.split('=', 1)
                v = v.strip('"').strip("'")
                os.environ[k] = v
    print(f"[OK] 已加载环境变量: {ENV_FILE_PATH}")
else:
    print(f"[FAIL] 未找到: {ENV_FILE_PATH}")
    sys.exit(1)

from longbridge.openapi import (
    Config, QuoteContext, TradeContext,
    OrderSide, OrderType, TimeInForceType, OutsideRTH,
    SubType, Period, AdjustType
)

def test_config():
    """测试1: 配置加载"""
    print("\n" + "="*60)
    print("测试1: 配置加载")
    print("="*60)
    try:
        config = Config.from_apikey_env()
        print(f"  [OK] Config 对象创建成功")
        print(f"  [INFO] App Key: {os.environ.get('LONGPORT_APP_KEY', 'N/A')[:8]}...")
        print(f"  [INFO] Access Token: {os.environ.get('LONGPORT_ACCESS_TOKEN', 'N/A')[:20]}...")
        return config
    except Exception as e:
        print(f"  [FAIL] Config 创建失败: {e}")
        traceback.print_exc()
        return None

def test_quote_api(config):
    """测试2: 行情API连接"""
    print("\n" + "="*60)
    print("测试2: 行情API连接")
    print("="*60)
    try:
        quote_ctx = QuoteContext(config)
        print(f"  [OK] QuoteContext 创建成功")
        
        # 测试获取报价
        quotes = quote_ctx.quote(["QQQ.US"])
        if quotes:
            q = quotes[0]
            print(f"  [OK] QQQ行情获取成功")
            print(f"       最新价: ${q.last_done}")
            print(f"       开盘价: ${q.open}")
            print(f"       最高价: ${q.high}")
            print(f"       最低价: ${q.low}")
            print(f"       成交量: {q.volume}")
        return quote_ctx
    except Exception as e:
        print(f"  [FAIL] 行情API失败: {e}")
        traceback.print_exc()
        return None

def test_trade_api(config):
    """测试3: 交易API连接"""
    print("\n" + "="*60)
    print("测试3: 交易API连接")
    print("="*60)
    try:
        trade_ctx = TradeContext(config)
        print(f"  [OK] TradeContext 创建成功")
        return trade_ctx
    except Exception as e:
        print(f"  [FAIL] TradeContext 创建失败: {e}")
        traceback.print_exc()
        return None

def test_account_balance(trade_ctx):
    """测试4: 查询账户余额"""
    print("\n" + "="*60)
    print("测试4: 查询账户余额")
    print("="*60)
    try:
        balance = trade_ctx.account_balance()
        if balance:
            for b in balance:
                print(f"  [OK] 账户余额:")
                print(f"       总现金: ${b.total_cash}")
                print(f"       购买力: ${b.buy_power}")
                print(f"       净资产: ${b.net_assets}")
                print(f"       货币: {b.currency}")
                print(f"       风险等级: {b.risk_level}")
        else:
            print(f"  [WARN] 账户余额为空")
        return True
    except Exception as e:
        print(f"  [FAIL] 查询余额失败: {e}")
        traceback.print_exc()
        return False

def test_stock_positions(trade_ctx):
    """测试5: 查询持仓"""
    print("\n" + "="*60)
    print("测试5: 查询股票/期权持仓")
    print("="*60)
    try:
        positions = trade_ctx.stock_positions()
        if positions and hasattr(positions, 'channels'):
            total = 0
            for channel in positions.channels:
                for pos in channel.positions:
                    total += 1
                    print(f"  [POS] {pos.symbol} | 数量: {pos.quantity} | 成本: ${pos.cost_price}")
            if total == 0:
                print(f"  [INFO] 当前无持仓")
            else:
                print(f"  [OK] 共 {total} 个持仓")
        else:
            print(f"  [INFO] 当前无持仓")
        return True
    except Exception as e:
        print(f"  [FAIL] 查询持仓失败: {e}")
        traceback.print_exc()
        return False

def test_today_orders(trade_ctx):
    """测试6: 查询今日订单"""
    print("\n" + "="*60)
    print("测试6: 查询今日订单")
    print("="*60)
    try:
        orders = trade_ctx.today_orders()
        if orders:
            print(f"  [OK] 今日订单数: {len(orders)}")
            for o in orders[:5]:  # 只显示前5个
                print(f"       {o.order_id} | {o.symbol} | {o.side} | {o.status} | 数量: {o.quantity}")
        else:
            print(f"  [INFO] 今日无订单")
        return True
    except Exception as e:
        print(f"  [FAIL] 查询订单失败: {e}")
        traceback.print_exc()
        return False

def test_submit_order(trade_ctx, quote_ctx):
    """测试7: 提交测试订单（模拟盘）"""
    print("\n" + "="*60)
    print("测试7: 提交测试订单（模拟盘）")
    print("="*60)
    
    # 先获取当前价格
    try:
        quotes = quote_ctx.quote(["QQQ.US"])
        if quotes:
            current_price = float(quotes[0].last_done)
            print(f"  [INFO] QQQ当前价格: ${current_price:.2f}")
        else:
            print(f"  [FAIL] 无法获取QQQ价格")
            return False
    except Exception as e:
        print(f"  [FAIL] 获取价格失败: {e}")
        return False
    
    # 测试不同订单类型
    test_cases = [
        {
            "name": "市价单 (MO)",
            "params": {
                "symbol": "QQQ.US",
                "order_type": OrderType.MO,
                "side": OrderSide.Buy,
                "submitted_quantity": Decimal("1"),
                "time_in_force": TimeInForceType.Day,
                "outside_rth": OutsideRTH.AnyTime,
                "remark": "test_v5_market_order",
            }
        },
        {
            "name": "限价单 (LO)",
            "params": {
                "symbol": "QQQ.US",
                "order_type": OrderType.LO,
                "side": OrderSide.Buy,
                "submitted_quantity": Decimal("1"),
                "time_in_force": TimeInForceType.Day,
                "outside_rth": OutsideRTH.AnyTime,
                "submitted_price": Decimal(str(round(current_price * 0.95, 2))),  # 低于市价5%
                "remark": "test_v5_limit_order",
            }
        },
    ]
    
    results = []
    for tc in test_cases:
        print(f"\n  --- 测试: {tc['name']} ---")
        try:
            resp = trade_ctx.submit_order(**tc['params'])
            if resp and hasattr(resp, 'order_id'):
                print(f"  [OK] 下单成功!")
                print(f"       Order ID: {resp.order_id}")
                results.append({
                    "test": tc['name'],
                    "success": True,
                    "order_id": str(resp.order_id),
                    "error": None
                })
                
                # 尝试取消订单
                try:
                    cancel_resp = trade_ctx.cancel_order(resp.order_id)
                    print(f"  [OK] 订单已取消")
                except Exception as ce:
                    print(f"  [WARN] 取消订单失败: {ce}")
            else:
                print(f"  [WARN] 下单返回异常: {resp}")
                results.append({
                    "test": tc['name'],
                    "success": False,
                    "order_id": None,
                    "error": f"异常响应: {resp}"
                })
        except Exception as e:
            error_msg = str(e)
            print(f"  [FAIL] 下单失败: {error_msg}")
            
            # 分析错误类型
            error_analysis = analyze_error(error_msg)
            print(f"  [分析] {error_analysis}")
            
            results.append({
                "test": tc['name'],
                "success": False,
                "order_id": None,
                "error": error_msg,
                "analysis": error_analysis
            })
    
    return results

def analyze_error(error_msg):
    """分析API返回的错误信息"""
    error_str = str(error_msg).lower()
    
    if "insufficient" in error_str or "balance" in error_str or "资金" in error_str:
        return "资金不足 - 账户余额不足以完成此订单"
    elif "permission" in error_str or "权限" in error_str:
        return "权限不足 - 可能需要开通相关交易权限"
    elif "market" in error_str and "close" in error_str:
        return "市场已闭 - 当前非交易时段"
    elif "symbol" in error_str or "标的" in error_str:
        return "标的无效 - 股票代码不存在或不可交易"
    elif "quantity" in error_str or "数量" in error_str:
        return "数量无效 - 下单数量不符合要求"
    elif "price" in error_str or "价格" in error_str:
        return "价格无效 - 限价超出允许范围"
    elif "rate" in error_str or "limit" in error_str or "频率" in error_str:
        return "频率限制 - 请求过于频繁"
    elif "network" in error_str or "timeout" in error_str or "连接" in error_str:
        return "网络问题 - 连接超时或网络异常"
    elif "auth" in error_str or "token" in error_str:
        return "认证失败 - Token可能已过期"
    elif "order_type" in error_str:
        return "订单类型不支持"
    elif "outside_rth" in error_str or "盘前盘后" in error_str:
        return "盘前盘后交易未开通"
    else:
        return f"未知错误 - 请查看完整错误信息"

def main():
    print("="*60)
    print("LongBridge V5 下单接口测试")
    print("="*60)
    
    # 测试1: 配置
    config = test_config()
    if not config:
        print("\n[ABORT] 配置加载失败，无法继续测试")
        return
    
    # 测试2: 行情
    quote_ctx = test_quote_api(config)
    
    # 测试3: 交易API
    trade_ctx = test_trade_api(config)
    if not trade_ctx:
        print("\n[ABORT] 交易API连接失败，无法继续测试")
        return
    
    # 测试4: 账户余额
    test_account_balance(trade_ctx)
    
    # 测试5: 持仓
    test_stock_positions(trade_ctx)
    
    # 测试6: 今日订单
    test_today_orders(trade_ctx)
    
    # 测试7: 提交订单
    if quote_ctx:
        results = test_submit_order(trade_ctx, quote_ctx)
        
        # 汇总分析
        print("\n" + "="*60)
        print("测试结果汇总")
        print("="*60)
        for r in results:
            status = "SUCCESS" if r['success'] else "FAILED"
            print(f"  {r['test']}: {status}")
            if r['error']:
                print(f"    错误: {r['error'][:100]}")
                if 'analysis' in r:
                    print(f"    分析: {r['analysis']}")
    
    print("\n" + "="*60)
    print("测试完成")
    print("="*60)

if __name__ == "__main__":
    main()
