import pytest

from unittest.mock import AsyncMock

from app.db.models import PaymentStatus
from app.schemas.events import PaymentWebhookPayload
from app.services import webhooks


@pytest.mark.asyncio
async def test_send_webhook_posts_payload(monkeypatch) -> None:
    response = type("Response", (), {"raise_for_status": lambda self: None})()

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            self.post = AsyncMock(return_value=response)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(webhooks.httpx, "AsyncClient", FakeClient)
    payload = PaymentWebhookPayload(
        payment_id="00000000-0000-0000-0000-000000000001",
        amount="10.00",
        currency="RUB",
        description="test",
        metadata={"a": 1},
        status=PaymentStatus.SUCCEEDED,
        created_at="2026-03-25T00:00:00Z",
        processed_at="2026-03-25T00:00:01Z",
    )

    await webhooks.send_webhook(
        webhook_url="https://example.com/webhook", payload=payload
    )


@pytest.mark.asyncio
async def test_send_webhook_propagates_http_errors(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self):
            raise RuntimeError("http error")

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            self.post = AsyncMock(return_value=FakeResponse())

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(webhooks.httpx, "AsyncClient", FakeClient)
    payload = PaymentWebhookPayload(
        payment_id="00000000-0000-0000-0000-000000000001",
        amount="10.00",
        currency="RUB",
        description="test",
        metadata={"a": 1},
        status=PaymentStatus.FAILED,
        created_at="2026-03-25T00:00:00Z",
        processed_at="2026-03-25T00:00:01Z",
    )

    with pytest.raises(RuntimeError, match="http error"):
        await webhooks.send_webhook(
            webhook_url="https://example.com/webhook", payload=payload
        )
