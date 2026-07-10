import typing
from datetime import datetime

# The transient-failure signal is shared with the Investigation Store library so
# that a store repository error is caught by the same handlers as an adapter
# error and turned into a 503 (retry), not a 500.
from investigation_store import DownstreamUnavailableError

from alert_collector import models

__all__ = [
    "AlertRepository",
    "CorrelationTaskScheduler",
    "DownstreamUnavailableError",
    "EventPublisher",
]


class AlertRepository(typing.Protocol):
    async def record_delivery(
        self,
        alert: models.NormalizedAlert,
        raw_payload: bytes,
        received_at: datetime,
        correlation_delay_seconds: int,
    ) -> models.DeliveryResult: ...

    async def record_rejection(
        self,
        raw_payload: bytes,
        reason: str,
        received_at: datetime,
    ) -> models.RejectionResult: ...

    async def mark_correlation_scheduled(
        self,
        alert_record_id: str,
        scheduled_at: datetime,
    ) -> None: ...

    async def list_pending_events(
        self, limit: int = 100
    ) -> list[models.StoreEvent]: ...

    async def mark_event_published(
        self,
        event_id: str,
        published_at: datetime,
    ) -> None: ...


class CorrelationTaskScheduler(typing.Protocol):
    async def schedule(self, task: models.CorrelationTask) -> None: ...


class EventPublisher(typing.Protocol):
    async def publish(self, event: models.CollectorEvent) -> None: ...
