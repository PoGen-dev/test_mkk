import logging

from fastapi import FastAPI, Request

app = FastAPI(title="Webhook mock")
logger = logging.getLogger(__name__)


@app.post("/webhooks/payment")
async def webhook_receiver(request: Request) -> dict:
    payload = await request.json()
    logger.info("Webhook received: %s", payload)
    return {"received": True, "payload": payload}
