import asyncio
import logging

import pytest
from httpx import ASGITransport, AsyncClient

from deriv_ai_bot.alerts import AlertDispatcher
from deriv_ai_bot.api import create_api
from deriv_ai_bot.config import Settings
from deriv_ai_bot.domain import BotMode, Direction, Signal
from deriv_ai_bot.execution.order_manager import OrderManager
from deriv_ai_bot.risk import RiskState, assess, record_risk_rejection
from deriv_ai_bot.storage import Store


class NeverTradeClient:
    async def proposal(self, **kwargs):
        raise AssertionError("A risk rejection must not request a proposal")

    async def buy(self, **kwargs):
        raise AssertionError("A risk rejection must not submit a buy")


class SuccessfulNotifier:
    async def send(self, text):
        return True


def signal(direction=Direction.CALL, confidence=0.9, news_state="CLEAR"):
    return Signal(
        strategy="trend_following_v1",
        symbol="R_100",
        timeframe="60s",
        direction=direction,
        confidence=confidence,
        news_state=news_state,
        indicator_snapshot={"epoch": 1_700_000_000, "close": 100.0},
    )


@pytest.mark.parametrize(
    ("state", "signal_args", "overrides", "reason"),
    [
        (None, {}, {"max_risk": 0.03}, "calculated stake is invalid or below minimum"),
        (RiskState(balance=5), {}, {}, "balance below minimum"),
        (RiskState(balance=0), {}, {}, "invalid account balance"),
        (RiskState(balance=100, daily_pnl=-2), {}, {}, "daily loss limit reached"),
        (RiskState(balance=100, weekly_pnl=-5), {}, {}, "weekly loss limit reached"),
        (RiskState(balance=100, peak_equity=100, equity=90), {}, {}, "drawdown limit reached"),
        (RiskState(balance=100, open_trades=1), {}, {}, "maximum concurrent trades reached"),
        (None, {}, {"daily_trades": 20}, "maximum daily trades reached"),
        (None, {}, {"consecutive_losses": 3}, "consecutive-loss limit reached"),
        (None, {"confidence": 0.69}, {}, "confidence below threshold"),
        (None, {"news_state": "BLACKOUT"}, {}, "news blackout active"),
        (None, {}, {"data_fresh": False}, "data stale or invalid"),
        (None, {}, {"symbol_enabled": False}, "symbol disabled"),
        (None, {}, {"market_open": False}, "market closed"),
        (RiskState(balance=100, api_healthy=False), {}, {}, "API connection unhealthy"),
        (RiskState(balance=100, kill_switch=True), {}, {}, "kill switch active"),
        (None, {}, {"bot_paused": True}, "bot paused"),
        (None, {}, {"duplicate_intent": True}, "duplicate trade intent"),
        (None, {}, {"spread_bps": 51}, "spread exceeds limit"),
        (None, {}, {"latency_ms": 2001}, "API latency exceeds limit"),
        (None, {"direction": Direction.NO_TRADE}, {}, "no-trade signal"),
        (None, {}, {"mode": "UNSAFE"}, "invalid mode"),
    ],
)
def test_all_risk_rejections_persist_alert_and_api_without_order_calls(
    tmp_path, caplog, state, signal_args, overrides, reason
):
    caplog.set_level(logging.INFO)
    candidate = signal(**signal_args)
    state = state or RiskState(balance=100)
    parameters = {
        "max_risk": 0.01,
        "max_daily_loss": 0.02,
        "max_weekly_loss": 0.05,
        "max_drawdown": 0.10,
        "max_concurrent": 1,
        "min_confidence": 0.70,
        "min_balance": 10,
        **overrides,
    }
    decision = assess(candidate, state, **parameters)
    assert not decision.approved
    assert reason in decision.reasons
    store = Store(f"sqlite:///{tmp_path / 'risk-e2e.db'}")
    correlation_id = f"risk-test:{reason}"
    rejection = record_risk_rejection(
        store,
        candidate,
        decision,
        balance=state.balance,
        max_risk=overrides.get("max_risk", 0.01),
        max_stake=2,
        configuration_snapshot={"max_concurrent_trades": 1},
        correlation_id=correlation_id,
    )
    result = asyncio.run(
        OrderManager(NeverTradeClient(), store).execute(
            candidate,
            decision,
            mode=BotMode.PAPER,
            account_id="",
            currency="",
            duration=1,
            duration_unit="m",
        )
    )
    alert_status = asyncio.run(
        AlertDispatcher(SuccessfulNotifier(), store).send(
            f"Risk rejection: {reason}",
            severity="WARNING",
            event_type="RISK_REJECTED",
            symbol=candidate.symbol,
            account_mode="PAPER",
            correlation_id=correlation_id,
            dedupe_key=correlation_id,
        )
    )
    assert result["status"] == "REJECTED"
    assert alert_status == "SENT"
    assert store.trades() == []
    assert store.records("risk_events")[0]["payload"]["rejection_id"] == rejection.rejection_id
    assert any(row["type"] == "RISK_REJECTED" for row in store.audit_records())
    assert "PAPER risk rejected" in caplog.text

    async def query_api():
        app = create_api(Settings(_env_file=None), store, run_worker=False)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://risk-test"
        ) as client:
            return (await client.get("/risk-events")).json()

    rows = asyncio.run(query_api())
    assert any(reason in row["payload"]["risk_rules_violated"] for row in rows)
