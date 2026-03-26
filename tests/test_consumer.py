import uuid
import pytest

from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import AsyncMock

from app.db.models import Currency, PaymentStatus
from app.schemas.events import PaymentCreatedEvent, PaymentWebhookPayload
from app import consumer
from tests.conftest import FakeMessage, FakeSession


@pytest.mark.asyncio
async def test_simulate_gateway_success_and_failure(monkeypatch) -> None:
    sleep = AsyncMock()
    monkeypatch.setattr(consumer.asyncio, "sleep", sleep)
    monkeypatch.setattr(consumer.random, "uniform", lambda a, b: 2.5)
    monkeypatch.setattr(consumer.random, "random", lambda: 0.1)
    assert await consumer._simulate_gateway() == PaymentStatus.SUCCEEDED

    monkeypatch.setattr(consumer.random, "random", lambda: 0.95)
    assert await consumer._simulate_gateway() == PaymentStatus.FAILED
    assert sleep.await_count == 2


@pytest.mark.asyncio
async def test_build_webhook_payload(payment_factory) -> None:
    payment = payment_factory(
        status=PaymentStatus.SUCCEEDED, processed_at=datetime.now(timezone.utc)
    )

    payload = await consumer._build_webhook_payload(payment)

    assert payload == PaymentWebhookPayload(
        payment_id=payment.id,
        amount=payment.amount,
        currency=payment.currency,
        description=payment.description,
        metadata=payment.metadata_json,
        status=payment.status,
        created_at=payment.created_at,
        processed_at=payment.processed_at,
    )


@pytest.mark.asyncio
async def test_mark_failed_after_exhausted_retries_marks_pending(
    payment_factory, monkeypatch
) -> None:
    payment = payment_factory(status=PaymentStatus.PENDING)
    session = FakeSession(get_results={payment.id: payment})
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)

    await consumer._mark_failed_after_exhausted_retries(payment.id)

    assert payment.status == PaymentStatus.FAILED
    assert payment.processed_at is not None
    assert session.commits == 1


@pytest.mark.asyncio
async def test_mark_failed_after_exhausted_retries_skips_missing_payment(
    monkeypatch,
) -> None:
    session = FakeSession()
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)

    await consumer._mark_failed_after_exhausted_retries(uuid.uuid4())

    assert session.commits == 0


@pytest.mark.asyncio
async def test_mark_failed_after_exhausted_retries_skips_non_pending(
    payment_factory, monkeypatch
) -> None:
    payment = payment_factory(status=PaymentStatus.SUCCEEDED)
    session = FakeSession(get_results={payment.id: payment})
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)

    await consumer._mark_failed_after_exhausted_retries(payment.id)

    assert session.commits == 0
    assert payment.status == PaymentStatus.SUCCEEDED


@pytest.mark.asyncio
async def test_schedule_retry_publishes_with_incremented_attempt(monkeypatch) -> None:
    publish = AsyncMock()
    sleep = AsyncMock()
    monkeypatch.setattr(consumer.broker, "publish", publish)
    monkeypatch.setattr(consumer.asyncio, "sleep", sleep)
    event = PaymentCreatedEvent(payment_id=uuid.uuid4())

    await consumer._schedule_retry(event, attempt=2, error_text="x" * 300)

    sleep.assert_awaited_once_with(2.0)
    publish.assert_awaited_once()
    kwargs = publish.await_args.kwargs
    assert kwargs["routing_key"] == consumer.settings.payments_queue_name
    assert kwargs["headers"]["x-attempt"] == 3
    assert len(kwargs["headers"]["x-error"]) == 256


@pytest.mark.asyncio
async def test_send_to_dlq(monkeypatch) -> None:
    publish = AsyncMock()
    monkeypatch.setattr(consumer.broker, "publish", publish)
    event = PaymentCreatedEvent(payment_id=uuid.uuid4())

    await consumer._send_to_dlq(event, attempt=3, error_text="boom")

    kwargs = publish.await_args.kwargs
    assert kwargs["exchange"] == consumer.PAYMENTS_DLX_EXCHANGE
    assert kwargs["routing_key"] == consumer.settings.payments_dlq_routing_key
    assert kwargs["headers"] == {"x-attempt": 3, "x-error": "boom"}


@pytest.mark.asyncio
async def test_process_payment_acks_when_payment_missing(monkeypatch) -> None:
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: FakeSession())
    msg = FakeMessage()

    await consumer.process_payment(PaymentCreatedEvent(payment_id=uuid.uuid4()), msg)

    msg.ack.assert_awaited_once()
    msg.nack.assert_not_called()


