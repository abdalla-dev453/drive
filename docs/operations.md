# Operations

## Startup

1. Confirm the system clock is synchronized and the public Deriv WebSocket is reachable.
2. Confirm `BOT_MODE=paper`, the expected symbols/timeframe, and the kill-switch state. Do not print
   `.env`; the public feed needs no Deriv token.
3. Review `config/risk_limits.yaml`, PAPER payout/cost assumptions, database path, and at least 1 GiB
   free disk space.
   Version 1 observation defaults to one symbol (`R_100`) on one 5-minute timeframe, one open
   position, at most three entries per UTC day, 0.5% risk per trade, and a 1% daily loss stop.
   The settings validator bounds these controls to one symbol, 3–5 daily trades, 0.25%–0.5% risk,
   and a 1%–2% daily loss limit. A final validation report must cover at least seven continuous days;
   shorter runs are exploratory only.
4. Confirm the last restart left no unexplained open PAPER positions or pending data-gap reviews.
5. Set a unique `DASHBOARD_API_KEY`, then start `python app.py dashboard` or the headless
   `python app.py paper` worker.
6. Query `/health` and `/status`. Do not start observation if database, WebSocket, tick freshness,
   or candle completeness reports `FAIL`.

## Daily monitoring

- Confirm `/status` reports `PAPER`, expected connection health and a recent tick timestamp.
- Check `/health` for database connectivity, tick freshness, candle completeness, recent API error
  rate, alert delivery state, disk space, and process memory. The `/health` dashboard check is
  in-process; a separate monitor must probe the bound HTTP endpoint to verify external availability.
- Review `/risk-events`, `/circuit-breakers`, `/trades` and `/audit` before resuming after any
  restart or kill-switch event.
- Review `/data-quality` and generate a UTC daily report with
  `python scripts/paper_report.py --day YYYY-MM-DD`.
- Review calendar availability; PAPER can continue with news `UNAVAILABLE`, which must be recorded
  when interpreting simulation output.
- Confirm the SQLite file is writable and that the configured backup process completed.
- Check that alert delivery is configured. Telegram is best effort, not a durable alert queue.

## Monitoring and retention limits

The configured stale-data threshold defaults to 90 seconds; repeated market-data/API failures trip
the circuit breaker at five failures. Risk defaults are in `config/risk_limits.yaml`. These are
application defaults, not externally monitored service-level objectives. Version 1 does not rotate
or prune its database records. `/health` warns at one market API error per minute, at less than 1 GiB
free disk, and at 80% system memory use; it marks disk critical below 250 MiB and memory critical at
90%. Set an external scheduler/monitor to poll `/health` at least once per minute, notify an operator
on `WARN`, and stop observation on `FAIL`/`CRITICAL`. Health data is not an independent monitor; use
the process supervisor for restart alerts and HTTP availability probes. Telegram is best effort.

Application file logging is not configured by default. Capture stdout/stderr through a supervisor
with a 30-day retention policy; do not retain token-bearing old Git bundles in ordinary cloud-sync
folders. Database backup retention and access control are operator-owned; verify backups by restoring
to a separate test database.

## Security checklist

- Confirm `.env` is ignored and is not tracked (`git ls-files --error-unmatch .env` must fail).
- Keep `.env.example` as placeholders only; never paste credentials into tracked files, logs, alerts,
  issue reports or screenshots.
- Rotate any credential that was committed or exposed. Removing it from the current tree does not
  remove Git history, clones, backups or CI artifacts; follow [the history cleanup procedure](security.md).
- Run the configured secret scanner with redacted output before publishing changes.
- Use PAPER mode only. The Deriv token is not needed for the public market-data PAPER runner.
- Use a unique dashboard API key and keep the dashboard bound to loopback.

## Incident handling

Use the authenticated kill control to pause new entries and preserve active PAPER monitoring; use Ctrl+C for graceful process shutdown. WebSocket failures use bounded exponential reconnect delay. A detected data gap trips the kill switch, marks affected PAPER positions `REVIEW`, and books a conservative full-stake loss. Inspect `/trades` and `/audit` before calling `/controls/reset-kill`, then `/controls/resume`.

## Recovery limits

The market-data loop restores its subscriptions and reseeds candle history after reconnect. Deriv account reconciliation is still incomplete; LIVE remains disabled. Restarting resumes PAPER capture and uses the local database for account/risk state.

## Shutdown and rollback

Use Ctrl+C or the authenticated `/controls/stop` action, then confirm `/status` reports `STOPPED` and
the worker has exited. A restart reuses the SQLite database and idempotency keys; review open
positions, data-quality incidents, and risk events before resuming. For an application rollback,
stop the process, preserve a database backup, check out the previously reviewed commit, and run the
unit/integration suite before restarting. Do not restore an old Git bundle into an active remote;
pre-rewrite bundles contain the revoked credential and are recovery-only secret material.
