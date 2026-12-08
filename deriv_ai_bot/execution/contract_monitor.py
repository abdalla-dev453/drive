"""Monitor an accepted contract to settlement and write its terminal result once."""

from __future__ import annotations

from datetime import UTC, datetime

from ..deriv import DerivClient, DerivError
from ..storage import Store


class ContractMonitor:
    def __init__(self, client: DerivClient, store: Store):
        self.client, self.store = client, store

    async def monitor(
        self, intent_id: str, contract_id: str, *, timeout_seconds: float = 86400
    ) -> dict:
        response = await self.client.open_contract(contract_id)
        snapshot = response.get("proposal_open_contract", {})
        if not isinstance(snapshot, dict):
            raise DerivError("BAD_CONTRACT_STATE", "Missing contract state")
        while not self._terminal(snapshot):
            event = await self.client.next_event(timeout=timeout_seconds)
            if event.get("msg_type") == "proposal_open_contract":
                update = event.get("proposal_open_contract", {})
                if str(update.get("contract_id")) == str(contract_id):
                    snapshot = update
        profit = float(snapshot.get("profit", 0))
        payout = float(snapshot.get("payout", 0))
        closed_at = datetime.now(UTC)
        status = "CLOSED" if snapshot.get("is_sold") else "SETTLED"
        self.store.settle_trade(
            intent_id,
            status=status,
            payout=payout,
            profit_loss=profit,
            closed_at=closed_at,
            contract_id=contract_id,
        )
        self.store.finalize_intent(
            intent_id, status, {"contract_id": contract_id, "profit": profit, "payout": payout}
        )
        self.store.add_record(
            "contracts",
            {
                "intent_id": intent_id,
                "contract_id": contract_id,
                "profit": profit,
                "payout": payout,
            },
            status=status,
        )
        return {
            "intent_id": intent_id,
            "contract_id": contract_id,
            "status": status,
            "profit": profit,
            "payout": payout,
        }

    @staticmethod
    def _terminal(contract: dict) -> bool:
        status = str(contract.get("status", "")).lower()
        return bool(
            contract.get("is_sold")
            or contract.get("is_expired")
            or status in {"won", "lost", "sold", "expired"}
        )

    async def close_early(self, contract_id: str, *, permitted: bool) -> dict:
        if not permitted:
            raise PermissionError("Strategy or user policy does not permit early close")
        return await self.client.sell(contract_id, price=0)
