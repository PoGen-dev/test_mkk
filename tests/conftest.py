import uuid
import pytest

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock
from httpx import ASGITransport, AsyncClient

from app.db.models import Currency, Payment, PaymentStatus


class FakeTransaction:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def __aenter__(self):
        self.session.begin_entered += 1
        if self.session.begin_error is not None:
            raise self.session.begin_error
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeSession:
    def __init__(
        self,
        *,
        scalar_results: list[Any] | None = None,
        get_results: dict[Any, Any] | None = None,
        flush_error: Exception | None = None,
        scalars_rows: list[Any] | None = None,
    ) -> None:
        self.scalar_results = list(scalar_results or [])
        self.get_results = dict(get_results or {})
        self.flush_error = flush_error
        self.scalars_rows = list(scalars_rows or [])
        self.begin_error: Exception | None = None
        self.begin_entered = 0
        self.added: list[Any] = []
        self.commits = 0
        self.rollbacks = 0
        self.refreshed: list[Any] = []
        self.scalar_calls = 0
        self.scalars_calls = 0
        self.closed = False

    def begin(self) -> FakeTransaction:
        return FakeTransaction(self)

    async def scalar(self, _stmt):
        self.scalar_calls += 1
        if self.scalar_results:
            return self.scalar_results.pop(0)
        return None

    async def scalars(self, _stmt):
        self.scalars_calls += 1

        class _Result:
            def __init__(self, rows: list[Any]) -> None:
                self._rows = rows

            def all(self) -> list[Any]:
                return self._rows

        return _Result(self.scalars_rows)

    async def get(self, _model, key):
        return self.get_results.get(key)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        if self.flush_error is not None:
            raise self.flush_error

        for obj in self.added:
            if isinstance(obj, Payment):
                if getattr(obj, "id", None) is None:
                    obj.id = uuid.uuid4()
                if getattr(obj, "created_at", None) is None:
                    obj.created_at = datetime.now(timezone.utc)
                if getattr(obj, "status", None) is None:
                    obj.status = PaymentStatus.PENDING

    async def refresh(self, obj: Any) -> None:
        self.refreshed.append(obj)
        if isinstance(obj, Payment) and getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(timezone.utc)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def close(self) -> None:
        self.closed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeMessage:
    def __init__(self, *, headers: dict[str, Any] | None = None) -> None:
        self.headers = headers or {}
        self.ack = AsyncMock()
        self.nack = AsyncMock()


@pytest.fixture
def payment_factory():
    def _factory(**overrides: Any) -> Payment:
        payment = Payment(
            amount=overrides.pop("amount", Decimal("100.00")),
            currency=overrides.pop("currency", Currency.RUB),
            description=overrides.pop("description", "Test payment"),
            metadata_json=overrides.pop("metadata_json", {"order_id": 1}),
            webhook_url=overrides.pop("webhook_url", "https://example.com/webhook"),
            idempotency_key=overrides.pop("idempotency_key", f"idem-{uuid.uuid4()}"),
        )
        payment.id = overrides.pop("id", uuid.uuid4())
        payment.status = overrides.pop("status", PaymentStatus.PENDING)
        payment.created_at = overrides.pop("created_at", datetime.now(timezone.utc))
        payment.processed_at = overrides.pop("processed_at", None)
        payment.webhook_delivered_at = overrides.pop("webhook_delivered_at", None)
        for key, value in overrides.items():
            setattr(payment, key, value)
        return payment

    return _factory


@pytest.fixture
async def async_client():
    from app.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client
