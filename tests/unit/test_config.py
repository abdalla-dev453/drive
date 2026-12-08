import pytest
from pydantic import SecretStr, ValidationError

from deriv_ai_bot.config import Settings


def test_paper_is_safe_default():
    settings = Settings(_env_file=None)
    assert settings.bot_mode == "paper"
    assert settings.deriv_api_token is None


def test_blank_deriv_token_is_treated_as_unset():
    settings = Settings(_env_file=None, deriv_api_token=SecretStr(""))
    assert settings.deriv_api_token is None


def test_live_requires_explicit_credentials_and_phrase():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, bot_mode="live")


def test_yaml_values_are_overridden_by_environment(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text(
        "mode: paper\nsymbols: [R_50]\nrisk:\n  max_risk_per_trade: 0.004\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MAX_RISK_PER_TRADE", "0.004")
    monkeypatch.setenv("MAX_DAILY_LOSS", "0.01")
    settings = Settings.from_yaml(config)
    assert settings.symbols == ["R_50"]
    assert settings.max_risk_per_trade == 0.004


@pytest.mark.parametrize(
    "values",
    [
        {"symbols": ["bad symbol"]},
        {"symbols": ["R_100", "R_100"]},
        {"symbols": ["R_100", "frxEURUSD"]},
        {"max_concurrent_trades": 2},
        {"max_daily_trades": 6},
        {"max_daily_trades": 2},
        {"max_risk_per_trade": 0.006},
        {"max_risk_per_trade": 0.002},
        {"max_daily_loss": 0.025},
        {"max_daily_loss": 0.005},
        {"database_url": "not a url"},
        {"min_stake": 2, "max_stake": 1},
        {"telegram_chat_id": "chat-without-token"},
        {"alert_max_attempts": 0},
        {"alert_backoff_seconds": 61},
        {"alert_rate_per_minute": 0},
    ],
)
def test_invalid_runtime_configuration_fails_fast(values):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)
