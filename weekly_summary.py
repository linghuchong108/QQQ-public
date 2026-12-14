#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每周交易总结模块
统计本周（周一至周五）的交易数据并生成周报

增强版指标体系:
- 基础: 本周交易总数/总胜率/总盈亏/盈亏比
- 每日拆分: 每天的PnL/胜率/交易数
- 风险调整: 周度Sharpe/Sortino/最大回撤
- 策略分析: 方向偏好/最佳最差日/连续统计
"""

import os
import json
import math
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional
from zoneinfo import ZoneInfo

# 时区常量
TZ_ET = ZoneInfo("America/New_York")
TZ_HKT = ZoneInfo("Asia/Shanghai")


def load_week_trades(week_end_date: str = None) -> Dict[str, List[Dict[str, Any]]]:
    """
    加载一周的交易记录（周一至指定日期）

    参数:
        week_end_date: 周结束日期（周五），格式 'YYYY-MM-DD'，为 None 时自动计算本周五

    返回:
        {日期字符串: 交易列表} 的字典
    """
    if week_end_date is None:
        now_et = datetime.now(TZ_ET)
        # 找到本周五
        days_until_friday = 4 - now_et.weekday()  # 4 = Friday
        if days_until_friday < 0:
            days_until_friday += 7
        friday = now_et + timedelta(days=days_until_friday)
        week_end_date = friday.strftime('%Y-%m-%d')

    end_dt = datetime.strptime(week_end_date, '%Y-%m-%d')
    # 周一 = end_dt - 4天
    start_dt = end_dt - timedelta(days=4)

    records_dir = os.path.join(os.path.dirname(__file__), 'records')
    week_data = {}

    current = start_dt
    while current <= end_dt:
        date_str = current.strftime('%Y-%m-%d')
        file_path = os.path.join(records_dir, f'{date_str}.json')
        if os.path.exists(file_path):
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    trades = data.get('trades', [])
                    if trades:
                        week_data[date_str] = trades
            except Exception as e:
                print(f"加载 {date_str} 记录失败: {e}")
        current += timedelta(days=1)

    return week_data


def calculate_weekly_summary(week_data: Dict[str, List[Dict[str, Any]]],
                              week_end_date: str) -> Dict[str, Any]:
    """
    计算周度交易总结

    参数:
        week_data: {日期: 交易列表} 字典
        week_end_date: 周结束日期

    返回:
        周度总结字典
    """
    # 合并所有交易
    all_trades = []
    for date_str in sorted(week_data.keys()):
        for trade in week_data[date_str]:
            trade_copy = trade.copy()
            trade_copy['_record_date'] = date_str
            all_trades.append(trade_copy)

    if not all_trades:
        return _empty_weekly_summary(week_end_date)

    # 过滤pending（未平仓隔夜持仓）
    all_trades = [t for t in all_trades if t.get('result') not in ('pending', 'PENDING')]
    if not all_trades:
        return _empty_weekly_summary(week_end_date)

    # ===================== 基础统计 =====================
    total_trades = len(all_trades)
    # 标准化result字段（处理大小写不一致: 'Win'/'WIN'/'win'/'LOSE'/'lose'/'Lose'）
    for t in all_trades:
        r = t.get('result', '')
        if isinstance(r, str):
            t['result'] = r.lower().strip()

    wins = sum(1 for t in all_trades if t.get('result') == 'win')
    losses = sum(1 for t in all_trades if t.get('result') == 'lose')
    breakeven = total_trades - wins - losses
    win_rate = (wins / total_trades * 100) if total_trades > 0 else 0.0

    pnls = [t.get('pnl_usd', 0) for t in all_trades]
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

    # 赔率 (Payoff Ratio)
    payoff_ratio = abs(avg_win / avg_loss) if avg_loss != 0 else float('inf')

    # 期望值
    win_prob = wins / total_trades if total_trades > 0 else 0.0
    loss_prob = losses / total_trades if total_trades > 0 else 0.0
    expectancy = win_prob * avg_win + loss_prob * avg_loss

    # ===================== 风险调整指标 =====================
    returns = [t.get('pnl_pct', 0) for t in all_trades]

    if len(returns) > 1:
        mean_ret = sum(returns) / len(returns)
        variance = sum((r - mean_ret) ** 2 for r in returns) / (len(returns) - 1)
        std_ret = math.sqrt(variance)
    else:
        mean_ret = returns[0] if returns else 0.0
        std_ret = 0.0

    downside_returns = [r for r in returns if r < 0]
    if len(downside_returns) > 1:
        mean_down = sum(downside_returns) / len(downside_returns)
        down_variance = sum((r - mean_down) ** 2 for r in downside_returns) / (len(downside_returns) - 1)
        down_std = math.sqrt(down_variance)
    else:
        down_std = 0.0

    sharpe = (mean_ret / std_ret) if std_ret > 0 else 0.0
    sortino = (mean_ret / down_std) if down_std > 0 else 0.0

    # 最大回撤（基于累计PnL曲线）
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

    recovery_factor = abs(total_pnl / max_drawdown) if max_drawdown > 0 else float('inf')

    # ===================== 每日拆分 =====================
    daily_stats = {}
    for date_str in sorted(week_data.keys()):
        day_trades = week_data[date_str]
        day_pnls = [t.get('pnl_usd', 0) for t in day_trades]
        day_wins = sum(1 for t in day_trades if t.get('result') == 'win')
        day_losses = sum(1 for t in day_trades if t.get('result') == 'lose')
        day_total = len(day_trades)
        day_win_rate = (day_wins / day_total * 100) if day_total > 0 else 0.0

        daily_stats[date_str] = {
            'trades': day_total,
            'wins': day_wins,
            'losses': day_losses,
            'win_rate': day_win_rate,
            'pnl': sum(day_pnls),
            'best_pnl': max(day_pnls) if day_pnls else 0,
            'worst_pnl': min(day_pnls) if day_pnls else 0,
        }

    # ===================== 连续统计 =====================
    max_consecutive_wins, max_consecutive_losses = _calculate_streaks(all_trades)

    # ===================== 单笔最佳/最差 =====================
    best_single = max(all_trades, key=lambda x: x.get('pnl_usd', 0))
    worst_single = min(all_trades, key=lambda x: x.get('pnl_usd', 0))

    # ===================== 方向分布 =====================
    call_trades = [t for t in all_trades if t.get('dir') == 'call']
    put_trades = [t for t in all_trades if t.get('dir') == 'put']

    call_stats = _calc_dir_stats(call_trades)
    put_stats = _calc_dir_stats(put_trades)

    # ===================== 规模指标 =====================
    total_contracts = sum(t.get('contracts', 0) for t in all_trades)
    total_notional = sum(t.get('entry_price', 0) * t.get('contracts', 0) * 100 for t in all_trades)
    avg_contracts = total_contracts / total_trades if total_trades > 0 else 0
    pnl_per_contract = total_pnl / total_contracts if total_contracts > 0 else 0

    # ===================== 最佳/最差交易日 =====================
    best_day = max(daily_stats.items(), key=lambda x: x[1]['pnl']) if daily_stats else ('', {})
    worst_day = min(daily_stats.items(), key=lambda x: x[1]['pnl']) if daily_stats else ('', {})

    # ===================== 交易日数 =====================
    trading_days = len(week_data)
    profitable_days = sum(1 for d in daily_stats.values() if d['pnl'] > 0)

    return {
        'week_end': week_end_date,
        'trading_days': trading_days,
        'profitable_days': profitable_days,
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
        'sharpe': sharpe,
        'sortino': sortino,
        'std_ret': std_ret,
        'max_drawdown': max_drawdown,
        'recovery_factor': recovery_factor,
        'max_consecutive_wins': max_consecutive_wins,
        'max_consecutive_losses': max_consecutive_losses,
        'best_single_pnl': best_single.get('pnl_usd', 0),
        'best_single_pct': best_single.get('pnl_pct', 0),
        'best_single_symbol': best_single.get('opt_symbol', ''),
        'worst_single_pnl': worst_single.get('pnl_usd', 0),
        'worst_single_pct': worst_single.get('pnl_pct', 0),
        'worst_single_symbol': worst_single.get('opt_symbol', ''),
        'avg_win': avg_win,
        'avg_loss': avg_loss,
        'call_stats': call_stats,
        'put_stats': put_stats,
        'total_notional': total_notional,
        'avg_contracts': avg_contracts,
        'pnl_per_contract': pnl_per_contract,
        'daily_stats': daily_stats,
        'best_day': {'date': best_day[0], **best_day[1]} if best_day[0] else {},
        'worst_day': {'date': worst_day[0], **worst_day[1]} if worst_day[0] else {},
        'strategy': 'QQQ 0DTE v5.2',
        'timestamp': datetime.now(TZ_HKT).strftime('%H:%M'),
    }


def _empty_weekly_summary(week_end_date: str) -> Dict[str, Any]:
    return {
        'week_end': week_end_date,
        'trading_days': 0, 'profitable_days': 0,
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
        'call_stats': {'count': 0, 'wins': 0, 'losses': 0, 'win_rate': 0.0, 'pnl': 0.0},
        'put_stats': {'count': 0, 'wins': 0, 'losses': 0, 'win_rate': 0.0, 'pnl': 0.0},
        'total_notional': 0.0, 'avg_contracts': 0.0, 'pnl_per_contract': 0.0,
        'daily_stats': {},
        'best_day': {}, 'worst_day': {},
        'strategy': 'QQQ 0DTE v5.2',
        'timestamp': datetime.now(TZ_HKT).strftime('%H:%M'),
    }


def _calc_dir_stats(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not trades:
        return {'count': 0, 'wins': 0, 'losses': 0, 'win_rate': 0.0, 'pnl': 0.0}
    # 过滤pending
    trades = [t for t in trades if t.get('result') not in ('pending', 'PENDING')]
    if not trades:
        return {'count': 0, 'wins': 0, 'losses': 0, 'win_rate': 0.0, 'pnl': 0.0}
    # 标准化result字段
    for t in trades:
        r = t.get('result', '')
        if isinstance(r, str):
            t['result'] = r.lower().strip()
    wins = sum(1 for t in trades if t.get('result') == 'win')
    losses = sum(1 for t in trades if t.get('result') == 'lose')
    return {
        'count': len(trades),
        'wins': wins,
        'losses': losses,
        'win_rate': (wins / len(trades) * 100) if trades else 0.0,
        'pnl': sum(t.get('pnl_usd', 0) for t in trades),
    }


def _calculate_streaks(trades: List[Dict[str, Any]]) -> tuple:
    if not trades:
        return 0, 0
    max_wins = max_losses = 0
    current_wins = current_losses = 0
    for t in trades:
        r = t.get('result', '')
        if isinstance(r, str):
            r = r.lower().strip()
        if r == 'win':
            current_wins += 1
            current_losses = 0
            max_wins = max(max_wins, current_wins)
        elif r == 'lose':
            current_losses += 1
            current_wins = 0
            max_losses = max(max_losses, current_losses)
    return max_wins, max_losses


def _fmt_pnl(p: float) -> str:
    if p >= 0:
        return f"+${p:,.0f}"
    return f"-${abs(p):,.0f}"


def _fmt_pct(p: float) -> str:
    return f"{p:+.1f}" if p != 0 else "0.0"


def _fmt_inf(v) -> str:
    if v == float('inf'):
        return "∞"
    return f"{v:.2f}"


def format_weekly_message(summary: Dict[str, Any]) -> str:
    """格式化周度总结消息"""
    s = summary

    if s['total_trades'] == 0:
        return f"""📊 周度总结 (截至 {s['week_end']})

