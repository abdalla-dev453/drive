import asyncio
import json
import logging
import math
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import ClassVar

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select

from deriv_ai_bot import runner
from deriv_ai_bot.api import create_api
from deriv_ai_bot.config import Settings
from deriv_ai_bot.storage import Store, TickRecord, TradeStateEvent


def _bars(count: int, slope: float) -> list[dict]:
    result = []
    for index in range(count):
        close = 100 + slope * index + 2.5 * math.sin(index / 5) + 0.7 * math.sin(index / 1.9)
        result.append(
            {
                "epoch": index * 60,
                "open": close - 0.1,
                "high": close + 0.25,
                "low": close - 0.25,
                "close": close,
                "volume": 1,
            }
        )
    return result


class _Feed:
    def __init__(self, historical, ticks, stop):
        self.messages = [
            json.dumps(
                {
                    "candles": historical,
                    "echo_req": {"ticks_history": "R_100"},
                }
            ),
            *[
                json.dumps(
                    {"tick": {"symbol": "R_100", "epoch": epoch, "quote": quote}}
                )
                for epoch, quote in ticks
            ],
        ]
        self.stop = stop
        self.sent = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        if not self.messages:
            self.stop.set()
            raise TimeoutError("controlled feed exhausted")
        value = self.messages.pop(0)
        if not self.messages:
            self.stop.set()
        return value


class _Notifier:
    sent: ClassVar[list[str]] = []

    def __init__(self, *_):
        pass

    async def send(self, text):
        self.sent.append(text)
        return True


class _Calendar:
    events: ClassVar[list] = []

    def __init__(self, *_):
        pass

    async def fetch(self):
        return self.events


