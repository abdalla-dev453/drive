# Historical data pipeline

## Public provider ingestion

Use `scripts/ingest_history.py --public-deriv` to download a bounded candle window from Deriv's
unauthenticated public market-data WebSocket. This path does not read `.env`, authorize an account,
or expose account-scoped commands. Only the supported Deriv candle granularities from 60 seconds to
one day are accepted. The currently forming candle is omitted.

The ingester rejects empty/short input, non-numeric or non-finite OHLCV, invalid price ranges,
duplicate or out-of-order timestamps, future or incomplete candles, and gaps that do not match the
requested timeframe. A provider closure or feed gap therefore requires choosing a continuous
window; it is not silently filled.

## Local file ingestion

CSV, Parquet (`pip install -e '.[parquet]'`), and JSON candle arrays are accepted. Local files are
always `unverified` unless explicitly marked `--synthetic-fixture`; they cannot be labeled
`provider_history`. That label is assigned only through the public Deriv fetch path. Local source
names are recorded, but no authenticity claim is made for a CSV supplied by an operator.

## Identity and storage

Each accepted dataset is written atomically into ignored `data/historical/` using a content-derived
filename. SQLite stores dataset ID, SHA-256 checksum, source and source kind, dataset kind, symbol,
timeframe, start/end UTC and epochs, row count, ingestion timestamp, stored path, and validation
status. Backtest and walk-forward tools require that dataset ID, recompute the stored file checksum,
and persist the same dataset identity and run configuration with outputs. Editing or replacing a
stored file makes the checksum check fail closed.

The checksum covers exact source bytes for files and canonical normalized candle JSON for provider
history. The dataset ID also incorporates symbol, timeframe, source kind, and dataset kind. This
provides traceability and reproducibility; it does not independently certify provider data or prove
strategy performance.
