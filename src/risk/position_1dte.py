# QQQ 0DTE 期权日内策略 - 1DTE 仓位管理器

"""
1DTE position manager with independent state machine.
Handles position lifecycle: open, monitor, stop-loss, trailing take-profit,
overnight logic, and next-day resumption.
"""

import pandas as pd
import numpy as np
from datetime import datetime, time, timedelta
from typing import Dict, Any, Optional, List, Tuple
from enum import Enum
import logging

logger = logging.getLogger(__name__)


class PositionStatus(Enum):
    """Position status"""
    ACTIVE = "active"
    CLOSED = "closed"
    OVERNIGHT = "overnight"
    FLUSHED = "flushed"


class OneDTEPosition:
    """Represents a single 1DTE position."""

    def __init__(
        self,
        entry_timestamp: datetime,
        entry_price: float,
        strike_price: float,
        option_type: str,
        contract_qty: int,
        delta: float,
        commission: float = 0.65,
        symbol: str = "",
        expiration_date: str = "",
    ):
        self.entry_timestamp = entry_timestamp
        self.entry_price = entry_price
        self.strike_price = strike_price
        self.option_type = option_type
        self.contract_qty = contract_qty
        self.delta = delta
        self.commission = commission
        self.symbol = symbol
        self.expiration_date = expiration_date

        self.status = PositionStatus.ACTIVE
        self.exit_timestamp = None
        self.exit_price = None
        self.exit_reason = None
        self.is_overnight = False
        self.overnight_entry_price = None  # price at overnight mark

        # Trailing stop tracking
        self.max_profit_pct = 0.0
        self.trailing_triggered = False

        # Cost
        self.total_cost = entry_price * 100 * contract_qty + commission

    def calculate_pnl_pct(self, current_price: float) -> float:
        """Calculate P&L percentage based on current price."""
        if self.entry_price == 0:
            return 0.0
        return (current_price - self.entry_price) / self.entry_price

    def update_trailing_stop(self, current_price: float, trailing_threshold: float, trailing_drawdown: float):
        """
        Update trailing stop state.

        Args:
            current_price: Current option price
            trailing_threshold: Profit % to activate trailing stop
            trailing_drawdown: Drawback % to trigger exit
        """
        pnl_pct = self.calculate_pnl_pct(current_price)

        if pnl_pct > self.max_profit_pct:
            self.max_profit_pct = pnl_pct

        # If profit exceeds threshold, enable trailing
        if pnl_pct >= trailing_threshold:
            self.trailing_triggered = True
            # Trailing stop: exit if draw from peak profit exceeds threshold
            drawdown = (self.max_profit_pct - pnl_pct) / self.max_profit_pct if self.max_profit_pct > 0 else 0
            if drawdown >= trailing_drawdown:
                self.trailing_triggered = True  # mark for exit

    def close_position(
        self,
        exit_timestamp: datetime,
        exit_price: float,
        exit_reason: str,
    ) -> float:
        """Close position and return realized P&L."""
        self.exit_timestamp = exit_timestamp
        self.exit_price = exit_price
        self.exit_reason = exit_reason

        if self.status == PositionStatus.OVERNIGHT:
            # Use overnight entry price if set
            base_price = self.overnight_entry_price or self.entry_price
        else:
            base_price = self.entry_price

        revenue = exit_price * 100 * self.contract_qty - self.commission
        cost = base_price * 100 * self.contract_qty + self.commission
        realized_pnl = revenue - cost

        self.status = PositionStatus.CLOSED
        return realized_pnl


