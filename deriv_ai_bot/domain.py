"""Typed domain records shared between strategy, risk and execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5


class Direction(StrEnum):
    CALL = "CALL"
    PUT = "PUT"
    NO_TRADE = "NO_TRADE"


class BotMode(StrEnum):
    PAPER = "PAPER"
    LIVE = "LIVE"


@dataclass(frozen=True)
class Candle:
    epoch: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


@dataclass
class Signal:
    strategy: str
    symbol: str
    timeframe: str
    direction: Direction
    confidence: float
    entry_reason: list[str] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)
    indicator_snapshot: dict[str, Any] = field(default_factory=dict)
    market_regime: str = "UNDEFINED"
    news_state: str = "UNAVAILABLE"
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    data_freshness: str = "OK"

    @property
    def idempotency_key(self) -> str:
        epoch = self.indicator_snapshot.get("epoch", "unknown")
        return f"{self.strategy}:{self.symbol}:{self.timeframe}:{epoch}:{self.direction.value}"


@dataclass(frozen=True)
class TradeIntent:
    intent_id: str
    symbol: str
    direction: Direction
    stake: float
    created_at: datetime
    idempotency_key: str | None = None

    @classmethod
    def create(
        cls, symbol: str, direction: Direction, stake: float, *, idempotency_key: str | None = None
    ) -> TradeIntent:
        intent_id = str(uuid5(NAMESPACE_URL, idempotency_key)) if idempotency_key else str(uuid4())
        return cls(intent_id, symbol, direction, stake, datetime.now(UTC), idempotency_key)
