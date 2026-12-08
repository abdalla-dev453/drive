# Backup and recovery

## SQLite backup

Stop the bot before a filesystem copy, or use SQLite's online backup API. From Python, with the
application environment configured:

```powershell
python -c "import os, sqlite3; src=sqlite3.connect('deriv_ai_bot.db'); dst=sqlite3.connect('backups/deriv_ai_bot-backup.db'); src.backup(dst); dst.close(); src.close()"
```

Create the `backups` directory first and protect it as sensitive operational data. Do not back up
`.env` into Git or a shared folder. Record the UTC backup time, database path, file size and a
SHA-256 checksum without printing database contents.

## Restore

1. Stop the worker and API process.
2. Preserve the damaged database as a separate incident artifact.
3. Copy a verified backup to the configured database path.
4. Run `python -m pytest -q` and a read-only integrity check (`sqlite3 <database> "PRAGMA integrity_check;"`).
5. Inspect trade and intent state before restarting PAPER mode.

Version 1 does not implement automated backups, schema migrations, point-in-time recovery or
database restore verification. A backup policy, retention schedule and off-device copy must be
configured by the operator before relying on this procedure.

## Rollback

Keep the prior source revision and a verified database backup. Stop the service, restore the source
revision using the repository's normal reviewed deployment process, and restore the database only
if the newer version changed its schema or corrupted state. Schema migrations are not currently
implemented, so do not assume backward compatibility. Validate PAPER startup and the dashboard
before returning to routine operation.