📈 本周暂无交易记录
系统已就绪，等待下周交易信号...

⏱️ {s['timestamp']}"""

    lines = []
    lines.append(f"📊 周度交易总结 (截至 {s['week_end']})")
    lines.append("")

    # ① 本周概览
    lines.append("━━━ ① 本周概览 ━━━")
    lines.append(f"📅 交易日 {s['trading_days']}天 | 盈利日 {s['profitable_days']}天")
    lines.append(f"📈 总计 {s['total_trades']}笔 | 🟢{s['wins']}胜 🔴{s['losses']}负 🟡{s['breakeven']}平")
    lines.append(f"🏆 胜率 {s['win_rate']:.1f}%")
    lines.append(f"💰 周总盈亏 {_fmt_pnl(s['total_pnl'])}")
    lines.append("")

    # ② 盈亏分析
    lines.append("━━━ ② 盈亏分析 ━━━")
    lines.append(f"📊 毛盈利 {_fmt_pnl(s['gross_profit'])} / 毛亏损 {_fmt_pnl(-s['gross_loss'])}")
    lines.append(f"📐 盈亏比(PF) {_fmt_inf(s['profit_factor'])}")
    lines.append(f"📐 赔率(Payoff) {_fmt_inf(s['payoff_ratio'])}")
    lines.append(f"🎯 期望值 {_fmt_pnl(s['expectancy'])}/笔")
    lines.append(f"💵 平均盈利 {_fmt_pnl(s['avg_win'])} / 平均亏损 {_fmt_pnl(s['avg_loss'])}")
    lines.append("")

    # ③ 风险指标
    lines.append("━━━ ③ 风险指标 ━━━")
    lines.append(f"📊 Sharpe {_fmt_pct(s['sharpe'])} | Sortino {_fmt_pct(s['sortino'])}")
    lines.append(f"📉 最大回撤 ${abs(s['max_drawdown']):,.0f}")
    lines.append(f"📈 恢复因子 {_fmt_inf(s['recovery_factor'])}")
    lines.append("")

    # ④ 每日拆分
    lines.append("━━━ ④ 每日明细 ━━━")
    for date_str, ds in sorted(s['daily_stats'].items()):
        icon = "🟢" if ds['pnl'] > 0 else ("🔴" if ds['pnl'] < 0 else "⚪")
        weekday = datetime.strptime(date_str, '%Y-%m-%d').strftime('%a')
        lines.append(f"{icon} {date_str}({weekday}) {ds['trades']}笔 | 胜率{ds['win_rate']:.0f}% | {_fmt_pnl(ds['pnl'])}")
    lines.append("")

    # ⑤ 方向分布
    lines.append("━━━ ⑤ 方向分布 ━━━")
    cs = s['call_stats']
    ps = s['put_stats']
    lines.append(f"🔵 CALL: {cs['count']}笔 胜率{cs['win_rate']:.1f}% | {_fmt_pnl(cs['pnl'])}")
    lines.append(f"🔴 PUT:  {ps['count']}笔 胜率{ps['win_rate']:.1f}% | {_fmt_pnl(ps['pnl'])}")
    lines.append("")

    # ⑥ 最佳/最差
    lines.append("━━━ ⑥ 亮点 ━━━")
    if s.get('best_day'):
        bd = s['best_day']
        lines.append(f"🏆 最佳交易日 {bd.get('date','')} {_fmt_pnl(bd.get('pnl',0))}")
    if s.get('worst_day'):
        wd = s['worst_day']
        lines.append(f"💀 最差交易日 {wd.get('date','')} {_fmt_pnl(wd.get('pnl',0))}")
    lines.append(f"🏆 最佳单笔 {_fmt_pnl(s['best_single_pnl'])} ({_fmt_pct(s['best_single_pct'])}%)")
    lines.append(f"💀 最差单笔 {_fmt_pnl(s['worst_single_pnl'])} ({_fmt_pct(s['worst_single_pct'])}%)")
    lines.append(f"🔥 最长连胜 {s['max_consecutive_wins']}笔")
    lines.append(f"❄️ 最长连亏 {s['max_consecutive_losses']}笔")
    lines.append("")

    # ⑦ 规模
    lines.append("━━━ ⑦ 规模 ━━━")
    lines.append(f"💼 周名义敞口 ${s['total_notional']:,.0f}")
    lines.append(f"📏 平均持仓 {s['avg_contracts']:,.0f}张 | PnL/合约 ${s['pnl_per_contract']:.2f}")
    lines.append("")

    lines.append(f"🤖 {s['strategy']}")
    lines.append(f"⏱️ {s['timestamp']}")

    return "\n".join(lines)


def get_friday_of_current_week() -> str:
    """获取本周五日期（美东时间）"""
    now_et = datetime.now(TZ_ET)
    days_until_friday = 4 - now_et.weekday()
    if days_until_friday < 0:
        days_until_friday += 7
    friday = now_et + timedelta(days=days_until_friday)
    return friday.strftime('%Y-%m-%d')


def main():
    """测试用"""
    print("📊 周度交易总结测试")
    print("=" * 60)

    friday = get_friday_of_current_week()
    print(f"📅 本周五: {friday}")

    week_data = load_week_trades(friday)
    print(f"📝 加载 {len(week_data)} 天数据")

    summary = calculate_weekly_summary(week_data, friday)
    message = format_weekly_message(summary)
    print(message)


if __name__ == '__main__':
    main()
