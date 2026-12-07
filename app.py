import os
import asyncio
import json
from datetime import datetime, timezone

import websockets
from dotenv import load_dotenv

load_dotenv()

API_TOKEN = os.getenv("DERIV_API_TOKEN")
APP_ID = os.getenv("DERIV_APP_ID")
SYMBOL = os.getenv("DERIV_SYMBOL", "R_100")
MAX_RISK = float(os.getenv("MAX_RISK_PER_TRADE", "0.01"))
MAX_DAILY_LOSS = float(os.getenv("MAX_DAILY_LOSS", "0.03"))

WS_URL = f"wss://ws.derivws.com/websockets/v3?app_id={APP_ID}"


async def send(ws, request_id, payload):
    payload["req_id"] = request_id
    await ws.send(json.dumps(payload))
    while True:
        response = json.loads(await ws.recv())
        if response.get("req_id") == request_id:
            return response


async def authorize(ws):
    return await send(ws, 1, {"authorize": API_TOKEN})


async def get_balance(ws):
    response = await send(ws, 2, {"balance": 1})
    return float(response["balance"]["balance"])


async def subscribe_ticks(ws, symbol):
    await send(ws, 3, {"ticks": symbol, "subscribe": 1})


async def place_trade(ws, contract_type, stake, duration, duration_unit="s"):
    payload = {
        "buy": "1",
        "price": stake,
        "parameters": {
            "amount": stake,
            "basis": "stake",
            "contract_type": contract_type,
            "currency": "USD",
            "duration": duration,
            "duration_unit": duration_unit,
            "symbol": SYMBOL,
        },
    }
    return await send(ws, 10, payload)


async def main():
    async with websockets.connect(WS_URL, ping_interval=20) as ws:
        auth = await authorize(ws)
        if "error" in auth:
            raise RuntimeError(auth["error"]["message"])

        balance = await get_balance(ws)
        stake = round(balance * MAX_RISK, 2)
        print(f"Connected. Balance: {balance}, stake: {stake}")

        await subscribe_ticks(ws, SYMBOL)

        while True:
            message = json.loads(await ws.recv())
            if "tick" in message:
                price = message["tick"]["quote"]
                print(datetime.now(timezone.utc), SYMBOL, price)

                # Replace this with your real strategy signal.
                signal = "CALL" if price % 2 == 0 else "PUT"

                # DEMO SAFETY: comment the next lines until fully tested.
                # trade = await place_trade(ws, signal, stake, 60)
                # print(trade)


if __name__ == "__main__":
    asyncio.run(main())
