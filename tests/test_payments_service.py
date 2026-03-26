import uuid
import pytest

from decimal import Decimal
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db.models import Outbox, Payment, PaymentStatus
from app.schemas.payment import CreatePaymentRequest
from app.services.payments import create_payment, get_payment_by_id
from tests.conftest import FakeSession


@pytest.mark.asyncio
async def test_create_payment_creates_payment_and_outbox() -> None:
    session = FakeSession()
    payload = CreatePaymentRequest(
        amount=Decimal("1499.99"),
        currency="RUB",
        description="Оплата заказа",
        metadata={"order_id": 123},
        webhook_url="https://example.com/webhook",
    )

    payment, created = await create_payment(
        session=session, payload=payload, idempotency_key="idem-1"
    )

    assert created is True
    assert isinstance(payment, Payment)
    assert payment.idempotency_key == "idem-1"
    assert payment.status == PaymentStatus.PENDING
    assert session.begin_entered == 1
    assert len(session.added) == 2
    outbox = next(item for item in session.added if isinstance(item, Outbox))
    assert outbox.topic == settings.payments_queue_name
    assert outbox.aggregate_id == payment.id
    assert outbox.payload == {"payment_id": str(payment.id)}
    assert outbox.headers == {"x-attempt": 1}
    assert session.refreshed == [payment]


@pytest.mark.asyncio
async def test_create_payment_returns_existing_for_same_idempotency_key(
    payment_factory,
) -> None:
    existing = payment_factory(idempotency_key="idem-1")
    session = FakeSession(scalar_results=[existing])
    payload = CreatePaymentRequest(
        amount=Decimal("10.00"),
        currency="USD",
        description="duplicate",
        metadata={},
        webhook_url="https://example.com/webhook",
    )

    payment, created = await create_payment(
        session=session, payload=payload, idempotency_key="idem-1"
    )

    assert created is False
    assert payment is existing
    assert session.added == []
    assert session.refreshed == []


@pytest.mark.asyncio
async def test_create_payment_returns_existing_after_integrity_error(
    payment_factory,
) -> None:
    existing = payment_factory(idempotency_key="idem-1")
    err = IntegrityError("insert", {}, Exception("duplicate"))
    session = FakeSession(scalar_results=[None, existing], flush_error=err)
    payload = CreatePaymentRequest(
        amount=Decimal("10.00"),
        currency="EUR",
        description="integrity",
        metadata={},
        webhook_url="https://example.com/webhook",
    )

    payment, created = await create_payment(
        session=session, payload=payload, idempotency_key="idem-1"
    )

    assert created is False
    assert payment is existing
    assert session.rollbacks == 1


@pytest.mark.asyncio
async def test_create_payment_reraises_integrity_error_when_existing_missing() -> None:
    err = IntegrityError("insert", {}, Exception("duplicate"))
    session = FakeSession(scalar_results=[None, None], flush_error=err)
    payload = CreatePaymentRequest(
        amount=Decimal("10.00"),
        currency="EUR",
        description="integrity",
        metadata={},
        webhook_url="https://example.com/webhook",
    )

    with pytest.raises(IntegrityError):
        await create_payment(session=session, payload=payload, idempotency_key="idem-1")

    assert session.rollbacks == 1


@pytest.mark.asyncio
async def test_get_payment_by_id_returns_none_for_invalid_uuid() -> None:
    session = FakeSession()

    result = await get_payment_by_id(session=session, payment_id="not-a-uuid")

    assert result is None


@pytest.mark.asyncio
async def test_get_payment_by_id_fetches_payment(payment_factory) -> None:
    payment = payment_factory()
    session = FakeSession(get_results={payment.id: payment})

    result = await get_payment_by_id(session=session, payment_id=str(payment.id))

    assert result is payment


@pytest.mark.asyncio
async def test_payment_model_defaults(payment_factory) -> None:
    payment = payment_factory(status=PaymentStatus.PENDING)

    assert payment.amount == Decimal("100.00")
    assert payment.metadata_json == {"order_id": 1}
    assert payment.status == PaymentStatus.PENDING
    assert payment.webhook_delivered_at is None
    assert isinstance(uuid.UUID(str(payment.id)), uuid.UUID)
