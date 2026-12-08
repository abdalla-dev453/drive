# Architecture and implementation milestones

## Final target architecture

```mermaid
flowchart TD
  WS[Deriv WS] --> MD[Market data and candle builder]
  NEWS[Calendar provider] --> NF[News filter]
  MD --> DB[(SQLAlchemy repository)]
  DB --> FE[Feature and indicator engine]
  FE --> RG[Regime classifier]
  RG --> ST[Strategy and confidence scorer]
  NF --> ST
  ST --> RM[Risk manager and circuit breakers]
  RM --> OL[Intent ledger]
  OL --> EX[Proposal, buy, contract monitor, reconciliation]
  EX --> DB
  DB --> BT[Backtest and walk-forward]
  DB --> API[Local authenticated FastAPI]
  API --> UI[Dashboard and manual controls]
  EX --> AL[Pluggable alerts]
```

## Implemented flow

Public ticks and historical candles are stored through SQLAlchemy. Tick aggregation skips incomplete first buckets and detects gaps. Indicators use chronological completed candles, and Donchian bands are shifted one candle. Signals are rule based. Risk assessment returns explicit rejection reasons and zero stake on any rejection. PAPER positions settle against the next completed candle; data gaps put the position under review and book a worst-case loss. The local authenticated API starts the PAPER worker and exposes persistent bot controls.

## Milestones

1. Architecture, schema and validated configuration (implemented).
2. Candle, indicator, regime, strategy, risk and calendar filter foundation (implemented).
3. Durable historical/live market data and PAPER simulator (implemented; synthetic payout assumptions).
4. Research backtest and walk-forward baseline (implemented; simplified contract model).
5. Local authenticated API and Telegram notifier (implemented).
6. Deriv proposal/buy/monitor interfaces and safety gates (implemented but not enabled in runner).
7. Full account reconciliation and promotion evidence (incomplete; required before LIVE).

## Persisted schema

Core relational tables include `candles`, `audit_logs`, `trade_intents`, `trade_state_events`,
`trades`, and `bot_controls`. Additional record families (accounts, symbols, ticks, economic events,
signals, orders, contracts, risk events, circuit-breaker events, bot states, configuration versions,
backtest runs/trades, performance snapshots and alerts) are represented by indexed tables with
JSON payloads, not full first-class relational schemas. Generic payload writes reject credential-like
keys; no token column exists. SQLite initialization uses `create_all` and does not perform
schema-versioned migrations for existing databases. The API audit log is not a substitute for
complete order and account reconciliation.

## Configuration shape

`Settings` is the validated runtime schema in `deriv_ai_bot/config.py`; environment variables override defaults. YAML examples live under `config/`. Defaults: PAPER, R_100, 300-second candles, 0.5% maximum per-trade risk, 2% daily loss, 5% weekly loss, 10% drawdown, one concurrent trade and 0.70 minimum signal score. Real API credentials are never included in YAML.
