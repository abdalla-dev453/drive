import logging
import subprocess
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from deriv_ai_bot.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def test_gitignore_ignores_local_env_but_keeps_example():
    patterns = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in patterns
    assert ".env.*" in patterns
    assert "!.env.example" in patterns
    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "-q", ".env"], cwd=ROOT, check=False
    )
    example_ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", "-q", ".env.example"], cwd=ROOT, check=False
    )
    assert ignored.returncode == 0
    assert example_ignored.returncode == 1


def test_env_example_contains_only_empty_or_obvious_placeholder_secrets():
    env_example = ROOT / ".env.example"
    assert env_example.is_file()
    secret_fields = {
        "DERIV_API_TOKEN",
        "TELEGRAM_BOT_TOKEN",
        "NEWS_PROVIDER_API_KEY",
        "DASHBOARD_API_KEY",
        "LIVE_CONFIRMATION_PHRASE",
    }
    for line in env_example.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key in secret_fields:
            assert not value or value.startswith(("YOUR_", "change-me", "REPLACE_"))


def test_secret_values_are_redacted_from_settings_rendering_and_validation(caplog):
    token = "audit-only-secret-sentinel"
    settings = Settings(_env_file=None, deriv_api_token=SecretStr(token))
    assert token not in repr(settings)
    logging.getLogger("security-test").warning("settings=%r", settings)
    assert token not in caplog.text
    with pytest.raises(ValidationError) as exc:
        Settings(
            _env_file=None,
            bot_mode="live",
            deriv_api_token=SecretStr(token),
            deriv_app_id="app-placeholder",
            deriv_account_id="account-placeholder",
            deriv_account_type="real",
        )
    assert token not in str(exc.value)
    assert token not in caplog.text


def test_live_configuration_fails_closed_when_required_secrets_are_missing():
    with pytest.raises(ValidationError, match="LIVE mode requires DERIV_API_TOKEN"):
        Settings(_env_file=None, bot_mode="live")
