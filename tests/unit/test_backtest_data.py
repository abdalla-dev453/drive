import csv
import hashlib
import json
from pathlib import Path

import pytest

from deriv_ai_bot.analytics import backtest, load_candles, performance, validate_candles
from deriv_ai_bot.historical_data import (
    ingest_file,
    ingest_public_history,
    load_verified_dataset,
)
from deriv_ai_bot.storage import Store


def valid_bars():
    return [
        {"epoch": 100, "open": 10, "high": 11, "low": 9, "close": 10.5, "volume": 1},
        {"epoch": 160, "open": 10.5, "high": 12, "low": 10, "close": 11.5, "volume": 2},
    ]


def history_bars(count=61):
    start = 1_700_000_000
    rows = []
    for index in range(count):
        close = 100 + index * 0.1
        rows.append(
            {
                "epoch": start + index * 60,
                "open": close - 0.02,
                "high": close + 0.1,
                "low": close - 0.1,
                "close": close,
                "volume": 10,
            }
        )
    return rows


@pytest.mark.parametrize(
    ("bars", "reason"),
    [
        ([{"epoch": 1, "open": 1}], "missing required fields"),
        ([valid_bars()[0], valid_bars()[0]], "duplicated or out of order"),
        ([valid_bars()[0], {**valid_bars()[1], "epoch": 99}], "duplicated or out of order"),
        ([{**valid_bars()[0], "close": float("nan")}], "non-finite"),
        ([{**valid_bars()[0], "high": 8}], "invalid OHLCV relationships"),
        ([{**valid_bars()[0], "epoch": 101}], "in the future"),
    ],
)
def test_historical_data_validation_rejects_invalid_candles(bars, reason):
    with pytest.raises(ValueError, match=reason):
        validate_candles(bars, now_epoch=100)


def test_csv_loader_validates_and_normalizes_rows(tmp_path):
    path = tmp_path / "candles.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=valid_bars()[0].keys())
        writer.writeheader()
        writer.writerows(valid_bars())
    assert load_candles(path, now_epoch=200) == valid_bars()


def test_parquet_loader_reports_missing_optional_engine(tmp_path, monkeypatch):
    import pandas as pd

    path = tmp_path / "candles.parquet"
    path.touch()

    def unavailable(_):
        raise ImportError("no parquet engine")

    monkeypatch.setattr(pd, "read_parquet", unavailable)
    with pytest.raises(ValueError, match=r"pip install \.\[parquet\]"):
        load_candles(path, now_epoch=200)


def test_parquet_loader_round_trips_with_optional_engine(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    path = tmp_path / "candles.parquet"
    rows = history_bars()
    pd.DataFrame(rows).to_parquet(path, index=False)
    assert load_candles(path, now_epoch=rows[-1]["epoch"] + 60) == rows


def test_metrics_match_known_pnl_answer():
    result = performance([2, -1, 3, -2], starting_balance=100)
    assert result["total_trades"] == 4
    assert result["wins"] == 2
    assert result["losses"] == 2
    assert result["win_rate"] == 0.5
    assert result["gross_profit"] == 5
    assert result["gross_loss"] == 3
    assert result["net_profit"] == 2
    assert result["profit_factor"] == pytest.approx(5 / 3)
    assert result["expectancy"] == 0.5
    assert result["average_win"] == 2.5
    assert result["average_loss"] == -1.5
    assert result["max_drawdown"] == 2
    assert result["sharpe"] is None
    assert result["sortino"] is None


def test_daily_return_metrics_match_known_answer():
    day = 1_700_000_000
    epochs = [day, day + 60, day + 86_400, day + 2 * 86_400]
    result = performance([10, -5, 20, -5], epochs=epochs, starting_balance=100)
    expected_returns = [0.05, 20 / 105, -5 / 125]
    expected_sharpe = (
        sum(expected_returns) / len(expected_returns)
        / (sum((x - sum(expected_returns) / len(expected_returns)) ** 2 for x in expected_returns) / 2) ** 0.5
        * 252**0.5
    )
    assert result["net_profit"] == 20
    assert result["max_drawdown"] == 5
    assert result["max_drawdown_fraction"] == pytest.approx(5 / 110)
    assert result["sharpe"] == pytest.approx(expected_sharpe)
    assert result["sortino"] is not None
    assert result["equity_curve"] == [110, 105, 125, 120]
    assert result["drawdown_curve"] == [0, 5, 0, 5]


def test_backtest_results_default_to_unverified_dataset_label():
    result = backtest(valid_bars())
    assert result["dataset_type"] == "unverified"
    assert result["dataset"]["checksum_sha256"]


def test_file_ingestion_registers_checksummed_unverified_dataset(tmp_path):
    path = tmp_path / "provider-export.csv"
    rows = history_bars()
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    store = Store(f"sqlite:///{tmp_path / 'datasets.db'}")
    manifest = ingest_file(
        store,
        path,
        symbol="R_100",
        timeframe_seconds=60,
        dataset_dir=tmp_path / "data",
        now_epoch=rows[-1]["epoch"] + 60,
    )
    saved = store.dataset_by_id(manifest.dataset_id)
    assert manifest.dataset_kind == "unverified"
    assert manifest.checksum_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert manifest.row_count == 61
    assert manifest.start_epoch == rows[0]["epoch"]
    assert manifest.end_epoch == rows[-1]["epoch"]
    assert manifest.validation_status == "VALID"
    assert saved is not None and saved["checksum_sha256"] == manifest.checksum_sha256
    assert Path(manifest.stored_path).read_bytes() == path.read_bytes()
    assert load_verified_dataset(saved) == rows
    loaded = load_candles(manifest.stored_path, now_epoch=rows[-1]["epoch"] + 60)
    result = backtest(
        loaded,
        dataset_type=manifest.dataset_kind,
        dataset_manifest=saved,
    )
    assert result["dataset"]["dataset_id"] == manifest.dataset_id
    assert result["dataset"]["checksum_sha256"] == manifest.checksum_sha256


def test_modified_stored_dataset_fails_checksum_verification(tmp_path):
    rows = history_bars()
    path = tmp_path / "source.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    store = Store(f"sqlite:///{tmp_path / 'checksum.db'}")
    manifest = ingest_file(
        store,
        path,
        symbol="R_100",
        timeframe_seconds=60,
        dataset_dir=tmp_path / "datasets",
        now_epoch=rows[-1]["epoch"] + 60,
    )
    Path(manifest.stored_path).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="checksum mismatch"):
        load_verified_dataset(manifest.__dict__)


