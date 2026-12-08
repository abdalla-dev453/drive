"""SQLite-first persistence; tables are portable to PostgreSQL via DATABASE_URL."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import (
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class PayloadRecord(Base):
    """Extensible payload table base; secrets must never be added to payloads."""

    __abstract__ = True
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    account_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    symbol: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")


class AccountRecord(PayloadRecord):
    __tablename__ = "accounts"


class SymbolRecord(PayloadRecord):
    __tablename__ = "symbols"


class TickRecord(PayloadRecord):
    __tablename__ = "ticks"


class EconomicEventRecord(PayloadRecord):
    __tablename__ = "economic_events"


class NewsItemRecord(PayloadRecord):
    __tablename__ = "news_items"


class SignalRecord(PayloadRecord):
    __tablename__ = "signals"


class OrderRecord(PayloadRecord):
    __tablename__ = "orders"


class ContractRecord(PayloadRecord):
    __tablename__ = "contracts"


class RiskEventRecord(PayloadRecord):
    __tablename__ = "risk_events"


class CircuitBreakerEventRecord(PayloadRecord):
    __tablename__ = "circuit_breaker_events"


class BotStateRecord(PayloadRecord):
    __tablename__ = "bot_states"


class ConfigurationVersionRecord(PayloadRecord):
    __tablename__ = "configuration_versions"


class BacktestRunRecord(PayloadRecord):
    __tablename__ = "backtest_runs"


class BacktestTradeRecord(PayloadRecord):
    __tablename__ = "backtest_trades"


class DatasetRecord(PayloadRecord):
    __tablename__ = "datasets"


class DataQualityRecord(PayloadRecord):
    __tablename__ = "data_quality_events"


class PerformanceSnapshotRecord(PayloadRecord):
    __tablename__ = "performance_snapshots"


class AlertRecord(PayloadRecord):
    __tablename__ = "alerts"


class CandleRow(Base):
    __tablename__ = "candles"
    __table_args__ = (UniqueConstraint("symbol", "timeframe", "epoch"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    timeframe: Mapped[str] = mapped_column(String(16))
    epoch: Mapped[int] = mapped_column(Integer, index=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float, default=0)


class AuditEvent(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    event_type: Mapped[str] = mapped_column(String(64), index=True)
    correlation_id: Mapped[str] = mapped_column(String(64), index=True)
    details_json: Mapped[str] = mapped_column(Text)


class TradeIntentRow(Base):
    __tablename__ = "trade_intents"
    intent_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(256), unique=True, nullable=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    mode: Mapped[str] = mapped_column(String(8))
    symbol: Mapped[str] = mapped_column(String(32))
    direction: Mapped[str] = mapped_column(String(8))
    stake: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result_json: Mapped[str] = mapped_column(Text, default="{}")


class TradeRow(Base):
    __tablename__ = "trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    intent_id: Mapped[str] = mapped_column(String(36), unique=True, index=True)
    account_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    strategy_version: Mapped[str] = mapped_column(String(64), default="trend_following_v1")
    mode: Mapped[str] = mapped_column(String(8))
    symbol: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str] = mapped_column(String(16), default="5m")
    direction: Mapped[str] = mapped_column(String(8))
    stake: Mapped[float] = mapped_column(Float)
    payout: Mapped[float] = mapped_column(Float, default=0)
    profit_loss: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(20), index=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    contract_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    proposal_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    entry_price: Mapped[float] = mapped_column(Float, default=0)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expiry_epoch: Mapped[int | None] = mapped_column(Integer, nullable=True)
    signal_confidence: Mapped[float] = mapped_column(Float, default=0)
    indicator_snapshot: Mapped[str] = mapped_column(Text, default="{}")
    market_regime: Mapped[str] = mapped_column(String(32), default="UNDEFINED")
    news_state: Mapped[str] = mapped_column(String(24), default="UNAVAILABLE")
    risk_check_json: Mapped[str] = mapped_column(Text, default="{}")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_reference_json: Mapped[str] = mapped_column(Text, default="{}")


class TradeStateEvent(Base):
    __tablename__ = "trade_state_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    intent_id: Mapped[str] = mapped_column(String(36), index=True)
    old_status: Mapped[str] = mapped_column(String(20))
    new_status: Mapped[str] = mapped_column(String(20))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    details_json: Mapped[str] = mapped_column(Text, default="{}")


class BotControl(Base):
    __tablename__ = "bot_controls"
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class Store:
    def __init__(self, url: str) -> None:
        self.engine = create_engine(
            url,
            future=True,
            connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
        )
        self.sessions = sessionmaker(self.engine, expire_on_commit=False, class_=Session)
        Base.metadata.create_all(self.engine)

    def audit(self, event_type: str, correlation_id: str, details: dict) -> None:
        with self.sessions.begin() as db:
            db.add(
                AuditEvent(
                    event_type=event_type,
                    correlation_id=correlation_id,
                    details_json=json.dumps(details, default=str),
                )
            )

    def audit_records(self, limit: int = 100) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)).all()
            return [
                {
                    "at": row.created_at.isoformat(),
                    "type": row.event_type,
                    "correlation_id": row.correlation_id,
                    "details": json.loads(row.details_json),
                }
                for row in rows
            ]

    def records(self, entity: str, limit: int = 100) -> list[dict]:
        allowed = {
            "signals": SignalRecord,
            "risk_events": RiskEventRecord,
            "economic_events": EconomicEventRecord,
            "alerts": AlertRecord,
            "backtest_runs": BacktestRunRecord,
            "datasets": DatasetRecord,
            "circuit_breaker_events": CircuitBreakerEventRecord,
            "data_quality_events": DataQualityRecord,
        }
        if entity not in allowed:
            raise ValueError("Unsupported query entity")
        with self.sessions() as db:
            rows = db.scalars(
                select(allowed[entity]).order_by(allowed[entity].id.desc()).limit(limit)
            ).all()
            return [
                {
                    "at": row.created_at.isoformat(),
                    "symbol": row.symbol,
                    "status": row.status,
                    "payload": json.loads(row.payload_json),
                }
                for row in rows
            ]

    def alert_was_delivered(self, dedupe_key: str) -> bool:
        with self.sessions() as db:
            rows = db.scalars(
                select(AlertRecord).where(AlertRecord.status == "SENT").order_by(AlertRecord.id.desc())
            ).all()
            return any(json.loads(row.payload_json).get("dedupe_key") == dedupe_key for row in rows)

    def add_record(
        self,
        entity: str,
        payload: dict,
        *,
        account_id: str | None = None,
        symbol: str | None = None,
        status: str | None = None,
    ) -> None:
        allowed = {
            "accounts": AccountRecord,
            "symbols": SymbolRecord,
            "ticks": TickRecord,
            "economic_events": EconomicEventRecord,
            "news_items": NewsItemRecord,
            "signals": SignalRecord,
            "orders": OrderRecord,
            "contracts": ContractRecord,
            "risk_events": RiskEventRecord,
            "circuit_breaker_events": CircuitBreakerEventRecord,
            "bot_states": BotStateRecord,
            "configuration_versions": ConfigurationVersionRecord,
            "backtest_runs": BacktestRunRecord,
            "backtest_trades": BacktestTradeRecord,
            "datasets": DatasetRecord,
            "data_quality_events": DataQualityRecord,
            "performance_snapshots": PerformanceSnapshotRecord,
            "alerts": AlertRecord,
        }
        if entity not in allowed:
            raise ValueError("Unsupported entity")
        # Guard against accidental credential persistence even via generic JSON payloads.
        forbidden = {"token", "api_token", "deriv_api_token", "authorization", "password"}

        def contains_secret(value: object) -> bool:
            if isinstance(value, dict):
                return any(k.lower() in forbidden or contains_secret(v) for k, v in value.items())
            if isinstance(value, (list, tuple)):
                return any(contains_secret(v) for v in value)
            return False

        if contains_secret(payload):
            raise ValueError("Credential-like fields cannot be persisted")
        with self.sessions.begin() as db:
            db.add(
                allowed[entity](
                    account_id=account_id,
                    symbol=symbol,
                    status=status,
                    payload_json=json.dumps(payload, default=str),
                )
            )

    def dataset_by_id(self, dataset_id: str) -> dict | None:
        for row in self.records("datasets", limit=100_000):
            if row["payload"].get("dataset_id") == dataset_id:
                return row["payload"]
        return None

    def get_control(self, name: str, default: str = "") -> str:
        with self.sessions() as db:
            row = db.get(BotControl, name)
            return row.value if row else default

    def set_control(self, name: str, value: str) -> None:
        with self.sessions.begin() as db:
            row = db.get(BotControl, name)
            if row is None:
                db.add(BotControl(name=name, value=value, updated_at=datetime.now(UTC)))
            else:
                row.value, row.updated_at = value, datetime.now(UTC)

    def save_intent(self, intent, mode: str) -> None:
        with self.sessions.begin() as db:
            if db.get(TradeIntentRow, intent.intent_id) is not None:
                raise ValueError("Duplicate intent id")
            if intent.idempotency_key is not None and db.scalar(
                select(TradeIntentRow.intent_id).where(
                    TradeIntentRow.idempotency_key == intent.idempotency_key
                )
            ):
                raise ValueError("Duplicate intent idempotency key")
            db.add(
                TradeIntentRow(
                    intent_id=intent.intent_id,
                    idempotency_key=intent.idempotency_key,
                    status="PENDING",
                    mode=mode,
                    symbol=intent.symbol,
                    direction=intent.direction.value,
                    stake=intent.stake,
                    created_at=intent.created_at,
                )
            )

    def intent_exists(self, idempotency_key: str) -> bool:
        with self.sessions() as db:
            return db.scalar(
                select(TradeIntentRow.intent_id).where(
                    TradeIntentRow.idempotency_key == idempotency_key
                )
            ) is not None

    def unresolved_live_intents(self) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(
                select(TradeIntentRow).where(
                    TradeIntentRow.mode == "LIVE",
                    TradeIntentRow.status.in_({"UNKNOWN", "SUBMITTED", "FILLED"}),
                )
            ).all()
            return [
                {
                    "intent_id": row.intent_id,
                    "status": row.status,
                    "symbol": row.symbol,
                    "result": json.loads(row.result_json),
                }
                for row in rows
            ]

    def finalize_intent(self, intent_id: str, status: str, result: dict) -> None:
        with self.sessions.begin() as db:
            row = db.get(TradeIntentRow, intent_id)
            if row is None:
                raise ValueError("Unknown intent")
            allowed = {
                "PENDING": {"PROPOSED", "SUBMITTED", "REJECTED", "ERROR", "UNKNOWN", "PAPER"},
                "PROPOSED": {"SUBMITTED", "REJECTED", "ERROR", "UNKNOWN"},
                "SUBMITTED": {"FILLED", "REJECTED", "ERROR", "UNKNOWN"},
                "FILLED": {"SETTLED", "CLOSED", "ERROR"},
                "PAPER": {"SETTLED", "CLOSED", "ERROR"},
            }
            if status != row.status and status not in allowed.get(row.status, set()):
                raise ValueError(f"Invalid intent transition {row.status} -> {status}")
            old_status = row.status
            row.status, row.result_json = status, json.dumps(result, default=str)
            db.add(
                TradeStateEvent(
                    intent_id=intent_id,
                    old_status=old_status,
                    new_status=status,
                    details_json=json.dumps(result, default=str),
                )
            )

    def add_trade(self, **kwargs) -> None:
        with self.sessions.begin() as db:
            db.add(TradeRow(**kwargs))

    def settle_trade(
        self,
        intent_id: str,
        *,
        status: str,
        payout: float,
        profit_loss: float,
        closed_at: datetime,
        contract_id: str | None = None,
    ) -> None:
        with self.sessions.begin() as db:
            row = db.scalar(select(TradeRow).where(TradeRow.intent_id == intent_id))
            if row is None:
                raise ValueError("Trade not found")
            if row.status in {"SETTLED", "CLOSED"}:
                raise ValueError("Completed trades are immutable")
            row.status, row.payout, row.profit_loss, row.closed_at = (
                status,
                payout,
                profit_loss,
                closed_at,
            )
            if contract_id:
                row.contract_id = contract_id

    def open_paper_trades(self, symbol: str | None = None) -> list[dict]:
        with self.sessions() as db:
            query = select(TradeRow).where(TradeRow.mode == "PAPER", TradeRow.status == "OPEN")
            if symbol:
                query = query.where(TradeRow.symbol == symbol)
            rows = db.scalars(query).all()
            return [
                {
                    k: getattr(row, k)
                    for k in (
                        "intent_id",
                        "symbol",
                        "direction",
                        "stake",
                        "entry_price",
                        "expiry_epoch",
                    )
                }
                for row in rows
            ]

    def settle_due_paper(
        self,
        symbol: str,
        candle_epoch: int,
        close: float,
        *,
        payout_fraction: float = 0.80,
        cost_fraction: float = 0.0002,
    ) -> list[dict]:
        completed = []
        with self.sessions.begin() as db:
            rows = db.scalars(
                select(TradeRow).where(
                    TradeRow.mode == "PAPER",
                    TradeRow.status == "OPEN",
                    TradeRow.symbol == symbol,
                    TradeRow.expiry_epoch <= candle_epoch,
                )
            ).all()
            for trade in rows:
                won = (
                    close > trade.entry_price
                    if trade.direction == "CALL"
                    else close < trade.entry_price
                )
                costs = trade.stake * cost_fraction
                gross_profit = trade.stake * payout_fraction if won else -trade.stake
                profit = gross_profit - costs
                trade.status, trade.closed_at = "SETTLED", datetime.now(UTC)
                trade.profit_loss, trade.payout, trade.exit_price = (
                    profit,
                    max(0, trade.stake + profit),
                    close,
                )
                intent = db.get(TradeIntentRow, trade.intent_id)
                if intent:
                    intent.status = "SETTLED"
                    intent.result_json = json.dumps(
                        {
                            "pnl": profit,
                            "gross_pnl": gross_profit,
                            "cost": costs,
                            "won": won,
                            "outcome": "WIN" if won else "LOSS",
                            "entry_price": trade.entry_price,
                            "exit_price": close,
                            "payout_fraction": payout_fraction,
                            "cost_fraction": cost_fraction,
                            "settlement_close": close,
                        }
                    )
                    db.add(
                        TradeStateEvent(
                            intent_id=trade.intent_id,
                            old_status="PAPER",
                            new_status="SETTLED",
                            details_json=intent.result_json,
                        )
                    )
                completed.append(
                    {
                        "intent_id": trade.intent_id,
                        "profit_loss": profit,
                        "gross_profit": gross_profit,
                        "cost": costs,
                        "won": won,
                        "entry_price": trade.entry_price,
                        "exit_price": close,
                        "payout_fraction": payout_fraction,
                        "cost_fraction": cost_fraction,
                    }
                )
        return completed

    def mark_paper_review(self, symbol: str, reason: str) -> list[str]:
        intent_ids = []
        with self.sessions.begin() as db:
            rows = db.scalars(
                select(TradeRow).where(
                    TradeRow.mode == "PAPER", TradeRow.status == "OPEN", TradeRow.symbol == symbol
                )
            ).all()
            for trade in rows:
                trade.status, trade.error_message = "REVIEW", reason
                trade.closed_at, trade.profit_loss, trade.payout = (
                    datetime.now(UTC),
                    -trade.stake,
                    0,
                )
                intent = db.get(TradeIntentRow, trade.intent_id)
                if intent and intent.status == "PAPER":
                    intent.status, intent.result_json = "ERROR", json.dumps({"reason": reason})
                    db.add(
                        TradeStateEvent(
                            intent_id=trade.intent_id,
                            old_status="PAPER",
                            new_status="ERROR",
                            details_json=intent.result_json,
                        )
                    )
                intent_ids.append(trade.intent_id)
        return intent_ids

    def paper_account_state(self, starting_balance: float) -> dict:
        with self.sessions() as db:
            rows = db.scalars(
                select(TradeRow).where(TradeRow.mode == "PAPER").order_by(TradeRow.id)
            ).all()
        closed = [r for r in rows if r.status in {"SETTLED", "CLOSED", "REVIEW"}]
        now = datetime.now(UTC)
        today = [r for r in closed if r.closed_at and r.closed_at.date() == now.date()]
        week_start = now.date().toordinal() - now.weekday()
        week = [r for r in closed if r.closed_at and r.closed_at.date().toordinal() >= week_start]
        balance = starting_balance + sum(r.profit_loss for r in closed)
        equity, peak = starting_balance, starting_balance
        for trade in closed:
            equity += trade.profit_loss
            peak = max(peak, equity)
        consecutive = 0
        for trade in reversed(closed):
            if trade.profit_loss >= 0:
                break
            consecutive += 1
        opened_today = [r for r in rows if r.opened_at and r.opened_at.date() == now.date()]
        return {
            "balance": balance,
            "daily_pnl": sum(t.profit_loss for t in today),
            "weekly_pnl": sum(t.profit_loss for t in week),
            "peak_equity": peak,
            "equity": balance,
            "open_trades": sum(r.status == "OPEN" for r in rows),
            "daily_trades": len(opened_today),
            "consecutive_losses": consecutive,
        }

    def trades(self, limit: int = 100) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(select(TradeRow).order_by(TradeRow.id.desc()).limit(limit)).all()
            return [
                {
                    k: getattr(row, k)
                    for k in (
                        "id",
                        "intent_id",
                        "mode",
                        "symbol",
                        "timeframe",
                        "direction",
                        "stake",
                        "payout",
                        "profit_loss",
                        "status",
                        "opened_at",
                        "closed_at",
                        "contract_id",
                        "proposal_id",
                        "entry_price",
                        "exit_price",
                        "signal_confidence",
                        "market_regime",
                        "news_state",
                        "risk_check_json",
                        "indicator_snapshot",
                        "error_message",
                    )
                }
                for row in rows
            ]

    def save_candle(self, symbol: str, timeframe: str, candle: dict) -> bool:
        values = [candle.get(k) for k in ("open", "high", "low", "close", "volume")]
        if (
            candle.get("epoch", -1) < 0
            or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in values)
            or min(cast(list[float], values[:4])) <= 0
            or candle["high"] < max(candle["open"], candle["close"], candle["low"])
            or candle["low"] > min(candle["open"], candle["close"], candle["high"])
            or candle["volume"] < 0
        ):
            raise ValueError("Invalid OHLCV candle")
        with self.sessions.begin() as db:
            query = select(CandleRow).where(
                CandleRow.symbol == symbol, CandleRow.timeframe == timeframe
            )
            latest = db.scalar(query.order_by(CandleRow.epoch.desc()).limit(1))
            interval = int(timeframe.removesuffix("s"))
            gap = latest is not None and candle["epoch"] - latest.epoch > interval
            exists = db.scalar(
                select(CandleRow).where(
                    CandleRow.symbol == symbol,
                    CandleRow.timeframe == timeframe,
                    CandleRow.epoch == candle["epoch"],
                )
            )
            if exists is None:
                db.add(CandleRow(symbol=symbol, timeframe=timeframe, **candle))
            return gap

    def candles(self, symbol: str, timeframe: str, limit: int = 1000) -> list[dict]:
        with self.sessions() as db:
            rows = db.scalars(
                select(CandleRow)
                .where(CandleRow.symbol == symbol, CandleRow.timeframe == timeframe)
                .order_by(CandleRow.epoch.desc())
                .limit(limit)
            ).all()
            return [
                {k: getattr(row, k) for k in ("epoch", "open", "high", "low", "close", "volume")}
                for row in reversed(rows)
            ]