async def _run_controlled_case(
    tmp_path,
    monkeypatch,
    *,
    direction,
    news=False,
    paused=False,
    stale=False,
    kill=False,
    stop_after_open=False,
):
    history_count = 104 if direction == "CALL" else 108
    slope = 0.08 if direction == "CALL" else -0.08
    source = _bars(112, slope)
    now_bucket = int(time.time()) // 60 * 60
    if stale:
        now_bucket -= 7200
    start = now_bucket - history_count * 60
    historical = [
        {**bar, "epoch": start + index * 60}
        for index, bar in enumerate(source[:history_count])
    ]
    # The final server candle is intentionally partial and must be excluded by the runner.
    partial = {**source[history_count], "epoch": now_bucket}
    first_live = history_count
    expiry_index = first_live + 1
    last_boundary = first_live + 2
    feed_ticks = []
    data_indices = [first_live] if stop_after_open else range(first_live, last_boundary + 1)
    for index in data_indices:
        candle_close = source[index]["close"]
        if index == expiry_index:
            if direction == "CALL":
                candle_close = source[first_live]["close"] + 2.0  # favorable expiry move.
            else:
                candle_close = source[first_live]["close"] + 2.0  # adverse PUT expiry move.
        bucket = now_bucket + (index - first_live) * 60
        feed_ticks.append((bucket, candle_close - 0.1))
        feed_ticks.append((bucket + 59, candle_close))
    final_index = first_live + 1 if stop_after_open else last_boundary + 1
    feed_ticks.append((now_bucket + (final_index - first_live) * 60, source[final_index]["close"]))

    stop = asyncio.Event()
    feed = _Feed([*historical, partial], feed_ticks, stop)
    _Notifier.sent = []
    if news:
        _Calendar.events = [
            SimpleNamespace(
                name="controlled high impact event",
                currency="USD",
                impact="high",
                at=datetime.now(UTC) + timedelta(minutes=1),
            )
        ]
    else:
        _Calendar.events = []
    monkeypatch.setattr(runner.websockets, "connect", lambda *_, **__: feed)
    monkeypatch.setattr(runner, "TelegramNotifier", _Notifier)
    monkeypatch.setattr(runner, "HttpCalendarProvider", _Calendar)
    settings = Settings(
        _env_file=None,
        symbols=["R_100"],
        timeframe_seconds=60,
        stale_data_seconds=90,
        news_calendar_url="https://calendar.invalid/test",
        news_blackout_minutes=30,
        min_confidence=0.70,
        max_risk_per_trade=0.005,
        max_daily_trades=3,
        starting_paper_balance=100,
        dashboard_api_key=SecretStr("integration-key"),
    )
    store = Store(f"sqlite:///{tmp_path / f'{direction}-{news}-{paused}.db'}")
    if paused:
        store.set_control("status", "PAUSED")
    if news:
        store.set_control("status", "RUNNING")
    if kill:
        store.set_control("status", "KILL_SWITCH")
        store.set_control("kill_switch", "1")
    elif not kill:
        store.set_control("kill_switch", "0")
    await runner.run_paper(settings, store, stop)
    return settings, store, feed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("direction", "expected_won"), [("CALL", True), ("PUT", False)]
)
async def test_mocked_paper_runner_ingests_settles_and_updates_api(
    tmp_path, monkeypatch, caplog, direction, expected_won
):
    caplog.set_level(logging.INFO)
    settings, store, feed = await _run_controlled_case(
        tmp_path, monkeypatch, direction=direction
    )
    trades = store.trades()
    assert len(trades) == 1
    trade = trades[0]
    assert trade["mode"] == "PAPER"
    assert trade["direction"] == direction
    assert trade["status"] == "SETTLED"
    risk_context = json.loads(trade["risk_check_json"])
    assert risk_context["signal_reasons"]
    assert risk_context["simulation_assumptions"]["payout_fraction"] == settings.paper_payout_fraction
    assert risk_context["simulation_assumptions"]["expiry_seconds"] == settings.timeframe_seconds
    close_event = next(
        row for row in store.audit_records() if row["type"] == "PAPER_TRADE_SETTLED"
    )
    assert close_event["details"]["entry_price"] == trade["entry_price"]
    assert close_event["details"]["exit_price"] == trade["exit_price"]
    assert (trade["profit_loss"] > 0) is expected_won
    assert trade["contract_id"] is None  # explicitly simulated; no Deriv contract was bought.
    assert store.get_control("status") == "STOPPED"
    assert len(store.candles("R_100", "60s", 200)) >= 100
    assert store.records("signals")
    with store.sessions() as session:
        state_events = session.scalars(select(TradeStateEvent)).all()
    assert any(event.new_status == "SETTLED" for event in state_events)
    assert any("PAPER position opened" in text for text in _Notifier.sent)
    assert any("PAPER trade settled" in text for text in _Notifier.sent)
    assert any("Market monitoring stopped" in text for text in _Notifier.sent)
    assert all(request.get("buy") is None and request.get("authorize") is None for request in feed.sent)
    assert "PAPER market-data loop stopped gracefully" in caplog.text

    transport = ASGITransport(app=create_api(settings, store, run_worker=False))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        status = (await client.get("/status")).json()
        api_trades = (await client.get("/trades")).json()
        performance = (await client.get("/performance")).json()
        api_alerts = (await client.get("/alerts")).json()
    assert status["mode"] == "PAPER"
    assert status["status"] == "STOPPED"
    assert api_trades[0]["intent_id"] == trade["intent_id"]
    assert performance["account"]["balance"] == pytest.approx(
        settings.starting_paper_balance + trade["profit_loss"]
    )
    alert_rows = store.records("alerts")
    assert any(row["status"] == "SENT" for row in alert_rows)
    assert api_alerts
    opened_alert = next(row for row in api_alerts if row["payload"]["event_type"] == "TRADE_OPENED")
    assert opened_alert["payload"]["symbol"] == "R_100"
    assert opened_alert["payload"]["account_mode"] == "PAPER"


@pytest.mark.asyncio
async def test_news_blackout_rejection_is_persisted_and_alerted(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    settings, store, _ = await _run_controlled_case(
        tmp_path, monkeypatch, direction="CALL", news=True
    )
    assert store.trades() == []
    rejections = store.records("risk_events")
    assert rejections
    assert any("news blackout active" in " ".join(row["payload"]["reasons"]) for row in rejections)
    assert any("Risk rejection" in text for text in _Notifier.sent)
    assert "PAPER risk rejected" in caplog.text
    transport = ASGITransport(app=create_api(settings, store, run_worker=False))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = (await client.get("/risk-events")).json()
    assert response[0]["status"] == "REJECTED"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("controls", "reason"),
    [
        ({"stale": True}, "data stale or invalid"),
        ({"paused": True}, "bot paused"),
        ({"kill": True}, "kill switch active"),
    ],
)
async def test_paper_runner_persists_fail_closed_rejections(
    tmp_path, monkeypatch, caplog, controls, reason
):
    caplog.set_level(logging.INFO)
    settings, store, _ = await _run_controlled_case(
        tmp_path, monkeypatch, direction="CALL", **controls
    )
    assert store.trades() == []
    events = store.records("risk_events")
    assert events
    assert any(reason in row["payload"]["reasons"] for row in events)
    assert any("Risk rejection" in text for text in _Notifier.sent)
    assert "PAPER risk rejected" in caplog.text
    transport = ASGITransport(app=create_api(settings, store, run_worker=False))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        rows = (await client.get("/risk-events")).json()
    assert rows


