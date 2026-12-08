import asyncio

import pytest

from deriv_ai_bot.domain import BotMode, Direction, Signal, TradeIntent
from deriv_ai_bot.execution.order_manager import OrderManager
from deriv_ai_bot.risk import RiskDecision
from deriv_ai_bot.storage import Store


def test_paper_intent_is_persisted_and_settled(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'test.db'}")
    signal = Signal(
        "trend_following_v1",
        "R_100",
        "300s",
        Direction.CALL,
        0.9,
        indicator_snapshot={"close": 100.0, "epoch": 300},
    )
    result = asyncio.run(
        OrderManager(None, store).execute(
            signal,
            RiskDecision(True, 0.5, ()),
            mode=BotMode.PAPER,
            account_id="",
            currency="",
            duration=1,
            duration_unit="m",
        )
    )
    assert result["status"] == "PAPER"
    assert len(store.open_paper_trades("R_100")) == 1
    closed = store.settle_due_paper("R_100", 600, 101.0)
    assert closed[0]["won"] is True
    assert store.paper_account_state(100)["balance"] > 100
    with pytest.raises(ValueError):
        store.finalize_intent(result["intent_id"], "FILLED", {})


def test_generic_store_rejects_nested_credentials(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'safe.db'}")
    with pytest.raises(ValueError, match="Credential-like"):
        store.add_record("signals", {"metadata": {"authorization": "secret"}})


def test_duplicate_intent_rejected(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'duplicate.db'}")
    intent = TradeIntent.create("R_100", Direction.CALL, 0.5)
    store.save_intent(intent, "PAPER")
    with pytest.raises(ValueError, match="Duplicate"):
        store.save_intent(intent, "PAPER")


def test_open_paper_trade_survives_store_restart_and_settles_once(tmp_path):
    url = f"sqlite:///{tmp_path / 'restart.db'}"
    store = Store(url)
    signal = Signal(
        "trend_following_v1",
        "R_100",
        "60s",
        Direction.PUT,
        0.9,
        indicator_snapshot={"close": 100.0, "epoch": 600},
    )
    result = asyncio.run(
        OrderManager(None, store).execute(
            signal,
            RiskDecision(True, 0.5, ()),
            mode=BotMode.PAPER,
            account_id="",
            currency="",
            duration=1,
            duration_unit="m",
        )
    )
    restarted = Store(url)
    assert restarted.open_paper_trades("R_100")[0]["intent_id"] == result["intent_id"]
    settled = restarted.settle_due_paper("R_100", 660, 99.0)
    assert settled == [
        {
            "intent_id": result["intent_id"],
            "profit_loss": pytest.approx(0.3999),
            "gross_profit": pytest.approx(0.4),
            "cost": pytest.approx(0.0001),
            "won": True,
            "entry_price": 100.0,
            "exit_price": 99.0,
            "payout_fraction": 0.8,
            "cost_fraction": 0.0002,
        }
    ]
    assert restarted.settle_due_paper("R_100", 660, 99.0) == []
