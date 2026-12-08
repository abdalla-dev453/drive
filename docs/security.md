# Security and credential handling

## Exposed Deriv token response

The Deriv token previously present in the tracked `.env` file must be treated as compromised.
Revoke it in Deriv and create a replacement with the minimum permissions needed. Do not put the
replacement in Git, issue reports, screenshots, logs, or this repository. Store it only in a
private local `.env` file or a secrets manager. PAPER mode uses public market data and does not
need an account token. Version 1 does not support LIVE execution.

Removing `.env` from the index prevents future commits from tracking the local file, but does not
remove earlier copies from Git history or clones. Coordinate the history rewrite with every
repository user before force-pushing; all clones must be re-cloned or carefully cleaned afterward.

From the repository root, after confirming the replacement token is not in any tracked file:

```powershell
git rm --cached -- .env
git status --short
git check-ignore --no-index .env
git add .gitignore .env.example docs/security.md docs/operations.md
git diff --cached --stat
```

History cleanup is intentionally a separate, user-coordinated operation. Revoke the token first,
announce a push freeze, and make an encrypted, access-controlled backup. The bundle contains the
exposed credential and must be handled as secret material:

```powershell
git bundle create ..\drive-before-history-cleanup.bundle --all
git bundle verify ..\drive-before-history-cleanup.bundle
```

Install `git-filter-repo` and run the rewrite in a maintenance window after verifying the backup.
The following rewrites every commit containing `.env`:

```powershell
git filter-repo --force --path .env --invert-paths
git log --all --full-history -- .env
gitleaks git --redact --log-opts="--all --full-history"
```

After verifying no historical `.env` remains and all project branches/tags are present, coordinate
the force-push with collaborators. This changes commit IDs; replace `origin` if needed:

```powershell
git push --force --all origin
git push --force --tags origin
```

The push rewrites shared history and invalidates old commit IDs; coordinate downtime, protections,
branches, tags, forks, CI caches and collaborators first. If the file was renamed or copied, include
those paths too. Revoking the exposed token is required even after rewriting because old clones and
backups may still contain it.

If verification fails before the force-push, stop and restore the working repository from the
verified bundle. If a force-push has already happened, restoring the old refs also restores the
compromised `.env` in history; keep the token revoked, freeze access, notify collaborators, and rerun
the cleanup before reopening pushes. Do not roll back to an exposed credential as an operating state.

To verify current tracking and remaining history after cleanup:

```powershell
git ls-files --error-unmatch .env
git log --all --full-history -- .env
gitleaks git --redact
```

The first command should fail because `.env` is no longer tracked; the second should print no
commits. Gitleaks scans history with redacted findings. Do not use a search command that prints
credential values into a terminal or log.

For routine local scanning, install Gitleaks v8.24.2 and pre-commit, then run `pre-commit install`
and `pre-commit run --all-files`. The local system hook invokes Gitleaks against staged changes;
configure an equivalent redacted history scan in CI. Never add a detected value to a baseline until
verified as a non-secret placeholder. Keep `.env.example` limited to empty values and obvious
placeholders.

## Local token rotation

1. Sign in to Deriv's account security/token settings and revoke the exposed token.
2. Create a replacement with only the required permissions. PAPER operation needs no account token.
3. Store it in a private local secret store, or edit the ignored `.env` locally (`notepad .env`); do
   not put its value in a shell command, tracked file, or support message.
4. Restart the process that reads the environment and verify only that authenticated operation
   reports success. Never print the environment variable to verify it. Do not configure LIVE; the
   Version 1 runner keeps it disabled.
