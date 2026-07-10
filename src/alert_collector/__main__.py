import json
import logging
import os
import secrets
from datetime import UTC, datetime
from typing import Annotated

import fastapi
import pydantic
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from alert_collector import logging_setup, memory, models, ports
from alert_collector.normalize import InvalidNotificationError, normalize
from alert_collector.settings import Settings

logging_setup.setup_logging()
log = logging.getLogger("alert_collector.ingest")
app = fastapi.FastAPI(title="prj-apex-alert-collector")

_settings = Settings.from_env()
_security = HTTPBasic()

if _settings.use_gcp:
    from investigation_store import AlertRepository

    from alert_collector.gcp import (
        CloudTasksCorrelationScheduler,
        PubSubEventPublisher,
    )

    _repository: ports.AlertRepository = AlertRepository(
        project_id=_settings.spanner_project_id or "",
        instance_id=_settings.spanner_instance_id or "",
        database_id=_settings.spanner_database_id or "",
    )
    _scheduler: ports.CorrelationTaskScheduler = CloudTasksCorrelationScheduler(
        project_id=_settings.tasks_project_id or "",
        location=_settings.tasks_location or "",
        queue=_settings.tasks_queue or "",
        correlator_url=_settings.correlator_url or "",
        correlator_audience=_settings.correlator_audience or "",
        service_account_email=_settings.tasks_service_account,
    )
    _publisher: ports.EventPublisher = PubSubEventPublisher(
        project_id=_settings.events_project_id or "",
        topic=_settings.events_topic or "",
    )
else:
    _repository = memory.InMemoryAlertRepository()
    _scheduler = memory.InMemoryCorrelationTaskScheduler()
    _publisher = memory.InMemoryEventPublisher()


def get_repository() -> ports.AlertRepository:
    return _repository


def get_scheduler() -> ports.CorrelationTaskScheduler:
    return _scheduler


def get_publisher() -> ports.EventPublisher:
    return _publisher


def get_settings() -> Settings:
    return _settings


def verify_webhook(
    credentials: Annotated[HTTPBasicCredentials, fastapi.Depends(_security)],
) -> None:
    expected_user = os.getenv("WEBHOOK_USER", "")
    expected_pass = os.getenv("WEBHOOK_PASS", "")
    user_ok = secrets.compare_digest(credentials.username, expected_user)
    pass_ok = secrets.compare_digest(credentials.password, expected_pass)
    if not (expected_user and expected_pass and user_ok and pass_ok):
        raise fastapi.HTTPException(
            status_code=401,
            detail="invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )


async def _publish_pending_events(
    repository: ports.AlertRepository,
    publisher: ports.EventPublisher,
) -> None:
    while events := await repository.list_pending_events(limit=100):
        for event in events:
            await publisher.publish(event)
            await repository.mark_event_published(event.event_id, datetime.now(tz=UTC))
        if len(events) < 100:
            return


async def _reject(
    *,
    raw_payload: bytes,
    reason: str,
    received_at: datetime,
    repository: ports.AlertRepository,
    publisher: ports.EventPublisher,
) -> dict[str, str]:
    await repository.record_rejection(raw_payload, reason, received_at)
    await _publish_pending_events(repository, publisher)
    log.warning("rejected monitoring notification: %s", reason)
    return {"status": "rejected", "reason": reason}


@app.post(
    "/v1/alerts",
    status_code=200,
    dependencies=[fastapi.Depends(verify_webhook)],
)
async def ingest_alert(
    request: fastapi.Request,
    repository: Annotated[ports.AlertRepository, fastapi.Depends(get_repository)],
    scheduler: Annotated[
        ports.CorrelationTaskScheduler, fastapi.Depends(get_scheduler)
    ],
    publisher: Annotated[ports.EventPublisher, fastapi.Depends(get_publisher)],
    settings: Annotated[Settings, fastapi.Depends(get_settings)],
) -> dict[str, str]:
    received_at = datetime.now(tz=UTC)
    raw_payload = await request.body()

    try:
        payload = json.loads(raw_payload)
        notification = models.MonitoringNotification.model_validate(payload)
        alert = normalize(notification)
    except json.JSONDecodeError:
        reason = "request body is not valid JSON"
        try:
            return await _reject(
                raw_payload=raw_payload,
                reason=reason,
                received_at=received_at,
                repository=repository,
                publisher=publisher,
            )
        except ports.DownstreamUnavailableError as exc:
            raise fastapi.HTTPException(status_code=503, detail=str(exc)) from exc
    except pydantic.ValidationError:
        reason = "request body is not a Cloud Monitoring notification"
        try:
            return await _reject(
                raw_payload=raw_payload,
                reason=reason,
                received_at=received_at,
                repository=repository,
                publisher=publisher,
            )
        except ports.DownstreamUnavailableError as exc:
            raise fastapi.HTTPException(status_code=503, detail=str(exc)) from exc
    except InvalidNotificationError as exc:
        try:
            return await _reject(
                raw_payload=raw_payload,
                reason=str(exc),
                received_at=received_at,
                repository=repository,
                publisher=publisher,
            )
        except ports.DownstreamUnavailableError as downstream_exc:
            raise fastapi.HTTPException(
                status_code=503, detail=str(downstream_exc)
            ) from downstream_exc

    try:
        result = await repository.record_delivery(
            alert,
            raw_payload,
            received_at,
            settings.correlation_delay_seconds,
        )
        if result.needs_correlation_task:
            due_at = result.alert_record.correlation_due_at
            if due_at is None:
                raise RuntimeError("pending Alert Record has no correlation due time")
            await scheduler.schedule(
                models.CorrelationTask(
                    alert_record_id=result.alert_record.alert_record_id,
                    task_name=f"correlate-{result.alert_record.alert_record_id}",
                    schedule_time=due_at,
                )
            )
            await repository.mark_correlation_scheduled(
                result.alert_record.alert_record_id,
                datetime.now(tz=UTC),
            )
        await _publish_pending_events(repository, publisher)
    except ports.DownstreamUnavailableError as exc:
        raise fastapi.HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "status": "recorded",
        "alert_record_id": result.alert_record.alert_record_id,
        "classification": result.alert_record.classification.value,
    }


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "mode": "gcp" if _settings.use_gcp else "local"}
