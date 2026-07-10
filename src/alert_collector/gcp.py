"""GCP adapters for the collector's non-Spanner boundaries.

Alert Record persistence now lives in the Investigation Store library
(``investigation_store.AlertRepository``); this module keeps only the Cloud
Tasks correlation scheduler and the Pub/Sub audit-event publisher.
"""

import asyncio
import json

from google.api_core import exceptions as google_exceptions
from google.cloud import pubsub_v1, tasks_v2
from google.protobuf import timestamp_pb2

from alert_collector import models, ports


class CloudTasksCorrelationScheduler:
    def __init__(
        self,
        *,
        project_id: str,
        location: str,
        queue: str,
        correlator_url: str,
        correlator_audience: str,
        service_account_email: str | None,
    ) -> None:
        self._client = tasks_v2.CloudTasksAsyncClient()
        self._project_id = project_id
        self._location = location
        self._queue = queue
        self._correlator_url = correlator_url
        self._correlator_audience = correlator_audience
        self._service_account_email = service_account_email

    async def schedule(self, task: models.CorrelationTask) -> None:
        parent = self._client.queue_path(
            self._project_id, self._location, self._queue
        )
        timestamp = timestamp_pb2.Timestamp()
        timestamp.FromDatetime(task.schedule_time)
        request: dict[str, object] = {
            "http_method": tasks_v2.HttpMethod.POST,
            "url": self._correlator_url,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(
                {"alert_record_id": task.alert_record_id},
                separators=(",", ":"),
            ).encode(),
        }
        if self._service_account_email:
            request["oidc_token"] = {
                "service_account_email": self._service_account_email,
                "audience": self._correlator_audience,
            }
        cloud_task = {
            "name": self._client.task_path(
                self._project_id,
                self._location,
                self._queue,
                task.task_name,
            ),
            "http_request": request,
            "schedule_time": timestamp,
        }
        try:
            await self._client.create_task(
                request={"parent": parent, "task": cloud_task}, timeout=5.0
            )
        except google_exceptions.AlreadyExists:
            return
        except Exception as exc:
            raise ports.DownstreamUnavailableError(
                f"failed to schedule correlation task: {exc}"
            ) from exc


class PubSubEventPublisher:
    def __init__(self, project_id: str, topic: str) -> None:
        self._client = pubsub_v1.PublisherClient()
        self._topic_path = self._client.topic_path(project_id, topic)

    async def publish(self, event: models.StoreEvent) -> None:
        payload = event.model_dump_json().encode()
        try:
            future = self._client.publish(
                self._topic_path,
                payload,
                event_id=event.event_id,
                event_type=event.event_type,
            )
            await asyncio.to_thread(future.result, timeout=5.0)
        except Exception as exc:
            raise ports.DownstreamUnavailableError(
                f"failed to publish audit event: {exc}"
            ) from exc
