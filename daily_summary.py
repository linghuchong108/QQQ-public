#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日交易总结推送模块
负责统计当日交易数据并发送飞书消息

增强版指标体系（参考专业量化系统）:
- 基础: 交易次数/胜率/总盈亏/盈亏比
- 风险调整: 期望值/Sharpe/Sortino/最大回撤/恢复因子
- 分布: PnL桶分布/方向分布/合约数分布
- 集中度: 最大亏损占比/Top3盈亏占比
- 规模: 总名义敞口/平均持仓规模/PnL每合约
"""

import os
import json
import math
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional
from zoneinfo import ZoneInfo

# 时区常量
TZ_ET = ZoneInfo("America/New_York")    # 美东时间（自动EDT/EST切换）
TZ_HKT = ZoneInfo("Asia/Shanghai")      # 北京/香港时间


def load_trades_from_records(date_str: str = None) -> List[Dict[str, Any]]:
    """
    从 records 目录加载交易记录
    
    参数:
        date_str: 日期字符串，格式 'YYYY-MM-DD'，为 None 时加载今天的数据
    
    返回:
        交易记录列表
    """
    if date_str is None:
        today_et = datetime.now(TZ_ET).strftime('%Y-%m-%d')
        date_str = today_et
    
    records_dir = os.path.join(os.path.dirname(__file__), 'records')
    target_file = os.path.join(records_dir, f'{date_str}.json')
    
    if not os.path.exists(target_file):
        yesterday_et = (datetime.now(TZ_ET) - timedelta(days=1)).strftime('%Y-%m-%d')
        target_file = os.path.join(records_dir, f'{yesterday_et}.json')
    
    if not os.path.exists(target_file):
        return []
    
    try:
        with open(target_file, 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data.get('trades', [])
    except Exception as e:
        print(f"加载交易记录失败: {e}")
        return []


def _empty_summary(date_str: str) -> Dict[str, Any]:
    """空交易时的默认总结"""
    return {
        'date': date_str,
        'total_trades': 0, 'wins': 0, 'losses': 0, 'breakeven': 0,
        'win_rate': 0.0, 'total_pnl': 0.0,
        'gross_profit': 0.0, 'gross_loss': 0.0,
        'profit_factor': 0.0, 'payoff_ratio': 0.0, 'expectancy': 0.0,
        'sharpe': 0.0, 'sortino': 0.0, 'std_ret': 0.0,
        'max_drawdown': 0.0, 'recovery_factor': 0.0,
        'max_consecutive_wins': 0, 'max_consecutive_losses': 0,
        'best_single_pnl': 0.0, 'best_single_pct': 0.0, 'best_single_symbol': '',
        'worst_single_pnl': 0.0, 'worst_single_pct': 0.0, 'worst_single_symbol': '',
        'avg_win': 0.0, 'avg_loss': 0.0,
        'worst_concentration': 0.0, 'top3_concentration': 0.0,
        'call_stats': {'count': 0, 'wins': 0, 'losses': 0, 'win_rate': 0.0, 'pnl': 0.0},
        'put_stats': {'count': 0, 'wins': 0, 'losses': 0, 'win_rate': 0.0, 'pnl': 0.0},
        'total_notional': 0.0, 'avg_contracts': 0.0, 'pnl_per_contract': 0.0,
        'pnl_buckets': {}, 'contract_buckets': {},
        'strategy': 'QQQ 0DTE v5.2',
        'timestamp': datetime.now(TZ_HKT).strftime('%H:%M')
    }


def calculate_summary(trades: List[Dict[str, Any]], date_str: str) -> Dict[str, Any]:
    """
    计算增强版交易总结数据
    
    指标体系:
      1. 基础统计: 交易次数/胜率/总盈亏/盈亏比
      2. 风险调整收益: 期望值/Sharpe/Sortino/最大回撤/恢复因子
      3. 分布分析: PnL桶分布/方向分布/合约规模分布
      4. 集中度: 最大亏损占比/Top3盈亏占比
      5. 规模指标: 总名义敞口/平均持仓/PnL每合约
    """
    if not trades:
        return _empty_summary(date_str)
    
    # 分离pending（未平仓隔夜持仓）和已完成交易
    pending_trades = [t for t in trades if t.get('result') == 'pending']
    trades = [t for t in trades if t.get('result') != 'pending']
    
    if not trades:
        result = _empty_summary(date_str)
        if pending_trades:
            result['pending_count'] = len(pending_trades)
            result['pending_symbols'] = [t.get('opt_symbol','') for t in pending_trades]
        return result
    
    # ===================== 基础统计 =====================
    total_trades = len(trades)
    wins = sum(1 for t in trades if t.get('result') == 'win')
    losses = sum(1 for t in trades if t.get('result') == 'lose')
    breakeven = sum(1 for t in trades if t.get('result') not in ('win', 'lose'))
    win_rate = (wins / total_trades * 100) if total_trades > 0 else 0.0
    
    pnls = [t.get('pnl_usd', 0) for t in trades]
    total_pnl = sum(pnls)
    
    # 毛盈利 / 毛亏损
    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = sum(abs(p) for p in pnls if p < 0)
    
    # 盈亏比 (Profit Factor)
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    # 平均盈利 / 平均亏损
    winning_pnls = [p for p in pnls if p > 0]
    losing_pnls = [p for p in pnls if p < 0]
    avg_win = sum(winning_pnls) / len(winning_pnls) if winning_pnls else 0.0
    avg_loss = sum(losing_pnls) / len(losing_pnls) if losing_pnls else 0.0
    
    # 盈亏比 (Avg Win / Avg Loss) — 单笔平均盈利与平均亏损之比
    payoff_ratio = abs(avg_win / avg_loss) if avg_loss != 0 else float('inf')
    
    # ===================== 期望值 (Expectancy) =====================
    # E = WinRate × AvgWin - LossRate × |AvgLoss|
    win_prob = wins / total_trades if total_trades > 0 else 0.0
    loss_prob = losses / total_trades if total_trades > 0 else 0.0
    expectancy = win_prob * avg_win + loss_prob * avg_loss  # avg_loss is negative
    
    # ===================== 风险调整指标 =====================
    # 收益率序列
    returns = [t.get('pnl_pct', 0) for t in trades]
    
    # 波动率 (标准差, 样本标准差)
    if len(returns) > 1:
        mean_ret = sum(returns) / len(returns)
        variance = sum((r - mean_ret) ** 2 for r in returns) / (len(returns) - 1)
        std_ret = math.sqrt(variance)
    else:
        mean_ret = returns[0] if returns else 0.0
        std_ret = 0.0
    
    # 下行波动率 (只考虑亏损交易)
    downside_returns = [r for r in returns if r < 0]
    if len(downside_returns) > 1:
        mean_down = sum(downside_returns) / len(downside_returns)
        down_variance = sum((r - mean_down) ** 2 for r in downside_returns) / (len(downside_returns) - 1)
        down_std = math.sqrt(down_variance)
    else:
        down_std = 0.0
    
    # Sharpe Ratio (简化版: 均值/标准差, 假设无风险利率=0)
    sharpe = (mean_ret / std_ret) if std_ret > 0 else 0.0
    
    # Sortino Ratio: 均值/下行标准差
    sortino = (mean_ret / down_std) if down_std > 0 else 0.0
    
    # 最大回撤 (Max Drawdown) - 基于累计PnL曲线
    cumulative_pnls = []
    running_total = 0.0
    for p in pnls:
        running_total += p
        cumulative_pnls.append(running_total)
    
    peak = float('-inf')
    max_drawdown = 0.0
    for cp in cumulative_pnls:
        if cp > peak:
            peak = cp
        dd = peak - cp
        if dd > max_drawdown:
            max_drawdown = dd
    
    # 恢复因子 (Recovery Factor)
    recovery_factor = abs(total_pnl / max_drawdown) if max_drawdown > 0 else float('inf')
    
    # ===================== 连续统计 =====================
    max_consecutive_wins, max_consecutive_losses = _calculate_streaks(trades)
    
    # ===================== 单笔最佳/最差 =====================
    best_single = max(trades, key=lambda x: x.get('pnl_usd', 0))
    worst_single = min(trades, key=lambda x: x.get('pnl_usd', 0))
    
    best_single_pnl = best_single.get('pnl_usd', 0)
    best_single_pct = best_single.get('pnl_pct', 0)
    best_single_symbol = best_single.get('opt_symbol', '')
    worst_single_pnl = worst_single.get('pnl_usd', 0)
    worst_single_pct = worst_single.get('pnl_pct', 0)
    worst_single_symbol = worst_single.get('opt_symbol', '')
    
    # ===================== 集中度分析 =====================
    # 最大亏损占总盈亏的比例
    worst_concentration = (abs(worst_single_pnl) / abs(total_pnl) * 100) if total_pnl != 0 else 0.0
    
    # Top3 盈亏占比
    sorted_pnls = sorted(pnls, reverse=True)
    top3_pnl = sum(sorted_pnls[:3])
    top3_concentration = (top3_pnl / abs(total_pnl) * 100) if total_pnl != 0 else 0.0
    
    # ===================== 方向分布 =====================
    call_trades = [t for t in trades if t.get('dir') == 'call']
    put_trades = [t for t in trades if t.get('dir') == 'put']
    
    call_stats = _calculate_direction_stats(call_trades, 'CALL')
    put_stats = _calculate_direction_stats(put_trades, 'PUT')
    
    # ===================== 规模指标 =====================
    # 总名义敞口 (entry_price × contracts × 100)
    total_notional = sum(t.get('entry_price', 0) * t.get('contracts', 0) * 100 for t in trades)
    # 平均持仓规模 (合约数)
    total_contracts = sum(t.get('contracts', 0) for t in trades)
    avg_contracts = total_contracts / total_trades if total_trades > 0 else 0
    # PnL每合约
    pnl_per_contract = total_pnl / total_contracts if total_contracts > 0 else 0
    
    # ===================== PnL桶分布 =====================
    pnl_buckets = _calculate_pnl_buckets(returns)
    
    # ===================== 合约数分布 =====================
    contract_buckets = _calculate_contract_buckets(trades)
    
    # ===== 信号类型归因统计 =====
    signal_stats = _calculate_signal_stats(trades)

    return {
            # 基础
            'date': date_str,
            'total_trades': total_trades,
            'wins': wins,
            'losses': losses,
            'breakeven': breakeven,
            'win_rate': win_rate,
            'total_pnl': total_pnl,
            'gross_profit': gross_profit,
            'gross_loss': gross_loss,
            'profit_factor': profit_factor,
            'payoff_ratio': payoff_ratio,
            'expectancy': expectancy,

            # 风险调整
            'sharpe': sharpe,
            'sortino': sortino,
            'std_ret': std_ret,
            'max_drawdown': max_drawdown,
            'recovery_factor': recovery_factor,

            # 连续
            'max_consecutive_wins': max_consecutive_wins,
            'max_consecutive_losses': max_consecutive_losses,

            # 单笔
            'best_single_pnl': best_single_pnl,
            'best_single_pct': best_single_pct,
            'best_single_symbol': best_single_symbol,
            'worst_single_pnl': worst_single_pnl,
            'worst_single_pct': worst_single_pct,
            'worst_single_symbol': worst_single_symbol,

            # 均值
            'avg_win': avg_win,
            'avg_loss': avg_loss,

            # 集中度
            'worst_concentration': worst_concentration,
            'top3_concentration': top3_concentration,

            # 方向
            'call_stats': call_stats,
            'put_stats': put_stats,

            # 规模
            'total_notional': total_notional,
            'avg_contracts': avg_contracts,
            'pnl_per_contract': pnl_per_contract,

            # 分布
            'pnl_buckets': pnl_buckets,
            'contract_buckets': contract_buckets,

            # 信号归因
            'signal_stats': signal_stats,

            'strategy': 'QQQ 0DTE v5.2',
            'timestamp': datetime.now(TZ_HKT).strftime('%H:%M'),
            # 隔夜持仓
            'pending_count': len(pending_trades),
            'pending_symbols': [t.get('opt_symbol','') for t in pending_trades],
        }


def _calculate_direction_stats(trades: List[Dict[str, Any]], direction_name: str) -> Dict[str, Any]:
    """计算方向统计"""
    if not trades:
        return {
            'count': 0, 'wins': 0, 'losses': 0, 'win_rate': 0.0, 'pnl': 0.0
        }
    
    wins = sum(1 for t in trades if t.get('result') == 'win')
    losses = sum(1 for t in trades if t.get('result') == 'lose')
    win_rate = (wins / len(trades) * 100) if trades else 0.0
    pnl = sum(t.get('pnl_usd', 0) for t in trades)
    
    return {
        'count': len(trades), 'wins': wins, 'losses': losses,
        'win_rate': win_rate, 'pnl': pnl
    }


def _calculate_pnl_buckets(returns: List[float]) -> Dict[str, int]:
    """
    计算PnL百分比桶分布
    
    桶定义:
      -50%以下 | -30%~-50% | -10%~-30% | -10%~0% | 0%~5% | 5%~10% | 10%~20% | 20%~50% | 50%以上
    """
    buckets = {
        '-50%以下': 0, '-50%~-30%': 0, '-30%~-10%': 0, '-10%~0%': 0,
        '0%~5%': 0, '5%~10%': 0, '10%~20%': 0, '20%~50%': 0, '50%以上': 0
    }
    
    for r in returns:
        if r < -50:
            buckets['-50%以下'] += 1
        elif r < -30:
            buckets['-50%~-30%'] += 1
        elif r < -10:
            buckets['-30%~-10%'] += 1
        elif r < 0:
            buckets['-10%~0%'] += 1
        elif r < 5:
            buckets['0%~5%'] += 1
        elif r < 10:
            buckets['5%~10%'] += 1
        elif r < 20:
            buckets['10%~20%'] += 1
        elif r < 50:
            buckets['20%~50%'] += 1
        else:
            buckets['50%以上'] += 1
    
    return buckets


def _calculate_contract_buckets(trades: List[Dict[str, Any]]) -> Dict[str, int]:
    """
    计算合约数桶分布
    
    桶定义:
      <1k | 1k~5k | 5k~10k | 10k~15k | 15k~20k | >20k
    """
    buckets = {'<1k': 0, '1k~5k': 0, '5k~10k': 0, '10k~15k': 0, '15k~20k': 0, '>20k': 0}
    
    for t in trades:
        c = t.get('contracts', 0)
        if c < 1000:
            buckets['<1k'] += 1
        elif c < 5000:
            buckets['1k~5k'] += 1
        elif c < 10000:
            buckets['5k~10k'] += 1
        elif c < 15000:
            buckets['10k~15k'] += 1
        elif c < 20000:
            buckets['15k~20k'] += 1
        else:
            buckets['>20k'] += 1
    
    return buckets


def _calculate_streaks(trades: List[Dict[str, Any]]) -> tuple:
    """计算最大连续胜负记录"""
    if not trades:
        return 0, 0
    
    max_wins = 0
    max_losses = 0
    current_wins = 0
    current_losses = 0
    
    for trade in trades:
        result = trade.get('result')
        if result == 'win':
            current_wins += 1
            current_losses = 0
            max_wins = max(max_wins, current_wins)
        elif result == 'lose':
            current_losses += 1
            current_wins = 0
            max_losses = max(max_losses, current_losses)
    
    return max_wins, max_losses


def _calculate_signal_stats(trades: List[Dict]) -> List[Dict]:
    """
    按 entry_signal.primary_type 或 signal_type 分组统计胜率
    
    返回 [{type, count, wins, pnl, avg_pnl}, ...] 按胜率降序
    """
    from collections import defaultdict

    groups = defaultdict(lambda: {'count': 0, 'wins': 0, 'pnl': 0.0})

    for t in trades:
        # 优先使用 entry_signal.primary_type，回退到 signal_type，再回退到 dir
        entry_sig = t.get('entry_signal', {})
        sig_name = entry_sig.get('primary_type', '') if isinstance(entry_sig, dict) else ''
        if not sig_name:
            sig_name = t.get('signal_type', '')
        if not sig_name:
            sig_name = 'unknown'

        g = groups[sig_name]
        g['count'] += 1
        g['pnl'] += t.get('pnl_usd', 0)
        if t.get('result') == 'win':
            g['wins'] += 1

    result = []
    for sig_name, g in groups.items():
        result.append({
            'type': sig_name,
            'count': g['count'],
            'wins': g['wins'],
            'pnl': round(g['pnl'], 2),
        })
    # 按胜率降序
    result.sort(key=lambda x: x['wins'] / x['count'] if x['count'] > 0 else 0, reverse=True)
    return result


def _fmt_pnl(p: float) -> str:
    """格式化PnL数字"""
    if p >= 0:
        return f"+${p:,.0f}"
    return f"-${abs(p):,.0f}"


def _fmt_dd(p: float) -> str:
    """格式化回撤(总是负数)"""
    return f"-${abs(p):,.0f}"


def _fmt_pct(p: float) -> str:
    """格式化百分比"""
    return f"{p:+.1f}" if p != 0 else "0.0"


def _fmt_inf(v) -> str:
    """处理无穷大值"""
    if v == float('inf'):
        return "∞"
    return f"{v:.2f}"


def format_summary_message(summary: Dict[str, Any]) -> str:
    """
    格式化增强版总结消息
    
    指标分类:
      ① 核心绩效: 交易次数/胜率/总盈亏/盈亏比/期望值
      ② 风险指标: Sharpe/Sortino/最大回撤/恢复因子/波动率
      ③ 分布分析: PnL桶/方向分布/合约规模
      ④ 集中度: 最大亏损占比/Top3占比
      ⑤ 规模: 名义敞口/每合约PnL
    """
    if summary['total_trades'] == 0:
        return f"""📊 日终总结 {summary['date']}

