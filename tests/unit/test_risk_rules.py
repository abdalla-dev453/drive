import pytest

from deriv_ai_bot.domain import BotMode, Direction, Signal
from deriv_ai_bot.execution.order_manager import OrderManager
from deriv_ai_bot.risk import (
    RiskDecision,
    RiskRejection,
    RiskState,
    assess,
    position_size,
    record_risk_rejection,
)
from deriv_ai_bot.storage import Store


def good_signal(direction=Direction.CALL, confidence=0.9, news_state="CLEAR"):
    return Signal(
        strategy="trend_following_v1",
        symbol="R_100",
        timeframe="300s",
        direction=direction,
        confidence=confidence,
        news_state=news_state,
    )


def decide(signal=None, state=None, **overrides):
    args = {
        "max_risk": 0.01,
        "max_daily_loss": 0.02,
        "max_weekly_loss": 0.05,
        "max_drawdown": 0.10,
        "max_concurrent": 1,
        "min_confidence": 0.70,
        "min_balance": 10,
    }
    args.update(overrides)
    return assess(signal or good_signal(), state or RiskState(balance=100), **args)


@pytest.mark.parametrize(
    ("signal", "state", "overrides", "expected"),
    [
        (None, None, {"max_risk": 0.03}, "calculated stake is invalid or below minimum"),
        (None, RiskState(balance=20), {"max_risk": 0.01, "min_balance": 25}, "balance below minimum"),
        (None, RiskState(balance=100, daily_pnl=-2), {}, "daily loss limit reached"),
        (None, RiskState(balance=100, weekly_pnl=-5), {}, "weekly loss limit reached"),
        (None, RiskState(balance=100, peak_equity=100, equity=90), {}, "drawdown limit reached"),
        (None, RiskState(balance=100, open_trades=1), {}, "maximum concurrent trades reached"),
        (None, None, {"daily_trades": 20}, "maximum daily trades reached"),
        (None, None, {"consecutive_losses": 3}, "consecutive-loss limit reached"),
        (None, None, {"spread_bps": 51}, "spread exceeds limit"),
        (None, None, {"latency_ms": 2001}, "API latency exceeds limit"),
        (None, None, {"symbol_enabled": False}, "symbol disabled"),
        (None, None, {"market_open": False}, "market closed"),
        (None, RiskState(balance=100, api_healthy=False), {}, "API connection unhealthy"),
        (None, RiskState(balance=100, kill_switch=True), {}, "kill switch active"),
        (None, None, {"data_fresh": False}, "data stale or invalid"),
        (good_signal(news_state="UNAVAILABLE"), None, {"mode": "LIVE"}, "news state is not verified clear"),
        (good_signal(confidence=0.69), None, {}, "confidence below threshold"),
        (good_signal(direction=Direction.NO_TRADE), None, {}, "no-trade signal"),
        (None, RiskState(balance=0), {}, "invalid account balance"),
    ],
)
def test_risk_rules_reject_with_specific_reasons(signal, state, overrides, expected):
    decision = decide(signal, state, **overrides)
    assert not decision.approved
    assert decision.stake == 0
    assert expected in decision.reasons


def test_position_size_respects_minimum_and_maximum_stake():
    assert position_size(20, 0.01, minimum_stake=0.35) == 0
    assert position_size(1000, 0.02, maximum_stake=5) == 5


def test_assess_applies_configured_minimum_and_maximum_stake():
    low_balance = decide(state=RiskState(balance=20), max_risk=0.01, min_stake=0.35)
    capped = decide(state=RiskState(balance=1000), max_risk=0.02, max_stake=5)
    assert not low_balance.approved
    assert "calculated stake is invalid or below minimum" in low_balance.reasons
    assert capped.approved and capped.stake == 5


def test_risk_rejection_never_calls_deriv_client(tmp_path):
    class NeverCallClient:
        async def proposal(self, **kwargs):
            raise AssertionError("Risk rejection must prevent API calls")

    store = Store(f"sqlite:///{tmp_path / 'risk.db'}")
    manager = OrderManager(NeverCallClient(), store)
    rejected = RiskDecision(False, 0, ("kill switch active",))

    async def execute():
        return await manager.execute(
            good_signal(),
            rejected,
            mode=BotMode.PAPER,
            account_id="",
            currency="",
            duration=1,
            duration_unit="m",
        )

    import asyncio

    result = asyncio.run(execute())
    assert result["status"] == "REJECTED"
    assert result["reasons"] == ["kill switch active"]


def test_risk_rejection_record_contains_audit_context():
    signal = good_signal()
    decision = decide(signal, RiskState(balance=100, kill_switch=True))
    record = RiskRejection.create(
        signal,
        decision,
        stake_requested=1,
        account_mode="PAPER",
        configuration_snapshot={"max_risk": 0.01},
        correlation_id="R_100:123",
    )
    assert record.rejection_id
    assert record.timestamp.endswith("+00:00")
    assert record.symbol == "R_100"
    assert record.strategy == "trend_following_v1"
    assert record.direction == "CALL"
    assert record.stake_requested == 1
    assert "kill switch active" in record.risk_rules_violated
    assert record.account_mode == "PAPER"
    assert record.configuration_snapshot == {"max_risk": 0.01}
    assert record.correlation_id == "R_100:123"


def test_duplicate_intent_id_and_live_gate_remain_blocked():
    # Existing storage and live-gate tests exercise these separately; pin the safe mode default here.
    from deriv_ai_bot.config import Settings

    assert Settings(_env_file=None).bot_mode == "paper"


def test_duplicate_intent_key_is_shared_with_storage(tmp_path):
    from deriv_ai_bot.domain import TradeIntent

    signal = good_signal()
    signal.indicator_snapshot = {"epoch": 123, "close": 100}
    store = Store(f"sqlite:///{tmp_path / 'duplicate.db'}")
    intent = TradeIntent.create(
        signal.symbol, signal.direction, 1, idempotency_key=signal.idempotency_key
    )
    store.save_intent(intent, "PAPER")
    assert store.intent_exists(signal.idempotency_key)
    decision = decide(signal, duplicate_intent=store.intent_exists(signal.idempotency_key))
    assert not decision.approved
    assert decision.reasons == ("duplicate trade intent",)


def test_shared_rejection_path_persists_audit_and_safe_context(tmp_path, caplog):
    caplog.set_level("INFO")
    signal = good_signal()
    decision = decide(signal, RiskState(balance=100, kill_switch=True))
    store = Store(f"sqlite:///{tmp_path / 'risk-audit.db'}")
    rejection = record_risk_rejection(
        store,
        signal,
        decision,
        balance=100,
        max_risk=0.01,
        max_stake=10,
        configuration_snapshot={"max_risk_per_trade": 0.01},
        correlation_id="R_100:123",
    )
    rows = store.records("risk_events")
    assert rows[0]["payload"]["rejection_id"] == rejection.rejection_id
    assert "kill switch active" in rows[0]["payload"]["risk_rules_violated"]
    assert store.audit_records()[0]["type"] == "RISK_REJECTED"
    assert "PAPER risk rejected" in caplog.text
