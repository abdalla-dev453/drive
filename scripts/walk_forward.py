"""Run reproducible walk-forward windows from one checksum-verified dataset."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from deriv_ai_bot.analytics import walk_forward
from deriv_ai_bot.config import public_database_url
from deriv_ai_bot.historical_data import load_verified_dataset
from deriv_ai_bot.storage import Store


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset_id")
    parser.add_argument("--train", type=int, default=500)
    parser.add_argument("--test", type=int, default=100)
    parser.add_argument("--output-dir", default="backtest_results")
    args = parser.parse_args()
    store = Store(public_database_url())
    manifest = store.dataset_by_id(args.dataset_id)
    if manifest is None:
        raise SystemExit("Unknown dataset ID; ingest the dataset before walk-forward analysis")
    candles = load_verified_dataset(manifest)
    windows = walk_forward(
        candles,
        args.train,
        args.test,
        symbol=manifest["symbol"],
        timeframe=f"{manifest['timeframe_seconds']}s",
        dataset_type=manifest["dataset_kind"],
        dataset_manifest=manifest,
    )
    run_config = {
        "engine_version": 2,
        "strategy": "trend_following_v1",
        "entry_model": "signal candle close",
        "settlement_model": "next completed candle close",
        "expiry_candles": 1,
        "symbol": manifest["symbol"],
        "timeframe": f"{manifest['timeframe_seconds']}s",
        "train_size": args.train,
        "test_size": args.test,
        "stake": 1.0,
        "payout_fraction": 0.8,
        "spread_fraction": 0.0002,
        "slippage_fraction": 0.0001,
        "commission_per_trade": 0.0,
        "min_confidence": 0.70,
        "starting_balance": 1000.0,
    }
    run_id = hashlib.sha256(
        json.dumps(
            {
                "dataset_id": manifest["dataset_id"],
                "dataset_checksum_sha256": manifest["checksum_sha256"],
                "run_config": run_config,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    result = {
        "run_id": run_id,
        "dataset": {
            "dataset_id": manifest["dataset_id"],
            "checksum_sha256": manifest["checksum_sha256"],
            "dataset_kind": manifest["dataset_kind"],
        },
        "run_config": run_config,
        "windows": windows,
    }
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "walk_forward.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    trades = [trade for window in windows for trade in window["trades"]]
    pd.DataFrame(trades).to_csv(output / "walk_forward_trades.csv", index=False)
    pd.DataFrame(
        [
            {"window": i, **window["metrics"]}
            for i, window in enumerate(windows)
        ]
    ).to_csv(output / "walk_forward_metrics.csv", index=False)
    for index, window in enumerate(windows):
        store.add_record(
            "backtest_runs",
            {
                "run_id": run_id,
                "run_config": run_config,
                "dataset_id": manifest["dataset_id"],
                "dataset_checksum_sha256": manifest["checksum_sha256"],
                "dataset_kind": manifest["dataset_kind"],
                "window": index,
                "test_start": window["test_start"],
                "metrics": window["metrics"],
            },
            symbol=manifest["symbol"],
            status="COMPLETE",
        )
    print(json.dumps({"run_id": run_id, "windows": len(windows)}, indent=2))


if __name__ == "__main__":
    main()
