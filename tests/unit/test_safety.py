import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from deriv_ai_bot.circuit_breaker import CircuitBreaker
from deriv_ai_bot.deriv import TokenBucket, gated_live_buy
from deriv_ai_bot.news import EconomicEvent, news_blackout


def test_news_blackout_is_timezone_aware_and_symmetric():
    now = datetime.now(UTC)
    event = EconomicEvent("rate decision", "USD", "high", now + timedelta(minutes=15))
    blocked, reasons = news_blackout([event], now=now, currencies={"USD"})
    assert blocked and "rate decision" in reasons[0]
    assert not news_blackout([event], now=now, currencies={"EUR"})[0]


def test_circuit_breaker_requires_confirmed_reset():
    breaker = CircuitBreaker(max_api_failures=2)
    breaker.api_failure()
    breaker.api_failure()
    assert breaker.active
    with pytest.raises(PermissionError):
        breaker.reset(user_confirmed=False)
    breaker.reset(user_confirmed=True)
    assert not breaker.active


def test_live_buy_gate_fails_closed_without_confirmation():
    class Client:
        async def buy(self, *_):
            raise AssertionError("must not execute")

    with pytest.raises(PermissionError):
        asyncio.run(
            gated_live_buy(
                Client(),
                proposal_id="p",
                max_price=1,
                live_enabled=False,
                confirmation_phrase="",
                expected_phrase="I_ACCEPT",
                risk_approved=True,
                kill_switch=False,
            )
        )


def test_token_bucket_rejects_nonpositive_rate():
    with pytest.raises(ValueError):
        TokenBucket(0)
