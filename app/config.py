from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_name: str = "payment-processing-service"
    api_key: str = "super-secret-api-key"

    database_url: str = "postgresql+asyncpg://payments:payments@postgres:5432/payments"
    rabbitmq_url: str = "amqp://payments:payments@rabbitmq:5672/"

    outbox_poll_interval_seconds: float = 1.0
    outbox_batch_size: int = 100

    processing_retry_max_attempts: int = 3
    processing_retry_base_delay_seconds: float = 1.0

    payments_exchange_name: str = "payments"
    payments_queue_name: str = "payments.new"
    payments_dlx_exchange_name: str = "payments.dlx"
    payments_dlq_queue_name: str = "payments.dlq"
    payments_dlq_routing_key: str = "payments.failed"


settings = Settings()