@pytest.mark.parametrize(
    ("bars", "pattern"),
    [
        (history_bars(59), "Insufficient history"),
        (
            [
                *history_bars(30),
                *[
                    {**row, "epoch": row["epoch"] + 60}
                    for row in history_bars()[30:]
                ],
            ],
            "Missing candle interval",
        ),
    ],
)
def test_dataset_series_validation_rejects_short_or_gapped_data(tmp_path, bars, pattern):
    path = tmp_path / "bars.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=history_bars()[0].keys())
        writer.writeheader()
        writer.writerows(bars)
    store = Store(f"sqlite:///{tmp_path / 'invalid.db'}")
    with pytest.raises(ValueError, match=pattern):
        ingest_file(
            store,
            path,
            symbol="R_100",
            timeframe_seconds=60,
            dataset_dir=tmp_path / "data",
            now_epoch=max(row["epoch"] for row in bars) + 60,
        )


def test_local_file_cannot_claim_provider_history(tmp_path):
    rows = history_bars()
    path = tmp_path / "local.csv"
    path.write_text(
        "epoch,open,high,low,close,volume\n"
        + "".join(
            f"{r['epoch']},{r['open']},{r['high']},{r['low']},{r['close']},{r['volume']}\n"
            for r in rows
        ),
        encoding="utf-8",
    )
    store = Store(f"sqlite:///{tmp_path / 'no-false-provider.db'}")
    with pytest.raises(ValueError, match="reserved for data fetched"):
        ingest_file(
            store,
            path,
            symbol="R_100",
            timeframe_seconds=60,
            dataset_dir=tmp_path / "data",
            dataset_kind="provider_history",
            now_epoch=rows[-1]["epoch"] + 60,
        )


def test_local_file_cannot_be_labeled_real(tmp_path):
    rows = history_bars()
    path = tmp_path / "claimed-real.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    store = Store(f"sqlite:///{tmp_path / 'no-real-label.db'}")
    with pytest.raises(ValueError, match="dataset_kind must be"):
        ingest_file(
            store,
            path,
            symbol="R_100",
            timeframe_seconds=60,
            dataset_dir=tmp_path / "data",
            dataset_kind="real",  # type: ignore[arg-type]
            now_epoch=rows[-1]["epoch"] + 60,
        )


@pytest.mark.asyncio
async def test_public_api_ingestion_marks_provider_and_writes_canonical_json(
    tmp_path, monkeypatch
):
    from deriv_ai_bot import historical_data

    rows = history_bars()

    async def fake_fetch(symbol, timeframe_seconds, count):
        assert symbol == "R_100"
        assert timeframe_seconds == 60
        assert count == 61
        return rows

    monkeypatch.setattr(historical_data, "fetch_public_candles", fake_fetch)
    store = Store(f"sqlite:///{tmp_path / 'public-history.db'}")
    manifest = await ingest_public_history(
        store,
        symbol="R_100",
        timeframe_seconds=60,
        count=61,
        dataset_dir=tmp_path / "datasets",
        now_epoch=rows[-1]["epoch"] + 60,
    )
    assert manifest.dataset_kind == "provider_history"
    assert manifest.source_kind == "deriv_public_api"
    stored = json.loads(Path(manifest.stored_path).read_text(encoding="utf-8"))
    assert len(stored) == 61
    assert hashlib.sha256(Path(manifest.stored_path).read_bytes()).hexdigest() == manifest.checksum_sha256


