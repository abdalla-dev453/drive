from datetime import UTC, datetime

import pytest

from deriv_ai_bot.observation_reports import DISCLAIMER, build_observation_report
from deriv_ai_bot.storage import Store


def test_daily_paper_report_counts_signals_rejections_incidents_and_alerts(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'observation.db'}")
    store.set_control("mode", "PAPER")
    store.add_record(
        "signals",
        {"symbol": "R_100", "timeframe": "60s", "direction": "CALL"},
        symbol="R_100",
        status="CALL",
    )
    store.add_record(
        "risk_events",
        {"risk_rules_violated": ["news blackout active", "data stale or invalid"]},
        symbol="R_100",
        status="REJECTED",
    )
    store.add_record(
        "data_quality_events",
        {"at": datetime.now(UTC).isoformat(), "reason": "malformed tick payload"},
        symbol="R_100",
        status="WARNING",
    )
    store.add_record(
        "alerts",
        {"event_type": "WEBSOCKET_RECONNECTED"},
        symbol="R_100",
        status="SENT",
    )
    report = build_observation_report(store, report_day=datetime.now(UTC).date())
    assert report["report_type"] == "daily"
    assert report["signals_generated"] == 1
    assert report["rejections"] == {
        "total": 1,
        "reasons": {"data stale or invalid": 1, "news blackout active": 1},
    }
    assert report["data_quality_incidents"]["count"] == 1
    assert report["reconnects"] == 1
    assert report["alert_delivery"]["success_rate"] == 1
    assert "simulated" in report["disclaimer"].lower()
    assert report["disclaimer"] == DISCLAIMER


def test_observation_report_refuses_non_paper_mode(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'live.db'}")
    store.set_control("mode", "LIVE")
    with pytest.raises(ValueError, match="restricted to PAPER"):
        build_observation_report(store)
