import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.config import settings
from app.db.models import Outbox, OutboxStatus
from app.db.session import AsyncSessionLocal
from app.messaging.topology import PAYMENTS_EXCHANGE

logger = logging.getLogger(__name__)


class OutboxRelay:
    def __init__(self, broker) -> None:
        self._broker = broker
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="outbox-relay")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                published = await self._publish_batch()
                if published == 0:
                    await asyncio.wait_for(
                        self._stop_event.wait(),
                        timeout=settings.outbox_poll_interval_seconds,
                    )
            except asyncio.TimeoutError:
                continue
            except Exception:
                logger.exception("Outbox relay iteration failed")
                await asyncio.sleep(settings.outbox_poll_interval_seconds)

    async def _publish_batch(self) -> int:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                stmt = (
                    select(Outbox)
                    .where(Outbox.status == OutboxStatus.PENDING)
                    .order_by(Outbox.created_at)
                    .limit(settings.outbox_batch_size)
                    .with_for_update(skip_locked=True)
                )
                rows = list((await session.scalars(stmt)).all())
                if not rows:
                    return 0

                for row in rows:
                    try:
                        await self._broker.publish(
                            row.payload,
                            exchange=PAYMENTS_EXCHANGE,
                            routing_key=row.topic,
                            headers=row.headers,
                            persist=True,
                            message_id=str(row.id),
                            correlation_id=str(row.aggregate_id),
                        )
                        row.status = OutboxStatus.PUBLISHED
                        row.published_at = datetime.now(timezone.utc)
                        row.last_error = None
                    except Exception as exc:
                        row.attempts += 1
                        row.last_error = str(exc)
                        logger.exception("Failed to publish outbox event %s", row.id)
                        raise
                    else:
                        row.attempts += 1

                return len(rows)
