import asyncio
import uuid
import pytest

from datetime import datetime, timezone
from unittest.mock import AsyncMock

from app.db.models import Outbox, OutboxStatus
from app.services import outbox_relay
from app.services.outbox_relay import OutboxRelay
from tests.conftest import FakeSession


def make_outbox() -> Outbox:
    row = Outbox(
        aggregate_type="payment",
        aggregate_id=uuid.uuid4(),
        topic="payments.new",
        payload={"payment_id": str(uuid.uuid4())},
        headers={"x-attempt": 1},
    )
    row.id = uuid.uuid4()
    row.status = OutboxStatus.PENDING
    row.attempts = 0
    row.created_at = datetime.now(timezone.utc)
    row.published_at = None
    row.last_error = None
    return row


@pytest.mark.asyncio
async def test_publish_batch_returns_zero_when_empty(monkeypatch) -> None:
    relay = OutboxRelay(broker=object())
    session = FakeSession(scalars_rows=[])
    monkeypatch.setattr(outbox_relay, "AsyncSessionLocal", lambda: session)

    published = await relay._publish_batch()

    assert published == 0


@pytest.mark.asyncio
async def test_publish_batch_marks_rows_as_published(monkeypatch) -> None:
    broker = type("Broker", (), {"publish": AsyncMock()})()
    relay = OutboxRelay(broker=broker)
    row = make_outbox()
    session = FakeSession(scalars_rows=[row])
    monkeypatch.setattr(outbox_relay, "AsyncSessionLocal", lambda: session)

    published = await relay._publish_batch()

    assert published == 1
    assert row.status == OutboxStatus.PUBLISHED
    assert row.published_at is not None
    assert row.last_error is None
    assert row.attempts == 1
    broker.publish.assert_awaited_once()


@pytest.mark.asyncio
async def test_publish_batch_records_error_and_raises(monkeypatch) -> None:
    broker = type(
        "Broker", (), {"publish": AsyncMock(side_effect=RuntimeError("publish failed"))}
    )()
    relay = OutboxRelay(broker=broker)
    row = make_outbox()
    session = FakeSession(scalars_rows=[row])
    monkeypatch.setattr(outbox_relay, "AsyncSessionLocal", lambda: session)

    with pytest.raises(RuntimeError, match="publish failed"):
        await relay._publish_batch()

    assert row.status == OutboxStatus.PENDING
    assert row.attempts == 1
    assert row.last_error == "publish failed"


@pytest.mark.asyncio
async def test_start_and_stop_cancel_background_task(monkeypatch) -> None:
    relay = OutboxRelay(broker=object())
    gate = asyncio.Event()

    async def fake_run():
        await gate.wait()

    monkeypatch.setattr(relay, "_run", fake_run)

    await relay.start()
    assert relay._task is not None
    await relay.stop()
    assert relay._stop_event.is_set()


@pytest.mark.asyncio
async def test_stop_without_started_task(monkeypatch) -> None:
    relay = OutboxRelay(broker=object())

    await relay.stop()

    assert relay._stop_event.is_set()


@pytest.mark.asyncio
async def test_run_continues_immediately_when_batch_published(monkeypatch) -> None:
    relay = OutboxRelay(broker=object())
    calls = {"count": 0}

    async def fake_publish_batch():
        calls["count"] += 1
        relay._stop_event.set()
        return 1

    wait_for = AsyncMock()
    monkeypatch.setattr(relay, "_publish_batch", fake_publish_batch)
    monkeypatch.setattr(outbox_relay.asyncio, "wait_for", wait_for)

    await relay._run()

    assert calls["count"] == 1
    wait_for.assert_not_called()


@pytest.mark.asyncio
async def test_run_waits_when_nothing_published(monkeypatch) -> None:
    relay = OutboxRelay(broker=object())

    async def fake_publish_batch():
        return 0

    async def fake_wait_for(_awaitable, timeout):
        relay._stop_event.set()
        _awaitable.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(relay, "_publish_batch", fake_publish_batch)
    monkeypatch.setattr(outbox_relay.asyncio, "wait_for", fake_wait_for)

    await relay._run()

    assert relay._stop_event.is_set()


@pytest.mark.asyncio
async def test_run_sleeps_on_unexpected_exception(monkeypatch) -> None:
    relay = OutboxRelay(broker=object())
    sleep = AsyncMock()

    async def fake_publish_batch():
        relay._stop_event.set()
        raise RuntimeError("boom")

    monkeypatch.setattr(relay, "_publish_batch", fake_publish_batch)
    monkeypatch.setattr(outbox_relay.asyncio, "sleep", sleep)

    await relay._run()

    sleep.assert_awaited_once_with(outbox_relay.settings.outbox_poll_interval_seconds)
