"""Sequential out-of-sample validation for candle CSV data."""

import argparse
import json
from pathlib import Path

import pandas as pd

from deriv_ai_bot.analytics import load_candles, walk_forward
from deriv_ai_bot.config import Settings
from deriv_ai_bot.storage import Store


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("csv")
    parser.add_argument("--train", type=int, default=500)
    parser.add_argument("--test", type=int, default=100)
    parser.add_argument("--output-dir", default="backtest_results")
    parser.add_argument("--data-kind", choices=("real", "synthetic", "unverified"), default="unverified")
    args = parser.parse_args()
    result = walk_forward(load_candles(args.csv), args.train, args.test)
    for window in result:
        window["dataset_type"] = args.data_kind
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "walk_forward.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    trades = [trade for window in result for trade in window["trades"]]
    pd.DataFrame(trades).to_csv(output / "walk_forward_trades.csv", index=False)
    store = Store(Settings.from_yaml().database_url)
    for index, window in enumerate(result):
        store.add_record(
            "backtest_runs",
            {
                "source": args.csv,
                "dataset_type": args.data_kind,
                "window": index,
                "test_start": window["test_start"],
                "metrics": window["metrics"],
            },
            status="COMPLETE",
        )
    print(json.dumps([window["metrics"] for window in result], indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
