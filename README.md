# prj-apex-alert-collector

Public Cloud Monitoring webhook ingress for the Apex Investigator. The Collector records
Monitoring Incidents durably and schedules new open alerts for the separate Alert
Correlator after 70 seconds. It does not deduplicate, correlate, or create Investigations.

## Behavior

`POST /v1/alerts` uses HTTP Basic authentication and accepts Cloud Monitoring schema 1.2.

- First valid open notification: create an Alert Record, preserve the exact delivery,
  publish an audit event, and schedule correlation.
- Retry or renotification: append a notification to the same Alert Record without another
  task.
- Close notification: update the existing Alert Record.
- Incident first observed closed: record it as `SELF_RESOLVED` without scheduling.
- Permanently invalid authenticated payload: quarantine it, publish a rejection event,
  and return `200`.
- Transient Spanner, Cloud Tasks, or Pub/Sub failure: return `503` for retry.

`GET /healthz` reports liveness and whether local or GCP adapters are active.

## Local Development

```sh
just sync
just check
```

Tests set `ENV=local` and use injected in-memory adapters. They never contact GCP.

Run the API locally:

```sh
ENV=local WEBHOOK_USER=cm WEBHOOK_PASS=secret \
  uv run uvicorn alert_collector.__main__:app --port 8094
```

## Schema Migrations

Collector-owned Spanner DDL lives under `schema/migrations` and is managed with Wrench.

```sh
# Validate all migrations against a disposable Dockerized Spanner emulator.
just migrate-check

# Apply to an emulator already listening on localhost:9010.
just migrate-local

# Apply to the configured database.
SPANNER_INSTANCE_ID=apex-spanner-instance \
SPANNER_DATABASE_ID=prj-apex-investigator \
  just migrate-up

# Create the next migration.
just migrate-create add-example
```

Wrench owns the `SchemaMigrations` table declared in `schema/schema.sql`.

## Production Configuration

Required outside `ENV=local` or `ENV=test`:

| Variable | Purpose |
|---|---|
| `GOOGLE_CLOUD_PROJECT` / `SPANNER_PROJECT_ID` | Investigator project |
| `SPANNER_INSTANCE_ID` | Spanner instance |
| `SPANNER_DATABASE_ID` | Investigator database |
| `TASKS_PROJECT_ID` | Cloud Tasks project |
| `TASKS_LOCATION` | Cloud Tasks region |
| `CORRELATION_TASKS_QUEUE` | Delayed correlation queue |
| `CORRELATOR_URL` | Private Correlator task endpoint |
| `CORRELATOR_AUDIENCE` | Correlator Cloud Run service URL used as OIDC audience |
| `TASKS_SERVICE_ACCOUNT` | OIDC identity used by Cloud Tasks |
| `EVENTS_PROJECT_ID` | Audit Pub/Sub project |
| `INVESTIGATION_EVENTS_TOPIC` | Audit event topic |
| `WEBHOOK_USER` | Cloud Monitoring Basic Auth username |
| `WEBHOOK_PASS` | Password mounted from Secret Manager |
| `CORRELATION_DELAY_SECONDS` | Delay before correlation; defaults to `70` |

The Cloud Run service remains publicly reachable because Cloud Monitoring sends the
webhook, but the application rejects requests without valid Basic Auth credentials.
Internal correlation tasks use a service-account OIDC token.

## Verification

```sh
just check
just migrate-check
just build
```
