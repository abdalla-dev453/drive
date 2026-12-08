"""Provider-neutral economic calendar blackout evaluator."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx


@dataclass(frozen=True)
class EconomicEvent:
    name: str
    currency: str
    impact: str
    at: datetime


def news_blackout(
    events: list[EconomicEvent],
    *,
    now: datetime,
    currencies: set[str],
    before_minutes: int = 30,
    after_minutes: int = 30,
) -> tuple[bool, list[str]]:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(UTC)
    reasons = []
    for event in events:
        if event.at.tzinfo is None:
            continue
        if event.impact.lower() != "high" or event.currency.upper() not in currencies:
            continue
        at = event.at.astimezone(UTC)
        if at - timedelta(minutes=before_minutes) <= now <= at + timedelta(minutes=after_minutes):
            reasons.append(f"high-impact event blackout: {event.currency.upper()} {event.name}")
    return bool(reasons), reasons


class HttpCalendarProvider:
    """Adapter for a calendar endpoint returning events with name, currency, impact and ISO timestamp."""

    def __init__(self, url: str | None, api_key: str | None = None):
        self.url, self.api_key = url, api_key

    async def fetch(self) -> list[EconomicEvent]:
        if not self.url:
            return []
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(self.url, headers=headers)
            response.raise_for_status()
            payload = response.json()
        events = payload.get("events") if isinstance(payload, dict) else None
        if not isinstance(events, list):
            raise TypeError("Calendar response must contain an events list")
        parsed = []
        for event in events:
            try:
                at = datetime.fromisoformat(str(event["at"]))
                if at.tzinfo is None:
                    raise ValueError("event timestamp must include timezone")
                parsed.append(
                    EconomicEvent(
                        str(event["name"]), str(event["currency"]), str(event["impact"]), at
                    )
                )
            except (KeyError, TypeError) as exc:
                raise ValueError("Malformed calendar event") from exc
        return parsed
