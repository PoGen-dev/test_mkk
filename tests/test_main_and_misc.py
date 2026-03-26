import pytest

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.api.deps import require_api_key
from app.db.session import get_db_session
from app.main import app as main_app
from app import main as main_module
from app.messaging.topology import (
    PAYMENTS_DLQ,
    PAYMENTS_DLX_EXCHANGE,
    PAYMENTS_EXCHANGE,
    PAYMENTS_QUEUE,
)
from app.webhook_mock import app as webhook_app
from tests.conftest import FakeSession


@pytest.mark.asyncio
async def test_healthcheck_endpoint() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=main_app), base_url="http://test"
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_lifespan_starts_and_stops_relay(monkeypatch) -> None:
    events: list[str] = []

    class FakeBroker:
        async def __aenter__(self):
            events.append("broker-enter")
            return self

        async def __aexit__(self, exc_type, exc, tb):
            events.append("broker-exit")
            return False

    class FakeRelay:
        def __init__(self, broker):
            self.broker = broker

        async def start(self):
            events.append("relay-start")

        async def stop(self):
            events.append("relay-stop")

    monkeypatch.setattr(
        main_module, "RabbitBroker", lambda *_args, **_kwargs: FakeBroker()
    )
    monkeypatch.setattr(main_module, "OutboxRelay", FakeRelay)

    async with main_module.lifespan(main_app):
        events.append("inside")

    assert events == [
        "broker-enter",
        "relay-start",
        "inside",
        "relay-stop",
        "broker-exit",
    ]


@pytest.mark.asyncio
async def test_require_api_key_accepts_valid_and_rejects_invalid() -> None:
    await require_api_key(settings.api_key)

    with pytest.raises(Exception) as exc_info:
        await require_api_key("wrong")

    assert getattr(exc_info.value, "status_code", None) == 401


@pytest.mark.asyncio
async def test_get_db_session_yields_session(monkeypatch) -> None:
    session = FakeSession()
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", lambda: session)

    yielded = []
    async for item in get_db_session():
        yielded.append(item)

    assert yielded == [session]


@pytest.mark.asyncio
async def test_webhook_mock_endpoint() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=webhook_app), base_url="http://test"
    ) as client:
        response = await client.post("/webhooks/payment", json={"ok": True})

    assert response.status_code == 200
    assert response.json() == {"received": True, "payload": {"ok": True}}


def test_topology_objects() -> None:
    assert PAYMENTS_EXCHANGE.name == "payments"
    assert PAYMENTS_QUEUE.name == "payments.new"
    assert PAYMENTS_QUEUE.arguments["x-dead-letter-exchange"] == "payments.dlx"
    assert PAYMENTS_DLX_EXCHANGE.name == "payments.dlx"
    assert PAYMENTS_DLQ.name == "payments.dlq"
