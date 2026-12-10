"""Environment-parsing tests for `policy_atlas.api.settings` (pin 9, task 026 C.3).

The DB pool settings (`db_pool_size`/`db_max_overflow`) are parsed here; their
threading into the lifespan's `create_engine` call is covered by the last test
in this file, which drives the real lifespan through `TestClient`.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine as real_create_engine
from sqlalchemy.engine import Engine

import policy_atlas.core.db as db_module
from policy_atlas.api.app import create_app
from policy_atlas.api.dev_issuer import init
from policy_atlas.api.settings import Settings, load_settings


def _set_required_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the minimum environment `load_settings` needs to succeed."""
    monkeypatch.setenv("OIDC_ISSUER", "http://dev-issuer.local")
    monkeypatch.setenv("OIDC_CLIENT_ID", "settings-test")
    monkeypatch.setenv("APP_ORIGIN", "http://app.example.test")
    monkeypatch.setenv("DATABASE_URL", os.environ["DATABASE_URL"])
    monkeypatch.setenv("OIDC_JWKS_URL", "https://dev-issuer.local/jwks")
    monkeypatch.delenv("OIDC_JWKS_PATH", raising=False)
    monkeypatch.setenv("PUBLIC_SITE_URL", "https://app.example.test")


def test_db_pool_settings_default_to_five_and_ten(monkeypatch: pytest.MonkeyPatch) -> None:
    """Absent `DB_POOL_SIZE`/`DB_MAX_OVERFLOW` fall back to the documented defaults."""
    _set_required_env(monkeypatch)
    monkeypatch.delenv("DB_POOL_SIZE", raising=False)
    monkeypatch.delenv("DB_MAX_OVERFLOW", raising=False)

    settings = load_settings()

    assert settings.db_pool_size == 5
    assert settings.db_max_overflow == 10


def test_db_pool_settings_honor_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """`DB_POOL_SIZE`/`DB_MAX_OVERFLOW` override the defaults when set."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv("DB_POOL_SIZE", "15")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "10")

    settings = load_settings()

    assert settings.db_pool_size == 15
    assert settings.db_max_overflow == 10


@pytest.mark.parametrize("value", [None, "", " , "])
def test_with_no_features_configured_only_evidence_search_is_on(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    """An unset or empty `POLICY_ATLAS_FEATURES_ON` never opens a newer feature."""
    _set_required_env(monkeypatch)
    if value is None:
        monkeypatch.delenv("POLICY_ATLAS_FEATURES_ON", raising=False)
    else:
        monkeypatch.setenv("POLICY_ATLAS_FEATURES_ON", value)

    assert load_settings().features_on == frozenset({"evidence_search"})


def test_the_features_on_list_is_read_comma_separated(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("POLICY_ATLAS_FEATURES_ON", "evidence_search, theory_of_change")

    assert load_settings().features_on == frozenset({"evidence_search", "theory_of_change"})


def test_an_unknown_feature_key_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("POLICY_ATLAS_FEATURES_ON", "evidence_search,mapping_stakeholders")

    with pytest.raises(RuntimeError, match="mapping_stakeholders"):
        load_settings()


@pytest.mark.parametrize(
    ("value", "elements"),
    [
        (None, frozenset()),
        ("", frozenset()),
        ("citation_flag", frozenset({"citation_flag"})),
        (" onboarding , problem_report,", frozenset({"onboarding", "problem_report"})),
    ],
)
def test_the_feedback_setting_is_a_list_of_element_names(
    monkeypatch: pytest.MonkeyPatch, value: str | None, elements: frozenset[str]
) -> None:
    """`POLICY_ATLAS_FEEDBACK`: every element is off unless the list names it."""
    _set_required_env(monkeypatch)
    if value is None:
        monkeypatch.delenv("POLICY_ATLAS_FEEDBACK", raising=False)
    else:
        monkeypatch.setenv("POLICY_ATLAS_FEEDBACK", value)

    assert load_settings().feedback_elements == elements


def test_an_unknown_feedback_element_fails_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """A spelling mistake must not leave an element silently off."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv("POLICY_ATLAS_FEEDBACK", "citation_flag,thumbs")

    with pytest.raises(RuntimeError, match="unknown elements \\['thumbs'\\]"):
        load_settings()


