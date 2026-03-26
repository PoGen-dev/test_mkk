from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Outbox, Payment
from app.schemas.events import PaymentCreatedEvent
from app.schemas.payment import CreatePaymentRequest


async def create_payment(
    *,
    session: AsyncSession,
    payload: CreatePaymentRequest,
    idempotency_key: str,
) -> tuple[Payment, bool]:
    payment = Payment(
        amount=payload.amount,
        currency=payload.currency,
        description=payload.description,
        metadata_json=payload.metadata,
        webhook_url=str(payload.webhook_url),
        idempotency_key=idempotency_key,
    )

    try:
        async with session.begin():
            existing = await session.scalar(
                select(Payment).where(Payment.idempotency_key == idempotency_key)
            )
            if existing is not None:
                return existing, False

            session.add(payment)
            await session.flush()

            outbox_event = Outbox(
                aggregate_type="payment",
                aggregate_id=payment.id,
                topic=settings.payments_queue_name,
                payload=PaymentCreatedEvent(payment_id=payment.id).model_dump(
                    mode="json"
                ),
                headers={"x-attempt": 1},
            )
            session.add(outbox_event)
    except IntegrityError:
        await session.rollback()
        existing = await session.scalar(
            select(Payment).where(Payment.idempotency_key == idempotency_key)
        )
        if existing is None:
            raise
        return existing, False

    await session.refresh(payment)
    return payment, True


async def get_payment_by_id(
    *, session: AsyncSession, payment_id: str
) -> Payment | None:
    try:
        payment_uuid = UUID(payment_id)
    except ValueError:
        return None

    return await session.get(Payment, payment_uuid)
