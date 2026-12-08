"""Backtest a CSV with epoch,open,high,low,close[,volume] columns."""

import argparse
import json
from pathlib import Path

import pandas as pd

from deriv_ai_bot.analytics import backtest, load_candles
from deriv_ai_bot.config import Settings
from deriv_ai_bot.storage import Store


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("csv")
    parser.add_argument("--symbol", default="R_100")
    parser.add_argument("--stake", type=float, default=1)
    parser.add_argument("--output-dir", default="backtest_results")
    parser.add_argument("--data-kind", choices=("real", "synthetic", "unverified"), default="unverified")
    args = parser.parse_args()
    result = backtest(
        load_candles(args.csv),
        symbol=args.symbol,
        stake=args.stake,
        dataset_type=args.data_kind,
    )
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    (output / "backtest.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    pd.DataFrame(result["trades"]).to_csv(output / "backtest_trades.csv", index=False)
    store = Store(Settings.from_yaml().database_url)
    store.add_record(
        "backtest_runs",
        {
            "source": args.csv,
            "dataset_type": args.data_kind,
            "symbol": args.symbol,
            "metrics": result["metrics"],
        },
        status="COMPLETE",
    )
    for trade in result["trades"]:
        store.add_record("backtest_trades", trade, symbol=args.symbol, status="SETTLED")
    print(json.dumps(result["metrics"], indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
