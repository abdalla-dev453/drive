"""Idempotent order intent flow. Ambiguous buys are marked UNKNOWN and never retried."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

from ..deriv import DerivClient, DerivError, gated_live_buy
from ..domain import BotMode, Direction, Signal, TradeIntent
from ..risk import RiskDecision
from ..storage import Store


class OrderManager:
    def __init__(self, client: DerivClient, store: Store):
        self.client, self.store = client, store
        self._inflight: set[str] = set()
        self._lock = asyncio.Lock()

    async def execute(
        self,
        signal: Signal,
        risk: RiskDecision,
        *,
        mode: BotMode,
        account_id: str,
        account_type: str = "demo",
        currency: str,
        duration: int,
        duration_unit: str,
        simulation_assumptions: dict | None = None,
        live_enabled: bool = False,
        confirmation_phrase: str = "",
        expected_phrase: str = "",
        acknowledge_loss: bool = False,
        kill_switch: bool = False,
    ) -> dict:
        if not risk.approved or risk.stake <= 0:
            self.store.audit(
                "ORDER_REJECTED_RISK", "risk", {"reasons": risk.reasons, "symbol": signal.symbol}
            )
            return {"status": "REJECTED", "reasons": list(risk.reasons)}
        if mode is BotMode.LIVE and self.store.unresolved_live_intents():
            raise PermissionError("Unresolved prior LIVE order requires account reconciliation")
        intent = TradeIntent.create(
            signal.symbol,
            signal.direction,
            risk.stake,
            idempotency_key=signal.idempotency_key,
        )
        async with self._lock:
            if intent.intent_id in self._inflight:
                raise ValueError("Duplicate order intent")
            self._inflight.add(intent.intent_id)
        try:
            # Durable intent precedes all network traffic, including proposal retrieval.
            self.store.save_intent(intent, mode.value)
            if mode is BotMode.PAPER:
                try:
                    interval = int(signal.timeframe.removesuffix("s"))
                except ValueError:
                    interval = 300
                snapshot = signal.indicator_snapshot
                entry_price, epoch = float(snapshot.get("close", 0)), int(snapshot.get("epoch", 0))
                if entry_price <= 0 or epoch <= 0:
                    self.store.finalize_intent(
                        intent.intent_id,
                        "REJECTED",
                        {"reason": "signal lacks valid close and epoch"},
                    )
                    return {
                        "intent_id": intent.intent_id,
                        "status": "REJECTED",
                        "reason": "invalid paper entry data",
                    }
                now = datetime.now(UTC)
                self.store.add_trade(
                    intent_id=intent.intent_id,
                    mode=mode.value,
                    symbol=signal.symbol,
                    direction=signal.direction.value,
                    stake=risk.stake,
                    payout=0,
                    profit_loss=0,
                    status="OPEN",
                    opened_at=now,
                    contract_id=None,
                    entry_price=entry_price,
                    expiry_epoch=epoch + interval,
                    signal_confidence=signal.confidence,
                    strategy_version=signal.strategy,
                    timeframe=signal.timeframe,
                    duration_seconds=interval,
                    market_regime=signal.market_regime,
                    news_state=signal.news_state,
                    risk_check_json=json.dumps(
                        {
                            "approved": risk.approved,
                            "reasons": risk.reasons,
                            "signal_reasons": signal.entry_reason,
                            "signal_blocking_reasons": signal.blocking_reasons,
                            "signal_confidence": signal.confidence,
                            "simulation_assumptions": simulation_assumptions or {},
                        }
                    ),
                    indicator_snapshot=json.dumps(snapshot, default=str),
                )
                result = {
                    "status": "PAPER",
                    "stake": risk.stake,
                    "direction": signal.direction.value,
                    "entry_price": entry_price,
                    "expiry_epoch": epoch + interval,
                    "simulation_assumptions": simulation_assumptions or {},
                }
                self.store.finalize_intent(intent.intent_id, "PAPER", result)
                return {"intent_id": intent.intent_id, **result}
            if (
                not live_enabled
                or not acknowledge_loss
                or confirmation_phrase != expected_phrase
                or not expected_phrase
            ):
                self.store.finalize_intent(
                    intent.intent_id, "REJECTED", {"reason": "live confirmation gate failed"}
                )
                raise PermissionError(
                    "LIVE requires explicit enablement, phrase, and loss acknowledgment"
                )
            if kill_switch:
                self.store.finalize_intent(
                    intent.intent_id, "REJECTED", {"reason": "kill switch active"}
                )
                raise PermissionError("Kill switch blocks order execution")
            if not account_id:
                self.store.finalize_intent(
                    intent.intent_id, "REJECTED", {"reason": "account id missing"}
                )
                raise ValueError("Deriv account id required")
            if account_type != "real":
                self.store.finalize_intent(
                    intent.intent_id,
                    "REJECTED",
                    {"reason": "LIVE requires an explicitly selected real account"},
                )
                raise PermissionError("LIVE requires account_type='real'")
            try:
                await self.client.connect_account(account_id)
            except Exception as exc:
                self.store.finalize_intent(
                    intent.intent_id,
                    "ERROR",
                    {"stage": "authentication", "error_type": type(exc).__name__},
                )
                raise
            contract_type = "CALL" if signal.direction is Direction.CALL else "PUT"
            try:
                response = await self.client.proposal(
                    symbol=signal.symbol,
                    contract_type=contract_type,
                    stake=risk.stake,
                    duration=duration,
                    duration_unit=duration_unit,
                    currency=currency,
                )
            except Exception as exc:
                self.store.finalize_intent(
                    intent.intent_id,
                    "ERROR",
                    {"stage": "proposal", "error_type": type(exc).__name__},
                )
                raise
            proposal = response.get("proposal")
            if not isinstance(proposal, dict) or not proposal.get("id"):
                self.store.finalize_intent(
                    intent.intent_id, "REJECTED", {"reason": "invalid proposal response"}
                )
                raise ValueError("Deriv returned an invalid price proposal")
            ask_price = float(proposal.get("ask_price", 0))
            if ask_price <= 0 or ask_price > risk.stake + 1e-8:
                self.store.finalize_intent(
                    intent.intent_id,
                    "REJECTED",
                    {"reason": "proposal price outside approved stake"},
                )
                raise ValueError("Proposal price invalid or exceeds risk-approved stake")
            returned_symbol = proposal.get("underlying_symbol", proposal.get("symbol"))
            returned_type = proposal.get("contract_type")
            if returned_symbol and returned_symbol != signal.symbol:
                self.store.finalize_intent(
                    intent.intent_id, "REJECTED", {"reason": "proposal symbol mismatch"}
                )
                raise ValueError("Deriv proposal symbol does not match the requested symbol")
            if returned_type and returned_type != contract_type:
                self.store.finalize_intent(
                    intent.intent_id, "REJECTED", {"reason": "proposal type mismatch"}
                )
                raise ValueError(
                    "Deriv proposal contract type does not match the requested direction"
                )
            self.store.finalize_intent(
                intent.intent_id,
                "PROPOSED",
                {"proposal_id": proposal["id"], "ask_price": ask_price},
            )
            # This is the only buy call. A timeout or disconnect after sending becomes UNKNOWN;
            # callers must reconcile with the account portfolio before any further purchase.
            try:
                bought = await gated_live_buy(
                    self.client,
                    proposal_id=str(proposal["id"]),
                    max_price=ask_price,
                    live_enabled=live_enabled,
                    confirmation_phrase=confirmation_phrase,
                    expected_phrase=expected_phrase,
                    risk_approved=risk.approved,
                    kill_switch=kill_switch,
                )
            except Exception as exc:
                ambiguous = not isinstance(exc, DerivError) or exc.code in {
                    "TIMEOUT",
                    "DISCONNECTED",
                }
                status = "UNKNOWN" if ambiguous else "REJECTED"
                self.store.finalize_intent(
                    intent.intent_id,
                    status,
                    {
                        "proposal_id": proposal["id"],
                        "error_code": exc.code
                        if isinstance(exc, DerivError)
                        else type(exc).__name__,
                    },
                )
                raise
            self.store.finalize_intent(
                intent.intent_id, "SUBMITTED", {"proposal_id": proposal["id"]}
            )
            buy = bought.get("buy", {})
            contract_id = str(buy.get("contract_id", ""))
            if not contract_id:
                self.store.finalize_intent(
                    intent.intent_id, "UNKNOWN", {"reason": "buy response missing contract id"}
                )
                raise DerivError(
                    "AMBIGUOUS_BUY", "Buy response lacked contract id; reconcile account portfolio"
                )
            self.store.finalize_intent(
                intent.intent_id,
                "FILLED",
                {"contract_id": contract_id, "proposal_id": proposal["id"]},
            )
            now = datetime.now(UTC)
            self.store.add_trade(
                intent_id=intent.intent_id,
                mode=mode.value,
                symbol=signal.symbol,
                direction=signal.direction.value,
                stake=float(buy.get("buy_price", ask_price)),
                payout=float(proposal.get("payout", 0)),
                profit_loss=0,
                status="OPEN",
                opened_at=now,
                contract_id=contract_id,
                proposal_id=str(proposal["id"]),
                strategy_version=signal.strategy,
                timeframe=signal.timeframe,
                duration_seconds=duration,
                signal_confidence=signal.confidence,
                indicator_snapshot=json.dumps(signal.indicator_snapshot, default=str),
                market_regime=signal.market_regime,
                news_state=signal.news_state,
                risk_check_json=json.dumps({"approved": risk.approved, "reasons": risk.reasons}),
                api_reference_json=json.dumps(
                    {"proposal_id": proposal["id"], "contract_id": contract_id}
                ),
            )
            self.store.add_record(
                "orders",
                {
                    "intent_id": intent.intent_id,
                    "proposal_id": proposal["id"],
                    "contract_id": contract_id,
                    "stake": risk.stake,
                },
                account_id=account_id,
                symbol=signal.symbol,
                status="FILLED",
            )
            self.store.add_record(
                "contracts",
                {
                    "intent_id": intent.intent_id,
                    "contract_id": contract_id,
                    "proposal_id": proposal["id"],
                    "entry_price": buy.get("buy_price", ask_price),
                },
                account_id=account_id,
                symbol=signal.symbol,
                status="OPEN",
            )
            return {"intent_id": intent.intent_id, "status": "FILLED", "contract_id": contract_id}
        except Exception as exc:
            self.store.audit("ORDER_ERROR", intent.intent_id, {"error_type": type(exc).__name__})
            raise
        finally:
            self._inflight.discard(intent.intent_id)
