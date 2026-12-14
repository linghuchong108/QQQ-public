"""
获取2026-06-12 QQQ 1分钟K线数据并分析信号触发情况
"""
import os
import sys
import json
from datetime import datetime, timedelta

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

from longbridge.openapi import (
    Config, QuoteContext, TradeContext,
    Period, AdjustType, TradeSessions
)

def main():
    config = Config.from_apikey_env()
    quote_ctx = QuoteContext(config)
    
    print("="*80)
    print("QQQ 2026-06-12 K线数据获取与信号分析")
    print("="*80)
    
    # 获取历史K线 - 用candlesticks获取最近的数据
    print("\n[1] 获取QQQ 1分钟K线...")
    try:
        # 获取最近500根K线
        candles = quote_ctx.candlesticks("QQQ.US", Period.Min_1, 500, AdjustType.NoAdjust, TradeSessions.All)
        print(f"  获取到 {len(candles)} 根K线")
        
        # 找到6月12日的K线
        june12_candles = []
        for c in candles:
            dt = str(c.timestamp)
            if '2026-06-12' in dt or '20260612' in dt:
                june12_candles.append(c)
        
        print(f"  6月12日K线数: {len(june12_candles)}")
        
        if june12_candles:
            print(f"\n[2] 6月12日K线详情:")
            for i, c in enumerate(june12_candles[:20]):
                print(f"  [{i:3d}] {c.timestamp} | O:{c.open:>8.2f} H:{c.high:>8.2f} L:{c.low:>8.2f} C:{c.close:>8.2f} V:{c.volume:>10}")
            
            if len(june12_candles) > 20:
                print(f"  ... 共 {len(june12_candles)} 根，显示前20根")
            
            # 计算关键指标
            opens = [float(c.open) for c in june12_candles]
            highs = [float(c.high) for c in june12_candles]
            lows = [float(c.low) for c in june12_candles]
            closes = [float(c.close) for c in june12_candles]
            volumes = [int(c.volume) for c in june12_candles]
            
            print(f"\n[3] 统计分析:")
            print(f"  开盘价: ${opens[0]:.2f}")
            print(f"  收盘价: ${closes[-1]:.2f}")
            print(f"  最高价: ${max(highs):.2f}")
            print(f"  最低价: ${min(lows):.2f}")
            print(f"  日内振幅: {(max(highs)-min(lows))/opens[0]*100:.2f}%")
            print(f"  涨跌幅: {(closes[-1]-opens[0])/opens[0]*100:.2f}%")
            print(f"  平均成交量: {sum(volumes)/len(volumes):.0f}")
            print(f"  最大单根成交量: {max(volumes)}")
            
            # 保存完整数据
            candle_data = []
            for c in june12_candles:
                candle_data.append({
                    'timestamp': str(c.timestamp),
                    'open': float(c.open),
                    'high': float(c.high),
                    'low': float(c.low),
                    'close': float(c.close),
                    'volume': int(c.volume),
                    'turnover': float(c.turnover) if hasattr(c, 'turnover') else 0
                })
            
            with open('D:/qqq-trading-system-main/data/klines/QQQ_2026-06-12_full.json', 'w') as f:
                json.dump(candle_data, f, indent=2)
            print(f"\n  已保存完整K线数据到: data/klines/QQQ_2026-06-12_full.json")
            
            # 简单信号分析
            print(f"\n[4] 信号触发分析:")
            analyze_signals(candle_data)
        else:
            print("\n  [WARN] 未找到6月12日K线数据")
            # 显示最后几根K线的时间
            print(f"\n  最后10根K线时间:")
            for c in candles[-10:]:
                print(f"    {c.timestamp}")
                
    except Exception as e:
        print(f"  [FAIL] 获取K线失败: {e}")
        import traceback
        traceback.print_exc()