@pytest.mark.asyncio
async def test_public_api_ingestion_drops_only_incomplete_latest_candle(tmp_path, monkeypatch):
    from deriv_ai_bot import historical_data

    rows = history_bars()

    async def fake_fetch(*_):
        return rows

    monkeypatch.setattr(historical_data, "fetch_public_candles", fake_fetch)
    store = Store(f"sqlite:///{tmp_path / 'partial.db'}")
    manifest = await ingest_public_history(
        store,
        symbol="R_100",
        timeframe_seconds=60,
        count=61,
        dataset_dir=tmp_path / "datasets",
        now_epoch=rows[-1]["epoch"] + 30,
    )
    assert manifest.row_count == 60
    assert manifest.end_epoch == rows[-2]["epoch"]


@pytest.mark.asyncio
async def test_public_api_ingestion_rejects_future_timestamp(tmp_path, monkeypatch):
    from deriv_ai_bot import historical_data

    rows = history_bars()
    rows[-1] = {**rows[-1], "epoch": rows[-1]["epoch"] + 120}

    async def fake_fetch(*_):
        return rows

    monkeypatch.setattr(historical_data, "fetch_public_candles", fake_fetch)
    store = Store(f"sqlite:///{tmp_path / 'future.db'}")
    with pytest.raises(ValueError, match="in the future"):
        await ingest_public_history(
            store,
            symbol="R_100",
            timeframe_seconds=60,
            count=61,
            dataset_dir=tmp_path / "datasets",
            now_epoch=rows[-2]["epoch"] + 60,
        )


def test_backtest_cannot_forge_provider_kind_without_manifest():
    with pytest.raises(ValueError, match="require an ingested dataset manifest"):
        backtest(valid_bars(), dataset_type="provider_history")


def test_backtest_known_answer_uses_causal_signal_completed_close_and_expiry(monkeypatch):
    from deriv_ai_bot import analytics
    from deriv_ai_bot.domain import Direction, Signal

    start = 1_600_000_000
    bars = [
        {
            "epoch": start + i * 60,
            "open": 100,
            "high": 100.1,
            "low": 99.9,
            "close": 100,
            "volume": 1,
        }
        for i in range(61)
    ]
    for index, close in zip((56, 57, 58, 59, 60), (101, 99, 101, 99, 101)):
        bars[index]["close"] = close
        bars[index]["high"] = max(100.1, close)
        bars[index]["low"] = min(99.9, close)
    observed_lengths = []

    def deterministic_signal(rows, **kwargs):
        signal_index = 55 + len(observed_lengths)
        observed_lengths.append(len(rows))
        assert [row["epoch"] for row in rows] == [
            row["epoch"] for row in bars[: signal_index + 1]
        ]
        return Signal(
            strategy="trend_following_v1",
            symbol=kwargs["symbol"],
            timeframe=kwargs["timeframe"],
            direction=Direction.CALL,
            confidence=0.9,
            entry_reason=["known-answer fixture"],
            indicator_snapshot=rows[-1],
        )

    monkeypatch.setattr(analytics, "trend_signal", deterministic_signal)
    result = backtest(
        bars,
        timeframe="60s",
        stake=1,
        spread_fraction=0.01,
        slippage_fraction=0.02,
        commission_per_trade=0.01,
        payout_fraction=0.8,
        starting_balance=100,
    )
    assert observed_lengths == [56, 57, 58, 59, 60]
    assert [trade["outcome"] for trade in result["trades"]] == [
        "WIN",
        "LOSS",
        "WIN",
        "LOSS",
        "WIN",
    ]
    assert [trade["entry_price"] for trade in result["trades"]] == [100, 101, 99, 101, 99]
    assert [trade["pnl"] for trade in result["trades"]] == pytest.approx(
        [0.76, -1.04, 0.76, -1.04, 0.76]
    )
    assert result["metrics"]["total_trades"] == 5
    assert result["metrics"]["win_rate"] == 0.6
    assert result["metrics"]["net_profit"] == pytest.approx(0.2)
    assert result["metrics"]["max_drawdown"] == pytest.approx(1.32)
    assert result["equity_curve"] == pytest.approx([100.76, 99.72, 100.48, 99.44, 100.2])
    assert all(t["assumptions"]["expiry_candles"] == 1 for t in result["trades"])


def test_future_candles_cannot_change_past_indicator_snapshot():
    import pandas as pd

    from deriv_ai_bot.indicators import feature_frame

    bars = history_bars(80)
    changed_future = [dict(row) for row in bars]
    for row in changed_future[60:]:
        row["open"] += 500
        row["high"] += 500
        row["low"] += 500
        row["close"] += 500
    before = feature_frame(bars).iloc[59]
    after = feature_frame(changed_future).iloc[59]
    pd.testing.assert_series_equal(before, after)
