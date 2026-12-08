import asyncio

from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from deriv_ai_bot.api import create_api
from deriv_ai_bot.config import Settings
from deriv_ai_bot.storage import Store


def test_write_controls_require_auth_and_persist(tmp_path):
    store = Store(f"sqlite:///{tmp_path / 'api.db'}")
    settings = Settings(_env_file=None, dashboard_api_key=SecretStr("test-key"))

    async def run():
        transport = ASGITransport(app=create_api(settings, store, run_worker=False))
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            assert (await client.get("/status")).status_code == 200
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json()["mode"] == "PAPER"
            assert "database" in health.json()["checks"]
            assert (await client.post("/controls/pause")).status_code == 401
            response = await client.post("/controls/pause", headers={"X-API-Key": "test-key"})
            assert response.status_code == 200
            assert response.json()["status"] == "PAUSED"

    asyncio.run(run())
    assert store.get_control("status") == "PAUSED"
