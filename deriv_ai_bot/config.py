"""Validated settings. Live mode is opt-in and requires explicit runtime confirmation."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Literal

import yaml
from dotenv import dotenv_values
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


def public_database_url() -> str:
    """Resolve the local DB for public-data tools without reading .env credentials."""
    return os.environ.get("DATABASE_URL", "sqlite:///./deriv_ai_bot.db")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    deriv_api_token: SecretStr | None = None
    deriv_app_id: str = ""
    deriv_account_id: str = ""
    deriv_account_type: Literal["demo", "real"] = "demo"
    deriv_env: str = "development"
    bot_mode: Literal["paper", "live"] = "paper"
    database_url: str = "sqlite:///./deriv_ai_bot.db"
    dashboard_api_key: SecretStr = SecretStr("change-me-before-starting-dashboard")
    live_confirmation_phrase: str = "I_ACKNOWLEDGE_REAL_MONEY_RISK"
    symbols: list[str] = Field(default_factory=lambda: ["R_100"])
    timeframe_seconds: int = Field(default=300, ge=60, le=86400)
    max_risk_per_trade: float = Field(default=0.005, ge=0.0025, le=0.005)
    max_daily_loss: float = Field(default=0.01, ge=0.01, le=0.02)
    max_weekly_loss: float = Field(default=0.05, gt=0, le=0.20)
    max_drawdown: float = Field(default=0.10, gt=0, le=0.50)
    min_balance: float = Field(default=10, ge=0)
    max_concurrent_trades: int = Field(default=1, ge=1, le=1)
    max_daily_trades: int = Field(default=3, ge=3, le=5)
    max_consecutive_losses: int = Field(default=3, ge=1)
    min_stake: float = Field(default=0.35, gt=0)
    max_stake: float = Field(default=2.0, gt=0)
    starting_paper_balance: float = Field(default=100, gt=0)
    paper_payout_fraction: float = Field(default=0.80, gt=0, le=1)
    paper_cost_fraction: float = Field(default=0.0002, ge=0, le=0.05)
    min_confidence: float = Field(default=0.70, ge=0, le=1)
    stale_data_seconds: int = Field(default=90, ge=1)
    news_blackout_minutes: int = Field(default=30, ge=0)
    news_calendar_url: str | None = None
    news_provider_api_key: SecretStr | None = None
    news_currencies: list[str] = Field(default_factory=lambda: ["USD"])
    news_refresh_seconds: int = Field(default=900, ge=60)
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    alert_max_attempts: int = Field(default=3, ge=1, le=10)
    alert_backoff_seconds: float = Field(default=0.25, ge=0, le=60)
    alert_rate_per_minute: int = Field(default=30, ge=1, le=600)
    dashboard_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"

    @model_validator(mode="after")
    def reject_unsafe_live_defaults(self) -> Settings:
        if self.deriv_api_token is not None and not self.deriv_api_token.get_secret_value().strip():
            self.deriv_api_token = None
        if self.bot_mode == "live" and not self.deriv_api_token:
            raise ValueError("LIVE mode requires DERIV_API_TOKEN; PAPER is the safe default")
        if self.bot_mode == "live" and (
            not self.deriv_app_id or not self.deriv_account_id or self.deriv_account_type != "real"
        ):
            raise ValueError(
                "LIVE requires Deriv app id, real account id, and DERIV_ACCOUNT_TYPE=real"
            )
        if (
            self.bot_mode == "live"
            and self.live_confirmation_phrase == "I_ACKNOWLEDGE_REAL_MONEY_RISK"
        ):
            raise ValueError(
                "Set a private, non-default LIVE_CONFIRMATION_PHRASE before LIVE configuration"
            )
        if self.min_stake > self.max_stake:
            raise ValueError("min_stake must not exceed max_stake")
        if bool(self.telegram_bot_token) != bool(self.telegram_chat_id):
            raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be configured together")
        try:
            make_url(self.database_url)
        except Exception as exc:
            raise ValueError("DATABASE_URL is not a valid SQLAlchemy URL") from exc
        return self

    @field_validator("symbols")
    @classmethod
    def validate_symbols(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("symbols must contain at least one Deriv symbol")
        if len(value) != 1:
            raise ValueError("PAPER observation allows exactly one configured symbol")
        if len({symbol.upper() for symbol in value}) != len(value):
            raise ValueError("symbols must not contain duplicates")
        if any(not re.fullmatch(r"[A-Za-z0-9_]{1,32}", symbol) for symbol in value):
            raise ValueError("each symbol must contain only letters, numbers, and underscores")
        return value

    @field_validator("timeframe_seconds")
    @classmethod
    def supported_deriv_granularity(cls, value: int) -> int:
        if value not in {60, 120, 180, 300, 600, 900, 1800, 3600, 7200, 14400, 28800, 86400}:
            raise ValueError("timeframe_seconds must be a Deriv ticks_history granularity")
        return value

    @classmethod
    def from_yaml(cls, path: str | Path = "config/default.yaml") -> Settings:
        """Load YAML defaults, then override them with .env and process environment values."""
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict):
            raise TypeError("Configuration YAML must contain an object")
        values = {k: v for k, v in raw.items() if k in cls.model_fields}
        if "mode" in raw:
            values["bot_mode"] = raw["mode"]
        for section in ("risk", "news"):
            nested = raw.get(section, {})
            if isinstance(nested, dict):
                values.update({k: v for k, v in nested.items() if k in cls.model_fields})
        if isinstance(raw.get("news"), dict) and "blackout_minutes" in raw["news"]:
            values["news_blackout_minutes"] = raw["news"]["blackout_minutes"]
        dashboard = raw.get("dashboard", {})
        if isinstance(dashboard, dict) and "port" in dashboard:
            values["dashboard_port"] = dashboard["port"]
        env_values = dict(dotenv_values(".env"))
        env_values.update(os.environ)
        for field_name in cls.model_fields:
            env_name = field_name.upper()
            env_value = env_values.get(env_name)
            if env_value is None:
                continue
            if env_value == "" and field_name in {
                "deriv_api_token",
                "news_provider_api_key",
                "telegram_bot_token",
                "dashboard_api_key",
            }:
                if field_name == "dashboard_api_key":
                    values[field_name] = "change-me-before-starting-dashboard"
                    continue
                values[field_name] = None
                continue
            if field_name in {"symbols", "news_currencies"}:
                try:
                    env_value = json.loads(env_value)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{env_name} must be a JSON array") from exc
            values[field_name] = env_value
        return cls(**values)
