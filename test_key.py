import os
from longbridge.openapi import Config, QuoteContext
from longbridge.openapi.exceptions import OpenApiException

# 1. 配置环境变量（请替换为您的实际凭证）
os.environ["LONGPORT_APP_KEY"] = "LONGBRIDGE_APP_KEY"
os.environ["LONGPORT_ACCESS_TOKEN"] = "LONGBRIDGE_ACCESS_TOKEN"
os.environ["LONGPORT_ENV"] = "sim" # ⚠️ 关键：模拟环境必须设置为 sim

def verify_credentials():
    try:
    # 2. 从环境变量加载配置
        config = Config.from_env()
            
    # 3. 初始化行情上下文
        ctx = QuoteContext(config)
            
    # 4. 调用轻量级接口验证（获取交易日历，无需行情权限）
        dates = ctx.trade_date()
        print("✅ 验证成功！凭证有效且网络连通。")
        print(f"📅 接口返回示例: {dates}")
            
    except OpenApiException as e:
        print(f"❌ API 验证失败: {e}")
            
           # 针对 401004 错误的专项提示
        if e.code == 401004:
            print("\n🔍 针对 401004 (token invalid) 的排查清单:")
        print("1. 检查 Token 是否完整复制（无首尾空格或换行符）")
        print("2. 确认 Token 未过期（OAuth Access Token 默认有效期 2 小时）")
        print("3. 确认 App Key 与 Token 属于同一开发者应用")
        print("4. 确认环境变量 LONGPORT_ENV=sim 已正确设置（模拟/生产 Token 不互通）")
        print("5. 若使用 HMAC 认证，请检查 App Secret 是否匹配")
    except Exception as e:
        print(f"❌ 运行异常: {e}")

if __name__ == "__main__":
    verify_credentials()
