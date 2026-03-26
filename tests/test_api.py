import uuid
import pytest

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.api.routes.payments import router
from app.db.models import PaymentStatus
from app.schemas.payment import PaymentAcceptedResponse, PaymentDetailsResponse


@pytest.fixture
async def test_app_client(monkeypatch):
    from app.api.routes import payments as payments_routes
    from app.db.session import get_db_session

    app = FastAPI()
    app.include_router(router)

    async def override_db():
        yield object()

    app.dependency_overrides[get_db_session] = override_db

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client, payments_routes


@pytest.mark.asyncio
async def test_create_payment_endpoint_success(test_app_client) -> None:
    client, payments_routes = test_app_client
    payment_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    payments_routes.create_payment = AsyncMock(
        return_value=(
            type(
                "PaymentObj",
                (),
                {
                    "id": payment_id,
                    "status": PaymentStatus.PENDING,
                    "created_at": created_at,
                },
            )(),
            True,
        )
    )

    response = await client.post(
        "/api/v1/payments",
        headers={"X-API-Key": settings.api_key, "Idempotency-Key": "idem-1"},
        json={
            "amount": "1499.99",
            "currency": "RUB",
            "description": "Оплата заказа",
            "metadata": {"order_id": 123},
            "webhook_url": "https://example.com/webhook",
        },
    )

    assert response.status_code == 202
    assert response.json() == PaymentAcceptedResponse(
        payment_id=payment_id,
        status=PaymentStatus.PENDING,
        created_at=created_at,
    ).model_dump(mode="json")


@pytest.mark.asyncio
async def test_create_payment_endpoint_duplicate_and_blank_idempotency_key(
    test_app_client,
) -> None:
    client, payments_routes = test_app_client
    payment_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    payments_routes.create_payment = AsyncMock(
        return_value=(
            type(
                "PaymentObj",
                (),
                {
                    "id": payment_id,
                    "status": PaymentStatus.PENDING,
                    "created_at": created_at,
                },
            )(),
            False,
        )
    )

    duplicate = await client.post(
        "/api/v1/payments",
        headers={"X-API-Key": settings.api_key, "Idempotency-Key": "idem-1"},
        json={
            "amount": "1499.99",
            "currency": "RUB",
            "description": "Оплата заказа",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    missing = await client.post(
        "/api/v1/payments",
        headers={"X-API-Key": settings.api_key, "Idempotency-Key": "   "},
        json={
            "amount": "1499.99",
            "currency": "RUB",
            "description": "Оплата заказа",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )

    assert duplicate.status_code == 202
    assert missing.status_code == 400
    assert missing.json()["detail"] == "Idempotency-Key header is required"


@pytest.mark.asyncio
async def test_create_payment_endpoint_validation_and_auth_errors(
    test_app_client,
) -> None:
    client, _ = test_app_client

    unauthorized = await client.post(
        "/api/v1/payments",
        headers={"X-API-Key": "wrong", "Idempotency-Key": "idem-1"},
        json={
            "amount": "1499.99",
            "currency": "RUB",
            "description": "Оплата заказа",
            "metadata": {},
            "webhook_url": "https://example.com/webhook",
        },
    )
    invalid = await client.post(
        "/api/v1/payments",
        headers={"X-API-Key": settings.api_key, "Idempotency-Key": "idem-1"},
        json={
            "amount": "0",
            "currency": "RUB",
            "description": "",
            "metadata": {},
            "webhook_url": "not-a-url",
        },
    )

    assert unauthorized.status_code == 401
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_get_payment_endpoint_success(test_app_client) -> None:
    client, payments_routes = test_app_client
    payment_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    processed_at = datetime.now(timezone.utc)
    payments_routes.get_payment_by_id = AsyncMock(
        return_value=type(
            "PaymentObj",
            (),
            {
                "id": payment_id,
                "amount": Decimal("1499.99"),
                "currency": "USD",
                "description": "Оплата заказа",
                "metadata_json": {"order_id": 123},
                "status": PaymentStatus.SUCCEEDED,
                "webhook_url": "https://example.com/webhook",
                "created_at": created_at,
                "processed_at": processed_at,
                "webhook_delivered_at": processed_at,
            },
        )()
    )

    response = await client.get(
        f"/api/v1/payments/{payment_id}",
        headers={"X-API-Key": settings.api_key},
    )

    assert response.status_code == 200
    assert response.json() == PaymentDetailsResponse(
        payment_id=payment_id,
        amount=Decimal("1499.99"),
        currency="USD",
        description="Оплата заказа",
        metadata={"order_id": 123},
        status=PaymentStatus.SUCCEEDED,
        webhook_url="https://example.com/webhook",
        created_at=created_at,
        processed_at=processed_at,
        webhook_delivered_at=processed_at,
    ).model_dump(mode="json")


@pytest.mark.asyncio
async def test_get_payment_endpoint_not_found(test_app_client) -> None:
    client, payments_routes = test_app_client
    payments_routes.get_payment_by_id = AsyncMock(return_value=None)

    response = await client.get(
        "/api/v1/payments/not-found",
        headers={"X-API-Key": settings.api_key},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Payment not found"
