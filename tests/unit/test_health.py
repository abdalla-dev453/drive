from datetime import UTC, datetime

from deriv_ai_bot.health import health_snapshot
from deriv_ai_bot.storage import Store


def test_health_snapshot_checks_database_ticks_candles_and_error_thresholds(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'health.db'}")
    now = 1_700_000_120
    store.set_control("connection_health", "CONNECTED")
    store.set_control("last_market_tick_epoch", str(now))
    for epoch in (now - 120, now - 60):
        store.save_candle(
            "R_100",
            "60s",
            {
                "epoch": epoch,
                "open": 100,
                "high": 101,
                "low": 99,
                "close": 100,
                "volume": 1,
            },
        )
    report = health_snapshot(
        store,
        database_url=f"sqlite:///{tmp_path / 'health.db'}",
        symbols=["R_100"],
        timeframe_seconds=60,
        stale_after_seconds=90,
        now_epoch=now,
    )
    assert report["checks"]["database"]["status"] == "PASS"
    assert report["checks"]["websocket"]["status"] == "PASS"
    assert report["checks"]["tick_freshness"]["status"] == "PASS"
    assert report["checks"]["candle_completeness"]["symbols"]["R_100"] == "COMPLETE"


def test_health_warns_when_api_error_rate_reaches_one_per_minute(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'errors.db'}")
    now = int(datetime.now(UTC).timestamp())
    for _ in range(5):
        store.add_record(
            "data_quality_events",
            {"at": datetime.now(UTC).isoformat(), "reason": "Deriv API error response"},
            status="WARNING",
        )
    report = health_snapshot(
        store,
        database_url=f"sqlite:///{tmp_path / 'errors.db'}",
        symbols=["R_100"],
        timeframe_seconds=60,
        stale_after_seconds=90,
        now_epoch=now,
    )
    assert report["checks"]["api_errors"]["count_5m"] == 5
    assert report["checks"]["api_errors"]["rate_per_minute"] == 1
    assert report["checks"]["api_errors"]["status"] == "WARN"
