"""Deriv's current OTP-authenticated Options WebSocket client and public market client."""

from __future__ import annotations

import asyncio
import json
import random
import time
from itertools import count
from typing import Any
from urllib.parse import quote

import httpx
import websockets

PUBLIC_WS = "wss://api.derivws.com/trading/v1/options/ws/public"
REST_BASE = "https://api.derivws.com"


class DerivError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code, self.retryable = code, retryable


class TokenBucket:
    """Async token bucket with monotonic timing; no busy waiting."""

    def __init__(self, rate_per_minute: int, capacity: int | None = None):
        if rate_per_minute <= 0:
            raise ValueError("rate_per_minute must be positive")
        self.rate = rate_per_minute / 60
        self.capacity = float(capacity or rate_per_minute)
        self.tokens, self.updated = self.capacity, time.monotonic()
        self.lock = asyncio.Lock()

    async def acquire(self) -> None:
        while True:
            async with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
                self.updated = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                wait = (1 - self.tokens) / self.rate
            await asyncio.sleep(wait)


class DerivClient:
    """One WebSocket reader demultiplexes req_id replies while retaining stream events."""

    def __init__(self, app_id: str = "", token: str | None = None, timeout: float = 12.0):
        self.app_id, self.token, self.timeout = app_id, token, timeout
        self.ws: Any = None
        self.ids = count(1)
        self.pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.reader: asyncio.Task | None = None
        self.send_lock = asyncio.Lock()
        self.trade_limit = TokenBucket(80)
        self.other_limit = TokenBucket(220)

    async def connect_public(self) -> None:
        await self._connect(PUBLIC_WS)

    async def connect_account(self, account_id: str) -> None:
        if not self.token or not self.app_id or not account_id:
            raise ValueError(
                "PAT, Deriv app id, and account id are required for account WebSocket access"
            )
        headers = {"Authorization": f"Bearer {self.token}", "Deriv-App-ID": self.app_id}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                safe_account_id = quote(account_id, safe="")
                response = await client.post(
                    f"{REST_BASE}/trading/v1/options/accounts/{safe_account_id}/otp",
                    headers=headers,
                )
                response.raise_for_status()
                payload = response.json()
                ws_url = payload["data"]["url"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            # Do not include request headers or response body; they can contain sensitive material.
            raise DerivError(
                "OTP_FAILED",
                f"Could not obtain authenticated Deriv WebSocket URL ({type(exc).__name__})",
            ) from exc
        await self._connect(ws_url)

    async def _connect(self, url: str) -> None:
        await self.close()
        delay = 1.0
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                self.ws = await websockets.connect(url, ping_interval=20, close_timeout=5)
                self.reader = asyncio.create_task(self._read_loop())
                return
            except (OSError, TimeoutError, websockets.WebSocketException) as exc:
                last_error = exc
                if attempt < 5:
                    await asyncio.sleep(delay + random.uniform(0, delay * 0.2))
                    delay = min(delay * 2, 30)
        raise DerivError(
            "CONNECT_FAILED",
            f"Deriv connection failed ({type(last_error).__name__})",
            retryable=True,
        )

    async def _read_loop(self) -> None:
        try:
            ws = self.ws
            if ws is None:
                return
            async for raw in ws:
                try:
                    event = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    await self.events.put({"_client_error": "malformed_json"})
                    continue
                req_id = event.get("req_id")
                future = self.pending.get(req_id) if isinstance(req_id, int) else None
                if future is not None and not future.done():
                    if "error" in event:
                        error = event["error"]
                        code = str(error.get("code", "UNKNOWN"))
                        retryable = code in {
                            "RateLimit",
                            "ServerError",
                            "ServiceUnavailable",
                        }
                        future.set_exception(
                            DerivError(
                                code,
                                str(error.get("message", "Deriv API error")),
                                retryable=retryable,
                            )
                        )
                    else:
                        future.set_result(event)
                else:
                    await self.events.put(event)
        except asyncio.CancelledError:
            raise
        except (OSError, websockets.WebSocketException):
            pass
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(
                        DerivError(
                            "DISCONNECTED",
                            "Deriv WebSocket disconnected",
                            retryable=True,
                        )
                    )

    async def close(self) -> None:
        if self.reader is not None:
            self.reader.cancel()
            try:
                await self.reader
            except asyncio.CancelledError:
                pass
            self.reader = None
        if self.ws is not None:
            await self.ws.close()
            self.ws = None
        for future in self.pending.values():
            if not future.done():
                future.set_exception(DerivError("DISCONNECTED", "WebSocket closed"))
        self.pending.clear()

    async def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.ws is None:
            raise DerivError("NOT_CONNECTED", "Connect before sending requests")
        trade_calls = {"proposal", "proposal_open_contract", "buy", "sell"}
        await (
            self.trade_limit if next(iter(payload), "") in trade_calls else self.other_limit
        ).acquire()
        req_id = next(self.ids)
        future = asyncio.get_running_loop().create_future()
        self.pending[req_id] = future
        try:
            async with self.send_lock:
                await self.ws.send(json.dumps({**payload, "req_id": req_id}))
            return await asyncio.wait_for(future, timeout=self.timeout)
        except TimeoutError as exc:
            raise DerivError(
                "TIMEOUT",
                "Deriv request timed out; reconcile state before any order retry",
                retryable=False,
            ) from exc
        finally:
            self.pending.pop(req_id, None)

    async def next_event(self, timeout: float | None = None) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(self.events.get(), timeout=timeout)
        except TimeoutError as exc:
            raise DerivError(
                "STREAM_TIMEOUT", "No Deriv stream update received", retryable=True
            ) from exc

    async def proposal(
        self,
        *,
        symbol: str,
        contract_type: str,
        stake: float,
        duration: int,
        duration_unit: str,
        currency: str,
    ) -> dict[str, Any]:
        if stake <= 0 or duration <= 0:
            raise ValueError("Stake and duration must be positive")
        return await self.request(
            {
                "proposal": 1,
                "amount": stake,
                "basis": "stake",
                "contract_type": contract_type,
                "currency": currency,
                "duration": duration,
                "duration_unit": duration_unit,
                "underlying_symbol": symbol,
            }
        )

    async def buy(self, proposal_id: str, max_price: float) -> dict[str, Any]:
        if not proposal_id or max_price <= 0:
            raise ValueError("Valid proposal id and positive max price required")
        return await self.request({"buy": proposal_id, "price": max_price})

    async def open_contract(self, contract_id: str | int) -> dict[str, Any]:
        return await self.request(
            {
                "proposal_open_contract": 1,
                "contract_id": int(contract_id),
                "subscribe": 1,
            }
        )

    async def sell(self, contract_id: str | int, price: float = 0) -> dict[str, Any]:
        return await self.request({"sell": int(contract_id), "price": price})


async def gated_live_buy(
    client: DerivClient,
    *,
    proposal_id: str,
    max_price: float,
    live_enabled: bool,
    confirmation_phrase: str,
    expected_phrase: str,
    risk_approved: bool,
    kill_switch: bool,
) -> dict[str, Any]:
    """Only call after the intent has been durably recorded; buy is never retried here."""
    if not live_enabled or not expected_phrase or confirmation_phrase != expected_phrase:
        raise PermissionError("LIVE execution requires explicit mode and exact confirmation phrase")
    if not risk_approved or kill_switch:
        raise PermissionError("Risk decision or kill switch blocks LIVE execution")
    return await client.buy(proposal_id, max_price)