def test_the_follow_up_settings_default_to_three_weeks_and_no_release_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset, and as the deploy sends them: an empty release date opens nothing."""
    _set_required_env(monkeypatch)
    for name in ("DELAY_DAYS", "WINDOW_DAYS"):
        monkeypatch.delenv(f"POLICY_ATLAS_FOLLOW_UP_{name}", raising=False)
    monkeypatch.setenv("POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE", "")

    settings = load_settings()

    assert (settings.follow_up_delay_days, settings.follow_up_window_days) == (21, 60)
    assert settings.follow_up_release_date is None


def test_the_follow_up_settings_are_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Staging sets the delay to 0, so that a new output is due at once."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv("POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS", "0")
    monkeypatch.setenv("POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS", "7")
    monkeypatch.setenv("POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE", "2027-01-12")

    settings = load_settings()

    assert (settings.follow_up_delay_days, settings.follow_up_window_days) == (0, 7)
    assert settings.follow_up_release_date == date(2027, 1, 12)


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("WINDOW_DAYS", "21", "WINDOW_DAYS must be more than"),
        ("DELAY_DAYS", "-1", "DELAY_DAYS must be a non-negative integer"),
        ("RELEASE_DATE", "12 January", "RELEASE_DATE must be an ISO date"),
    ],
)
def test_a_wrong_follow_up_setting_fails_at_startup(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str, message: str
) -> None:
    """A window that never opens, or a date that cannot be read, must not start."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv(f"POLICY_ATLAS_FOLLOW_UP_{name}", value)

    with pytest.raises(RuntimeError, match=message):
        load_settings()


@pytest.mark.parametrize(("value", "version"), [(None, None), ("", None), ("v3.2.0", "v3.2.0")])
def test_the_version_setting_is_optional(
    monkeypatch: pytest.MonkeyPatch, value: str | None, version: str | None
) -> None:
    """`POLICY_ATLAS_VERSION` is stored on feedback events; blank means unknown."""
    _set_required_env(monkeypatch)
    if value is None:
        monkeypatch.delenv("POLICY_ATLAS_VERSION", raising=False)
    else:
        monkeypatch.setenv("POLICY_ATLAS_VERSION", value)

    assert load_settings().pa_version == version


def test_db_pool_size_zero_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """`DB_POOL_SIZE` must be a positive integer — a zero-sized pool is nonsensical."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv("DB_POOL_SIZE", "0")

    with pytest.raises(RuntimeError, match="DB_POOL_SIZE must be a positive integer"):
        load_settings()


def test_db_max_overflow_zero_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    """`DB_MAX_OVERFLOW=0` disables overflow but is a valid, documented value."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv("DB_MAX_OVERFLOW", "0")

    settings = load_settings()

    assert settings.db_max_overflow == 0


