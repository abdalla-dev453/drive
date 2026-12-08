"""Best-effort Telegram notifications; secrets are never included in message payloads by default."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import httpx


class TelegramNotifier:
    def __init__(self, token: str | None, chat_id: str | None):
        self.token, self.chat_id = token, chat_id

    async def send(self, text: str) -> bool:
        if not self.token or not self.chat_id:
            return False
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text[:4000]},
            )
            response.raise_for_status()
            return True


class AlertDispatcher:
    """Retry and persist PAPER alerts without allowing delivery errors to stop the worker."""

    def __init__(
        self,
        notifier,
        store,
        *,
        max_attempts: int = 3,
        base_delay: float = 0.25,
        rate_per_minute: int = 30,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        if max_attempts < 1 or rate_per_minute < 1 or base_delay < 0:
            raise ValueError("Invalid alert retry or rate-limit configuration")
        self.notifier, self.store = notifier, store
        self.max_attempts, self.base_delay = max_attempts, base_delay
        self.rate_per_minute, self.sleep, self.monotonic = rate_per_minute, sleep, monotonic
        self.sent_times: deque[float] = deque()

    async def send(
        self,
        text: str,
        *,
        severity: str,
        event_type: str,
        symbol: str | None,
        account_mode: str,
        correlation_id: str,
        dedupe_key: str,
    ) -> str:
        payload: dict[str, object] = {
            "at": datetime.now(UTC).isoformat(),
            "severity": severity,
            "event_type": event_type,
            "symbol": symbol,
            "account_mode": account_mode,
            "correlation_id": correlation_id,
            "details": text,
            "dedupe_key": dedupe_key,
        }
        if self.store.alert_was_delivered(dedupe_key):
            payload["delivery"] = "SUPPRESSED_DUPLICATE"
            self.store.add_record("alerts", payload, symbol=symbol, status="SUPPRESSED")
            return "SUPPRESSED"

        now = self.monotonic()
        while self.sent_times and now - self.sent_times[0] >= 60:
            self.sent_times.popleft()
        if len(self.sent_times) >= self.rate_per_minute:
            payload.update(delivery="THROTTLED", attempts=0)
            self.store.add_record("alerts", payload, symbol=symbol, status="THROTTLED")
            return "THROTTLED"
        self.sent_times.append(now)

        error_type = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                delivered = await self.notifier.send(text)
                if delivered:
                    payload.update(delivery="SENT", attempts=attempt)
                    self.store.add_record("alerts", payload, symbol=symbol, status="SENT")
                    return "SENT"
                error_type = "DeliveryUnavailable"
            except Exception as exc:  # noqa: BLE001 - isolate even unexpected notifier failures.
                error_type = type(exc).__name__
            if attempt < self.max_attempts:
                await self.sleep(self.base_delay * (2 ** (attempt - 1)))

        payload.update(delivery="DEAD_LETTER", attempts=self.max_attempts, error_type=error_type)
        self.store.add_record("alerts", payload, symbol=symbol, status="DEAD_LETTER")
        return "DEAD_LETTER"
