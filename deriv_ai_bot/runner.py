"""PAPER data loop. It records signal decisions and never submits a buy request."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

import websockets

from .alerts import AlertDispatcher, TelegramNotifier
from .candles import CandleBuilder
from .circuit_breaker import CircuitBreaker
from .deriv import DerivClient
from .domain import BotMode
from .execution.order_manager import OrderManager
from .indicators import feature_frame
from .news import HttpCalendarProvider, news_blackout
from .risk import RiskState, assess, record_risk_rejection
from .storage import Store
from .strategy import trend_signal

logger = logging.getLogger(__name__)


async def run_paper(settings, store: Store, stop: asyncio.Event) -> None:
    order_manager = OrderManager(DerivClient(), store)
    breaker = CircuitBreaker(max_api_failures=5)
    breaker_reset_id = store.get_control("breaker_reset_id", "0")
    news_provider = HttpCalendarProvider(
        settings.news_calendar_url,
        settings.news_provider_api_key.get_secret_value()
        if settings.news_provider_api_key
        else None,
    )
    calendar_events = []
    calendar_available = False
    last_calendar_refresh = 0.0
    last_health_update = 0.0
    notifier = TelegramNotifier(
        settings.telegram_bot_token.get_secret_value() if settings.telegram_bot_token else None,
        settings.telegram_chat_id,
    )
    alert_dispatcher = AlertDispatcher(
        notifier,
        store,
        max_attempts=settings.alert_max_attempts,
        base_delay=settings.alert_backoff_seconds,
        rate_per_minute=settings.alert_rate_per_minute,
    )
    alert_tasks: set[asyncio.Task] = set()

    async def send_alert(text: str, event_type: str, symbol: str | None) -> None:
        at = datetime.now(UTC).isoformat()
        event_id = str(uuid4())
        dedupe_bucket = int(time.time()) // 300
        dedupe_key = hashlib.sha256(f"{text}:{dedupe_bucket}".encode()).hexdigest()
        severity = (
            "WARNING"
            if any(
                term in text.lower()
                for term in ("rejection", "failed", "disconnected", "circuit breaker", "kill")
            )
            else "INFO"
        )
        result = await alert_dispatcher.send(
            f"{at} [PAPER] {text}",
            severity=severity,
            event_type=event_type,
            symbol=symbol,
            account_mode="PAPER",
            correlation_id=event_id,
            dedupe_key=dedupe_key,
        )
        if result in {"DEAD_LETTER", "THROTTLED"}:
            logger.warning("Alert delivery %s correlation_id=%s", result, event_id)

    def queue_alert(
        text: str, *, event_type: str = "PAPER_EVENT", symbol: str | None = None
    ) -> None:
        task = asyncio.create_task(send_alert(text, event_type, symbol))
        alert_tasks.add(task)
        task.add_done_callback(alert_tasks.discard)

    def record_data_quality_incident(reason: str, symbol: str | None = None) -> None:
        payload = {"reason": reason, "at": datetime.now(UTC).isoformat()}
        store.add_record(
            "data_quality_events",
            payload,
            symbol=symbol,
            status="WARNING",
        )
        store.audit("DATA_QUALITY_INCIDENT", symbol or "market-data", payload)

    def record_breaker(reason: str, symbol: str | None = None) -> None:
        record_data_quality_incident(reason, symbol)
        event = {
            "reason": reason,
            "triggered_at": breaker.triggered_at.isoformat() if breaker.triggered_at else None,
            "consecutive_api_failures": breaker.failures,
        }
        if symbol is not None:
            event["symbol"] = symbol
        store.add_record("circuit_breaker_events", event, symbol=symbol, status="ACTIVE")
        store.set_control("status", "KILL_SWITCH")
        store.set_control("kill_switch", "1")
        store.audit("CIRCUIT_BREAKER", symbol or "market-data", event)
        queue_alert(f"Circuit breaker active: {reason}", event_type="CIRCUIT_BREAKER")

    def trip_breaker(reason: str, symbol: str | None = None) -> None:
        was_active = breaker.active
        breaker.trip(reason)
        if breaker.active and not was_active:
            record_breaker(reason, symbol)

    prior_status = store.get_control("status", "STOPPED")
    if prior_status not in {"PAUSED", "KILL_SWITCH"}:
        store.set_control("status", "RUNNING")
    store.set_control("mode", "PAPER")
    queue_alert("Market monitoring started", event_type="BOT_STARTED")
    delay = 1.0
    disconnected = False
    while not stop.is_set():
        try:
            async with websockets.connect(
                "wss://api.derivws.com/trading/v1/options/ws/public", ping_interval=20
            ) as ws:
                delay = 1.0
                breaker.api_recovered()
                store.set_control("connection_health", "CONNECTED")
                if disconnected:
                    queue_alert("Market data reconnected", event_type="WEBSOCKET_RECONNECTED")
                    disconnected = False
                for request_id, symbol in enumerate(settings.symbols, start=1):
                    await ws.send(
                        json.dumps({"ticks": symbol, "subscribe": 1, "req_id": request_id})
                    )
                    await ws.send(
                        json.dumps(
                            {
                                "ticks_history": symbol,
                                "end": "latest",
                                "count": 1000,
                                "style": "candles",
                                "granularity": settings.timeframe_seconds,
                                "req_id": request_id + 1000,
                            }
                        )
                    )
                builders = {
                    symbol: CandleBuilder(settings.timeframe_seconds) for symbol in settings.symbols
                }
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=45)
                    try:
                        message = json.loads(raw)
                    except (json.JSONDecodeError, TypeError):
                        record_data_quality_incident("malformed websocket JSON")
                        logger.warning("Skipped malformed Deriv WebSocket message")
                        continue
                    if not isinstance(message, dict):
                        record_data_quality_incident("websocket message was not an object")
                        logger.warning("Skipped non-object Deriv WebSocket message")
                        continue
                    if "error" in message:
                        record_data_quality_incident("Deriv API error response")
                        error_count = int(store.get_control("api_error_count", "0")) + 1
                        store.set_control("api_error_count", str(error_count))
                        was_active = breaker.active
                        breaker.api_failure()
                        logger.error(
                            "Deriv data API error: %s",
                            message["error"].get("code", "unknown"),
                        )
                        if breaker.active and not was_active:
                            record_breaker("repeated Deriv API errors")
                        continue
                    historical = message.get("candles")
                    if isinstance(historical, list) and historical:
                        history_symbol = message.get("echo_req", {}).get("ticks_history")
                        if history_symbol not in builders:
                            continue
                        # The last server candle can still be forming; exclude it from completed-bar features.
                        for bar in historical[:-1]:
                            try:
                                history_candle = {
                                    "epoch": int(bar["epoch"]),
                                    "open": float(bar["open"]),
                                    "high": float(bar["high"]),
                                    "low": float(bar["low"]),
                                    "close": float(bar["close"]),
                                    "volume": 0.0,
                                }
                            except (KeyError, TypeError, ValueError):
                                record_data_quality_incident(
                                    "malformed historical candle", history_symbol
                                )
                                logger.warning(
                                    "Skipped malformed historical candle for %s", history_symbol
                                )
                                continue
                            store.save_candle(
                                history_symbol,
                                f"{settings.timeframe_seconds}s",
                                history_candle,
                            )
                        continue
                    tick = message.get("tick")
                    if not isinstance(tick, dict):
                        continue
                    symbol = tick.get("symbol")
                    if not isinstance(symbol, str) or symbol not in builders:
                        continue
                    try:
                        tick_epoch, quote = int(tick["epoch"]), float(tick["quote"])
                    except (KeyError, TypeError, ValueError):
                        record_data_quality_incident("malformed tick payload", symbol)
                        logger.warning("Skipped malformed Deriv tick for %s", symbol)
                        continue
                    if tick_epoch < 0 or quote <= 0 or not math.isfinite(quote):
                        record_data_quality_incident("invalid tick values", symbol)
                        logger.warning("Skipped invalid Deriv tick for %s", symbol)
                        continue
                    builder = builders[symbol]
                    if tick_epoch < builder.last_tick or (
                        tick_epoch == builder.last_tick and quote == builder.last_price
                    ):
                        record_data_quality_incident("duplicate or out-of-order tick", symbol)
                        logger.info("Skipped duplicate or out-of-order Deriv tick for %s", symbol)
                        continue
                    store.add_record(
                        "ticks",
                        {"epoch": tick_epoch, "quote": quote},
                        symbol=symbol,
                    )
                    now_health = time.monotonic()
                    if now_health - last_health_update >= 10:
                        store.set_control("last_market_tick_epoch", str(tick_epoch))
                        last_health_update = now_health
                    candle = builder.add(tick_epoch, quote)
                    if candle is None:
                        if builders[symbol].gap_detected:
                            trip_breaker("market data gap", symbol)
                            reviewed = store.mark_paper_review(
                                symbol,
                                "data gap overlapped simulated contract; worst-case loss booked",
                            )
                            if reviewed:
                                store.audit(
                                    "PAPER_REVIEW_REQUIRED", symbol, {"intent_ids": reviewed}
                                )
                        continue
                    timeframe = f"{settings.timeframe_seconds}s"
                    persisted_gap = store.save_candle(symbol, timeframe, candle)
                    data_gap = builders[symbol].gap_detected or persisted_gap
                    if data_gap:
                        record_data_quality_incident("market data candle gap", symbol)
                        trip_breaker("market data gap", symbol)
                        reviewed = store.mark_paper_review(
                            symbol, "data gap overlapped simulated contract; worst-case loss booked"
                        )
                        if reviewed:
                            store.audit("PAPER_REVIEW_REQUIRED", symbol, {"intent_ids": reviewed})
                    reset_now = store.get_control("breaker_reset_id", "0")
                    if breaker.active and reset_now != breaker_reset_id:
                        breaker.reset(user_confirmed=True)
                    breaker_reset_id = reset_now
                    settled = (
                        []
                        if data_gap or breaker.active
                        else store.settle_due_paper(
                            symbol,
                            candle["epoch"],
                            candle["close"],
                            payout_fraction=settings.paper_payout_fraction,
                            cost_fraction=settings.paper_cost_fraction,
                        )
                    )
                    for trade in settled:
                        store.audit("PAPER_TRADE_SETTLED", trade["intent_id"], trade)
                        queue_alert(
                            f"PAPER trade settled with P/L {trade['profit_loss']:.2f}",
                            event_type="TRADE_CLOSED",
                            symbol=symbol,
                        )
                    rows = store.candles(symbol, timeframe, 1000)
                    frame = feature_frame(rows).replace({float("nan"): None})
                    if len(frame) >= 55:
                        now_mono = time.monotonic()
                        if (
                            settings.news_calendar_url
                            and now_mono - last_calendar_refresh >= settings.news_refresh_seconds
                        ):
                            try:
                                calendar_events = await news_provider.fetch()
                                calendar_available = True
                                last_calendar_refresh = now_mono
                                for calendar_event in calendar_events:
                                    store.add_record(
                                        "economic_events",
                                        {
                                            "name": calendar_event.name,
                                            "currency": calendar_event.currency,
                                            "impact": calendar_event.impact,
                                            "at": calendar_event.at.isoformat(),
                                        },
                                        status="SCHEDULED",
                                    )
                            except (
                                OSError,
                                TimeoutError,
                                ValueError,
                                TypeError,
                                websockets.WebSocketException,
                            ) as exc:
                                calendar_available = False
                                last_calendar_refresh = now_mono
                                logger.warning("Calendar refresh failed: %s", type(exc).__name__)
                        blackout, news_reasons = (
                            news_blackout(
                                calendar_events,
                                now=datetime.now(UTC),
                                currencies={
                                    currency.upper() for currency in settings.news_currencies
                                },
                                before_minutes=settings.news_blackout_minutes,
                                after_minutes=settings.news_blackout_minutes,
                            )
                            if calendar_available
                            else (False, [])
                        )
                        news_state = (
                            "NEWS_RISK"
                            if blackout
                            else "CLEAR"
                            if calendar_available
                            else "UNAVAILABLE"
                        )
                        store.set_control("news_state", news_state)
                        signal = trend_signal(
                            cast(list[dict[str, Any]], frame.to_dict("records")),
                            symbol=symbol,
                            timeframe=timeframe,
                            min_confidence=settings.min_confidence,
                            news_risk=blackout,
                            news_state=news_state,
                            stale=time.time() - int(tick["epoch"]) > settings.stale_data_seconds,
                        )
                        store.add_record(
                            "signals",
                            signal.__dict__,
                            symbol=symbol,
                            status=signal.direction.value,
                        )
                        store.audit("SIGNAL", f"{symbol}:{candle['epoch']}", signal.__dict__)
                        if signal.direction.value != "NO_TRADE":
                            queue_alert(
                                f"Signal {signal.direction.value} {symbol}; confidence {signal.confidence:.2f}; {signal.market_regime}",
                                event_type="SIGNAL",
                                symbol=symbol,
                            )
                        if blackout:
                            queue_alert(
                                f"News blackout for {symbol}: {'; '.join(news_reasons)}",
                                event_type="NEWS_BLACKOUT",
                                symbol=symbol,
                            )
                        state_data = store.paper_account_state(settings.starting_paper_balance)
                        remote_status = store.get_control("status", "RUNNING")
                        remote_kill = store.get_control("kill_switch", "0") == "1"
                        risk_state = RiskState(
                            balance=state_data["balance"],
                            daily_pnl=state_data["daily_pnl"],
                            weekly_pnl=state_data["weekly_pnl"],
                            peak_equity=state_data["peak_equity"],
                            equity=state_data["equity"],
                            open_trades=state_data["open_trades"],
                            kill_switch=breaker.active or remote_kill or remote_status == "KILL_SWITCH",
                        )
                        decision = assess(
                            signal,
                            risk_state,
                            max_risk=settings.max_risk_per_trade,
                            max_daily_loss=settings.max_daily_loss,
                            max_weekly_loss=settings.max_weekly_loss,
                            max_drawdown=settings.max_drawdown,
                            max_concurrent=settings.max_concurrent_trades,
                            min_confidence=settings.min_confidence,
                            min_balance=settings.min_balance,
                            daily_trades=state_data["daily_trades"],
                            max_daily_trades=settings.max_daily_trades,
                            consecutive_losses=state_data["consecutive_losses"],
                            max_consecutive_losses=settings.max_consecutive_losses,
                            min_stake=settings.min_stake,
                            max_stake=settings.max_stake,
                            bot_paused=remote_status == "PAUSED",
                            duplicate_intent=store.intent_exists(signal.idempotency_key),
                        )
                        if decision.approved:
                            result = await order_manager.execute(
                                signal,
                                decision,
                                mode=BotMode.PAPER,
                                account_id="",
                                currency="",
                                duration=1,
                                duration_unit="m",
                                simulation_assumptions={
                                    "model": "next completed candle close",
                                    "expiry_seconds": settings.timeframe_seconds,
                                    "payout_fraction": settings.paper_payout_fraction,
                                    "cost_fraction": settings.paper_cost_fraction,
                                },
                            )
                            store.audit(
                                "PAPER_TRADE_OPENED",
                                result.get("intent_id", ""),
                                result,
                            )
                            queue_alert(
                                f"PAPER position opened {symbol} {signal.direction.value}, stake {decision.stake:.2f}",
                                event_type="TRADE_OPENED",
                                symbol=symbol,
                            )
                        else:
                            configuration = {
                                "min_confidence": settings.min_confidence,
                                "max_risk_per_trade": settings.max_risk_per_trade,
                                "max_daily_loss": settings.max_daily_loss,
                                "max_weekly_loss": settings.max_weekly_loss,
                                "max_drawdown": settings.max_drawdown,
                                "max_concurrent_trades": settings.max_concurrent_trades,
                                "max_daily_trades": settings.max_daily_trades,
                                "max_consecutive_losses": settings.max_consecutive_losses,
                                "min_stake": settings.min_stake,
                                "max_stake": settings.max_stake,
                            }
                            correlation_id = f"{symbol}:{candle['epoch']}"
                            record_risk_rejection(
                                store,
                                signal,
                                decision,
                                balance=state_data["balance"],
                                max_risk=settings.max_risk_per_trade,
                                max_stake=settings.max_stake,
                                configuration_snapshot=configuration,
                                correlation_id=correlation_id,
                                account_mode="PAPER",
                            )
                            queue_alert(
                                f"Risk rejection for {symbol}: {', '.join(decision.reasons)}",
                                event_type="RISK_REJECTED",
                                symbol=symbol,
                            )

        except asyncio.CancelledError:
            raise
        except (
            OSError,
            TimeoutError,
            websockets.WebSocketException,
            ValueError,
            KeyError,
        ) as exc:
            logger.warning("Market data loop recovered after %s", type(exc).__name__)
            record_data_quality_incident(f"API error: market data connection {type(exc).__name__}")
            if not disconnected:
                queue_alert(
                    f"Market data disconnected: {type(exc).__name__}",
                    event_type="WEBSOCKET_DISCONNECTED",
                )
                disconnected = True
            store.set_control("connection_health", "DISCONNECTED")
            error_count = int(store.get_control("api_error_count", "0")) + 1
            store.set_control("api_error_count", str(error_count))
            was_active = breaker.active
            breaker.api_failure()
            if breaker.active and not was_active:
                record_breaker("repeated market data failures")
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except TimeoutError:
                pass
            delay = min(delay * 2, 30)
    queue_alert("Market monitoring stopped", event_type="BOT_STOPPED")
    if alert_tasks:
        await asyncio.gather(*alert_tasks, return_exceptions=True)
    store.set_control("connection_health", "DISCONNECTED")
    store.set_control("status", "STOPPED")
    logger.info("PAPER market-data loop stopped gracefully")


def main(mode: str = "paper") -> None:
    import uvicorn

    from .api import create_api
    from .config import Settings

    settings = Settings.from_yaml()
    store = Store(settings.database_url)
    if mode == "dashboard":
        if settings.dashboard_api_key.get_secret_value() == "change-me-before-starting-dashboard":
            raise RuntimeError("Set DASHBOARD_API_KEY before starting the dashboard")
        uvicorn.run(create_api(settings, store), host="127.0.0.1", port=settings.dashboard_port)
        return
    if mode != "paper":
        raise RuntimeError(
            "Only PAPER market-data operation is implemented; LIVE execution is disabled"
        )
    stop = asyncio.Event()

    async def start() -> None:
        try:
            await run_paper(settings, store, stop)
        finally:
            store.set_control("status", "STOPPED")
            logger.info("PAPER data loop stopped")

    asyncio.run(start())
