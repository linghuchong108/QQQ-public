# QQQ 0DTE 期权日内策略 - 1DTE 信号生成器

"""
1DTE signal generator with adjusted filter sensitivity.
Extends the 0DTE signal generator with 1DTE-specific parameters.
"""

import pandas as pd
import numpy as np
from datetime import datetime, time, timedelta
from typing import Dict, Any, Optional, Tuple
from enum import Enum
import logging

logger = logging.getLogger(__name__)


class SignalType(Enum):
    """Signal types"""
    CALL = "call"
    PUT = "put"
    NONE = "none"


class OneDTESignalGenerator:
    """
    1DTE signal generator with relaxed filter sensitivity.

    Compared to 0DTE:
    - Gap threshold: 0.5% (vs 0.3%)
    - RSI filter: >80 / <20 (vs >75 / <25)
    - No opening wait period, but needs 1-min confirmation after 13:30 switch
    - Time window: 13:30 - 15:40 ET (no new positions after 15:40)
    """

    # 1DTE-specific filter parameters
    GAP_THRESHOLD = 0.005          # 0.5%
    RSI_OVERBOUGHT = 80
    RSI_OVERSOLD = 20
    SIGNALING_DELAY_MINUTES = 1    # 1-min confirmation after 13:30
    LATEST_OPEN_TIME = time(15, 40)  # 15:40 ET — last chance for new 1DTE

    def __init__(self, config: Dict[str, Any]):
        self.config = config

        # RSI window (can be overridden)
        self.rsi_window = config.get('one_dte_rsi_window', 14)

        # MACD params (same as 0DTE by default)
        self.macd_fast = config.get('macd_fast', 6)
        self.macd_slow = config.get('macd_slow', 17)
        self.macd_signal = config.get('macd_signal', 6)

        # Bollinger Bands (same as 0DTE)
        self.bb_window = config.get('bb_window', 20)
        self.bb_std_mult = config.get('bb_std_mult', 2.0)

        # Volume (same as 0DTE)
        self.volume_threshold = config.get('volume_ratio_threshold', 1.10)

        # Cache
        self.last_signal_time: Optional[datetime] = None
        self.last_signal_type: Optional[SignalType] = None
        self._switched_at_1330: Optional[datetime] = None

        # History cache for single-bar indicator calculation
        self._history: list = []
        self._max_history = 200

        # Incremental indicator state (avoids rebuilding DataFrame every bar)
        self._ema12: Optional[float] = None
        self._ema26: Optional[float] = None
        self._macd_line: float = 0.0
        self._signal_line: float = 0.0
        self._macd_hist: float = 0.0
        self._macd_bars: int = 0
        self._macd_line_history: list = []
        self._closes: list = []       # rolling close prices
        self._volumes: list = []      # rolling volumes
        self._gains: list = []        # for RSI
        self._losses: list = []       # for RSI
        self._avg_gain: float = 0.0
        self._avg_loss: float = 0.0
        self._prev_close: Optional[float] = None

    def reset(self):
        """Reset state for new trading day."""
        self._history = []
        self.last_signal_time = None
        self.last_signal_type = None
        self._switched_at_1330 = None
        self._ema12 = None
        self._ema26 = None
        self._macd_line = 0.0
        self._signal_line = 0.0
        self._macd_hist = 0.0
        self._macd_bars = 0
        self._macd_line_history = []
        self._closes = []
        self._volumes = []
        self._gains = []
        self._losses = []
        self._avg_gain = 0.0
        self._avg_loss = 0.0
        self._prev_close = None

    def calculate_rsi(self, prices: pd.Series, window: int = None) -> pd.Series:
        """Calculate RSI indicator."""
        if window is None:
            window = self.rsi_window
        delta = prices.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.rolling(window=window).mean()
        avg_loss = loss.rolling(window=window).mean()
        rs = avg_gain / avg_loss
        return 100 - (100 / (1 + rs))

    def calculate_macd(
        self, prices: pd.Series,
        fast: int = None, slow: int = None, signal: int = None
    ) -> pd.DataFrame:
        """Calculate MACD."""
        if fast is None:
            fast = self.macd_fast
        if slow is None:
            slow = self.macd_slow
        if signal is None:
            signal = self.macd_signal

        ema_fast = prices.ewm(span=fast, adjust=False).mean()
        ema_slow = prices.ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line

        return pd.DataFrame({
            'macd_line': macd_line,
            'signal_line': signal_line,
            'histogram': histogram,
        })

    def calculate_bollinger_bands(
        self, prices: pd.Series,
        window: int = None, std_mult: float = None
    ) -> pd.DataFrame:
        """Calculate Bollinger Bands."""
        if window is None:
            window = self.bb_window
        if std_mult is None:
            std_mult = self.bb_std_mult

        middle = prices.rolling(window=window).mean()
        std = prices.rolling(window=window).std()
        upper = middle + std_mult * std
        lower = middle - std_mult * std

        return pd.DataFrame({
            'upper': upper,
            'middle': middle,
            'lower': lower,
        })

    def calculate_volume_ma(self, volume: pd.Series, window: int = 5) -> pd.Series:
        """Calculate volume moving average."""
        return volume.shift(1).rolling(window=window).mean()

    def _get_et_timezone(self):
        """Get US Eastern timezone (simplified: UTC-4 EDT)."""
        from datetime import timezone, timedelta
        return timezone(timedelta(hours=-4))

    def _to_et(self, ts) -> datetime:
        """Convert a timestamp to US Eastern time."""
        if ts.tzinfo is not None:
            return ts.astimezone(self._get_et_timezone())
        return ts.replace(tzinfo=self._get_et_timezone())

    def _is_after_1330_et(self, ts: datetime) -> bool:
        """Check if timestamp is after 13:30 ET."""
        et = self._to_et(ts)
        return et.time() >= time(13, 30)

    def _is_within_1dte_window(self, ts: datetime) -> bool:
        """
        Check if timestamp is within valid 1DTE trading window:
        After 13:30 ET and before 15:40 ET.
        """
        et = self._to_et(ts)
        t = et.time()
        return t >= time(13, 30) and t < self.LATEST_OPEN_TIME

    def check_gap_filter(self, df: pd.DataFrame, col: str = 'close') -> pd.Series:
        """
        Check gap filter: skip if price moved more than GAP_THRESHOLD from prior bar.

        Args:
            df: DataFrame with price data
            col: Price column name

        Returns:
            Boolean series — True if gap is acceptable
        """
        prev = df[col].shift(1)
        gap = (df[col] - prev).abs() / prev
        return gap <= self.GAP_THRESHOLD

    def check_rsi_filter(self, prices: pd.Series) -> pd.Series:
        """
        RSI filter: skip if RSI > 80 (overbought) or < 20 (oversold).

        Returns:
            Boolean series — True if RSI is within acceptable range
        """
        rsi = self.calculate_rsi(prices)
        return (rsi < self.RSI_OVERBOUGHT) & (rsi > self.RSI_OVERSOLD)

    def check_volume_filter(self, df: pd.DataFrame) -> pd.Series:
        """Volume filter: volume must exceed MA * threshold."""
        vol_ma = self.calculate_volume_ma(df['volume'])
        return df['volume'] > vol_ma * self.volume_threshold

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Generate 1DTE trading signals.

        Args:
            df: DataFrame with timestamp, open, high, low, close, volume

        Returns:
            DataFrame with signal, delta_target, option_type columns
        """
        # Calculate indicators
        macd_df = self.calculate_macd(df['close'])
        bb_df = self.calculate_bollinger_bands(df['close'])
        vol_ma5 = self.calculate_volume_ma(df['volume'])
        rsi = self.calculate_rsi(df['close'])

        df = df.copy()
        df = pd.concat([df, macd_df, bb_df], axis=1)
        df['vol_ma5'] = vol_ma5
        df['rsi'] = rsi

        # Filters
        df['gap_ok'] = self.check_gap_filter(df)
        df['rsi_ok'] = self.check_rsi_filter(df['close'])
        df['vol_ok'] = self.check_volume_filter(df)

        df['signal'] = SignalType.NONE.value
        df['delta_target'] = np.nan
        df['option_type'] = ''

        for i in range(len(df)):
            row = df.iloc[i]
            et_time = self._to_et(row['timestamp'])

            # Must be after 13:30 ET
            if not self._is_after_1330_et(row['timestamp']):
                continue

            # Must be within 1DTE window (before 15:40)
            if not self._is_within_1dte_window(row['timestamp']):
                continue

            # 1-min confirmation after 13:30 switch
            if self._is_after_1330_et(row['timestamp']):
                if self._switched_at_1330 is None:
                    self._switched_at_1330 = et_time
                else:
                    elapsed = (et_time - self._switched_at_1330).total_seconds() / 60
                    if elapsed < self.SIGNALING_DELAY_MINUTES:
                        continue

            # All filters must pass
            gap_ok = row.get('gap_ok', True)
            rsi_ok = row.get('rsi_ok', True)
            vol_ok = row.get('vol_ok', True)
            if not (gap_ok and rsi_ok and vol_ok):
                continue

            # Cooldown check
            if self.last_signal_time is not None:
                elapsed = (et_time - self._switched_at_1330 or et_time - self.last_signal_time).total_seconds() / 60
                min_gap = self.config.get('min_kline_gap', 1)
                if elapsed < min_gap:
                    continue

            # Signal logic (same MACD+BB structure as 0DTE)
            macd_val = float(row['macd_line'].iloc[0] if hasattr(row['macd_line'], 'iloc') else row['macd_line'])
            close_val = float(row['close'].iloc[0] if hasattr(row['close'], 'iloc') else row['close'])
            middle_val = float(row['middle'].iloc[0] if hasattr(row['middle'], 'iloc') else row['middle'])

            if macd_val > 0 and close_val > middle_val:
                df.at[i, 'signal'] = SignalType.CALL.value
                df.at[i, 'delta_target'] = 0.30
                df.at[i, 'option_type'] = 'call'
                self.last_signal_time = row['timestamp']
                self.last_signal_type = SignalType.CALL

            elif macd_val <= 0 and close_val < middle_val:
                df.at[i, 'signal'] = SignalType.PUT.value
                df.at[i, 'delta_target'] = 0.30
                df.at[i, 'option_type'] = 'put'
                self.last_signal_time = row['timestamp']
                self.last_signal_type = SignalType.PUT

        return df

    def _update_indicators(self, close: float, volume: int):
        """Incrementally update all indicators with a new bar."""
        self._closes.append(close)
        self._volumes.append(volume)
        if len(self._closes) > self._max_history:
            self._closes = self._closes[-self._max_history:]
            self._volumes = self._volumes[-self._max_history:]

        # --- MACD (EMA12/EMA26/Signal) ---
        self._macd_bars += 1
        ema12_mult = 2.0 / (12 + 1)
        ema26_mult = 2.0 / (26 + 1)
        signal_mult = 2.0 / (9 + 1)
        if self._ema12 is None:
            self._ema12 = np.mean(self._closes[-12:]) if len(self._closes) >= 12 else close
            self._ema26 = np.mean(self._closes[-26:]) if len(self._closes) >= 26 else close
        else:
            self._ema12 = self._ema12 + ema12_mult * (close - self._ema12)
            self._ema26 = self._ema26 + ema26_mult * (close - self._ema26)
        self._macd_line = self._ema12 - self._ema26
        self._macd_line_history.append(self._macd_line)
        if len(self._macd_line_history) > 50:
            self._macd_line_history = self._macd_line_history[-50:]
        if self._macd_bars < 9:
            self._signal_line = np.mean(self._macd_line_history) if self._macd_line_history else self._macd_line
        elif self._macd_bars == 9:
            self._signal_line = np.mean(self._macd_line_history[-9:])
        else:
            self._signal_line = self._signal_line + signal_mult * (self._macd_line - self._signal_line)
        self._macd_hist = 2.0 * (self._macd_line - self._signal_line)

        # --- RSI (Wilder smoothing) ---
        if self._prev_close is not None:
            delta = close - self._prev_close
            self._gains.append(max(delta, 0))
            self._losses.append(max(-delta, 0))
            if len(self._gains) > self._max_history:
                self._gains = self._gains[-self._max_history:]
                self._losses = self._losses[-self._max_history:]
            period = self.rsi_window
            if len(self._gains) == period:
                self._avg_gain = sum(self._gains) / period
                self._avg_loss = sum(self._losses) / period
            elif len(self._gains) > period:
                self._avg_gain = (self._avg_gain * (period - 1) + self._gains[-1]) / period
                self._avg_loss = (self._avg_loss * (period - 1) + self._losses[-1]) / period
        self._prev_close = close

    def _get_rsi(self) -> float:
        """Get current RSI value."""
        if self._avg_loss == 0:
            return 100.0 if self._avg_gain > 0 else 50.0
        if len(self._gains) < self.rsi_window:
            return 50.0
        rs = self._avg_gain / self._avg_loss
        return 100.0 - (100.0 / (1.0 + rs))

    def _get_bb_middle(self) -> Optional[float]:
        """Get Bollinger Band middle (SMA20)."""
        window = self.bb_window
        if len(self._closes) < window:
            return None
        return np.mean(self._closes[-window:])

    def _get_vol_ma(self, window: int = 5) -> float:
        """Get volume moving average."""
        if len(self._volumes) < window + 1:
            return 0.0
        return np.mean(self._volumes[-(window+1):-1])

    def generate_single_signal(self, bar: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Generate signal for a single bar (incremental indicators, no DataFrame)."""
        ts = bar.get('timestamp')
        if ts is None:
            return None

        # --- Time window check (13:30 - 15:40 ET) ---
        if not self._is_within_1dte_window(ts):
            # Still update indicators even outside window (for continuity)
            close_val = float(bar.get('close', 0))
            vol_val = int(bar.get('volume', 0))
            if close_val > 0:
                self._update_indicators(close_val, vol_val)
            return None

        close_val = float(bar.get('close', 0))
        vol_val = int(bar.get('volume', 0))
        if close_val <= 0:
            return None

        # --- Update incremental indicators ---
        self._update_indicators(close_val, vol_val)

        # Need enough data for indicators
        if self._macd_bars < 30:
            return None

        macd_val = self._macd_line
        middle_val = self._get_bb_middle()
        if middle_val is None:
            return None

        rsi_val = self._get_rsi()
        vol_ma_val = self._get_vol_ma(5)

        # --- Filters ---
        # RSI filter
        if rsi_val > self.RSI_OVERBOUGHT or rsi_val < self.RSI_OVERSOLD:
            return None

        # Gap filter (compare with previous bar)
        if self._prev_close is not None and self._prev_close > 0:
            # _prev_close was set to previous bar's close in _update_indicators
            # but it's already updated to current close, so use history
            pass
        if len(self._closes) >= 2:
            prev_c = self._closes[-2]
            if prev_c > 0:
                gap_pct = abs(close_val - prev_c) / prev_c
                if gap_pct > self.GAP_THRESHOLD:
                    return None

        # Volume filter
        if vol_ma_val > 0 and vol_val < vol_ma_val * self.volume_threshold:
            return None

        # --- Cooldown check ---
        et_time = self._to_et(ts)
        if self.last_signal_time is not None:
            elapsed = (et_time - self.last_signal_time).total_seconds() / 60
            min_gap = self.config.get('min_kline_gap', 1)
            if elapsed < min_gap:
                return None

        # --- Signal logic: MACD + Bollinger Bands ---
        if macd_val > 0 and close_val > middle_val:
            logger.debug(f"1DTE CALL: macd={macd_val:.4f}, close={close_val:.2f}, mid={middle_val:.2f}, rsi={rsi_val:.1f}")
            self.last_signal_time = ts
            return {
                'signal': 'call',
                'strike_price': None,
                'option_type': 'call',
                'delta_target': 0.30,
                'timestamp': ts,
                'price': close_val,
            }

        elif macd_val <= 0 and close_val < middle_val:
            logger.debug(f"1DTE PUT: macd={macd_val:.4f}, close={close_val:.2f}, mid={middle_val:.2f}, rsi={rsi_val:.1f}")
            self.last_signal_time = ts
            return {
                'signal': 'put',
                'strike_price': None,
                'option_type': 'put',
                'delta_target': 0.30,
                'timestamp': ts,
                'price': close_val,
            }

        return None
