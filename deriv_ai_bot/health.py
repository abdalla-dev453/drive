"""Operational health checks with explicit thresholds and no credential reporting."""

from __future__ import annotations

import itertools
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from .storage import Store

API_ERROR_WINDOW_SECONDS = 300
API_ERROR_WARN_PER_MINUTE = 1.0
DISK_WARN_BYTES = 1024**3
DISK_CRITICAL_BYTES = 250 * 1024**2
MEMORY_WARN_FRACTION = 0.80
MEMORY_CRITICAL_FRACTION = 0.90


def _memory_usage() -> tuple[int | None, int | None]:
    try:
        if os.name == "nt":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_ulong),
                    ("memory_load", ctypes.c_ulong),
                    ("total_physical", ctypes.c_ulonglong),
                    ("available_physical", ctypes.c_ulonglong),
                    ("total_page_file", ctypes.c_ulonglong),
                    ("available_page_file", ctypes.c_ulonglong),
                    ("total_virtual", ctypes.c_ulonglong),
                    ("available_virtual", ctypes.c_ulonglong),
                    ("available_extended_virtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                used = status.total_physical - status.available_physical
                return used, status.total_physical
        else:
            total_bytes = None
            available_bytes = None
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    total_bytes = int(line.split()[1]) * 1024
                elif line.startswith("MemAvailable:"):
                    available_bytes = int(line.split()[1]) * 1024
            if total_bytes is not None and available_bytes is not None:
                return total_bytes - available_bytes, total_bytes
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    return None, None


def _disk_free(database_url: str) -> int | None:
    try:
        url = make_url(database_url)
        database_name = url.database
        if url.get_backend_name() != "sqlite" or database_name in {None, ":memory:"}:
            return None
        if database_name is None:
            return None
        database = Path(database_name)
        root = database.resolve().parent
        return int(__import__("shutil").disk_usage(root).free)
    except (OSError, ValueError, SQLAlchemyError):
        return None


def health_snapshot(
    store: Store,
    *,
    database_url: str,
    symbols: list[str],
    timeframe_seconds: int,
    stale_after_seconds: int,
    now_epoch: int | None = None,
) -> dict:
    now = int(time.time()) if now_epoch is None else now_epoch
    checks: dict[str, dict] = {}
    try:
        with store.engine.connect() as db_connection:
            db_connection.execute(text("SELECT 1"))
        checks["database"] = {"status": "PASS"}
    except SQLAlchemyError as exc:
        checks["database"] = {"status": "FAIL", "error_type": type(exc).__name__}
        return {
            "mode": "PAPER",
            "checked_at": datetime.now(UTC).isoformat(),
            "status": "UNHEALTHY",
            "checks": {"database": checks["database"]},
        }

    websocket_state = store.get_control("connection_health", "UNKNOWN")
    checks["websocket"] = {
        "status": "PASS" if websocket_state == "CONNECTED" else "FAIL",
        "state": websocket_state,
    }
    tick_value = store.get_control("last_market_tick_epoch", "")
    last_tick = int(tick_value) if tick_value.isdigit() else None
    age = now - last_tick if last_tick is not None else None
    checks["tick_freshness"] = {
        "status": "PASS" if age is not None and 0 <= age <= stale_after_seconds else "FAIL",
        "age_seconds": age,
        "threshold_seconds": stale_after_seconds,
    }

    per_symbol: dict[str, str] = {}
    for symbol in symbols:
        rows = store.candles(symbol, f"{timeframe_seconds}s", 21)
        if len(rows) < 2:
            per_symbol[symbol] = "INSUFFICIENT_CANDLES"
        elif any(
            current["epoch"] - prior["epoch"] != timeframe_seconds
            for prior, current in itertools.pairwise(rows)
        ):
            per_symbol[symbol] = "GAP_OR_DUPLICATE"
        elif rows[-1]["epoch"] + timeframe_seconds > now:
            per_symbol[symbol] = "LATEST_CANDLE_INCOMPLETE"
        else:
            per_symbol[symbol] = "COMPLETE"
    checks["candle_completeness"] = {
        "status": "PASS" if per_symbol and all(v == "COMPLETE" for v in per_symbol.values()) else "FAIL",
        "symbols": per_symbol,
    }
    # The route can confirm this app is serving the health request. External reachability is
    # measured only by a separate process calling this endpoint.
    checks["dashboard"] = {"status": "PASS_IN_PROCESS"}

    recent_quality = []
    for row in store.records("data_quality_events", limit=100_000):
        at = datetime.fromisoformat(row["at"])
        if at.tzinfo is None:
            at = at.replace(tzinfo=UTC)
        if 0 <= now - int(at.timestamp()) <= API_ERROR_WINDOW_SECONDS:
            reason = row["payload"].get("reason", "")
            if "API error" in reason:
                recent_quality.append(row)
    error_rate = len(recent_quality) / (API_ERROR_WINDOW_SECONDS / 60)
    checks["api_errors"] = {
        "count_5m": len(recent_quality),
        "rate_per_minute": error_rate,
        "status": "WARN" if error_rate >= API_ERROR_WARN_PER_MINUTE else "PASS",
        "warning_threshold_per_minute": API_ERROR_WARN_PER_MINUTE,
    }

    recent_alerts = store.records("alerts", limit=20)
    last_alert_status = recent_alerts[0]["status"] if recent_alerts else None
    checks["alert_delivery"] = {
        "status": "UNKNOWN"
        if last_alert_status is None
        else "PASS"
        if last_alert_status == "SENT"
        else "WARN",
        "last_status": last_alert_status,
    }
    free_bytes = _disk_free(database_url)
    checks["disk_space"] = {
        "free_bytes": free_bytes,
        "status": "UNKNOWN"
        if free_bytes is None
        else "CRITICAL"
        if free_bytes < DISK_CRITICAL_BYTES
        else "WARN"
        if free_bytes < DISK_WARN_BYTES
        else "PASS",
        "warning_threshold_bytes": DISK_WARN_BYTES,
        "critical_threshold_bytes": DISK_CRITICAL_BYTES,
    }
    used, total = _memory_usage()
    fraction = used / total if used is not None and total else None
    checks["memory"] = {
        "used_bytes": used,
        "total_bytes": total,
        "used_fraction": fraction,
        "status": "UNKNOWN"
        if fraction is None
        else "CRITICAL"
        if fraction >= MEMORY_CRITICAL_FRACTION
        else "WARN"
        if fraction >= MEMORY_WARN_FRACTION
        else "PASS",
    }
    statuses = [check["status"] for check in checks.values()]
    overall = (
        "UNHEALTHY"
        if any(status in {"FAIL", "CRITICAL"} for status in statuses)
        else "DEGRADED"
        if any(status in {"WARN", "UNKNOWN"} for status in statuses)
        else "HEALTHY"
    )
    return {"mode": "PAPER", "checked_at": datetime.now(UTC).isoformat(), "status": overall, "checks": checks}
