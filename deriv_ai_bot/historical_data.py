"""Reproducible historical candle ingestion with explicit provenance."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import websockets

from .analytics import load_candles, validate_candles
from .storage import Store

PUBLIC_DERIV_WS = "wss://api.derivws.com/trading/v1/options/ws/public"
DatasetKind = Literal["provider_history", "unverified", "synthetic"]


@dataclass(frozen=True)
class DatasetManifest:
    dataset_id: str
    checksum_sha256: str
    source: str
    source_kind: str
    dataset_kind: DatasetKind
    symbol: str
    timeframe_seconds: int
    start_epoch: int
    end_epoch: int
    start_utc: str
    end_utc: str
    row_count: int
    ingested_at: str
    validation_status: str
    stored_path: str


def _validate_metadata(symbol: str, timeframe_seconds: int, minimum_rows: int) -> None:
    if not symbol or len(symbol) > 32 or not symbol.replace("_", "").isalnum():
        raise ValueError("Symbol must contain only letters, digits, or underscores")
    if timeframe_seconds < 1:
        raise ValueError("Timeframe must be a positive number of seconds")
    if minimum_rows < 2:
        raise ValueError("Minimum history must be at least two candles")


def _validate_series(
    candles: list[dict], *, timeframe_seconds: int, minimum_rows: int, now_epoch: int | None
) -> list[dict]:
    cutoff = int(time.time()) if now_epoch is None else now_epoch
    normalized = validate_candles(candles, now_epoch=cutoff)
    if normalized[-1]["epoch"] + timeframe_seconds > cutoff:
        raise ValueError("Latest candle is incomplete at the dataset cutoff")
    if len(normalized) < minimum_rows:
        raise ValueError(
            f"Insufficient history: found {len(normalized)} candles; need {minimum_rows}"
        )
    for prior, current in itertools.pairwise(normalized):
        delta = current["epoch"] - prior["epoch"]
        if delta != timeframe_seconds:
            if delta > timeframe_seconds:
                missing = max(delta // timeframe_seconds - 1, 1)
                raise ValueError(
                    f"Missing candle interval after epoch {prior['epoch']}: "
                    f"expected {timeframe_seconds}s, found {delta}s ({missing} missing)"
                )
            raise ValueError(
                f"Candle interval mismatch after epoch {prior['epoch']}: "
                f"expected {timeframe_seconds}s, found {delta}s"
            )
    return normalized


def _stable_bytes(candles: list[dict]) -> bytes:
    return json.dumps(
        candles, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _store_dataset(
    store: Store,
    *,
    candles: list[dict],
    content: bytes,
    suffix: str,
    source: str,
    source_kind: str,
    dataset_kind: DatasetKind,
    symbol: str,
    timeframe_seconds: int,
    dataset_dir: str | Path,
    now_epoch: int | None,
    minimum_rows: int,
) -> DatasetManifest:
    _validate_metadata(symbol, timeframe_seconds, minimum_rows)
    if dataset_kind not in {"provider_history", "unverified", "synthetic"}:
        raise ValueError("dataset_kind must be provider_history, unverified, or synthetic")
    normalized = _validate_series(
        candles,
        timeframe_seconds=timeframe_seconds,
        minimum_rows=minimum_rows,
        now_epoch=now_epoch,
    )
    if dataset_kind == "provider_history" and source_kind != "deriv_public_api":
        raise ValueError("provider_history is reserved for data fetched from the public Deriv API")
    checksum = hashlib.sha256(content).hexdigest()
    identity_material = (
        f"{checksum}|{symbol}|{timeframe_seconds}|{source_kind}|{dataset_kind}"
    ).encode()
    dataset_id = hashlib.sha256(identity_material).hexdigest()
    root = Path(dataset_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"{dataset_id}{suffix}"
    if not target.exists():
        fd, temporary_name = tempfile.mkstemp(prefix=".ingest-", dir=root)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, target)
        except BaseException:
            Path(temporary_name).unlink(missing_ok=True)
            raise
    manifest = DatasetManifest(
        dataset_id=dataset_id,
        checksum_sha256=checksum,
        source=source,
        source_kind=source_kind,
        dataset_kind=dataset_kind,
        symbol=symbol,
        timeframe_seconds=timeframe_seconds,
        start_epoch=normalized[0]["epoch"],
        end_epoch=normalized[-1]["epoch"],
        start_utc=datetime.fromtimestamp(normalized[0]["epoch"], UTC).isoformat(),
        end_utc=datetime.fromtimestamp(normalized[-1]["epoch"], UTC).isoformat(),
        row_count=len(normalized),
        ingested_at=datetime.now(UTC).isoformat(),
        validation_status="VALID",
        stored_path=str(target),
    )
    store.add_record(
        "datasets",
        asdict(manifest),
        symbol=symbol,
        status="VALID",
    )
    return manifest


def ingest_file(
    store: Store,
    path: str | Path,
    *,
    symbol: str,
    timeframe_seconds: int,
    dataset_dir: str | Path,
    dataset_kind: DatasetKind = "unverified",
    source: str | None = None,
    now_epoch: int | None = None,
    minimum_rows: int = 60,
) -> DatasetManifest:
    """Ingest a local file without allowing caller-supplied provider provenance."""
    source_path = Path(path).expanduser().resolve(strict=True)
    if dataset_kind == "provider_history":
        raise ValueError("provider_history is reserved for data fetched from the public Deriv API")
    if source_path.stat().st_size > 512 * 1024 * 1024:
        raise ValueError("Historical dataset exceeds the 512 MiB ingestion limit")
    content = source_path.read_bytes()
    candles = load_candles(source_path, now_epoch=now_epoch)
    return _store_dataset(
        store,
        candles=candles,
        content=content,
        suffix=source_path.suffix.lower(),
        source=source or source_path.name,
        source_kind="local_file",
        dataset_kind=dataset_kind,
        symbol=symbol,
        timeframe_seconds=timeframe_seconds,
        dataset_dir=dataset_dir,
        now_epoch=now_epoch,
        minimum_rows=minimum_rows,
    )


async def fetch_public_candles(
    symbol: str, timeframe_seconds: int, count: int
) -> list[dict]:
    """Fetch unauthenticated public Deriv candle history; this never authorizes an account."""
    if count < 2 or count > 5000:
        raise ValueError("Public history count must be between 2 and 5000")
    supported_granularities = {
        60, 120, 180, 300, 600, 900, 1800, 3600, 7200, 14400, 28800, 86400
    }
    if timeframe_seconds not in supported_granularities:
        raise ValueError("Public Deriv candles require a supported granularity from 60 to 86400s")
    request_id = 74001
    request = {
        "ticks_history": symbol,
        "end": "latest",
        "count": count,
        "style": "candles",
        "granularity": timeframe_seconds,
        "req_id": request_id,
    }
    async with websockets.connect(PUBLIC_DERIV_WS, ping_interval=20, close_timeout=5) as ws:
        await ws.send(json.dumps(request))
        while True:
            response = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
            if not isinstance(response, dict):
                continue
            if response.get("req_id") != request_id:
                continue
            if "error" in response:
                code = response["error"].get("code", "unknown")
                raise ValueError(f"Deriv public history request failed ({code})")
            rows = response.get("candles")
            if not isinstance(rows, list) or not rows:
                raise ValueError("Deriv public history response contained no candles")
            return [
                {
                    "epoch": int(row["epoch"]),
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row.get("volume", 0) or 0),
                }
                for row in rows
            ]


async def ingest_public_history(
    store: Store,
    *,
    symbol: str,
    timeframe_seconds: int,
    count: int,
    dataset_dir: str | Path,
    now_epoch: int | None = None,
    minimum_rows: int = 60,
) -> DatasetManifest:
    candles = await fetch_public_candles(symbol, timeframe_seconds, count)
    current = int(datetime.now(UTC).timestamp()) if now_epoch is None else now_epoch
    validated = validate_candles(candles, now_epoch=current)
    # The most recent candle can be in progress and must not be treated as complete.
    completed = [c for c in validated if c["epoch"] + timeframe_seconds <= current]
    normalized = _validate_series(
        completed,
        timeframe_seconds=timeframe_seconds,
        minimum_rows=minimum_rows,
        now_epoch=current,
    )
    content = _stable_bytes(normalized)
    return _store_dataset(
        store,
        candles=normalized,
        content=content,
        suffix=".json",
        source="Deriv public historical candles API",
        source_kind="deriv_public_api",
        dataset_kind="provider_history",
        symbol=symbol,
        timeframe_seconds=timeframe_seconds,
        dataset_dir=dataset_dir,
        now_epoch=current,
        minimum_rows=minimum_rows,
    )


def load_verified_dataset(manifest: dict) -> list[dict]:
    """Reload a stored dataset only when its bytes and manifest row bounds still agree."""
    path = Path(manifest["stored_path"])
    content = path.read_bytes()
    checksum = hashlib.sha256(content).hexdigest()
    if checksum != manifest.get("checksum_sha256"):
        raise ValueError("Stored dataset checksum mismatch; refusing backtest")
    candles = load_candles(path)
    normalized = _validate_series(
        candles,
        timeframe_seconds=int(manifest["timeframe_seconds"]),
        minimum_rows=2,
        now_epoch=None,
    )
    if (
        len(normalized) != int(manifest["row_count"])
        or normalized[0]["epoch"] != int(manifest["start_epoch"])
        or normalized[-1]["epoch"] != int(manifest["end_epoch"])
    ):
        raise ValueError("Stored dataset contents do not match the registered manifest")
    return normalized
