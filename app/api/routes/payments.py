from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_api_key
from app.db.session import get_db_session
from app.schemas.payment import (
    CreatePaymentRequest,
    PaymentAcceptedResponse,
    PaymentDetailsResponse,
)
from app.services.payments import create_payment, get_payment_by_id

router = APIRouter(
    prefix="/api/v1/payments",
    tags=["payments"],
    dependencies=[Depends(require_api_key)],
)


@router.post(
    "", status_code=status.HTTP_202_ACCEPTED, response_model=PaymentAcceptedResponse
)
async def create_payment_endpoint(
    payload: CreatePaymentRequest,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    idempotency_key: str = Header(alias="Idempotency-Key"),
) -> PaymentAcceptedResponse:
    if not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )

    payment, created = await create_payment(
        session=session, payload=payload, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = status.HTTP_202_ACCEPTED

    return PaymentAcceptedResponse(
        payment_id=payment.id,
        status=payment.status,
        created_at=payment.created_at,
    )


@router.get("/{payment_id}", response_model=PaymentDetailsResponse)
async def get_payment_endpoint(
    payment_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> PaymentDetailsResponse:
    payment = await get_payment_by_id(session=session, payment_id=payment_id)
    if payment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found"
        )

    return PaymentDetailsResponse(
        payment_id=payment.id,
        amount=payment.amount,
        currency=payment.currency,
        description=payment.description,
        metadata=payment.metadata_json,
        status=payment.status,
        webhook_url=payment.webhook_url,
        created_at=payment.created_at,
        processed_at=payment.processed_at,
        webhook_delivered_at=payment.webhook_delivered_at,
    )
