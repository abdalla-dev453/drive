# Incident response

## Severity and first actions

- **Credential exposure:** revoke the affected credential immediately, clear it from local
  configuration, preserve redacted evidence, and coordinate Git history cleanup. Do not post the
  secret in chat, logs, tickets or a commit.
- **Unexpected order or account state:** Version 1 LIVE order entry is disabled. If an account
  discrepancy is observed, stop the process, use the Deriv account interface to verify state, and
  do not restart any execution path until reconciliation is independently confirmed.
- **Market-data or database failure:** stop new PAPER entries using the authenticated kill control
  or process stop, preserve the database, note UTC time and error class, and investigate before
  resetting the breaker.
- **Alert delivery failure:** retain local logs and database evidence. Telegram is best effort and
  must not be treated as the system of record.

## Recovery sequence

1. Record UTC time, mode, process version and the last known connection status without including
   credentials.
2. Stop the worker gracefully. Do not delete its database or reset the kill switch to hide the
   failure.
3. Back up the SQLite database using the procedure in `backup_recovery.md`.
4. Inspect persisted trades, intents, risk events and audit entries. Keep LIVE disabled; unresolved
   order reconciliation is not implemented in Version 1.
5. Correct the underlying fault, run the relevant tests, then resume PAPER monitoring under review.
6. Record the cause, impact, recovery steps and follow-up owner in an incident log with secrets
   redacted.

## Escalation

Escalate credential leaks, unexpected order/account state, corrupted storage, or repeated circuit
breaker activations to the system owner before resuming. The current build has no external on-call
integration or guaranteed alert delivery.
