# Deriv AI Bot (Version 1)

A safety-first Deriv research bot. It starts in PAPER mode, stores completed candles, evaluates explainable signals, and simulates one-candle CALL/PUT outcomes. It makes no claim that signals predict markets or guarantee returns.

## Architecture

```mermaid
flowchart LR
  D[Deriv WebSocket ticks] --> C[Tick validation and candle builder]
  C --> S[(SQLAlchemy / SQLite candle store)]
  S --> I[Indicators]
  I --> G[Rule-based regime and trend signal]
  G --> R[Fail-closed risk checks]
  R --> L[Append-only audit and intent ledger]
  L --> P[PAPER simulator]
  L -. separately gated; LIVE promotion disabled .-> X[Deriv proposal / buy client]
  S --> B[Backtest / walk-forward]
  S --> A[Local authenticated FastAPI]
  A --> U[Loopback dashboard API]
  G --> N[Optional Telegram notifier]
```

## Install and configuration

Use Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e '.[dev]'
Copy-Item .env.example .env
```

Public market monitoring needs no token or app id. Set `DATABASE_URL`, `BOT_MODE=paper`, `LOG_LEVEL` as needed. Optional calendar integration uses `NEWS_CALENDAR_URL`, a JSON endpoint returning `{"events":[{"name":"...","currency":"USD","impact":"high","at":"2026-12-07T12:00:00Z"}]}`; the API key, if needed, is sent as a Bearer token. Without a successful calendar refresh, news state remains `UNAVAILABLE` and LIVE risk checks reject it. Never paste tokens into source, issue reports, or logs. Dashboard requires a unique `DASHBOARD_API_KEY` before startup.

## Run PAPER monitoring

```powershell
python app.py paper
```

The monitor connects to Deriv's public Options WebSocket, requests historical candles, subscribes to ticks, skips partial buckets, and persists ticks/candles/signals. Approved signals create virtual PAPER positions. These settle against the next completed candle using the configured fixed payout and cost assumptions. A market data gap trips a persistent kill switch; an affected open paper trade is marked for review and charged the full stake as a conservative loss. Stop with Ctrl+C.

## Backtest

Ingest unauthenticated public Deriv history (no account token is used) or a local data file:

```powershell
python scripts/ingest_history.py --public-deriv --symbol frxEURUSD --timeframe-seconds 60 --count 500
python scripts/backtest.py <dataset-id>
python scripts/walk_forward.py <dataset-id> --train 300 --test 60
```

For local data, use `python scripts/ingest_history.py --file candles.csv --symbol frxEURUSD --timeframe-seconds 60`.
CSV, Parquet, and JSON inputs require `epoch,open,high,low,close` plus optional `volume`, at least
60 complete candles, ordered timestamps, and contiguous intervals. Local data is always labeled
`unverified` unless explicitly marked `--synthetic-fixture`; local files cannot claim provider
provenance. Install `.[parquet]` for Parquet support. Ingested data is stored under ignored
`data/historical/` with a SHA-256 manifest in SQLite. Backtest and walk-forward commands take that
manifest's dataset ID and verify the stored checksum before running. Outputs include JSON, trade
CSV, equity CSV, and database records. Provider history means data returned by Deriv's public API;
it does not imply an independently audited exchange feed. Results remain simulations and are not
evidence of live profitability.

Create a daily or all-time observation report with `python scripts/paper_report.py --day 2026-12-08`
or `python scripts/paper_report.py --final`. The report reads persisted PAPER records, checks the
in-process API responses against the database, and explicitly marks external dashboard process
availability as unprobed. Reports are written under ignored `observation_reports/` and saved as
performance snapshots.

## Dashboard API

Set a random `DASHBOARD_API_KEY`, then run `python app.py dashboard`. This starts the local API and the PAPER worker together. The API binds to `127.0.0.1`; write controls require `X-API-Key`. `/controls/start`, `/pause`, `/resume`, `/stop`, `/kill`, and `/reset-kill` control entries; data and existing paper position monitoring continue while entries are paused. Do not reverse-proxy it to a public network. `/docs` exposes local API documentation. Read-only endpoints include status, signals, trades, news, risk events, data-quality incidents, audit, and performance.

## LIVE mode

LIVE trade execution is not enabled by either runner or dashboard. An isolated OTP-based Deriv client and order manager require a real account, risk approval, exact confirmation phrase, and real-money acknowledgment. The dashboard promotion endpoint remains disabled because automated promotion evidence and unattended account reconciliation are not complete. Do not interpret `BOT_MODE=live` as authorization. Use PAPER mode only.

Security incident handling, token rotation, and history cleanup instructions are in
[`docs/security.md`](docs/security.md). Recovery procedures and the current limitations are in
[`docs/incident_response.md`](docs/incident_response.md) and [`docs/backup_recovery.md`](docs/backup_recovery.md).

## Quality commands

`make install`, `make lint`, `make typecheck`, `make test`, `make paper`,
`make ingest-history ARGS="--public-deriv --symbol frxEURUSD --timeframe-seconds 60 --count 500"`,
`make backtest DATASET_ID=...`, `make walkforward DATASET_ID=...`,
`make paper-report ARGS="--final"`, `make dashboard`. `make live`
explicitly reports that LIVE is disabled.
