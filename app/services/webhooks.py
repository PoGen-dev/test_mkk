import httpx

from app.schemas.events import PaymentWebhookPayload


async def send_webhook(*, webhook_url: str, payload: PaymentWebhookPayload) -> None:
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(webhook_url, json=payload.model_dump(mode="json"))
        response.raise_for_status()
