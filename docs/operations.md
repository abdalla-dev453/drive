# Operations

## Startup

1. Confirm system clock and network are healthy.
2. Check `.env` has the intended app id and safe PAPER mode; do not display or copy token values.
3. Review `config/risk_limits.yaml` and confirm the SQLite database location has adequate disk space.
4. Start `python app.py dashboard` after setting a unique API key; this launches the PAPER worker and local API together.
5. Confirm tick/candle ingestion and calendar status through the API. Start the headless worker with `python app.py paper` when no dashboard is needed.

## Daily monitoring

- Confirm `/status` reports `PAPER`, expected connection health and a recent tick timestamp.
- Review `/risk-events`, `/circuit-breakers`, `/trades` and `/audit` before resuming after any
  restart or kill-switch event.
- Review calendar availability; PAPER can continue with news `UNAVAILABLE`, which must be recorded
  when interpreting simulation output.
- Confirm the SQLite file is writable and that the configured backup process completed.
- Check that alert delivery is configured. Telegram is best effort, not a durable alert queue.

## Monitoring and retention limits

The configured stale-data threshold defaults to 90 seconds; repeated market-data/API failures trip
the circuit breaker at five failures. Risk defaults are in `config/risk_limits.yaml`. These are
application defaults, not externally monitored service-level objectives. Version 1 does not rotate
or prune its database records and does not configure file logging; retain supervisor output and
database backups according to an operator-owned retention policy. Do not assume Telegram delivery
or the dashboard API is an independent monitoring channel.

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
