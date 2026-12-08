"""Auditable daily and final reports for the simulated PAPER observation stream."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

from .analytics import performance
from .storage import Store

DISCLAIMER = (
    "All positions and P/L in this report are simulated using configured PAPER assumptions. "
    "These results are not evidence of live execution quality or profitability."
)


def _as_utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)


def build_observation_report(
    store: Store,
    *,
    starting_balance: float = 100.0,
    report_day: date | None = None,
) -> dict:
    if starting_balance <= 0:
        raise ValueError("starting_balance must be positive")
    if store.get_control("mode", "PAPER") != "PAPER":
        raise ValueError("Observation reports are restricted to PAPER mode")
    lower = datetime.combine(report_day, time.min, UTC) if report_day else None
    upper = lower + timedelta(days=1) if lower else None

    def in_period(value: datetime | str | None) -> bool:
        at = _as_utc(value)
        if at is None:
            return False
        if lower is None:
            return True
        assert upper is not None
        return lower <= at < upper

    signals = [
        row for row in store.records("signals", limit=100_000) if in_period(row["at"])
    ]
    rejections = [
        row for row in store.records("risk_events", limit=100_000) if in_period(row["at"])
    ]
    quality = [
        row
        for row in store.records("data_quality_events", limit=100_000)
        if in_period(row["at"])
    ]
    alerts = [
        row for row in store.records("alerts", limit=100_000) if in_period(row["at"])
    ]
    trades = store.trades(limit=100_000)
    period_trades = [
        row for row in trades if in_period(row["closed_at"] or row["opened_at"])
    ]
    period_trades.sort(
        key=lambda row: _as_utc(row["closed_at"] or row["opened_at"])
        or datetime.min.replace(tzinfo=UTC)
    )
    settled = [
        row
        for row in period_trades
        if row["mode"] == "PAPER" and row["status"] in {"SETTLED", "CLOSED", "REVIEW"}
    ]
    pnl = [float(row["profit_loss"]) for row in settled]
    epochs = [
        int((_as_utc(row["closed_at"] or row["opened_at"]) or datetime.now(UTC)).timestamp())
        for row in settled
    ]
    reasons: dict[str, int] = {}
    for event in rejections:
        payload = event["payload"]
        for reason in payload.get("risk_rules_violated", payload.get("reasons", [])):
            reasons[reason] = reasons.get(reason, 0) + 1
    alert_status_counts: dict[str, int] = {}
    for row in alerts:
        alert_status_counts[row["status"] or "UNKNOWN"] = (
            alert_status_counts.get(row["status"] or "UNKNOWN", 0) + 1
        )
    raw_observed_times = [
        _as_utc(row["at"]) for row in signals
    ] + [
        _as_utc(row["opened_at"]) for row in period_trades
    ] + [
        _as_utc(row["closed_at"]) for row in period_trades
    ] + [_as_utc(row["at"]) for row in rejections + quality + alerts]
    observed_times = [value for value in raw_observed_times if value is not None]
    reconnects = sum(row["payload"].get("event_type") == "WEBSOCKET_RECONNECTED" for row in alerts)
    api_errors = sum("API error" in row["payload"].get("reason", "") for row in quality)
    attempted_alerts = sum(alert_status_counts.get(key, 0) for key in ("SENT", "DEAD_LETTER"))
    sent_alerts = alert_status_counts.get("SENT", 0)
    metrics = performance(pnl, epochs=epochs, starting_balance=starting_balance)
    period_label = report_day.isoformat() if report_day else "all persisted observations"
    report = {
        "report_type": "daily" if report_day else "final",
        "period": period_label,
        "observation_period": {
            "start_utc": min(observed_times).isoformat() if observed_times else None,
            "end_utc": max(observed_times).isoformat() if observed_times else None,
        },
        "mode": "PAPER",
        "symbols": sorted({row["payload"].get("symbol", row.get("symbol")) for row in signals}),
        "timeframes": sorted(
            {row["payload"].get("timeframe") for row in signals if row["payload"].get("timeframe")}
        ),
        "signals_generated": len(signals),
        "trades_simulated": len(settled),
        "open_paper_positions": sum(
            row["mode"] == "PAPER"
            and row["status"] == "OPEN"
            and (upper is None or (_as_utc(row["opened_at"]) or upper) < upper)
            for row in trades
        ),
        "rejections": {"total": len(rejections), "reasons": dict(sorted(reasons.items()))},
        "win_rate": metrics["win_rate"],
        "net_simulated_pnl": metrics["net_profit"],
        "maximum_drawdown": metrics["max_drawdown"],
        "data_quality_incidents": {
            "count": len(quality),
            "reasons": [row["payload"].get("reason", "unknown") for row in quality],
        },
        "api_errors": api_errors,
        "reconnects": reconnects,
        "alert_delivery": {
            "sent": sent_alerts,
            "attempted": attempted_alerts,
            "success_rate": sent_alerts / attempted_alerts if attempted_alerts else None,
            "statuses": alert_status_counts,
        },
        "api_database_consistency": "NOT_CHECKED",
        "metrics": metrics,
        "disclaimer": DISCLAIMER,
    }
    return report
