CREATE TABLE SchemaMigrations (
  Version INT64 NOT NULL,
  Dirty BOOL NOT NULL,
) PRIMARY KEY(Version);

CREATE TABLE SchemaMigrationsHistory (
  Version INT64 NOT NULL,
  Dirty BOOL NOT NULL,
  Created TIMESTAMP NOT NULL OPTIONS (
    allow_commit_timestamp = true
  ),
  Modified TIMESTAMP NOT NULL OPTIONS (
    allow_commit_timestamp = true
  ),
) PRIMARY KEY(Version);

CREATE TABLE SchemaMigrationsLock (
  ID INT64,
  LockIdentifier STRING(200),
  Expiry TIMESTAMP,
) PRIMARY KEY(ID);

CREATE TABLE alert_records (
  alert_record_id STRING(36) NOT NULL,
  source STRING(32) NOT NULL,
  external_incident_id STRING(256) NOT NULL,
  alert_name STRING(256) NOT NULL,
  service_name STRING(128) NOT NULL,
  severity STRING(16) NOT NULL,
  condition_name STRING(256) NOT NULL,
  error_code STRING(128) NOT NULL,
  resource_type STRING(128) NOT NULL,
  failure_fingerprint STRING(64) NOT NULL,
  monitoring_state STRING(16) NOT NULL,
  classification STRING(24) NOT NULL,
  investigation_id STRING(36),
  monitoring_opened_at TIMESTAMP NOT NULL,
  monitoring_closed_at TIMESTAMP,
  first_received_at TIMESTAMP NOT NULL,
  last_received_at TIMESTAMP NOT NULL,
  labels JSON,
  correlation_due_at TIMESTAMP,
  correlation_scheduled_at TIMESTAMP,
  created_at TIMESTAMP NOT NULL,
  updated_at TIMESTAMP NOT NULL,
) PRIMARY KEY(alert_record_id), ROW DELETION POLICY (OLDER_THAN(created_at, INTERVAL 90 DAY));

CREATE INDEX idx_alert_correlation_window ON alert_records(classification, monitoring_opened_at);

CREATE UNIQUE INDEX idx_alert_external_identity ON alert_records(source, external_incident_id);

CREATE INDEX idx_alert_fingerprint ON alert_records(failure_fingerprint, classification);

CREATE TABLE alert_notifications (
  alert_record_id STRING(36) NOT NULL,
  notification_id STRING(36) NOT NULL,
  monitoring_state STRING(16),
  renotify BOOL NOT NULL,
  raw_payload BYTES(MAX) NOT NULL,
  payload_sha256 STRING(64) NOT NULL,
  received_at TIMESTAMP NOT NULL,
) PRIMARY KEY(alert_record_id, notification_id),
  INTERLEAVE IN PARENT alert_records ON DELETE CASCADE;

CREATE TABLE rejected_alert_notifications (
  rejection_id STRING(36) NOT NULL,
  payload_sha256 STRING(64) NOT NULL,
  raw_payload BYTES(MAX) NOT NULL,
  rejection_reason STRING(256) NOT NULL,
  received_at TIMESTAMP NOT NULL,
) PRIMARY KEY(rejection_id), ROW DELETION POLICY (OLDER_THAN(received_at, INTERVAL 90 DAY));

CREATE TABLE collector_outbox_events (
  event_id STRING(36) NOT NULL,
  alert_record_id STRING(36),
  event_type STRING(64) NOT NULL,
  payload JSON NOT NULL,
  status STRING(16) NOT NULL,
  created_at TIMESTAMP NOT NULL,
  published_at TIMESTAMP,
) PRIMARY KEY(event_id), ROW DELETION POLICY (OLDER_THAN(created_at, INTERVAL 90 DAY));

CREATE INDEX idx_collector_outbox_pending ON collector_outbox_events(status, created_at);