def test_db_max_overflow_negative_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """`DB_MAX_OVERFLOW` rejects negative values via the non-negative helper."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv("DB_MAX_OVERFLOW", "-1")

    with pytest.raises(RuntimeError, match="DB_MAX_OVERFLOW must be a non-negative integer"):
        load_settings()


@pytest.mark.parametrize(
    ("value", "expected"), [(None, "api"), ("api", "api"), ("ops", "ops")]
)
def test_service_role_defaults_to_api_and_accepts_ops(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: str
) -> None:
    """The service role is API by default and accepts the isolated ops process."""
    _set_required_env(monkeypatch)
    if value is None:
        monkeypatch.delenv("POLICY_ATLAS_SERVICE_ROLE", raising=False)
    else:
        monkeypatch.setenv("POLICY_ATLAS_SERVICE_ROLE", value)

    assert load_settings().service_role == expected


def test_service_role_rejects_unknown_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """A typo cannot accidentally create a process with an unclear route table."""
    _set_required_env(monkeypatch)
    monkeypatch.setenv("POLICY_ATLAS_SERVICE_ROLE", "worker")

    with pytest.raises(RuntimeError, match="POLICY_ATLAS_SERVICE_ROLE must be api or ops"):
        load_settings()


@pytest.mark.parametrize(("value", "enabled"), [(None, False), ("0", False), ("1", True)])
def test_self_signup_is_enabled_only_for_one(
    monkeypatch: pytest.MonkeyPatch, value: str | None, enabled: bool
) -> None:
    """The self-signup sweep stays off unless explicitly enabled with `1`."""
    _set_required_env(monkeypatch)
    if value is None:
        monkeypatch.delenv("POLICY_ATLAS_SELF_SIGNUP", raising=False)
    else:
        monkeypatch.setenv("POLICY_ATLAS_SELF_SIGNUP", value)

    assert load_settings().self_signup_enabled is enabled


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        ("https://v3.policyatlas.uk", True),
        ("http://localhost:5173", True),
        ("http://127.0.0.1:8003", True),
        (None, False),
        ("http://v3.policyatlas.uk", False),
        ("https://v3.policyatlas.uk/app", False),
        ("https://v3.policyatlas.uk?x=1", False),
        ("https://v3.policyatlas.uk#top", False),
        ("https://user@v3.policyatlas.uk", False),
    ],
)
def test_ops_mode_requires_a_well_formed_public_site_url(
    monkeypatch: pytest.MonkeyPatch, value: str | None, accepted: bool
) -> None:
    _set_required_env(monkeypatch)
    if value is None:
        monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    else:
        monkeypatch.setenv("PUBLIC_SITE_URL", value)
    monkeypatch.setenv("POLICY_ATLAS_SERVICE_ROLE", "ops")
    if accepted:
        assert load_settings().public_site_url == value
    else:
        with pytest.raises(RuntimeError, match="PUBLIC_SITE_URL"):
            load_settings()


def test_the_api_starts_without_a_public_site_url_and_drops_a_trailing_slash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_required_env(monkeypatch)
    monkeypatch.setenv("POLICY_ATLAS_SERVICE_ROLE", "api")
    monkeypatch.delenv("PUBLIC_SITE_URL", raising=False)
    assert load_settings().public_site_url is None
    monkeypatch.setenv("PUBLIC_SITE_URL", "https://v3.policyatlas.uk/")
    assert load_settings().public_site_url == "https://v3.policyatlas.uk"


def test_self_signup_cap_and_ops_ui_directory_parse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The sweep cap and operations bundle directory are configurable."""
    _set_required_env(monkeypatch)
    ops_ui_dir = tmp_path / "ops-ui"
    monkeypatch.setenv("POLICY_ATLAS_SELF_SIGNUP_MAX_PER_HOUR", "7")
    monkeypatch.setenv("OPS_UI_DIR", str(ops_ui_dir))

    settings = load_settings()

    assert settings.self_signup_max_per_hour == 7
    assert settings.ops_ui_dir == ops_ui_dir


def test_lifespan_threads_pool_settings_into_create_engine(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lifespan passes `db_pool_size`/`db_max_overflow` through to `create_engine`."""
    del engine  # forces the session migration to head before this test runs
    captured: list[dict[str, object]] = []

    def _spy_create_engine(url: str, **kwargs: object) -> Engine:
        captured.append(kwargs)
        return real_create_engine(url, **kwargs)

    monkeypatch.setattr(db_module, "create_engine", _spy_create_engine)

    settings = Settings(
        "http://dev-issuer.local",
        "lifespan-pool-test",
        None,
        init(tmp_path / "issuer"),
        "http://app.example.test",
        os.environ["DATABASE_URL"],
        db_pool_size=7,
        db_max_overflow=3,
    )
    app = create_app(settings=settings)
    with TestClient(app):
        pass

    # The walks' engine; the process's other engines (the tick writer) are smaller.
    assert {
        "pool_pre_ping": True,
        "hide_parameters": True,
        "connect_args": db_module.session_limits(),
        "pool_size": 7,
        "max_overflow": 3,
    } in captured