@pytest.mark.asyncio
async def test_process_payment_success_path(payment_factory, monkeypatch) -> None:
    payment = payment_factory(status=PaymentStatus.PENDING)
    session = FakeSession(get_results={payment.id: payment})
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(
        consumer, "_simulate_gateway", AsyncMock(return_value=PaymentStatus.SUCCEEDED)
    )
    monkeypatch.setattr(consumer, "send_webhook", AsyncMock())
    msg = FakeMessage(headers={"x-attempt": 1})

    await consumer.process_payment(PaymentCreatedEvent(payment_id=payment.id), msg)

    assert payment.status == PaymentStatus.SUCCEEDED
    assert payment.processed_at is not None
    assert payment.webhook_delivered_at is not None
    assert session.commits == 2
    msg.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_payment_skips_gateway_for_already_processed_and_only_sends_webhook(
    payment_factory, monkeypatch
) -> None:
    processed_at = datetime.now(timezone.utc)
    payment = payment_factory(status=PaymentStatus.SUCCEEDED, processed_at=processed_at)
    session = FakeSession(get_results={payment.id: payment})
    simulate = AsyncMock()
    send_webhook = AsyncMock()
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(consumer, "_simulate_gateway", simulate)
    monkeypatch.setattr(consumer, "send_webhook", send_webhook)
    msg = FakeMessage()

    await consumer.process_payment(PaymentCreatedEvent(payment_id=payment.id), msg)

    simulate.assert_not_called()
    send_webhook.assert_awaited_once()
    assert session.commits == 1
    msg.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_payment_skips_webhook_when_already_delivered(
    payment_factory, monkeypatch
) -> None:
    delivered_at = datetime.now(timezone.utc)
    payment = payment_factory(
        status=PaymentStatus.SUCCEEDED,
        processed_at=delivered_at,
        webhook_delivered_at=delivered_at,
    )
    session = FakeSession(get_results={payment.id: payment})
    send_webhook = AsyncMock()
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(consumer, "send_webhook", send_webhook)
    msg = FakeMessage()

    await consumer.process_payment(PaymentCreatedEvent(payment_id=payment.id), msg)

    send_webhook.assert_not_called()
    assert session.commits == 0
    msg.ack.assert_awaited_once()


@pytest.mark.asyncio
async def test_process_payment_retries_when_processing_fails(
    payment_factory, monkeypatch
) -> None:
    payment = payment_factory(status=PaymentStatus.PENDING)
    session = FakeSession(get_results={payment.id: payment})
    schedule_retry = AsyncMock()
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(
        consumer, "_simulate_gateway", AsyncMock(side_effect=RuntimeError("boom"))
    )
    monkeypatch.setattr(consumer, "_schedule_retry", schedule_retry)
    monkeypatch.setattr(consumer, "_mark_failed_after_exhausted_retries", AsyncMock())
    monkeypatch.setattr(consumer, "_send_to_dlq", AsyncMock())
    msg = FakeMessage(headers={"x-attempt": 1})

    await consumer.process_payment(PaymentCreatedEvent(payment_id=payment.id), msg)

    schedule_retry.assert_awaited_once()
    msg.ack.assert_awaited_once()
    msg.nack.assert_not_called()


@pytest.mark.asyncio
async def test_process_payment_sends_to_dlq_after_max_attempts(
    payment_factory, monkeypatch
) -> None:
    payment = payment_factory(status=PaymentStatus.PENDING)
    session = FakeSession(get_results={payment.id: payment})
    mark_failed = AsyncMock()
    send_to_dlq = AsyncMock()
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(
        consumer, "_simulate_gateway", AsyncMock(side_effect=RuntimeError("boom"))
    )
    monkeypatch.setattr(consumer, "_mark_failed_after_exhausted_retries", mark_failed)
    monkeypatch.setattr(consumer, "_send_to_dlq", send_to_dlq)
    monkeypatch.setattr(consumer, "_schedule_retry", AsyncMock())
    msg = FakeMessage(
        headers={"x-attempt": consumer.settings.processing_retry_max_attempts}
    )

    await consumer.process_payment(PaymentCreatedEvent(payment_id=payment.id), msg)

    mark_failed.assert_awaited_once_with(payment.id)
    send_to_dlq.assert_awaited_once()
    msg.ack.assert_awaited_once()
    msg.nack.assert_not_called()


@pytest.mark.asyncio
async def test_process_payment_nacks_when_retry_scheduling_also_fails(
    payment_factory, monkeypatch
) -> None:
    payment = payment_factory(status=PaymentStatus.PENDING)
    session = FakeSession(get_results={payment.id: payment})
    monkeypatch.setattr(consumer, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(
        consumer, "_simulate_gateway", AsyncMock(side_effect=RuntimeError("boom"))
    )
    monkeypatch.setattr(
        consumer, "_schedule_retry", AsyncMock(side_effect=RuntimeError("retry failed"))
    )
    monkeypatch.setattr(consumer, "_mark_failed_after_exhausted_retries", AsyncMock())
    monkeypatch.setattr(consumer, "_send_to_dlq", AsyncMock())
    msg = FakeMessage(headers={"x-attempt": 1})

    with pytest.raises(RuntimeError, match="retry failed"):
        await consumer.process_payment(PaymentCreatedEvent(payment_id=payment.id), msg)

    msg.nack.assert_awaited_once_with(requeue=True)
    msg.ack.assert_not_called()


@pytest.mark.asyncio
async def test_load_payment(payment_factory) -> None:
    payment = payment_factory()
    session = FakeSession(get_results={payment.id: payment})

    result = await consumer._load_payment(session, payment.id)

    assert result is payment
