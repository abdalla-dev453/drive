"""Tick validation and deterministic OHLC aggregation."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class CandleBuilder:
    interval: int
    epoch: int | None = None
    open: float = 0
    high: float = 0
    low: float = 0
    close: float = 0
    volume: float = 0
    last_tick: int = -1
    last_price: float | None = None
    gap_detected: bool = False
    valid_current: bool = False

    def add(self, epoch: int, price: float, volume: float = 0) -> dict | None:
        if (
            epoch < 0
            or epoch < self.last_tick
            or (epoch == self.last_tick and price == self.last_price)
            or not math.isfinite(price)
            or not math.isfinite(volume)
            or price <= 0
            or volume < 0
            or self.interval <= 0
        ):
            return None
        self.last_tick, self.last_price = epoch, price
        bucket = epoch - epoch % self.interval
        self.gap_detected = False
        if self.epoch is None:
            self._start(bucket, price, volume, valid=epoch == bucket)
            return None
        if bucket < self.epoch:
            return None
        if bucket == self.epoch:
            self.high, self.low, self.close = (
                max(self.high, price),
                min(self.low, price),
                price,
            )
            self.volume += volume
            return None
        self.gap_detected = bucket > self.epoch + self.interval
        completed = {
            "epoch": self.epoch,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }
        was_complete = self.valid_current
        self._start(bucket, price, volume, valid=epoch == bucket)
        return completed if was_complete else None

    def _start(self, bucket: int, price: float, volume: float, *, valid: bool = False) -> None:
        self.epoch, self.open, self.high, self.low, self.close, self.volume = (
            bucket,
            price,
            price,
            price,
            price,
            volume,
        )
        self.valid_current = valid
