import asyncio
import json
from datetime import UTC, datetime

from alert_collector import models
from alert_collector.gcp import CloudTasksCorrelationScheduler

# Alert Record persistence (row encoding, JSON objects, byte handling) moved to
# the Investigation Store library and is covered by its emulator-backed
# test_alert_repository suite. This module keeps the collector-owned Cloud Tasks
# adapter contract.


class FakeCloudTasksClient:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.timeouts: list[float | None] = []

    def queue_path(self, project: str, location: str, queue: str) -> str:
        return f"projects/{project}/locations/{location}/queues/{queue}"

    def task_path(
        self, project: str, location: str, queue: str, task: str
    ) -> str:
        return f"{self.queue_path(project, location, queue)}/tasks/{task}"

    async def create_task(
        self, request: dict, timeout: float | None = None
    ) -> None:
        self.requests.append(request)
        self.timeouts.append(timeout)


def test_cloud_task_contract_uses_stable_name_identity_and_oidc() -> None:
    fake = FakeCloudTasksClient()
    scheduler = object.__new__(CloudTasksCorrelationScheduler)
    scheduler._client = fake
    scheduler._project_id = "project"
    scheduler._location = "asia-south1"
    scheduler._queue = "alert-correlation"
    scheduler._correlator_url = "https://correlator.example/tasks/correlate"
    scheduler._correlator_audience = "https://correlator.example"
    scheduler._service_account_email = "tasks@example.iam.gserviceaccount.com"
    task = models.CorrelationTask(
        alert_record_id="a4b1a615-1354-4c38-ac92-03427b90c832",
        task_name="correlate-a4b1a615-1354-4c38-ac92-03427b90c832",
        schedule_time=datetime(2026, 6, 19, 10, 0, tzinfo=UTC),
    )

    asyncio.run(scheduler.schedule(task))

    request = fake.requests[0]
    assert fake.timeouts == [5.0]
    assert request["parent"] == (
        "projects/project/locations/asia-south1/queues/alert-correlation"
    )
    cloud_task = request["task"]
    assert cloud_task["name"].endswith(f"/tasks/{task.task_name}")
    http_request = cloud_task["http_request"]
    assert json.loads(http_request["body"]) == {
        "alert_record_id": task.alert_record_id
    }
    assert http_request["oidc_token"] == {
        "service_account_email": "tasks@example.iam.gserviceaccount.com",
        "audience": "https://correlator.example",
    }
