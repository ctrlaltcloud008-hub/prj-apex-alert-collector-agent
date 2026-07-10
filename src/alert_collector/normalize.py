import hashlib
import json
import re
from datetime import UTC, datetime

from alert_collector import models

_ERROR_CODE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"oom(_kill(_count)?)?|oomkilled"), "OOM_KILL"),
    (re.compile(r"dlq(_message_count)?|dead.?letter"), "DLQ_MESSAGES_PRESENT"),
    (re.compile(r"pubsub.*backlog|backlog"), "PUBSUB_BACKLOG_OVERFLOW"),
    (re.compile(r"spanner.*latency"), "SPANNER_HIGH_LATENCY"),
    (re.compile(r"spanner.*error"), "SPANNER_HIGH_ERROR_RATE"),
    (re.compile(r"gcs.*error"), "GCS_HIGH_ERROR_RATE"),
    (re.compile(r"pod.*restart"), "POD_RESTART_LOOP"),
    (re.compile(r"hpa.*(unable|failure|scale)"), "HPA_SCALE_FAILURE"),
    (re.compile(r"ffprobe.*timeout"), "FFPROBE_TIMEOUT"),
    (re.compile(r"transcode.*(job.*failure|failure.*rate)"), "TRANSCODE_JOB_FAILURE"),
    (re.compile(r"error_rate"), "MSG_HANDLER_HIGH_ERROR_RATE"),
]

_CM_SEVERITY: dict[str, models.Severity] = {
    "critical": models.Severity.CRITICAL,
    "error": models.Severity.HIGH,
    "high": models.Severity.HIGH,
    "warning": models.Severity.MEDIUM,
    "medium": models.Severity.MEDIUM,
    "low": models.Severity.LOW,
    "no severity": models.Severity.LOW,
}


class InvalidNotificationError(ValueError):
    pass


def map_severity(cm_severity: str | None) -> models.Severity:
    if not cm_severity:
        return models.Severity.LOW
    return _CM_SEVERITY.get(cm_severity.strip().lower(), models.Severity.LOW)


def resolve_service_name(incident: models.CloudMonitoringIncident) -> str | None:
    resource_labels = incident.resource.labels if incident.resource else None
    metadata_labels = incident.metadata.user_labels if incident.metadata else None
    return (
        (incident.policy_user_labels or {}).get("service_name")
        or (metadata_labels or {}).get("service_name")
        or (resource_labels or {}).get("container_name")
        or (resource_labels or {}).get("service_name")
    )


def derive_error_code(
    condition_name: str,
    metric_type: str | None,
    labels: dict[str, str],
) -> str:
    if explicit := labels.get("error_code"):
        return explicit.strip().upper()
    metric_labels = " ".join(f"{key}={value}" for key, value in labels.items())
    needle = f"{condition_name} {metric_type or ''} {metric_labels}".lower()
    for pattern, code in _ERROR_CODE_RULES:
        if pattern.search(needle):
            return code
    return "UNKNOWN"


def failure_fingerprint(
    *,
    alert_name: str,
    condition_name: str,
    service_name: str,
    resource_type: str,
    error_code: str,
) -> str:
    normalized = {
        "condition": condition_name,
        "error_code": error_code,
        "policy": alert_name,
        "resource_type": resource_type,
        "service": service_name,
    }
    canonical = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _required(value: str | None, field: str, missing: list[str]) -> str:
    normalized = value.strip() if value else ""
    if not normalized:
        missing.append(field)
    return normalized


def normalize(notification: models.MonitoringNotification) -> models.NormalizedAlert:
    incident = notification.incident
    missing: list[str] = []
    external_incident_id = _required(incident.incident_id, "incident_id", missing)
    alert_name = _required(incident.policy_name, "policy_name", missing)
    condition_name = _required(incident.condition_name, "condition_name", missing)
    state_text = _required(incident.state, "state", missing).upper()
    resource_type = _required(
        incident.resource.type if incident.resource else None,
        "resource.type",
        missing,
    )
    service_name = resolve_service_name(incident)
    if not service_name:
        missing.append("service_name")
        service_name = ""
    if incident.started_at is None:
        missing.append("started_at")
    if state_text not in {state.value for state in models.MonitoringState}:
        missing.append("state(open|closed)")
    if missing:
        raise InvalidNotificationError(
            f"missing or invalid required fields: {', '.join(sorted(set(missing)))}"
        )

    resource_labels = incident.resource.labels if incident.resource else None
    metric_labels = incident.metric.labels if incident.metric else None
    metadata_labels = incident.metadata.user_labels if incident.metadata else None
    labels = {
        **(resource_labels or {}),
        **(metric_labels or {}),
        **(metadata_labels or {}),
        **(incident.policy_user_labels or {}),
    }
    error_code = derive_error_code(
        condition_name,
        incident.metric.type if incident.metric else None,
        labels,
    )
    monitoring_state = models.MonitoringState(state_text)
    opened_at = datetime.fromtimestamp(incident.started_at or 0, tz=UTC)
    closed_at = (
        datetime.fromtimestamp(incident.ended_at, tz=UTC)
        if incident.ended_at is not None
        else None
    )
    if monitoring_state is models.MonitoringState.CLOSED and closed_at is None:
        closed_at = opened_at

    return models.NormalizedAlert(
        external_incident_id=external_incident_id,
        alert_name=alert_name,
        service_name=service_name,
        severity=map_severity(incident.severity),
        condition_name=condition_name,
        error_code=error_code,
        resource_type=resource_type,
        failure_fingerprint=failure_fingerprint(
            alert_name=alert_name,
            condition_name=condition_name,
            service_name=service_name,
            resource_type=resource_type,
            error_code=error_code,
        ),
        monitoring_state=monitoring_state,
        monitoring_opened_at=opened_at,
        monitoring_closed_at=closed_at,
        renotify=incident.renotify,
        labels=labels,
    )
