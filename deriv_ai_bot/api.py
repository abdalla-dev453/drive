"""Local authenticated control API. Bind to loopback; do not expose directly to the internet."""

from __future__ import annotations

import asyncio
import hmac
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .health import health_snapshot
from .runner import run_paper


class Controls:
    def __init__(self, store):
        self.store = store
        self.status = store.get_control("status", "STOPPED")
        self.mode = store.get_control("mode", "PAPER")
        self.kill_switch = store.get_control("kill_switch", "0") == "1"
        self.audit: list[dict] = []


def create_api(
    settings, store, controls: Controls | None = None, *, run_worker: bool = True
) -> FastAPI:
    controls = controls or Controls(store)

    @asynccontextmanager
    async def lifespan(app):
        stop = None
        worker = None
        if run_worker:
            stop = asyncio.Event()
            worker = asyncio.create_task(run_paper(settings, store, stop))
        try:
            yield
        finally:
            if stop is not None:
                stop.set()
            if worker is not None:
                try:
                    await asyncio.wait_for(worker, timeout=50)
                except TimeoutError:
                    worker.cancel()
                    try:
                        await worker
                    except asyncio.CancelledError:
                        pass
                store.set_control("status", "STOPPED")
                store.set_control("connection_health", "DISCONNECTED")

    app = FastAPI(title="Deriv AI Bot local dashboard API", version="0.1.0", lifespan=lifespan)

    def authenticate(key: str | None) -> None:
        expected = settings.dashboard_api_key.get_secret_value()
        if (
            expected == "change-me-before-starting-dashboard"
            or not key
            or not hmac.compare_digest(key, expected)
        ):
            raise HTTPException(401, "Valid DASHBOARD_API_KEY required")

    @app.get("/status")
    def status():
        controls.status = store.get_control("status", controls.status)
        controls.mode = store.get_control("mode", controls.mode)
        controls.kill_switch = store.get_control("kill_switch", "0") == "1"
        account = store.paper_account_state(settings.starting_paper_balance)
        last_tick = store.get_control("last_market_tick_epoch", "")
        drawdown = (
            (account["peak_equity"] - account["equity"]) / account["peak_equity"]
            if account["peak_equity"] > 0
            else 0.0
        )
        return {
            "status": "KILL_SWITCH" if controls.kill_switch else controls.status,
            "mode": controls.mode,
            "kill_switch": controls.kill_switch,
            "active_strategy": "trend_following_v1",
            "balance": account["balance"],
            "equity": account["equity"],
            "today_pnl": account["daily_pnl"],
            "weekly_pnl": account["weekly_pnl"],
            "open_positions": account["open_trades"],
            "current_drawdown": drawdown,
            "news_state": store.get_control("news_state", "UNAVAILABLE"),
            "api_error_count": int(store.get_control("api_error_count", "0")),
            "connection_health": store.get_control("connection_health", "UNKNOWN"),
            "last_market_tick_epoch": int(last_tick) if last_tick.isdigit() else None,
        }

    @app.get("/health")
    def health():
        return health_snapshot(
            store,
            database_url=settings.database_url,
            symbols=settings.symbols,
            timeframe_seconds=settings.timeframe_seconds,
            stale_after_seconds=settings.stale_data_seconds,
        )

    @app.get("/trades")
    def trades():
        return store.trades()

    @app.get("/unresolved-orders")
    def unresolved_orders():
        return store.unresolved_live_intents()

    @app.get("/audit")
    def audit():
        return store.audit_records(100)

    @app.get("/signals")
    def signals():
        return store.records("signals")

    @app.get("/risk-events")
    def risk_events():
        return store.records("risk_events")

    @app.get("/alerts")
    def alerts():
        return store.records("alerts")

    @app.get("/news")
    def news():
        return store.records("economic_events")

    @app.get("/circuit-breakers")
    def circuit_breakers():
        return store.records("circuit_breaker_events")

    @app.get("/data-quality")
    def data_quality():
        return store.records("data_quality_events")

    @app.get("/performance")
    def performance():
        account = store.paper_account_state(settings.starting_paper_balance)
        trades = store.trades(10000)
        closed = [
            t
            for t in trades
            if t["mode"] == "PAPER" and t["status"] in {"SETTLED", "CLOSED", "REVIEW"}
        ]
        pnl = [float(t["profit_loss"]) for t in closed]
        from .analytics import performance as calculate

        return {"account": account, "metrics": calculate(pnl)}

    @app.post("/controls/{action}")
    def control(action: str, x_api_key: str | None = Header(default=None)):
        authenticate(x_api_key)
        if action not in {"start", "stop", "pause", "resume", "kill"}:
            raise HTTPException(404, "Unknown control")
        if action == "kill":
            controls.kill_switch, controls.status = True, "KILL_SWITCH"
        elif action == "start":
            controls.status = "RUNNING"
        elif action == "pause":
            controls.status = "PAUSED"
        elif action == "resume" and not controls.kill_switch:
            controls.status = "RUNNING"
        elif action == "stop":
            controls.status = "STOPPED"
        else:
            raise HTTPException(409, "Kill switch must be cleared out of band before resume")
        event = {"at": datetime.now(UTC).isoformat(), "action": action}
        store.set_control("status", controls.status)
        store.set_control("kill_switch", "1" if controls.kill_switch else "0")
        controls.audit.append(event)
        store.audit("CONTROL_" + action.upper(), "dashboard", event)
        return status()

    @app.post("/controls/reset-kill")
    def reset_kill(x_api_key: str | None = Header(default=None)):
        authenticate(x_api_key)
        controls.kill_switch = False
        store.set_control("kill_switch", "0")
        store.set_control("status", "PAUSED")
        event = {"at": datetime.now(UTC).isoformat(), "action": "reset-kill"}
        controls.audit.append(event)
        store.audit("CONTROL_RESET_KILL", "dashboard", event)
        return status()

    class LiveRequest(BaseModel):
        confirmation_phrase: str
        acknowledge_loss: bool

    @app.post("/controls/live")
    def enable_live(body: LiveRequest, x_api_key: str | None = Header(default=None)):
        authenticate(x_api_key)
        if (
            body.confirmation_phrase != settings.live_confirmation_phrase
            or not body.acknowledge_loss
        ):
            raise HTTPException(403, "Explicit phrase and real-money loss acknowledgment required")
        if settings.bot_mode != "live" or not settings.deriv_api_token:
            raise HTTPException(403, "LIVE mode requires environment configuration and Deriv token")
        raise HTTPException(
            501,
            "LIVE mode promotion gate is not implemented in Version 1; execution remains disabled",
        )

    return app
