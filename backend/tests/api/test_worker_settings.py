"""The queue and worker settings: defaults, and a bad value that names itself."""

from __future__ import annotations

import threading
from typing import Any, cast

import pytest
from sqlalchemy import create_engine

from policy_atlas.api.settings import load_worker_settings, worker_settings_from_env
from policy_atlas.runtime.process import WalkRuntime, build_worker
from policy_atlas.runtime.worker import WorkerConfig

_NAMES = (
    "RUN_EXECUTOR_MAX",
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
        ("HEARTBEAT_SECONDS", "0"),
        ("CLAIM_SCAN_SECONDS", "-2"),
        ("CLAIM_STREAK_SECONDS", "soon"),
        ("STEP_END_WRITE_WAIT_SECONDS", "inf"),
    ],
)
def test_a_bad_value_stops_the_start_and_names_the_setting(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match=name):
        worker_settings_from_env(run_executor_max=2)


def test_each_worker_setting_reaches_the_built_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    values = {
        "RUN_EXECUTOR_MAX": "3",
        "RUN_CEILING": "7",
        "LEASE_SECONDS": "200",
        "HEARTBEAT_SECONDS": "20",
        "CLAIM_SCAN_SECONDS": "5",
        "CLAIM_STREAK_SECONDS": "40",
        "RELEASE": "4",
        "DRAIN_SECONDS": "30",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    settings = load_worker_settings()
    engine = create_engine(settings.database_url)
    runtime = WalkRuntime(
        engine=engine, backends=cast(Any, None), stop_refresh=threading.Event()
    )
    try:
        built = build_worker(runtime, settings, kind="api", runs_walks=True)
        assert built.config == WorkerConfig(
            cap=3,
            ceiling=7,
            lease_s=200.0,
            heartbeat_s=20.0,
            scan_s=5.0,
            streak_s=40.0,
            release=4,
            drain_s=30.0,
        )
    finally:
        engine.dispose()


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
