"""Run a reproducible backtest from an ingested, checksum-verified dataset."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from deriv_ai_bot.analytics import backtest
from deriv_ai_bot.config import public_database_url
from deriv_ai_bot.historical_data import load_verified_dataset
from deriv_ai_bot.storage import Store


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset_id", help="Dataset identity printed by ingest_history.py")
    parser.add_argument("--stake", type=float, default=1)
    parser.add_argument("--output-dir", default="backtest_results")
    args = parser.parse_args()
    store = Store(public_database_url())
    manifest = store.dataset_by_id(args.dataset_id)
    if manifest is None:
        raise SystemExit("Unknown dataset ID; ingest the dataset before backtesting")
    candles = load_verified_dataset(manifest)
    result = backtest(
        candles,
        symbol=manifest["symbol"],
        timeframe=f"{manifest['timeframe_seconds']}s",
        stake=args.stake,
        dataset_type=manifest["dataset_kind"],
        dataset_manifest=manifest,
    )
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    identity = {
        "dataset_id": manifest["dataset_id"],
        "dataset_checksum_sha256": manifest["checksum_sha256"],
        "run_config": result["run_config"],
    }
    result["run_id"] = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    (output / "backtest.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    pd.DataFrame(result["trades"]).to_csv(output / "backtest_trades.csv", index=False)
    pd.DataFrame(
        {
            "epoch": [trade["entry_epoch"] for trade in result["trades"]],
            "equity": result["equity_curve"],
            "drawdown": result["drawdown_curve"],
        }
    ).to_csv(output / "backtest_equity.csv", index=False)
    store.add_record(
        "backtest_runs",
        {
            "run_id": result["run_id"],
            "dataset_id": manifest["dataset_id"],
            "dataset_checksum_sha256": manifest["checksum_sha256"],
            "dataset_kind": manifest["dataset_kind"],
            "symbol": manifest["symbol"],
            "timeframe_seconds": manifest["timeframe_seconds"],
            "run_config": result["run_config"],
            "metrics": result["metrics"],
        },
        symbol=manifest["symbol"],
        status="COMPLETE",
    )
    for trade in result["trades"]:
        store.add_record("backtest_trades", trade, symbol=manifest["symbol"], status="SETTLED")
    print(json.dumps({"run_id": result["run_id"], "metrics": result["metrics"]}, indent=2))


if __name__ == "__main__":
    main()