📈 暂无交易记录
系统已就绪，等待交易信号...

⏱️ {summary['timestamp']}"""
    
    s = summary
    lines = []
    
    # ===== 标题 =====
    lines.append(f"📊 日终总结 {s['date']}")
    lines.append("")
    
    # 隔夜持仓提示
    if s.get('pending_count'):
        syms = ', '.join(s.get('pending_symbols', []))
        lines.append(f"⏳ 隔夜未平仓: {s['pending_count']}笔 ({syms})")
        lines.append("  （不计入当日统计，次日平仓后自动对账）")
        lines.append("")
    
    # ===== ① 核心绩效 =====
    lines.append("━━━ ① 核心绩效 ━━━")
    lines.append(f"📈 {s['total_trades']}笔 | 🟢{s['wins']}胜 🟡{s['breakeven']}平 🔴{s['losses']}负 | 胜率 {s['win_rate']:.1f}%")
    lines.append(f"💰 总盈亏 {_fmt_pnl(s['total_pnl'])}")
    lines.append(f"📊 毛盈利 {_fmt_pnl(s['gross_profit'])} / 毛亏损 {_fmt_pnl(-s['gross_loss'])}")
    lines.append(f"📐 盈亏比(Profit Factor) {_fmt_inf(s['profit_factor'])}")
    lines.append(f"📐 赔率(Payoff Ratio) {_fmt_inf(s['payoff_ratio'])}")
    lines.append(f"🎯 期望值(Expectancy) {_fmt_pnl(s['expectancy'])}/笔")
    lines.append("")
    
    # ===== ② 风险指标 =====
    lines.append("━━━ ② 风险指标 ━━━")
    lines.append(f"📊 Sharpe Ratio {_fmt_pct(s['sharpe'])}")
    lines.append(f"📊 Sortino Ratio {_fmt_pct(s['sortino'])}")
    lines.append(f"📊 波动率(Std) {_fmt_pct(s['std_ret'])}%")
    lines.append(f"📉 最大回撤 {_fmt_dd(s['max_drawdown'])}")
    lines.append(f"📈 恢复因子(Recovery) {_fmt_inf(s['recovery_factor'])}")
    lines.append("")
    
    # ===== ③ 方向分布 =====
    lines.append("━━━ ③ 方向分布 ━━━")
    cs = s['call_stats']
    ps = s['put_stats']
    lines.append(f"🔵 CALL: {cs['count']}笔 (胜率 {cs['win_rate']:.1f}%) | PnL {_fmt_pnl(cs['pnl'])}")
    lines.append(f"🔴 PUT:  {ps['count']}笔 (胜率 {ps['win_rate']:.1f}%) | PnL {_fmt_pnl(ps['pnl'])}")

    # ===== [ALPHA-v7] 信号类型归因 =====
    ss = s.get('signal_stats', [])
    if ss:
        lines.append(f"📊 信号类型胜率统计")
        for sig_entry in ss:
            sig_name = sig_entry.get('type', 'unknown')
            sig_count = sig_entry.get('count', 0)
            sig_win = sig_entry.get('wins', 0)
            sig_pnl = sig_entry.get('pnl', 0)
            sig_win_rate = (sig_win / sig_count * 100) if sig_count > 0 else 0
            sig_avg = sig_pnl / sig_count if sig_count > 0 else 0
            # 标记优秀/警告
            prefix = '✅' if sig_win_rate >= 60 else ('⚠️' if sig_win_rate >= 40 else '❌')
            lines.append(f"  {prefix} {sig_name}: {sig_count}笔 {sig_win_rate:.0f}%胜率 {_fmt_pnl(sig_pnl)} (均{_fmt_pnl(sig_avg)})")
        lines.append("")
    
    # ===== ④ 单笔表现 =====
    lines.append("━━━ ④ 单笔表现 ━━━")
    lines.append(f"🏆 最佳 {_fmt_pnl(s['best_single_pnl'])} ({_fmt_pct(s['best_single_pct'])}%) {s['best_single_symbol']}")
    lines.append(f"💀 最差 {_fmt_pnl(s['worst_single_pnl'])} ({_fmt_pct(s['worst_single_pct'])}%) {s['worst_single_symbol']}")
    lines.append(f"📊 平均盈利 {_fmt_pnl(s['avg_win'])} / 平均亏损 {_fmt_pnl(s['avg_loss'])}")
    lines.append("")
    
    # ===== ⑤ 连续统计 =====
    lines.append("━━━ ⑤ 连续统计 ━━━")
    lines.append(f"🔥 最长连胜 {s['max_consecutive_wins']}笔")
    lines.append(f"❄️ 最长连亏 {s['max_consecutive_losses']}笔")
    lines.append("")
    
    # ===== ⑥ 集中度 =====
    lines.append("━━━ ⑥ 集中度 ━━━")
    lines.append(f"⚠️ 最大亏损占总盈亏 {s['worst_concentration']:.1f}%")
    lines.append(f"📊 Top3交易贡献 {s['top3_concentration']:.1f}%")
    lines.append("")
    
    # ===== ⑦ PnL桶分布 =====
    lines.append("━━━ ⑦ PnL% 分布 ━━━")
    buckets = s.get('pnl_buckets', {})
    bucket_labels = ['-50%以下', '-50%~-30%', '-30%~-10%', '-10%~0%', '0%~5%', '5%~10%', '10%~20%', '20%~50%', '50%以上']
    bucket_parts = []
    for label in bucket_labels:
        count = buckets.get(label, 0)
        if count > 0:
            bucket_parts.append(f"{label}: {count}")
    lines.append("  " + " | ".join(bucket_parts) if bucket_parts else "  无数据")
    lines.append("")
    
    # ===== ⑧ 规模 =====
    lines.append("━━━ ⑧ 规模指标 ━━━")
    lines.append(f"💼 总名义敞口 ${s['total_notional']:,.0f}")
    lines.append(f"📏 平均持仓 {s['avg_contracts']:,.0f}张")
    lines.append(f"📊 PnL/合约 ${s['pnl_per_contract']:.2f}")
    lines.append("")
    
    # ===== 底部 =====
    lines.append(f"🤖 {s['strategy']}")
    lines.append(f"⏱️ {s['timestamp']}")
    
    return "\n".join(lines)


def send_daily_summary(summary: Dict[str, Any], feishu_client=None) -> bool:
    """
    发送每日交易总结到飞书
    
    参数:
        summary: 交易总结数据
        feishu_client: 飞书客户端实例（可选）
    
    返回:
        是否发送成功
    """
    message = format_summary_message(summary)
    
    # 如果提供了飞书客户端，使用它发送
    if feishu_client:
        try:
            # 这里需要根据实际的飞书客户端API调整
            # feishu_client.send_message(message)
            print(f"飞书消息发送:\n{message}")
            return True
        except Exception as e:
            print(f"发送飞书消息失败: {e}")
            return False
    
    # 否则打印到控制台（用于测试）
    print(f"\n{'='*60}")
    print("📊 每日交易总结")
    print(f"{'='*60}")
    print(message)
    print(f"{'='*60}\n")
    
    return True


def get_latest_trading_day() -> str:
    """获取最近一个交易日（美东时间）"""
    now_et = datetime.now(TZ_ET)
    
    # 如果是周末，返回上周五
    if now_et.weekday() >= 5:  # 5=周六, 6=周日
        days_since_friday = now_et.weekday() - 4
        last_trading_day = now_et - timedelta(days=days_since_friday)
        return last_trading_day.strftime('%Y-%m-%d')
    
    # 如果是工作日但早于9:30，返回昨天
    if now_et.hour < 9 or (now_et.hour == 9 and now_et.minute < 30):
        yesterday = now_et - timedelta(days=1)
        # 检查是否是周末
        if yesterday.weekday() >= 5:
            days_since_friday = yesterday.weekday() - 4
            return (yesterday - timedelta(days=days_since_friday)).strftime('%Y-%m-%d')
        return yesterday.strftime('%Y-%m-%d')
    
    return now_et.strftime('%Y-%m-%d')


def main():
    """主函数 - 用于测试"""
    print("📊 每日交易总结测试")
    print("="*60)
    
    # 获取最近交易日
    trading_day = get_latest_trading_day()
    print(f"📅 交易日: {trading_day}")
    
    # 加载交易记录
    trades = load_trades_from_records(trading_day)
    print(f"📝 交易笔数: {len(trades)}")
    
    # 计算总结
    summary = calculate_summary(trades, trading_day)
    
    # 格式化并显示
    message = format_summary_message(summary)
    print(message)
    
    # 发送测试
    print("\n🔍 测试完成")


if __name__ == '__main__':
    main()
