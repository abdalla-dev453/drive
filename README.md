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

Prepare a CSV with `epoch,open,high,low,close` and optional `volume`, in chronological Unix seconds. Run:

```powershell
python scripts/backtest.py candles.csv --symbol R_100
python scripts/walk_forward.py candles.csv --train 500 --test 100
```

Backtests accept validated CSV or Parquet OHLCV candles, use the next candle close for settlement,
and apply fixed payout plus simple spread/slippage/commission assumptions. Pass `--data-kind real`,
`synthetic`, or `unverified`; results and database rows preserve that label. The default is
`unverified`. They write JSON, trade CSV, and database records. Walk-forward windows write
corresponding JSON/CSV output. This remains a research approximation for binary contracts; validate
against contract-specific pricing before drawing conclusions. No historical market dataset is
included in the repository, and synthetic runs are not market evidence.

## Dashboard API

Set a random `DASHBOARD_API_KEY`, then run `python app.py dashboard`. This starts the local API and the PAPER worker together. The API binds to `127.0.0.1`; write controls require `X-API-Key`. `/controls/start`, `/pause`, `/resume`, `/stop`, `/kill`, and `/reset-kill` control entries; data and existing paper position monitoring continue while entries are paused. Do not reverse-proxy it to a public network. `/docs` exposes local API documentation. Read-only endpoints include status, signals, trades, news, risk events, audit, and performance.

## LIVE mode

LIVE trade execution is not enabled by either runner or dashboard. An isolated OTP-based Deriv client and order manager require a real account, risk approval, exact confirmation phrase, and real-money acknowledgment. The dashboard promotion endpoint remains disabled because automated promotion evidence and unattended account reconciliation are not complete. Do not interpret `BOT_MODE=live` as authorization. Use PAPER mode only.

Security incident handling, token rotation, and history cleanup instructions are in
[`docs/security.md`](docs/security.md). Recovery procedures and the current limitations are in
[`docs/incident_response.md`](docs/incident_response.md) and [`docs/backup_recovery.md`](docs/backup_recovery.md).

## Quality commands

`make install`, `make lint`, `make typecheck`, `make test`, `make paper`, `make backtest CSV=...`, `make walkforward CSV=...`, `make dashboard`. `make live` explicitly reports that LIVE is disabled.