class OneDTEPositionManager:
    """
    Manages 1DTE positions independently from 0DTE.

    State machine:
    - IDLE: no 1DTE position
    - LONG: holding 1DTE Call
    - SHORT: holding 1DTE Put
    - COOLDOWN: cooling down after consecutive losses
    """

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.position: Optional[OneDTEPosition] = None

        # 1DTE-specific parameters
        self.stop_loss_pct = config.get('one_dte_stop_loss_pct', -0.12)  # -12%
        self.trailing_threshold = config.get('one_dte_trailing_threshold', 0.25)  # 25%
        self.trailing_drawdown = config.get('one_dte_trailing_drawdown', 0.25)  # 25%
        self.close_time = time(15, 50)  # 15:50 ET
        self.close_time_buffer = time(15, 55)  # 15:55 ET buffer

        # Position sizing
        self.target_delta_exposure = config.get('target_delta_exposure', 90)  # 90 shares notional
        self.max_position_cap_pct = config.get('max_position_cap_pct', 0.08)  # 8% of NAV

        # Risk
        self.commission_per_contract = config.get('commission_per_contract', 0.65)
        self.slippage_fixed = config.get('slippage_fixed', 0.02)

        # Consecutive loss tracking (per direction)
        self.consecutive_losses_call = 0
        self.consecutive_losses_put = 0
        self.total_consecutive_losses = 0

        # Overnight
        self.overnight_profit_threshold = 0.05  # 5%
        self.overnight_delta_cap = 0.30  # 30% of NAV
        self.gap_protection_pct = 0.15  # 15% overnight gap protection

        # State
        self._state = "IDLE"  # IDLE, LONG, SHORT

    @property
    def state(self) -> str:
        return self._state

    @property
    def has_position(self) -> bool:
        return self.position is not None and self.position.status == PositionStatus.ACTIVE

    def can_open_position(self, account_nav: float) -> Tuple[bool, str]:
        """Check if a new 1DTE position can be opened."""
        if self.has_position:
            return False, "Already has 1DTE position"

        # Check daily loss limit (global, handled by main RiskManager)
        # This is just 1DTE-specific checks
        return True, "OK"

    def calculate_contract_qty(
        self,
        contract_delta: float,
        contract_price: float,
        account_nav: float,
        position_multiplier: float = 1.0,
    ) -> int:
        """
        Calculate number of 1DTE contracts to open.

        Uses Delta exposure matching:
        base_qty = round(TARGET_DELTA_EXPOSURE / (contract_delta * 100))
        capped by NAV * max_position_cap_pct / contract_price

        Args:
            contract_delta: Delta of the selected contract
            contract_price: Premium per contract
            account_nav: Current account net asset value
            position_multiplier: Market-state-based multiplier

        Returns:
            Number of contracts (1 to max)
        """
        # Base quantity from delta exposure
        if contract_delta <= 0:
            return 1

        base_qty = round(self.target_delta_exposure / (contract_delta * 100))
        base_qty = max(1, base_qty)

        # NAV cap: max contracts affordable with X% of NAV
        nav_cap = int(account_nav * self.max_position_cap_pct / (contract_price * 100))
        nav_cap = max(1, nav_cap)

        # Take the smaller of the two
        max_qty = min(base_qty, nav_cap)

        # Apply position multiplier
        final_qty = max(1, round(max_qty * position_multiplier))

        return final_qty

    def open_position(
        self,
        timestamp: datetime,
        entry_price: float,
        strike_price: float,
        option_type: str,
        delta: float,
        symbol: str,
        expiration_date: str,
        account_nav: float,
        position_multiplier: float = 1.0,
    ) -> Optional[OneDTEPosition]:
        """Open a new 1DTE position."""
        if self.has_position:
            return None

        qty = self.calculate_contract_qty(delta, entry_price, account_nav, position_multiplier)

        position = OneDTEPosition(
            entry_timestamp=timestamp,
            entry_price=entry_price,
            strike_price=strike_price,
            option_type=option_type,
            contract_qty=qty,
            delta=delta,
            commission=self.commission_per_contract * qty,
            symbol=symbol,
            expiration_date=expiration_date,
        )

        self.position = position
        self._state = "LONG" if option_type == "call" else "SHORT"
        logger.info(
            f"1DTE {option_type.upper()} opened: {qty} contracts @ ${entry_price:.2f} "
            f"strike={strike_price} delta={delta:.3f}"
        )
        return position

    def check_exit_conditions(
        self,
        current_timestamp: datetime,
        current_price: float,
        account_nav: float,
    ) -> Tuple[bool, str]:
        """
        Check all 1DTE exit conditions.

        Returns: (should_exit, exit_reason)
        """
        if self.position is None or self.position.status not in (
            PositionStatus.ACTIVE, PositionStatus.OVERNIGHT
        ):
            return False, ""

        pnl_pct = self.position.calculate_pnl_pct(current_price)

        # 1. Hard stop loss
        if pnl_pct <= self.stop_loss_pct:
            return True, "1DTE Stop loss"

        # 2. Trailing take profit
        trailing_threshold = self.trailing_threshold
        trailing_drawdown = self.trailing_drawdown

        if pnl_pct >= trailing_threshold:
            if self.position.max_profit_pct > 0:
                drawdown = (self.position.max_profit_pct - pnl_pct) / self.position.max_profit_pct
                if drawdown >= trailing_drawdown:
                    return True, "1DTE Trailing take profit"
            # Also update max profit tracking
            if pnl_pct > self.position.max_profit_pct:
                self.position.max_profit_pct = pnl_pct

        # 3. Time-based close: 15:50 ET
        et_time = self._to_et(current_timestamp).time()
        if et_time >= self.close_time and not self.position.is_overnight:
            return True, "1DTE Time close"

        # 4. Overnight check at 15:50
        if et_time >= self.close_time and not self.position.is_overnight:
            can_overnight = self._can_hold_overnight(account_nav, current_price)
            if not can_overnight:
                return True, "1DTE Cannot overnight"

        return False, ""

    def _can_hold_overnight(self, account_nav: float, current_price: float) -> bool:
        """
        Check if 1DTE position can be held overnight.

        Conditions:
        - Signal direction still matches position
        - Market state is "trend"
        - Profit > 5%
        - Delta exposure <= 30% of NAV
        """
        if self.position is None:
            return False

        pnl_pct = self.position.calculate_pnl_pct(current_price)
        if pnl_pct < self.overnight_profit_threshold:
            return False

        delta_exposure = self.position.delta * self.position.contract_qty * 100
        if delta_exposure > account_nav * self.overnight_delta_cap:
            return False

        # Signal direction check — caller should verify this externally
        # Market state check — caller should verify this externally
        return True

    def check_overnight(
        self,
        current_timestamp: datetime,
        current_price: float,
        account_nav: float,
    ) -> List[Dict[str, Any]]:
        """
        At 15:50 ET, decide which 1DTE positions to hold overnight and which to close.

        Returns:
            List of actions: [{"action": "hold"|"close", "reason": "..."}]
        """
        actions = []

        if self.position is None:
            return actions

        if self.position.status != PositionStatus.ACTIVE:
            return actions

        et_time = self._to_et(current_timestamp).time()
        if et_time < self.close_time:
            return actions

        can_hold = self._can_hold_overnight(account_nav, current_price)

        if can_hold:
            # Mark for overnight
            self.position.is_overnight = True
            self.position.overnight_entry_price = current_price
            self.position.status = PositionStatus.OVERNIGHT
            actions.append({
                "action": "hold",
                "reason": "Meets overnight criteria",
            })
        else:
            actions.append({
                "action": "close",
                "reason": "Does not meet overnight criteria",
            })

        return actions

    def check_next_day_gap_protection(
        self,
        current_timestamp: datetime,
        open_price: float,
    ) -> Tuple[bool, str]:
        """
        Next day open: check if overnight gap causes >15% loss.

        Returns: (should_close, reason)
        """
        if self.position is None or self.position.status != PositionStatus.OVERNIGHT:
            return False, ""

        if self.position.overnight_entry_price is None:
            return False, ""

        pnl_pct = (open_price - self.position.overnight_entry_price) / self.position.overnight_entry_price

        if pnl_pct <= -self.gap_protection_pct:
            return True, "1DTE Overnight gap protection"

        return False, ""

    def close_position(
        self,
        timestamp: datetime,
        exit_price: float,
        exit_reason: str,
    ) -> float:
        """Close 1DTE position and return P&L."""
        if self.position is None:
            return 0.0

        realized_pnl = self.position.close_position(timestamp, exit_price, exit_reason)

        # Update consecutive loss counter
        if realized_pnl < 0:
            if self.position.option_type == "call":
                self.consecutive_losses_call += 1
            else:
                self.consecutive_losses_put += 1
            self.total_consecutive_losses += 1
        else:
            if self.position.option_type == "call":
                self.consecutive_losses_call = 0
            else:
                self.consecutive_losses_put = 0

        # Reset position
        self.position = None
        self._state = "IDLE"

        logger.info(f"1DTE position closed: {exit_reason} | P&L: ${realized_pnl:.2f}")
        return realized_pnl

    def flush_all(self, timestamp: datetime, current_price: float) -> float:
        """Emergency liquidate all 1DTE positions."""
        if self.position is None:
            return 0.0

        realized_pnl = self.close_position(timestamp, current_price, "1DTE Emergency flush")
        return realized_pnl

    def _to_et(self, ts: datetime) -> datetime:
        """Convert to US Eastern time."""
        from datetime import timezone, timedelta
        et_tz = timezone(timedelta(hours=-4))
        if ts.tzinfo is not None:
            return ts.astimezone(et_tz)
        return ts.replace(tzinfo=et_tz)

    def reset(self):
        """Reset 1DTE position manager state."""
        self.position = None
        self._state = "IDLE"
        self.consecutive_losses_call = 0
        self.consecutive_losses_put = 0
        self.total_consecutive_losses = 0
        self._switched_at_1330 = None
