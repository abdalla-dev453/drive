"""Circuit breaker that requires an explicit reset after hard risk triggers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class CircuitBreaker:
    max_api_failures: int = 5
    failures: int = 0
    active: bool = False
    reason: str | None = None
    triggered_at: datetime | None = None
    events: list[dict] = field(default_factory=list)

    def trip(self, reason: str) -> None:
        if not self.active:
            self.active, self.reason = True, reason
            self.triggered_at = datetime.now(UTC)
            self.events.append({"at": self.triggered_at.isoformat(), "reason": reason})

    def api_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.max_api_failures:
            self.trip("repeated API failures")

    def api_recovered(self) -> None:
        self.failures = 0

    def reset(self, *, user_confirmed: bool) -> None:
        if not user_confirmed:
            raise PermissionError("Explicit user confirmation required to reset circuit breaker")
        self.active, self.reason, self.triggered_at, self.failures = False, None, None, 0
