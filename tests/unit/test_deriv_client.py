import asyncio
import json

from deriv_ai_bot.deriv import DerivClient


class FakeSocket:
    def __init__(self):
        self.queue = asyncio.Queue()

    async def send(self, raw):
        request = json.loads(raw)
        await self.queue.put(
            json.dumps(
                {"req_id": request["req_id"], "msg_type": "balance", "balance": {"balance": 10}}
            )
        )

    def __aiter__(self):
        return self

    async def __anext__(self):
        event = await self.queue.get()
        if event is None:
            raise StopAsyncIteration
        return event

    async def close(self):
        await self.queue.put(None)


def test_request_id_correlation_and_stream_queue(monkeypatch):
    socket = FakeSocket()

    async def fake_connect(url, **kwargs):
        return socket

    monkeypatch.setattr("deriv_ai_bot.deriv.websockets.connect", fake_connect)

    async def run():
        client = DerivClient()
        await client.connect_public()
        reply = await client.request({"balance": 1})
        assert reply["balance"]["balance"] == 10
        await socket.queue.put(json.dumps({"msg_type": "tick", "tick": {"quote": 100}}))
        event = await client.next_event(timeout=1)
        assert event["msg_type"] == "tick"
        await client.close()

    asyncio.run(run())