@pytest.mark.asyncio
async def test_graceful_stop_preserves_open_paper_trade(tmp_path, monkeypatch):
    settings, store, _ = await _run_controlled_case(
        tmp_path, monkeypatch, direction="CALL", stop_after_open=True
    )
    trades = store.trades()
    assert len(trades) == 1
    assert trades[0]["mode"] == "PAPER"
    assert trades[0]["status"] == "OPEN"
    assert store.get_control("status") == "STOPPED"
    transport = ASGITransport(app=create_api(settings, store, run_worker=False))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        state = (await client.get("/status")).json()
    assert state["open_positions"] == 1


@pytest.mark.asyncio
async def test_websocket_disconnect_reconnects_resubscribes_and_alerts(
    tmp_path, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING)
    stop = asyncio.Event()
    now_bucket = int(time.time()) // 60 * 60
    good_feed = _Feed(
        [], [(now_bucket, 100.0)], stop
    )

    class BrokenFeed:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def send(self, _):
            return None

        async def recv(self):
            raise OSError("controlled disconnect")

    connections = iter([BrokenFeed(), good_feed])
    monkeypatch.setattr(runner.websockets, "connect", lambda *_, **__: next(connections))
    monkeypatch.setattr(runner, "TelegramNotifier", _Notifier)
    monkeypatch.setattr(runner, "HttpCalendarProvider", _Calendar)
    real_wait_for = asyncio.wait_for

    async def fast_backoff(awaitable, timeout):
        if timeout < 30:
            awaitable.close()
            await asyncio.sleep(0)
            raise TimeoutError
        return await real_wait_for(awaitable, timeout)

    monkeypatch.setattr(runner.asyncio, "wait_for", fast_backoff)
    settings = Settings(
        _env_file=None,
        symbols=["R_100"],
        timeframe_seconds=60,
        dashboard_api_key=SecretStr("integration-key"),
    )
    store = Store(f"sqlite:///{tmp_path / 'reconnect.db'}")
    await runner.run_paper(settings, store, stop)
    assert len(good_feed.sent) == 2
    assert good_feed.sent[0]["subscribe"] == 1
    assert good_feed.sent[1]["ticks_history"] == "R_100"
    assert store.get_control("api_error_count") == "1"
    assert "Market data loop recovered after OSError" in caplog.text
    alert_types = {row["payload"]["event_type"] for row in store.records("alerts")}
    assert "WEBSOCKET_DISCONNECTED" in alert_types
    assert "WEBSOCKET_RECONNECTED" in alert_types


@pytest.mark.asyncio
async def test_malformed_duplicate_and_out_of_order_ticks_are_skipped(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    stop = asyncio.Event()
    epoch = int(time.time()) // 60 * 60
    feed = _Feed([], [(epoch, 100.0), (epoch, 100.0), (epoch - 1, 99.0), (epoch + 60, 101.0)], stop)
    feed.messages.insert(1, "not-json")
    monkeypatch.setattr(runner.websockets, "connect", lambda *_, **__: feed)
    monkeypatch.setattr(runner, "TelegramNotifier", _Notifier)
    monkeypatch.setattr(runner, "HttpCalendarProvider", _Calendar)
    settings = Settings(_env_file=None, symbols=["R_100"], timeframe_seconds=60)
    store = Store(f"sqlite:///{tmp_path / 'tick-integrity.db'}")
    await runner.run_paper(settings, store, stop)
    with store.sessions() as session:
        ticks = session.scalars(select(TickRecord)).all()
    assert len(ticks) == 2
    assert "Skipped malformed Deriv WebSocket message" in caplog.text
    assert "Skipped duplicate or out-of-order Deriv tick" in caplog.text
