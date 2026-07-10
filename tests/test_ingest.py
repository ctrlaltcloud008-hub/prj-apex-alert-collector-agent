import hashlib
import json
import pathlib
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from alert_collector import __main__ as main_module
from alert_collector import memory, models, ports

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
AUTH = ("cm", "secret")


def _raw(name: str) -> str:
    return (FIXTURES / name).read_text()


def _load(name: str) -> dict:
    return json.loads(_raw(name))


@pytest.fixture
def repository() -> memory.InMemoryAlertRepository:
    return memory.InMemoryAlertRepository()


@pytest.fixture
def scheduler() -> memory.InMemoryCorrelationTaskScheduler:
    return memory.InMemoryCorrelationTaskScheduler()


@pytest.fixture
def publisher() -> memory.InMemoryEventPublisher:
    return memory.InMemoryEventPublisher()


@pytest.fixture
def client(
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
    publisher: memory.InMemoryEventPublisher,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    monkeypatch.setenv("WEBHOOK_USER", "cm")
    monkeypatch.setenv("WEBHOOK_PASS", "secret")
    main_module.app.dependency_overrides[main_module.get_repository] = lambda: (
        repository
    )
    main_module.app.dependency_overrides[main_module.get_scheduler] = lambda: scheduler
    main_module.app.dependency_overrides[main_module.get_publisher] = lambda: publisher
    yield TestClient(main_module.app)
    main_module.app.dependency_overrides.clear()


def test_first_open_notification_is_persisted_and_scheduled(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
    publisher: memory.InMemoryEventPublisher,
) -> None:
    raw_payload = _raw("open_alert.json")
    response = client.post(
        "/v1/alerts",
        content=raw_payload,
        headers={"Content-Type": "application/json"},
        auth=AUTH,
    )

    assert response.status_code == 200
    assert response.json()["status"] == "recorded"
    assert response.json()["classification"] == "PENDING"
    assert len(repository.records) == 1
    record = next(iter(repository.records.values()))
    assert record.service_name == "prj-apex-probe-service"
    assert record.error_code == "FFPROBE_TIMEOUT"
    assert record.severity is models.Severity.CRITICAL
    assert len(repository.notifications) == 1
    assert repository.notifications[0].raw_payload == raw_payload.encode()

    expected_fingerprint = hashlib.sha256(
        json.dumps(
            {
                "condition": "ffprobe_timeout_count > 0",
                "error_code": "FFPROBE_TIMEOUT",
                "policy": "probe-service-high-error-rate",
                "resource_type": "k8s_container",
                "service": "prj-apex-probe-service",
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    assert record.failure_fingerprint == expected_fingerprint

    assert len(scheduler.tasks) == 1
    task = next(iter(scheduler.tasks.values()))
    assert task.task_name == f"correlate-{record.alert_record_id}"
    assert task.alert_record_id == record.alert_record_id
    assert task.schedule_time == record.first_received_at + timedelta(seconds=70)
    assert len(publisher.events) == 1
    assert next(iter(publisher.events.values())).event_type == (
        "ALERT_NOTIFICATION_RECEIVED"
    )


def test_repeated_open_notification_uses_one_record_and_one_task(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
) -> None:
    first = client.post("/v1/alerts", json=_load("open_alert.json"), auth=AUTH)
    second = client.post("/v1/alerts", json=_load("open_alert.json"), auth=AUTH)

    assert first.status_code == second.status_code == 200
    assert first.json()["alert_record_id"] == second.json()["alert_record_id"]
    assert len(repository.records) == 1
    assert len(repository.notifications) == 2
    assert len(scheduler.tasks) == 1


def test_renotification_is_appended_without_another_task(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
) -> None:
    payload = _load("open_alert.json")
    client.post("/v1/alerts", json=payload, auth=AUTH)
    payload["incident"]["renotify"] = True
    response = client.post("/v1/alerts", json=payload, auth=AUTH)

    assert response.status_code == 200
    assert len(repository.records) == 1
    assert len(repository.notifications) == 2
    assert repository.notifications[-1].renotify is True
    assert len(scheduler.tasks) == 1


def test_close_notification_updates_existing_record(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
) -> None:
    client.post("/v1/alerts", json=_load("open_alert.json"), auth=AUTH)
    response = client.post("/v1/alerts", json=_load("closed_alert.json"), auth=AUTH)

    assert response.status_code == 200
    record = next(iter(repository.records.values()))
    assert record.monitoring_state is models.MonitoringState.CLOSED
    assert record.monitoring_closed_at is not None
    assert len(repository.notifications) == 2
    assert len(scheduler.tasks) == 1


def test_incident_first_observed_closed_is_self_resolved(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
) -> None:
    response = client.post("/v1/alerts", json=_load("closed_alert.json"), auth=AUTH)

    assert response.status_code == 200
    assert response.json()["classification"] == "SELF_RESOLVED"
    record = next(iter(repository.records.values()))
    assert record.classification is models.AlertClassification.SELF_RESOLVED
    assert scheduler.tasks == {}


def test_missing_auth_is_rejected_without_side_effects(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    publisher: memory.InMemoryEventPublisher,
) -> None:
    response = client.post("/v1/alerts", json=_load("open_alert.json"))

    assert response.status_code == 401
    assert repository.records == {}
    assert repository.rejections == []
    assert publisher.events == {}


def test_unknown_condition_is_recorded_as_unknown(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
) -> None:
    payload = _load("open_alert.json")
    payload["incident"]["condition_name"] = "some brand new signal"
    payload["incident"]["metric"]["type"] = "custom.googleapis.com/whatever"

    response = client.post("/v1/alerts", json=payload, auth=AUTH)

    assert response.status_code == 200
    assert next(iter(repository.records.values())).error_code == "UNKNOWN"


def test_policy_service_label_wins_over_resource_label(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
) -> None:
    payload = _load("open_alert.json")
    payload["incident"]["policy_user_labels"] = {
        "service_name": "prj-apex-upload-service"
    }
    payload["incident"]["metadata"]["user_labels"] = {}
    payload["incident"]["resource"]["labels"]["service_name"] = "upload-api"
    payload["incident"]["resource"]["labels"].pop("container_name", None)

    response = client.post("/v1/alerts", json=payload, auth=AUTH)

    assert response.status_code == 200
    assert (
        next(iter(repository.records.values())).service_name
        == "prj-apex-upload-service"
    )


def test_test_notification_is_quarantined_and_acknowledged(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
    publisher: memory.InMemoryEventPublisher,
) -> None:
    response = client.post(
        "/v1/alerts", json=_load("test_notification.json"), auth=AUTH
    )

    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert repository.records == {}
    assert len(repository.rejections) == 1
    assert scheduler.tasks == {}
    assert next(iter(publisher.events.values())).event_type == (
        "ALERT_NOTIFICATION_REJECTED"
    )


def test_non_json_body_is_quarantined(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
) -> None:
    response = client.post(
        "/v1/alerts",
        content="not-json",
        headers={"Content-Type": "application/json"},
        auth=AUTH,
    )

    assert response.status_code == 200
    assert response.json()["reason"] == "request body is not valid JSON"
    assert repository.rejections[0].raw_payload == b"not-json"


class FailingScheduler:
    async def schedule(self, task: models.CorrelationTask) -> None:
        del task
        raise ports.DownstreamUnavailableError("tasks unavailable")


class FailingPublisher:
    async def publish(self, event: models.CollectorEvent) -> None:
        del event
        raise ports.DownstreamUnavailableError("events unavailable")


def test_task_failure_returns_503_and_retry_finishes_same_task(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    scheduler: memory.InMemoryCorrelationTaskScheduler,
) -> None:
    main_module.app.dependency_overrides[main_module.get_scheduler] = FailingScheduler
    first = client.post("/v1/alerts", json=_load("open_alert.json"), auth=AUTH)

    assert first.status_code == 503
    assert len(repository.records) == 1
    assert next(iter(repository.records.values())).correlation_scheduled_at is None

    main_module.app.dependency_overrides[main_module.get_scheduler] = lambda: scheduler
    second = client.post("/v1/alerts", json=_load("open_alert.json"), auth=AUTH)

    assert second.status_code == 200
    assert len(repository.records) == 1
    assert len(scheduler.tasks) == 1


def test_event_failure_returns_503_and_keeps_outbox_pending(
    client: TestClient,
    repository: memory.InMemoryAlertRepository,
    publisher: memory.InMemoryEventPublisher,
) -> None:
    main_module.app.dependency_overrides[main_module.get_publisher] = FailingPublisher

    response = client.post("/v1/alerts", json=_load("open_alert.json"), auth=AUTH)

    assert response.status_code == 503
    assert len(repository.records) == 1
    assert repository.published_event_ids == set()

    main_module.app.dependency_overrides[main_module.get_publisher] = lambda: publisher
    retry = client.post("/v1/alerts", json=_load("open_alert.json"), auth=AUTH)

    assert retry.status_code == 200
    assert len(repository.records) == 1
    assert len(publisher.events) == 2
    assert repository.published_event_ids == set(repository.events)
