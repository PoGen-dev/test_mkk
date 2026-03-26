from faststream.rabbit import ExchangeType, RabbitExchange, RabbitQueue

from app.config import settings

PAYMENTS_EXCHANGE = RabbitExchange(
    settings.payments_exchange_name,
    type=ExchangeType.DIRECT,
    durable=True,
)

PAYMENTS_QUEUE = RabbitQueue(
    settings.payments_queue_name,
    durable=True,
    routing_key=settings.payments_queue_name,
    arguments={
        "x-dead-letter-exchange": settings.payments_dlx_exchange_name,
        "x-dead-letter-routing-key": settings.payments_dlq_routing_key,
    },
)

PAYMENTS_DLX_EXCHANGE = RabbitExchange(
    settings.payments_dlx_exchange_name,
    type=ExchangeType.DIRECT,
    durable=True,
)

PAYMENTS_DLQ = RabbitQueue(
    settings.payments_dlq_queue_name,
    durable=True,
    routing_key=settings.payments_dlq_routing_key,
)
