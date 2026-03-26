from contextlib import asynccontextmanager

from fastapi import FastAPI
from faststream.rabbit import RabbitBroker

from app.api.routes.payments import router as payments_router
from app.config import settings
from app.services.outbox_relay import OutboxRelay


@asynccontextmanager
async def lifespan(_: FastAPI):
    broker = RabbitBroker(settings.rabbitmq_url)
    relay = OutboxRelay(broker)
    async with broker:
        await relay.start()
        try:
            yield
        finally:
            await relay.stop()


app = FastAPI(title="Async Payment Processing Service", lifespan=lifespan)
app.include_router(payments_router)


@app.get("/health")
async def healthcheck() -> dict[str, str]:
    return {"status": "ok"}
