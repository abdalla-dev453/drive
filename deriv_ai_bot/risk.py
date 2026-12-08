"""Fail-closed pre-trade controls and bounded position sizing."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from .domain import Signal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RiskState:
    balance: float
    daily_pnl: float = 0
    weekly_pnl: float = 0
    peak_equity: float = 0
    equity: float = 0
    open_trades: int = 0
    api_healthy: bool = True
    kill_switch: bool = False


@dataclass(frozen=True)
class RiskDecision:
    approved: bool
    stake: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class RiskRejection:
    rejection_id: str
    timestamp: str
    symbol: str
    strategy: str
    direction: str
    confidence: float
    stake_requested: float
    rejection_reason: str
    risk_rules_violated: tuple[str, ...]
    account_mode: str
    configuration_snapshot: dict
    correlation_id: str

    @classmethod
    def create(
        cls,
        signal: Signal,
        decision: RiskDecision,
        *,
        stake_requested: float,
        account_mode: str,
        configuration_snapshot: dict,
        correlation_id: str,
    ) -> RiskRejection:
        return cls(
            rejection_id=str(uuid4()),
            timestamp=datetime.now(UTC).isoformat(),
            symbol=signal.symbol,
            strategy=signal.strategy,
            direction=signal.direction.value,
            confidence=signal.confidence,
            stake_requested=stake_requested,
            rejection_reason=decision.reasons[0] if decision.reasons else "unspecified rejection",
            risk_rules_violated=decision.reasons,
            account_mode=account_mode,
            configuration_snapshot=configuration_snapshot,
            correlation_id=correlation_id,
        )


def assess(
    signal: Signal,
    state: RiskState,
    *,
    max_risk: float,
    max_daily_loss: float,
    max_weekly_loss: float,
    max_drawdown: float,
    max_concurrent: int,
    min_confidence: float,
    min_balance: float,
    data_fresh: bool = True,
    symbol_enabled: bool = True,
    mode: str = "PAPER",
    daily_trades: int = 0,
    max_daily_trades: int = 20,
    consecutive_losses: int = 0,
    max_consecutive_losses: int = 3,
    spread_bps: float = 0,
    max_spread_bps: float = 50,
    latency_ms: float = 0,
    max_latency_ms: float = 2000,
    market_open: bool = True,
    min_stake: float = 0.35,
    max_stake: float | None = None,
    bot_paused: bool = False,
    duplicate_intent: bool = False,
) -> RiskDecision:
    reasons: list[str] = []
    if mode not in ("PAPER", "LIVE"):
        reasons.append("invalid mode")
    if signal.direction.value == "NO_TRADE":
        reasons.append("no-trade signal")
    if signal.confidence < min_confidence:
        reasons.append("confidence below threshold")
    if mode == "LIVE" and signal.news_state != "CLEAR":
        reasons.append("news state is not verified clear")
    elif signal.news_state in {"NEWS_RISK", "BLACKOUT"}:
        reasons.append("news blackout active")
    if not data_fresh or signal.data_freshness != "OK":
        reasons.append("data stale or invalid")
    if not symbol_enabled:
        reasons.append("symbol disabled")
    if not market_open:
        reasons.append("market closed")
    if state.kill_switch:
        reasons.append("kill switch active")
    if bot_paused:
        reasons.append("bot paused")
    if duplicate_intent:
        reasons.append("duplicate trade intent")
    if not state.api_healthy:
        reasons.append("API connection unhealthy")
    if state.balance < min_balance:
        reasons.append("balance below minimum")
    if state.balance <= 0:
        reasons.append("invalid account balance")
    if state.daily_pnl <= -state.balance * max_daily_loss:
        reasons.append("daily loss limit reached")
    if state.weekly_pnl <= -state.balance * max_weekly_loss:
        reasons.append("weekly loss limit reached")
    if (
        state.peak_equity > 0
        and (state.peak_equity - state.equity) / state.peak_equity >= max_drawdown
    ):
        reasons.append("drawdown limit reached")
    if state.open_trades >= max_concurrent:
        reasons.append("maximum concurrent trades reached")
    if daily_trades >= max_daily_trades:
        reasons.append("maximum daily trades reached")
    if consecutive_losses >= max_consecutive_losses:
        reasons.append("consecutive-loss limit reached")
    if spread_bps > max_spread_bps:
        reasons.append("spread exceeds limit")
    if latency_ms > max_latency_ms:
        reasons.append("API latency exceeds limit")
    stake = (
        position_size(
            state.balance,
            max_risk,
            minimum_stake=min_stake,
            maximum_stake=max_stake,
        )
        if state.balance > 0
        else 0
    )
    if stake <= 0:
        reasons.append("calculated stake is invalid or below minimum")
    return RiskDecision(not reasons, stake if not reasons else 0.0, tuple(reasons))


def position_size(
    balance: float,
    risk_fraction: float,
    *,
    minimum_stake: float = 0.35,
    maximum_stake: float | None = None,
) -> float:
    """Fixed fractional sizing bounded by balance and optional contract stake cap."""
    if balance <= 0 or risk_fraction <= 0 or risk_fraction > 0.02:
        return 0.0
    stake = balance * risk_fraction
    if maximum_stake is not None:
        stake = min(stake, maximum_stake)
    if stake < minimum_stake:
        return 0.0
    return round(stake, 2)


def record_risk_rejection(
    store,
    signal: Signal,
    decision: RiskDecision,
    *,
    balance: float,
    max_risk: float,
    max_stake: float,
    configuration_snapshot: dict,
    correlation_id: str,
    account_mode: str = "PAPER",
) -> RiskRejection:
    """Persist and log one fail-closed risk decision through the shared audit path."""
    requested = min(max(round(max(balance, 0) * max(max_risk, 0), 2), 0), max_stake)
    rejection = RiskRejection.create(
        signal,
        decision,
        stake_requested=requested,
        account_mode=account_mode,
        configuration_snapshot=configuration_snapshot,
        correlation_id=correlation_id,
    )
    payload = {
        **rejection.__dict__,
        "signal": signal.__dict__,
        "reasons": decision.reasons,
    }
    store.add_record("risk_events", payload, symbol=signal.symbol, status="REJECTED")
    store.audit("RISK_REJECTED", correlation_id, payload)
    logger.info(
        "%s risk rejected correlation_id=%s symbol=%s reasons=%s",
        account_mode,
        correlation_id,
        signal.symbol,
        ", ".join(decision.reasons),
    )
    return rejection
