import pytest

from alert_collector.settings import Settings

_PRODUCTION_VARIABLES = [
    "GOOGLE_CLOUD_PROJECT",
    "SPANNER_PROJECT_ID",
    "SPANNER_INSTANCE_ID",
    "SPANNER_DATABASE_ID",
    "TASKS_PROJECT_ID",
    "TASKS_LOCATION",
    "CORRELATION_TASKS_QUEUE",
    "CORRELATOR_URL",
    "CORRELATOR_AUDIENCE",
    "TASKS_SERVICE_ACCOUNT",
    "EVENTS_PROJECT_ID",
    "INVESTIGATION_EVENTS_TOPIC",
]


def test_local_settings_need_no_cloud_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENV", "local")
    for name in _PRODUCTION_VARIABLES:
        monkeypatch.delenv(name, raising=False)

    settings = Settings.from_env()

    assert settings.use_gcp is False
    assert settings.correlation_delay_seconds == 70


def test_production_settings_fail_fast_when_configuration_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENV", "production")
    for name in _PRODUCTION_VARIABLES:
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(RuntimeError, match="SPANNER_PROJECT_ID"):
        Settings.from_env()
