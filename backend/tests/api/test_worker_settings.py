"""The queue and worker settings: defaults, and a bad value that names itself."""

from __future__ import annotations

import pytest

from policy_atlas.api.settings import load_worker_settings, worker_settings_from_env

_NAMES = (
    "WORKER_MODE",
    "RUN_RESUME",
    "LEASE_SECONDS",
    "HEARTBEAT_SECONDS",
    "CLAIM_SCAN_SECONDS",
    "CLAIM_STREAK_SECONDS",
    "RUN_CEILING",
    "STEP_END_WRITE_WAIT_SECONDS",
    "RELEASE",
    "DRAIN_SECONDS",
)


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _NAMES:
        monkeypatch.delenv(name, raising=False)


def test_unset_settings_take_the_code_defaults() -> None:
    read = worker_settings_from_env(run_executor_max=3)
    assert read == {
        "worker_mode": "in_process",
        "worker_loop": True,
        "run_resume": False,
        "lease_seconds": 60.0,
        "heartbeat_seconds": 10.0,
        "claim_scan_seconds": 15.0,
        "claim_streak_seconds": 90.0,
        "run_ceiling": 3,
        "step_end_write_wait_seconds": 900.0,
        "release": 0,
        "drain_seconds": 300.0,
    }


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("WORKER_MODE", "thread"),
        ("RUN_RESUME", "yes"),
        ("LEASE_SECONDS", "-1"),
        ("RUN_CEILING", "0"),
        ("RELEASE", "x"),
        ("DRAIN_SECONDS", "never"),
    ],
)
def test_a_bad_value_stops_the_start_and_names_the_setting(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        worker_settings_from_env(run_executor_max=2)


def test_a_heartbeat_too_slow_for_the_lease_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEARTBEAT_SECONDS", "30")
    with pytest.raises(RuntimeError, match="HEARTBEAT_SECONDS"):
        worker_settings_from_env(run_executor_max=2)


def test_a_worker_starts_with_no_sign_in_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OIDC_ISSUER", "OIDC_CLIENT_ID", "APP_ORIGIN", "OIDC_JWKS_URL", "OIDC_JWKS_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/db")
    monkeypatch.setenv("WORKER_MODE", "service")
    settings = load_worker_settings()
    assert settings.worker_mode == "service"
    assert settings.database_url.endswith("/db")
