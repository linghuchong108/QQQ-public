# -*- coding: utf-8 -*-
"""TrendIronRule 配置解析"""
from dataclasses import dataclass, field


@dataclass
class CandleSignalConfig:
    """K线信号配置"""
    hammer_shadow_ratio: float = 2.0      # 锤子线影线/实体比
    engulfing_enabled: bool = True         # 吞没形态开关
    consecutive_bars: int = 2              # 连续阳/阴线根数


@dataclass
class IronRiskConfig:
    """风控配置"""
    risk_per_trade_pct: float = 0.01       # 单笔风险(净值%)
    reward_risk_ratio: float = 2.0         # 目标盈亏比
    daily_loss_limit_pct: float = 0.05     # 日最大亏损(净值%)
    consecutive_loss_pause: int = 2        # 连续亏损N笔后暂停
    pause_minutes: int = 30                # 暂停分钟数
    max_trades_per_day: int = 10           # 日最大交易次数


@dataclass
class IronConfig:
    """TrendIronRule 总配置"""
    enabled: bool = True
    swing_lookback: int = 2                # 摆动点前后比较根数
    key_level_touch_tolerance: float = 0.001  # 关键位触碰容差(价格比例)
    key_level_test_count_min: int = 2      # 最少测试次数才算关键位
    key_level_max: int = 6                 # 关键位最大保留数
    volume_mult: float = 0.8               # 成交量倍数阈值
    candle: CandleSignalConfig = field(default_factory=CandleSignalConfig)
    risk: IronRiskConfig = field(default_factory=IronRiskConfig)

    @classmethod
    def from_dict(cls, d: dict) -> "IronConfig":
        """从 settings.json 的 trend_iron_rule 节解析"""
        candle_d = d.get("candle_signal", {})
        risk_d = d.get("risk", {})
        return cls(
            enabled=d.get("enabled", True),
            swing_lookback=d.get("swing_lookback", 2),
            key_level_touch_tolerance=d.get("key_level_touch_tolerance", 0.001),
            key_level_test_count_min=d.get("key_level_test_count_min", 2),
            key_level_max=d.get("key_level_max", 6),
            volume_mult=d.get("volume_mult", 0.8),
            candle=CandleSignalConfig(
                hammer_shadow_ratio=candle_d.get("hammer_shadow_ratio", 2.0),
                engulfing_enabled=candle_d.get("engulfing_enabled", True),
                consecutive_bars=candle_d.get("consecutive_bars", 2),
            ),
            risk=IronRiskConfig(
                risk_per_trade_pct=risk_d.get("risk_per_trade_pct", 0.01),
                reward_risk_ratio=risk_d.get("reward_risk_ratio", 2.0),
                daily_loss_limit_pct=risk_d.get("daily_loss_limit_pct", 0.05),
                consecutive_loss_pause=risk_d.get("consecutive_loss_pause", 2),
                pause_minutes=risk_d.get("pause_minutes", 30),
                max_trades_per_day=risk_d.get("max_trades_per_day", 10),
            ),
        )
