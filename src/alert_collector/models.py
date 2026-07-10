"""Collector domain types.

Persisted-row types and shared enums come from the Investigation Store library
(``investigation_store.models``) so the collector and the store share one
vocabulary. Only inbound Cloud Monitoring payloads and collector-local task
types are defined here.
"""

from datetime import datetime

import pydantic

# Persisted rows and shared domain enums are owned by the Investigation Store.
from investigation_store.models import (
    AlertClassification,
    AlertNotification,
    AlertRecord,
    DeliveryResult,
    MonitoringState,
    NormalizedAlert,
    RejectedAlertNotification,
    RejectionResult,
    Severity,
    StoreEvent,
)

__all__ = [
    "AlertClassification",
    "AlertNotification",
    "AlertRecord",
    "CloudMonitoringIncident",
    "CollectorEvent",
    "CorrelationTask",
    "DeliveryResult",
    "Metadata",
    "Metric",
    "MonitoringNotification",
    "MonitoringState",
    "NormalizedAlert",
    "RejectedAlertNotification",
    "RejectionResult",
    "Resource",
    "Severity",
    "StoreEvent",
]


class CollectorEvent(StoreEvent):
    """A store audit event emitted by the collector.

    Fixes the collector's actor so existing call sites need not pass it.
    """

    actor: str = "alert-collector"


class _Lenient(pydantic.BaseModel):
    """Inbound Cloud Monitoring objects tolerate additive schema changes."""

    model_config = pydantic.ConfigDict(extra="allow")


class Resource(_Lenient):
    type: str | None = None
    labels: dict[str, str] | None = None


class Metric(_Lenient):
    type: str | None = None
    labels: dict[str, str] | None = None


class Metadata(_Lenient):
    user_labels: dict[str, str] | None = None
    system_labels: dict[str, str] | None = None


class CloudMonitoringIncident(_Lenient):
    incident_id: str | None = None
    policy_name: str | None = None
    condition_name: str | None = None
    state: str | None = None
    started_at: int | None = None
    ended_at: int | None = None
    renotify: bool = False
    severity: str | None = None
    summary: str | None = None
    url: str | None = None
    resource: Resource | None = None
    metric: Metric | None = None
    metadata: Metadata | None = None
    policy_user_labels: dict[str, str] | None = None


class MonitoringNotification(_Lenient):
    version: str | None = None
    incident: CloudMonitoringIncident


class CorrelationTask(pydantic.BaseModel):
    alert_record_id: str
    task_name: str
    schedule_time: datetime