def analyze_signals(candles):
    """简单信号分析 - 检查可能的入场点"""
    if len(candles) < 20:
        print("  K线数量不足，无法分析")
        return
    
    signals = []
    
    for i in range(20, len(candles)):
        c = candles[i]
        close = c['close']
        open_ = c['open']
        high = c['high']
        low = c['low']
        volume = c['volume']
        
        # 计算简单指标
        lookback = 10
        recent_closes = [candles[j]['close'] for j in range(i-lookback, i)]
        recent_volumes = [candles[j]['volume'] for j in range(i-lookback, i)]
        avg_volume = sum(recent_volumes) / len(recent_volumes) if recent_volumes else 1
        avg_close = sum(recent_closes) / len(recent_closes) if recent_closes else close
        
        # RSI计算
        gains = []
        losses = []
        for j in range(i-14, i):
            change = candles[j]['close'] - candles[j-1]['close']
            if change > 0:
                gains.append(change)
                losses.append(0)
            else:
                gains.append(0)
                losses.append(abs(change))
        
        avg_gain = sum(gains) / 14 if gains else 0
        avg_loss = sum(losses) / 14 if losses else 0.001
        rs = avg_gain / avg_loss if avg_loss > 0 else 100
        rsi = 100 - (100 / (1 + rs))
        
        # 检查条件
        body = abs(close - open_)
        body_pct = body / open_ if open_ > 0 else 0
        volume_ratio = volume / avg_volume if avg_volume > 0 else 1
        
        # 简单的做多信号条件
        bullish = (
            close > open_ and  # 阳线
            body_pct > 0.001 and  # 有一定实体
            rsi < 70 and  # 未超买
            rsi > 30 and  # 未超卖
            volume_ratio > 0.8  # 成交量不是太低
        )
        
        # 简单的做空信号条件
        bearish = (
            close < open_ and  # 阴线
            body_pct > 0.001 and
            rsi > 30 and
            rsi < 70 and
            volume_ratio > 0.8
        )
        
        if bullish or bearish:
            direction = "LONG" if bullish else "SHORT"
            signals.append({
                'index': i,
                'timestamp': c['timestamp'],
                'direction': direction,
                'price': close,
                'rsi': rsi,
                'body_pct': body_pct * 100,
                'volume_ratio': volume_ratio
            })
    
    if signals:
        print(f"  找到 {len(signals)} 个潜在信号:")
        for s in signals[:20]:
            print(f"    [{s['index']:3d}] {s['timestamp']} | {s['direction']:5s} | ${s['price']:>8.2f} | RSI:{s['rsi']:5.1f} | Body:{s['body_pct']:5.2f}% | Vol:{s['volume_ratio']:5.2f}x")
    else:
        print(f"  未找到符合条件的信号")
    
    # 分析可能的问题
    print(f"\n[5] 可能的未触发原因分析:")
    
    # 检查RSI分布
    rsi_values = []
    for i in range(20, len(candles)):
        gains = []
        losses = []
        for j in range(i-14, i):
            change = candles[j]['close'] - candles[j-1]['close']
            if change > 0:
                gains.append(change)
                losses.append(0)
            else:
                gains.append(0)
                losses.append(abs(change))
        avg_gain = sum(gains) / 14 if gains else 0
        avg_loss = sum(losses) / 14 if losses else 0.001
        rs = avg_gain / avg_loss if avg_loss > 0 else 100
        rsi = 100 - (100 / (1 + rs))
        rsi_values.append(rsi)
    
    if rsi_values:
        avg_rsi = sum(rsi_values) / len(rsi_values)
        min_rsi = min(rsi_values)
        max_rsi = max(rsi_values)
        print(f"  RSI分布: 平均={avg_rsi:.1f}, 最低={min_rsi:.1f}, 最高={max_rsi:.1f}")
        
        # 统计RSI在不同区间的比例
        oversold = sum(1 for r in rsi_values if r < 30) / len(rsi_values) * 100
        overbought = sum(1 for r in rsi_values if r > 70) / len(rsi_values) * 100
        normal = 100 - oversold - overbought
        print(f"  RSI区间: 超卖(<30)={oversold:.1f}%, 正常(30-70)={normal:.1f}%, 超买(>70)={overbought:.1f}%")
    
    # 检查成交量
    volumes = [c['volume'] for c in candles]
    avg_vol = sum(volumes) / len(volumes)
    low_vol_count = sum(1 for v in volumes if v < avg_vol * 0.5)
    print(f"  成交量: 平均={avg_vol:.0f}, 低量K线数={low_vol_count} ({low_vol_count/len(volumes)*100:.1f}%)")

if __name__ == "__main__":
    main()
