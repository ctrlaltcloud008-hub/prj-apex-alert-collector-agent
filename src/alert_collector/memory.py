import asyncio
import hashlib
import uuid
from datetime import timedelta

from alert_collector import models

_EVENT_NAMESPACE = uuid.UUID("6866e182-4c4f-45db-a6d0-c5bb770af37c")


def _event_id(record_id: str) -> str:
    return str(uuid.uuid5(_EVENT_NAMESPACE, record_id))


class InMemoryAlertRepository:
    def __init__(self) -> None:
        self.records: dict[str, models.AlertRecord] = {}
        self.identity_index: dict[tuple[str, str], str] = {}
        self.notifications: list[models.AlertNotification] = []
        self.rejections: list[models.RejectedAlertNotification] = []
        self.events: dict[str, models.CollectorEvent] = {}
        self.published_event_ids: set[str] = set()
        self._lock = asyncio.Lock()

    async def record_delivery(
        self,
        alert: models.NormalizedAlert,
        raw_payload: bytes,
        received_at,
        correlation_delay_seconds: int,
    ) -> models.DeliveryResult:
        async with self._lock:
            identity = (alert.source, alert.external_incident_id)
            alert_record_id = self.identity_index.get(identity)
            if alert_record_id is None:
                alert_record_id = str(uuid.uuid4())
                classification = (
                    models.AlertClassification.SELF_RESOLVED
                    if alert.monitoring_state is models.MonitoringState.CLOSED
                    else models.AlertClassification.PENDING
                )
                due_at = (
                    received_at + timedelta(seconds=correlation_delay_seconds)
                    if classification is models.AlertClassification.PENDING
                    else None
                )
                record = models.AlertRecord(
                    alert_record_id=alert_record_id,
                    source=alert.source,
                    external_incident_id=alert.external_incident_id,
                    alert_name=alert.alert_name,
                    service_name=alert.service_name,
                    severity=alert.severity,
                    condition_name=alert.condition_name,
                    error_code=alert.error_code,
                    resource_type=alert.resource_type,
                    failure_fingerprint=alert.failure_fingerprint,
                    monitoring_state=alert.monitoring_state,
                    classification=classification,
                    monitoring_opened_at=alert.monitoring_opened_at,
                    monitoring_closed_at=alert.monitoring_closed_at,
                    first_received_at=received_at,
                    last_received_at=received_at,
                    labels=alert.labels,
                    correlation_due_at=due_at,
                    created_at=received_at,
                    updated_at=received_at,
                )
                self.records[alert_record_id] = record
                self.identity_index[identity] = alert_record_id
            else:
                record = self.records[alert_record_id]
                update = {
                    "last_received_at": received_at,
                    "updated_at": received_at,
                }
                if alert.monitoring_state is models.MonitoringState.CLOSED:
                    update.update(
                        monitoring_state=models.MonitoringState.CLOSED,
                        monitoring_closed_at=alert.monitoring_closed_at or received_at,
                    )
                record = record.model_copy(update=update)
                self.records[alert_record_id] = record

            notification_id = str(uuid.uuid4())
            notification = models.AlertNotification(
                alert_record_id=alert_record_id,
                notification_id=notification_id,
                monitoring_state=alert.monitoring_state,
                renotify=alert.renotify,
                raw_payload=raw_payload,
                payload_sha256=hashlib.sha256(raw_payload).hexdigest(),
                received_at=received_at,
            )
            self.notifications.append(notification)
            event = models.CollectorEvent(
                event_id=_event_id(notification_id),
                event_type="ALERT_NOTIFICATION_RECEIVED",
                occurred_at=received_at,
                alert_record_id=alert_record_id,
                external_incident_id=alert.external_incident_id,
                failure_fingerprint=alert.failure_fingerprint,
                payload={
                    "classification": record.classification.value,
                    "monitoring_state": alert.monitoring_state.value,
                    "renotify": alert.renotify,
                },
            )
            self.events[event.event_id] = event
            return models.DeliveryResult(
                alert_record=record.model_copy(deep=True),
                notification=notification,
                event=event,
                needs_correlation_task=(
                    record.classification is models.AlertClassification.PENDING
                    and record.correlation_scheduled_at is None
                ),
            )

    async def record_rejection(
        self,
        raw_payload: bytes,
        reason: str,
        received_at,
    ) -> models.RejectionResult:
        async with self._lock:
            rejection_id = str(uuid.uuid4())
            rejection = models.RejectedAlertNotification(
                rejection_id=rejection_id,
                payload_sha256=hashlib.sha256(raw_payload).hexdigest(),
                raw_payload=raw_payload,
                rejection_reason=reason,
                received_at=received_at,
            )
            self.rejections.append(rejection)
            event = models.CollectorEvent(
                event_id=_event_id(rejection_id),
                event_type="ALERT_NOTIFICATION_REJECTED",
                occurred_at=received_at,
                payload={"rejection_reason": reason},
            )
            self.events[event.event_id] = event
            return models.RejectionResult(rejection=rejection, event=event)

    async def mark_correlation_scheduled(
        self,
        alert_record_id: str,
        scheduled_at,
    ) -> None:
        async with self._lock:
            record = self.records[alert_record_id]
            self.records[alert_record_id] = record.model_copy(
                update={
                    "correlation_scheduled_at": scheduled_at,
                    "updated_at": scheduled_at,
                }
            )

    async def list_pending_events(
        self, limit: int = 100
    ) -> list[models.CollectorEvent]:
        async with self._lock:
            return [
                event.model_copy(deep=True)
                for event_id, event in self.events.items()
                if event_id not in self.published_event_ids
            ][:limit]

    async def mark_event_published(self, event_id: str, published_at) -> None:
        del published_at
        async with self._lock:
            self.published_event_ids.add(event_id)


class InMemoryCorrelationTaskScheduler:
    def __init__(self) -> None:
        self.tasks: dict[str, models.CorrelationTask] = {}

    async def schedule(self, task: models.CorrelationTask) -> None:
        self.tasks.setdefault(task.task_name, task)


class InMemoryEventPublisher:
    def __init__(self) -> None:
        self.events: dict[str, models.CollectorEvent] = {}

    async def publish(self, event: models.CollectorEvent) -> None:
        self.events.setdefault(event.event_id, event.model_copy(deep=True))
