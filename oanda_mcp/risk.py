"""Server-side risk controls applied before any order that opens exposure.

These checks run on every new order (market, limit, stop and
market-if-touched), whether it comes from the REST API or from an MCP tool.
Closing trades or positions and cancelling orders are never blocked, so a
client can always reduce risk.

Environment variables
---------------------
``TRADING_ENABLED``
    Kill switch. ``false`` blocks every new order. Default ``true``.
``ALLOW_LIVE_TRADING``
    Must be ``true`` for new orders when ``OANDA_ENVIRONMENT=live``.
    Default ``false``: a live account is read-only until you opt in.
``MAX_UNITS_PER_ORDER``
    Largest absolute order size. Default ``100000``.
``ALLOWED_INSTRUMENTS``
    Comma-separated allowlist (for example ``EUR_USD,XAU_USD``). Empty allows all.
``MAX_ORDERS_PER_MINUTE``
    New orders accepted per rolling minute across all clients. Default ``10``.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, FrozenSet, Optional


class RiskLimitError(Exception):
    """An order was refused by a server-side risk control."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _truthy(value: Optional[str], default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, received '{raw}'") from exc
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


@dataclass
class RiskPolicy:
    environment: str = "practice"
    trading_enabled: bool = True
    allow_live_trading: bool = False
    max_units_per_order: int = 100_000
    allowed_instruments: FrozenSet[str] = frozenset()
    max_orders_per_minute: int = 10
    _recent: Deque[float] = field(default_factory=deque, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def from_env(cls, environment: str) -> "RiskPolicy":
        allowed = os.getenv("ALLOWED_INSTRUMENTS", "")
        return cls(
            environment=environment,
            trading_enabled=_truthy(os.getenv("TRADING_ENABLED"), True),
            allow_live_trading=_truthy(os.getenv("ALLOW_LIVE_TRADING"), False),
            max_units_per_order=_int_env("MAX_UNITS_PER_ORDER", 100_000),
            allowed_instruments=frozenset(
                i.strip().upper() for i in allowed.split(",") if i.strip()
            ),
            max_orders_per_minute=_int_env("MAX_ORDERS_PER_MINUTE", 10),
        )

    def check_new_order(self, instrument: str, units: int | str) -> None:
        """Raise RiskLimitError if a new order must not be sent to OANDA."""
        if not self.trading_enabled:
            raise RiskLimitError(
                "TRADING_DISABLED", "New orders are disabled (TRADING_ENABLED=false)."
            )
        if self.environment == "live" and not self.allow_live_trading:
            raise RiskLimitError(
                "LIVE_TRADING_DISABLED",
                "Live account is read-only. Set ALLOW_LIVE_TRADING=true to place real-money orders.",
            )
        if (
            self.allowed_instruments
            and instrument.upper() not in self.allowed_instruments
        ):
            raise RiskLimitError(
                "INSTRUMENT_NOT_ALLOWED", f"{instrument} is not in ALLOWED_INSTRUMENTS."
            )
        try:
            size = abs(int(float(units)))
        except (TypeError, ValueError):
            raise RiskLimitError("INVALID_UNITS", f"Invalid units: {units!r}")
        if size > self.max_units_per_order:
            raise RiskLimitError(
                "MAX_UNITS_EXCEEDED",
                f"Order size {size} exceeds MAX_UNITS_PER_ORDER={self.max_units_per_order}.",
            )
        self._consume_order_slot()

    def _consume_order_slot(self) -> None:
        now = time.monotonic()
        with self._lock:
            while self._recent and now - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= self.max_orders_per_minute:
                raise RiskLimitError(
                    "ORDER_RATE_EXCEEDED",
                    f"More than {self.max_orders_per_minute} new orders in the last minute (MAX_ORDERS_PER_MINUTE).",
                )
            self._recent.append(now)

    def status(self) -> dict:
        return {
            "trading_enabled": self.trading_enabled,
            "live_trading_allowed": self.environment != "live"
            or self.allow_live_trading,
            "max_units_per_order": self.max_units_per_order,
            "allowed_instruments": sorted(self.allowed_instruments) or "all",
            "max_orders_per_minute": self.max_orders_per_minute,
        }
