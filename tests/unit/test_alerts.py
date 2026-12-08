import asyncio

from deriv_ai_bot.alerts import AlertDispatcher, TelegramNotifier
from deriv_ai_bot.storage import Store


def event_args(key="event-1"):
    return {
        "severity": "WARNING",
        "event_type": "RISK_REJECTED",
        "symbol": "R_100",
        "account_mode": "PAPER",
        "correlation_id": key,
        "dedupe_key": key,
    }


class Sender:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def send(self, _):
        self.calls += 1
        outcome = self.outcomes.pop(0) if self.outcomes else True
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_alert_success_is_persisted_for_dashboard(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'alerts.db'}")
    sender = Sender([True])
    dispatcher = AlertDispatcher(sender, store)
    result = asyncio.run(dispatcher.send("risk rejected", **event_args()))
    assert result == "SENT"
    row = store.records("alerts")[0]
    assert row["status"] == "SENT"
    assert row["payload"]["event_type"] == "RISK_REJECTED"
    assert row["payload"]["account_mode"] == "PAPER"
    assert row["payload"]["correlation_id"] == "event-1"


def test_alert_retries_transient_failure_with_exponential_backoff(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'retry.db'}")
    sender = Sender([OSError("temporary"), OSError("temporary"), True])
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)

    dispatcher = AlertDispatcher(sender, store, base_delay=0.1, sleep=fake_sleep)
    result = asyncio.run(dispatcher.send("retry", **event_args()))
    assert result == "SENT"
    assert sender.calls == 3
    assert delays == [0.1, 0.2]
    assert store.records("alerts")[0]["payload"]["attempts"] == 3


def test_alert_retry_exhaustion_persists_dead_letter_without_raising(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'dead-letter.db'}")
    sender = Sender([OSError("permanent")] * 3)
    dispatcher = AlertDispatcher(sender, store, base_delay=0, sleep=lambda _: asyncio.sleep(0))
    result = asyncio.run(dispatcher.send("unavailable", **event_args()))
    assert result == "DEAD_LETTER"
    assert sender.calls == 3
    row = store.records("alerts")[0]
    assert row["status"] == "DEAD_LETTER"
    assert row["payload"]["attempts"] == 3
    assert row["payload"]["error_type"] == "OSError"


def test_alert_deduplicates_successful_delivery_across_dispatchers(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'dedupe.db'}")
    first = Sender([True])
    second = Sender([True])
    asyncio.run(AlertDispatcher(first, store).send("duplicate", **event_args()))
    result = asyncio.run(AlertDispatcher(second, store).send("duplicate", **event_args()))
    assert result == "SUPPRESSED"
    assert first.calls == 1
    assert second.calls == 0
    assert store.records("alerts")[0]["status"] == "SUPPRESSED"


def test_alert_rate_limit_records_throttled_event(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'throttle.db'}")
    sender = Sender([True, True])
    dispatcher = AlertDispatcher(sender, store, rate_per_minute=1)
    assert asyncio.run(dispatcher.send("first", **event_args("one"))) == "SENT"
    assert asyncio.run(dispatcher.send("second", **event_args("two"))) == "THROTTLED"
    assert sender.calls == 1
    assert any(row["status"] == "THROTTLED" for row in store.records("alerts"))


def test_telegram_notifier_sends_using_client_without_logging_token(monkeypatch, caplog):
    class Response:
        def raise_for_status(self):
            return None

    class Client:
        def __init__(self, **_):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, url, json):
            assert url.endswith("/sendMessage")
            assert json["text"] == "paper started"
            return Response()

    monkeypatch.setattr("deriv_ai_bot.alerts.httpx.AsyncClient", Client)
    result = asyncio.run(TelegramNotifier("telegram-secret-sentinel", "chat").send("paper started"))
    assert result
    assert "telegram-secret-sentinel" not in caplog.text
