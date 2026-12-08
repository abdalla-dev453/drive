"""Ingest local candles as unverified or retrieve provider history without credentials."""

import argparse
import asyncio
import json

from deriv_ai_bot.config import public_database_url
from deriv_ai_bot.historical_data import ingest_file, ingest_public_history
from deriv_ai_bot.storage import Store


def main() -> None:
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="CSV, Parquet, or canonical JSON candle file")
    source.add_argument(
        "--public-deriv", action="store_true", help="Fetch public candle history without auth"
    )
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--timeframe-seconds", type=int, required=True)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--minimum-rows", type=int, default=60)
    parser.add_argument("--dataset-dir", default="data/historical")
    parser.add_argument(
        "--synthetic-fixture",
        action="store_true",
        help="Explicitly mark a local file as synthetic; local files cannot be labeled provider history",
    )
    args = parser.parse_args()
    if args.synthetic_fixture and not args.file:
        parser.error("--synthetic-fixture is only valid with --file")
    store = Store(public_database_url())
    if args.public_deriv:
        manifest = asyncio.run(
            ingest_public_history(
                store,
                symbol=args.symbol,
                timeframe_seconds=args.timeframe_seconds,
                count=args.count,
                dataset_dir=args.dataset_dir,
                minimum_rows=args.minimum_rows,
            )
        )
    else:
        manifest = ingest_file(
            store,
            args.file,
            symbol=args.symbol,
            timeframe_seconds=args.timeframe_seconds,
            dataset_dir=args.dataset_dir,
            dataset_kind="synthetic" if args.synthetic_fixture else "unverified",
            minimum_rows=args.minimum_rows,
        )
    print(json.dumps(manifest.__dict__, indent=2))


if __name__ == "__main__":
    main()
