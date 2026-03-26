import asyncio
import logging
import random
from datetime import datetime, timezone

from faststream import FastStream
from faststream.rabbit import Channel, RabbitBroker, RabbitMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Payment, PaymentStatus
from app.db.session import AsyncSessionLocal
from app.messaging.topology import (
    PAYMENTS_DLX_EXCHANGE,
    PAYMENTS_EXCHANGE,
    PAYMENTS_QUEUE,
)
from app.schemas.events import PaymentCreatedEvent, PaymentWebhookPayload
from app.services.webhooks import send_webhook

logger = logging.getLogger(__name__)

broker = RabbitBroker(settings.rabbitmq_url, default_channel=Channel(prefetch_count=1))
app = FastStream(broker)


async def _load_payment(session: AsyncSession, payment_id):
    return await session.get(Payment, payment_id)


async def _simulate_gateway() -> PaymentStatus:
    await asyncio.sleep(random.uniform(2, 5))
    return PaymentStatus.SUCCEEDED if random.random() < 0.9 else PaymentStatus.FAILED


async def _build_webhook_payload(payment: Payment) -> PaymentWebhookPayload:
    return PaymentWebhookPayload(
        payment_id=payment.id,
        amount=payment.amount,
        currency=payment.currency,
        description=payment.description,
        metadata=payment.metadata_json,
        status=payment.status,
        created_at=payment.created_at,
        processed_at=payment.processed_at,
    )


async def _mark_failed_after_exhausted_retries(payment_id) -> None:
    async with AsyncSessionLocal() as session:
        payment = await _load_payment(session, payment_id)
        if payment is None:
            return
        if payment.status == PaymentStatus.PENDING:
            payment.status = PaymentStatus.FAILED
            payment.processed_at = datetime.now(timezone.utc)
            await session.commit()


async def _schedule_retry(
    event: PaymentCreatedEvent, attempt: int, error_text: str
) -> None:
    delay = settings.processing_retry_base_delay_seconds * (2 ** (attempt - 1))
    await asyncio.sleep(delay)
    await broker.publish(
        event.model_dump(mode="json"),
        exchange=PAYMENTS_EXCHANGE,
        routing_key=settings.payments_queue_name,
        headers={"x-attempt": attempt + 1, "x-error": error_text[:256]},
        persist=True,
        correlation_id=str(event.payment_id),
    )


async def _send_to_dlq(
    event: PaymentCreatedEvent, attempt: int, error_text: str
) -> None:
    await broker.publish(
        event.model_dump(mode="json"),
        exchange=PAYMENTS_DLX_EXCHANGE,
        routing_key=settings.payments_dlq_routing_key,
        headers={"x-attempt": attempt, "x-error": error_text[:256]},
        persist=True,
        correlation_id=str(event.payment_id),
    )


@broker.subscriber(PAYMENTS_QUEUE, PAYMENTS_EXCHANGE, no_ack=True)
async def process_payment(event: PaymentCreatedEvent, msg: RabbitMessage) -> None:
    attempt = int((msg.headers or {}).get("x-attempt", 1))

    try:
        async with AsyncSessionLocal() as session:
            payment = await _load_payment(session, event.payment_id)
            if payment is None:
                logger.warning("Payment %s not found, acking message", event.payment_id)
                await msg.ack()
                return

            if payment.status == PaymentStatus.PENDING:
                payment.status = await _simulate_gateway()
                payment.processed_at = datetime.now(timezone.utc)
                await session.commit()
                await session.refresh(payment)

            if payment.webhook_delivered_at is None:
                payload = await _build_webhook_payload(payment)
                await send_webhook(webhook_url=payment.webhook_url, payload=payload)
                payment.webhook_delivered_at = datetime.now(timezone.utc)
                await session.commit()

        await msg.ack()
    except Exception as exc:
        logger.exception(
            "Payment processing failed for payment_id=%s attempt=%s",
            event.payment_id,
            attempt,
        )
        try:
            if attempt >= settings.processing_retry_max_attempts:
                await _mark_failed_after_exhausted_retries(event.payment_id)
                await _send_to_dlq(event, attempt, str(exc))
                await msg.ack()
                return

            await _schedule_retry(event, attempt, str(exc))
            await msg.ack()
        except Exception:
            logger.exception(
                "Failed to reschedule or dead-letter payment_id=%s", event.payment_id
            )
            await msg.nack(requeue=True)
            raise
