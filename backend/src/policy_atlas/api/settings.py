"""Environment-backed configuration for the Policy Atlas API."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from math import isfinite
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from policy_atlas.core.limits import WIDEST_CALL_SITE, Limits, Tier
from policy_atlas.core.schema import FEATURE_KEYS

#: Where full-text ingestion runs: ``in_process`` on the API's own
#: threads (the default), or ``queued`` through the cloud queue and function.
IngestMode = Literal["in_process", "queued"]
#: Where walks run: ``in_process`` (the API process runs the worker loop, the
#: default) or ``service`` (separate worker processes do; the API runs none).
WorkerMode = Literal["in_process", "service"]

#: The in-app feedback elements. Each one has its own feature flag: an element
#: is on only when ``POLICY_ATLAS_FEEDBACK`` names it. The frontend reads the
#: same names from ``VITE_FEEDBACK`` at build time.
FEEDBACK_ELEMENTS = frozenset(
    {
        "citation_flag",
        "missing_paper",
        "use_intent",
        # The use-intent question on a theory of change, and on an options report.
        "use_intent_toc",
        "use_intent_scoping",
        # "Did you use this in your work?", three weeks after an output.
        "use_follow_up",
        "claim_flag",
        "problem_report",
        "onboarding",
        # The thumbs on the five smaller outputs. A claim's are behind ``claim_flag``.
        "rating_chat",
        "rating_section",
        "rating_finding",
        "rating_toc_link",
        "rating_assessment",
        # The thumbs on a source's pane.
        "rating_source",
    }
)


#: The features that are on for everyone when no one has chosen otherwise.
STARTING_FEATURES = frozenset({"evidence_search"})


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated process configuration for the API application.

    Args:
        oidc_issuer: Expected OIDC token issuer.
        oidc_client_id: Expected OIDC client identifier.
        oidc_jwks_url: Remote issuer JWKS URL, used by Cognito-shaped deployments.
        oidc_jwks_path: Local JWKS path, used only by the development issuer.
        app_origin: Sole browser origin allowed by CORS.
        database_url: SQLAlchemy database URL.
        run_executor_max: Maximum number of concurrent walk workers.
        runs_per_user: Maximum number of walks one person's tasks may hold on
            the walk executor at once; administrators are exempt
            (``RUNS_PER_USER``).
        task_quota_per_year: How many tasks one person may create in any
            365 days; administrators are exempt (``TASK_QUOTA_PER_YEAR``).
        jwks_cache_ttl_seconds: Duration for which a fetched JWKS is retained.
        sse_poll_interval_seconds: How often a stream reads the database when
            notices are off (``EVENTS_NOTIFY=0``): the short timer of today.
        stream_slow_seconds: With notices on, how often a stream reads the
            database even when no notice came (``STREAM_SLOW_SECONDS``). It
            bounds the longest a stream goes without a read when a notice is
            lost, and so also the longest a person whose access was removed
            keeps a stream open in that case.
        sse_heartbeat_seconds: Idle interval before an SSE keep-alive comment.
        db_pool_size: SQLAlchemy engine connection pool size.
        db_max_overflow: SQLAlchemy engine pool overflow above ``db_pool_size``.
        features_on: The features that are on for everyone unless an operator
            stored another default on the ops pages: the starting defaults
            (``POLICY_ATLAS_FEATURES_ON``, keys separated by commas). Evidence
            search only when unset, so a missing value never opens a feature.
        ingest_mode: Where full-text ingestion runs (``POLICY_ATLAS_INGEST_MODE``).
        ingest_queue_url: The SQS queue the documents go to in ``queued`` mode
            (``POLICY_ATLAS_INGEST_QUEUE_URL``); None in process.
        feedback_elements: The in-app feedback elements that are on
            (``POLICY_ATLAS_FEEDBACK``, a comma-separated list of names from
            :data:`FEEDBACK_ELEMENTS`). Empty by default: every element is off.
        follow_up_delay_days: How many days after an output is completed its
            follow-up question becomes due
            (``POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS``). 0 makes a new output due
            at once, for a test on staging.
        follow_up_window_days: How many days after an output is completed its
            follow-up stops being due (``POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS``).
            More than the delay.
        follow_up_release_date: The first day whose outputs get a follow-up
            (``POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE``, an ISO date; the day
            starts at 00:00 UTC). None by default: no output is ever due, so a
            missing value never opens the feature.
        correction_scores: Whether a user's correction of a model output is
            copied to Langfuse as a score
            (``POLICY_ATLAS_CORRECTION_SCORES=1``; off by default). See
            :mod:`policy_atlas.api.correction_scores`.
        pa_version: The version of the running application
            (``POLICY_ATLAS_VERSION``, set from the git tag or commit at
            deploy time). Stored on each feedback event. None when unset.
        posthog_project_token: Public PostHog project token, optional so analytics
            configuration never prevents the API from starting.
        posthog_host: PostHog ingestion host, optional with the project token.
        posthog_environment: The deployment each PostHog event names in its
            ``environment`` property: ``staging`` or ``prod`` from
            ``LANGFUSE_TRACING_ENVIRONMENT`` (the stack sets it on each service),
            ``local`` when unset. The browser sends the same property
            (``frontend/src/lib/analytics.ts``).
        service_role: Whether this process serves the public API or the isolated
            operations service (``POLICY_ATLAS_SERVICE_ROLE``; ``api`` by default).
        self_signup_enabled: Whether the waitlist sweep is on until an operator
            sets the switch on the ops pages (``POLICY_ATLAS_SELF_SIGNUP=1``; off
            by default). The operator's choice then replaces this value.
        self_signup_max_per_hour: Maximum accounts the waitlist sweep may create
            each hour (``POLICY_ATLAS_SELF_SIGNUP_MAX_PER_HOUR``).
        ops_ui_dir: Directory holding the operations single-page application
            (``OPS_UI_DIR``; ``/app/ops-ui`` by default).
        ops_csp: The Content Security Policy (the header that tells a browser
            where a page may load content from) for the operations pages
            (``OPS_CONTENT_SECURITY_POLICY``; the infrastructure code builds
            it). None sends no such policy.
        ops_csp_enforced: Whether the browser blocks what ``ops_csp`` forbids
            (``OPS_CSP_MODE=enforce``) or only reports it in its console.
        announcement_from_address: The sender of announcement email, for example
            ``Policy Atlas <updates@example.org>`` (``ANNOUNCEMENT_FROM_ADDRESS``).
            The operations service sends no email without it.
        announcement_reply_to: Where a reply to an announcement goes
            (``ANNOUNCEMENT_REPLY_TO``).
        public_site_url: The public site's address, no trailing slash
            (``PUBLIC_SITE_URL``). Not ``app_origin``: on the operations service
            that is the operations site. The operations service puts it in
            front of an invite link and does not start without it.
        public_api_url: The public API's address, no trailing slash
            (``PUBLIC_API_URL``); the one-click unsubscribe header points there.
        announcement_image_bucket: The storage bucket (Amazon S3) that holds
            announcement pictures (``ANNOUNCEMENT_IMAGE_BUCKET``).
        limits: The limits walks share in this process: model-call slots, walk
            pool widths and how long a walk waits for its child walks. One
            environment variable each; see :func:`limits_from_env`.
        events_notify: Whether each appended event also sends a Postgres notice
            (``EVENTS_NOTIFY=1``; off by default).
        worker_mode: Where walks run (``WORKER_MODE``): ``in_process`` or
            ``service``.
        worker_loop: Whether a timer thread drives this process's worker
            (heartbeat and scans). :func:`load_settings` turns it on; a test
            builds its settings by hand and drives the worker by calling it.
        run_resume: Whether a run whose worker died is taken by another
            worker (``RUN_RESUME=1``) or marked interrupted (``0``, the default).
        lease_seconds: How long a worker's run stays its own after its last
            heartbeat (``LEASE_SECONDS``).
        heartbeat_seconds: How often a worker writes its heartbeat
            (``HEARTBEAT_SECONDS``).
        claim_scan_seconds: How often a worker looks for runs to take
            (``CLAIM_SCAN_SECONDS``).
        claim_streak_seconds: How long a worker's own heartbeats must have
            succeeded without a gap before it may take a run whose worker
            died (``CLAIM_STREAK_SECONDS``).
        run_ceiling: The most runs the whole deployment holds at once
            (``RUN_CEILING``; by default ``run_executor_max``).
        step_end_write_wait_seconds: How long a step-end write waits for a
            database that cannot be reached (``STEP_END_WRITE_WAIT_SECONDS``).
        release: The release number of the running image (``RELEASE``).
        drain_seconds: How long a process that holds runs keeps going after it
            is told to stop (``DRAIN_SECONDS``).
        labs_enabled: Whether the Labs tab and its routes are on
            (``POLICY_ATLAS_LABS=1``; off by default). Off, every Labs route
            answers 404.
        labs_mcp_enabled: Whether the local-only Model Context Protocol endpoint
            ``/mcp`` is mounted (``POLICY_ATLAS_LABS_MCP=1``; off by default; needs
            ``labs_enabled`` too).
    """

    oidc_issuer: str
    oidc_client_id: str
    oidc_jwks_url: str | None
    oidc_jwks_path: Path | None
    app_origin: str
    database_url: str = field(repr=False)
    run_executor_max: int = 2
    runs_per_user: int = 3
    task_quota_per_year: int = 50
    jwks_cache_ttl_seconds: int = 300
    sse_poll_interval_seconds: float = 0.4
    stream_slow_seconds: float = 60.0
    sse_heartbeat_seconds: float = 15.0
    db_pool_size: int = 5
    db_max_overflow: int = 10
    features_on: frozenset[str] = STARTING_FEATURES
    ingest_mode: IngestMode = "in_process"
    ingest_queue_url: str | None = None
    feedback_elements: frozenset[str] = frozenset()
    follow_up_delay_days: int = 21
    follow_up_window_days: int = 60
    follow_up_release_date: date | None = None
    correction_scores: bool = False
    pa_version: str | None = None
    posthog_project_token: str | None = None
    posthog_host: str | None = None
    posthog_environment: str = "local"
    service_role: Literal["api", "ops"] = "api"
    self_signup_enabled: bool = False
    self_signup_max_per_hour: int = 100
    ops_ui_dir: Path | None = Path("/app/ops-ui")
    ops_csp: str | None = None
    ops_csp_enforced: bool = False
    announcement_from_address: str | None = None
    announcement_reply_to: str | None = None
    public_site_url: str | None = None
    public_api_url: str | None = None
    announcement_image_bucket: str | None = None
    limits: Limits = field(default_factory=Limits)
    events_notify: bool = False
    worker_mode: WorkerMode = "in_process"
    worker_loop: bool = False
    run_resume: bool = False
    lease_seconds: float = 60.0
    heartbeat_seconds: float = 10.0
    claim_scan_seconds: float = 15.0
    claim_streak_seconds: float = 90.0
    run_ceiling: int = 2
    step_end_write_wait_seconds: float = 900.0
    release: int = 0
    drain_seconds: float = 300.0
    labs_enabled: bool = False
    labs_mcp_enabled: bool = False


def load_settings() -> Settings:
    """Load and validate API configuration from the environment.

    Returns:
        A frozen, validated application settings object.

    Raises:
        RuntimeError: If required configuration is absent or mutually exclusive
            JWKS configuration is invalid, or ``queued`` ingestion has no queue URL.
    """
    # Pure os.environ by design: the DEV entry point loads backend/.env via
    # `uv run --env-file` (backend Makefile `dev` target). Loading .env here
    # would leak a developer's live keys into every test process that builds
    # an app.
    issuer = _required("OIDC_ISSUER")
    client_id = _required("OIDC_CLIENT_ID")
    app_origin = _required("APP_ORIGIN")
    database_url = _required("DATABASE_URL")
    jwks_url = _optional("OIDC_JWKS_URL")
    jwks_path_value = _optional("OIDC_JWKS_PATH")
    if (jwks_url is None) == (jwks_path_value is None):
        raise RuntimeError("set exactly one of OIDC_JWKS_URL or OIDC_JWKS_PATH")
    # https only: the JWKS is the verifier's trust root — fetching it over
    # cleartext would let an on-path attacker mint accepted tokens. Local dev
    # uses OIDC_JWKS_PATH, never a plain-http URL.
    if jwks_url is not None and not jwks_url.startswith("https://"):
        raise RuntimeError("OIDC_JWKS_URL must be an HTTPS URL")

    ingest_mode = ingest_mode_from_env()
    service_role = service_role_from_env()
    run_executor_max = _positive_int("RUN_EXECUTOR_MAX", default=2)

    follow_up_delay_days = _nonnegative_int("POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS", default=21)
    follow_up_window_days = _positive_int("POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS", default=60)
    if follow_up_window_days <= follow_up_delay_days:
        raise RuntimeError(
            "POLICY_ATLAS_FOLLOW_UP_WINDOW_DAYS must be more than "
            "POLICY_ATLAS_FOLLOW_UP_DELAY_DAYS"
        )

    jwks_path = Path(jwks_path_value) if jwks_path_value is not None else None
    if jwks_path is not None and not jwks_path.is_file():
        raise RuntimeError("OIDC_JWKS_PATH must name an existing JWKS file")

    return Settings(
        oidc_issuer=issuer,
        oidc_client_id=client_id,
        oidc_jwks_url=jwks_url,
        oidc_jwks_path=jwks_path,
        app_origin=app_origin,
        database_url=database_url,
        run_executor_max=run_executor_max,
        runs_per_user=_positive_int("RUNS_PER_USER", default=3),
        task_quota_per_year=_positive_int("TASK_QUOTA_PER_YEAR", default=50),
        jwks_cache_ttl_seconds=_positive_int("OIDC_JWKS_CACHE_TTL_SECONDS", default=300),
        sse_poll_interval_seconds=_positive_float("SSE_POLL_INTERVAL_SECONDS", default=0.4),
        stream_slow_seconds=_positive_float("STREAM_SLOW_SECONDS", default=60.0),
        sse_heartbeat_seconds=_positive_float("SSE_HEARTBEAT_SECONDS", default=15.0),
        db_pool_size=_positive_int("DB_POOL_SIZE", default=5),
        db_max_overflow=_nonnegative_int("DB_MAX_OVERFLOW", default=10),
        features_on=features_on_from_env(),
        ingest_mode=ingest_mode,
        ingest_queue_url=ingest_queue_url_from_env(ingest_mode),
        feedback_elements=feedback_elements_from_env(),
        follow_up_delay_days=follow_up_delay_days,
        follow_up_window_days=follow_up_window_days,
        follow_up_release_date=follow_up_release_date_from_env(),
        correction_scores=_optional("POLICY_ATLAS_CORRECTION_SCORES") == "1",
        pa_version=_optional("POLICY_ATLAS_VERSION"),
        posthog_project_token=_optional("POSTHOG_PROJECT_TOKEN"),
        posthog_host=_optional("POSTHOG_HOST"),
        posthog_environment=_optional("LANGFUSE_TRACING_ENVIRONMENT") or "local",
        service_role=service_role,
        self_signup_enabled=_optional("POLICY_ATLAS_SELF_SIGNUP") == "1",
        self_signup_max_per_hour=_positive_int(
            "POLICY_ATLAS_SELF_SIGNUP_MAX_PER_HOUR", default=100
        ),
        ops_ui_dir=Path(_optional("OPS_UI_DIR") or "/app/ops-ui"),
        ops_csp=_optional("OPS_CONTENT_SECURITY_POLICY"),
        ops_csp_enforced=_optional("OPS_CSP_MODE") == "enforce",
        announcement_from_address=_optional("ANNOUNCEMENT_FROM_ADDRESS"),
        announcement_reply_to=_optional("ANNOUNCEMENT_REPLY_TO"),
        public_site_url=public_site_url_from_env(required=service_role == "ops"),
        public_api_url=_url("PUBLIC_API_URL"),
        announcement_image_bucket=_optional("ANNOUNCEMENT_IMAGE_BUCKET"),
        limits=limits_from_env(),
        events_notify=_flag("EVENTS_NOTIFY"),
        **worker_settings_from_env(run_executor_max),
        labs_enabled=_optional("POLICY_ATLAS_LABS") == "1",
        labs_mcp_enabled=_optional("POLICY_ATLAS_LABS_MCP") == "1",
    )


def load_worker_settings() -> Settings:
    """Load the settings a worker process needs, and no sign-in settings.

    A worker serves no request, so it reads no ``OIDC_*`` or ``APP_ORIGIN``
    variable; those fields are left empty.

    Returns:
        Settings for :func:`policy_atlas.runtime.process.build_runtime`.

    Raises:
        RuntimeError: A missing ``DATABASE_URL`` or a value that is not valid;
            the message names the variable.
    """
    ingest_mode = ingest_mode_from_env()
    run_executor_max = _positive_int("RUN_EXECUTOR_MAX", default=2)
    return Settings(
        oidc_issuer="",
        oidc_client_id="",
        oidc_jwks_url=None,
        oidc_jwks_path=None,
        app_origin="",
        database_url=_required("DATABASE_URL"),
        run_executor_max=run_executor_max,
        db_pool_size=_positive_int("DB_POOL_SIZE", default=5),
        db_max_overflow=_nonnegative_int("DB_MAX_OVERFLOW", default=10),
        ingest_mode=ingest_mode,
        ingest_queue_url=ingest_queue_url_from_env(ingest_mode),
        posthog_project_token=_optional("POSTHOG_PROJECT_TOKEN"),
        posthog_host=_optional("POSTHOG_HOST"),
        posthog_environment=_optional("LANGFUSE_TRACING_ENVIRONMENT") or "local",
        limits=limits_from_env(),
        events_notify=_flag("EVENTS_NOTIFY"),
        **worker_settings_from_env(run_executor_max),
    )


def worker_settings_from_env(run_executor_max: int) -> dict[str, Any]:
    """Read the queue and worker settings, one environment variable each.

    ==================================  =====================================
    Variable                            Meaning (default)
    ==================================  =====================================
    ``WORKER_MODE``                     ``in_process`` or ``service``
    ``RUN_RESUME``                      ``1`` takes a lost run again (``0``)
    ``LEASE_SECONDS``                   a worker's hold after its last
                                        heartbeat (60)
    ``HEARTBEAT_SECONDS``               time between heartbeats (10)
    ``CLAIM_SCAN_SECONDS``              time between looks for runs (15)
    ``CLAIM_STREAK_SECONDS``            unbroken heartbeats before taking a
                                        lost run (90)
    ``RUN_CEILING``                     runs the deployment holds at once
                                        (``RUN_EXECUTOR_MAX``)
    ``STEP_END_WRITE_WAIT_SECONDS``     wait for an unreachable database (900)
    ``RELEASE``                         the image's release number (0)
    ``DRAIN_SECONDS``                   time to finish after a stop (300)
    ==================================  =====================================

    Args:
        run_executor_max: The worker cap, the default of ``RUN_CEILING``.

    Returns:
        The fields of :class:`Settings` they set.

    Raises:
        RuntimeError: A value is not valid, or the heartbeat is too slow for
            the lease; the message names the variable.
    """
    mode = _optional("WORKER_MODE")
    if mode not in (None, "in_process", "service"):
        raise RuntimeError("WORKER_MODE must be in_process or service")
    lease = lease_seconds()
    heartbeat = _positive_float("HEARTBEAT_SECONDS", default=10.0)
    # A missed heartbeat is allowed up to half an interval late; that gap
    # must stay under lease minus interval, or another worker could take a
    # run whose worker is only slow.
    if heartbeat * 2.5 >= lease:
        raise RuntimeError(
            "HEARTBEAT_SECONDS must be under LEASE_SECONDS / 2.5 "
            f"(got {heartbeat} and {lease})"
        )
    streak = _positive_float("CLAIM_STREAK_SECONDS", default=90.0)
    if streak < heartbeat:
        raise RuntimeError("CLAIM_STREAK_SECONDS must be at least HEARTBEAT_SECONDS")
    return {
        "worker_mode": mode or "in_process",
        "worker_loop": True,
        "run_resume": _flag("RUN_RESUME"),
        "lease_seconds": lease,
        "heartbeat_seconds": heartbeat,
        "claim_scan_seconds": _positive_float("CLAIM_SCAN_SECONDS", default=15.0),
        "claim_streak_seconds": streak,
        "run_ceiling": _positive_int("RUN_CEILING", default=run_executor_max),
        "step_end_write_wait_seconds": _positive_float(
            "STEP_END_WRITE_WAIT_SECONDS", default=900.0
        ),
        "release": _nonnegative_int("RELEASE", default=0),
        "drain_seconds": _positive_float("DRAIN_SECONDS", default=300.0),
    }


def limits_from_env() -> Limits:
    """Read the shared limits, one environment variable each.

    A variable that is not set keeps the value the code had before it became a
    setting (:class:`~policy_atlas.core.limits.Limits`). Counts are whole
    numbers above zero; times are seconds above zero.

    ======================================  ==================================
    Variable                                Limit
    ======================================  ==================================
    ``READ_SLOTS``                          first reads in flight (12)
    ``CLASSIFY_SLOTS``                      classifications in flight (48)
    ``INGEST_SLOTS``                        parse jobs at once (4 to 8, by cores)
    ``INGEST_THREADS``                      in-process ingest threads (10)
    ``OPTION_SEARCH_WIDTH``                 option searches at once (10)
    ``TOC_ITEM_WIDTH``                      item searches at once (8)
    ``ASSESS_WIDTH``                        option assessments at once (5)
    ``OPTION_SEARCH_JOIN_TIMEOUT_S``        longlist wait for searches (1,800)
    ``TOC_JOIN_FLOOR_S``                    shortest item-search wait (1,800)
    ``TOC_JOIN_ROUND_S``                    wait added per round (300)
    ``ASSESS_WALK_LIMIT_S``                 one option walk's run time (5,400)
    ``ASSESS_WAIT_CEILING_S``               an assessment's whole wait (43,200)
    ``MODEL_CALLS_FAST``                    ``fast`` calls in flight across the
                                            deployment (no limit)
    ``MODEL_CALLS_STANDARD``                the same, ``standard`` (no limit)
    ``MODEL_CALLS_FRONTIER``                the same, ``frontier`` (no limit)
    ``MODEL_CALLS_EMBED``                   the same, embeddings (no limit)
    ``TOKEN_DAY_CAP``                       the account's weighted tokens a day
                                            (no guard)
    ``TOKEN_DAY_SHARE``                     share of that cap above which new
                                            runs wait (0.85)
    ======================================  ==================================

    A model-call limit below its tier's widest single call site
    (``limits.WIDEST_CALL_SITE``) is refused: one run alone would pass it.

    Returns:
        The limits.

    Raises:
        RuntimeError: A value is not a number above zero; the message names
            the variable, so the process stops at start.
    """
    default = Limits()
    return Limits(
        read_slots=_positive_int("READ_SLOTS", default=default.read_slots),
        classify_slots=_positive_int("CLASSIFY_SLOTS", default=default.classify_slots),
        ingest_slots=_positive_int("INGEST_SLOTS", default=default.ingest_slots),
        ingest_threads=_positive_int("INGEST_THREADS", default=default.ingest_threads),
        option_search_width=_positive_int(
            "OPTION_SEARCH_WIDTH", default=default.option_search_width
        ),
        toc_item_width=_positive_int("TOC_ITEM_WIDTH", default=default.toc_item_width),
        assess_width=_positive_int("ASSESS_WIDTH", default=default.assess_width),
        option_search_join_timeout_s=_positive_float(
            "OPTION_SEARCH_JOIN_TIMEOUT_S", default=default.option_search_join_timeout_s
        ),
        toc_join_floor_s=_positive_float("TOC_JOIN_FLOOR_S", default=default.toc_join_floor_s),
        toc_join_round_s=_positive_float("TOC_JOIN_ROUND_S", default=default.toc_join_round_s),
        assess_walk_limit_s=_positive_float(
            "ASSESS_WALK_LIMIT_S", default=default.assess_walk_limit_s
        ),
        assess_wait_ceiling_s=_positive_float(
            "ASSESS_WAIT_CEILING_S", default=default.assess_wait_ceiling_s
        ),
        fast_calls=_model_calls("fast"),
        standard_calls=_model_calls("standard"),
        frontier_calls=_model_calls("frontier"),
        embed_calls=_model_calls("embed"),
        token_day_cap=_positive_int("TOKEN_DAY_CAP", default=0) or None,
        token_day_share=_share("TOKEN_DAY_SHARE", default=default.token_day_share),
    )


def _model_calls(tier: Tier) -> int | None:
    """Read one tier's deployment limit of calls in flight (``MODEL_CALLS_<TIER>``)."""
    name = f"MODEL_CALLS_{tier.upper()}"
    if _optional(name) is None:
        return None
    value = _positive_int(name, default=1)
    if value < WIDEST_CALL_SITE[tier]:
        raise RuntimeError(
            f"{name} must be at least {WIDEST_CALL_SITE[tier]}, the tier's widest call site"
        )
    return value


def _share(name: str, *, default: float) -> float:
    """Load a share: a number above 0 and at most 1."""
    value = _positive_float(name, default=default)
    if value > 1:
        raise RuntimeError(f"{name} must be at most 1")
    return value


def feedback_elements_from_env() -> frozenset[str]:
    """Read ``POLICY_ATLAS_FEEDBACK``: the feedback elements that are on.

    Returns:
        The named elements. Empty when the variable is unset or blank.

    Raises:
        RuntimeError: The variable names an element that does not exist, so a
            spelling mistake fails at startup and does not leave an element
            silently off.
    """
    value = _optional("POLICY_ATLAS_FEEDBACK") or ""
    elements = frozenset(name.strip() for name in value.split(",") if name.strip())
    unknown = elements - FEEDBACK_ELEMENTS
    if unknown:
        raise RuntimeError(
            f"POLICY_ATLAS_FEEDBACK names unknown elements {sorted(unknown)}; "
            f"the elements are {sorted(FEEDBACK_ELEMENTS)}"
        )
    return elements


def follow_up_release_date_from_env() -> date | None:
    """Read ``POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE``: the first day with follow-ups.

    Returns:
        The date, or ``None`` when the variable is unset or blank.

    Raises:
        RuntimeError: The value is not an ISO date (``2027-01-12``).
    """
    value = _optional("POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE")
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise RuntimeError(
            "POLICY_ATLAS_FOLLOW_UP_RELEASE_DATE must be an ISO date, for example 2027-01-12"
        ) from exc


def features_on_from_env() -> frozenset[str]:
    """Read ``POLICY_ATLAS_FEATURES_ON``: the feature keys that start on, comma-separated.

    An empty value counts as not set, so the configuration cannot say "nothing
    on"; only a default stored on the ops pages can.

    Returns:
        The keys, or Evidence search alone when the variable is unset or empty.

    Raises:
        RuntimeError: A key is not one of ``FEATURE_KEYS``.
    """
    value = _optional("POLICY_ATLAS_FEATURES_ON")
    keys = {key.strip() for key in (value or "").split(",") if key.strip()}
    if not keys:
        return STARTING_FEATURES
    unknown = sorted(keys - set(FEATURE_KEYS))
    if unknown:
        raise RuntimeError(f"POLICY_ATLAS_FEATURES_ON names unknown features: {unknown}")
    return frozenset(keys)


def public_site_url_from_env(*, required: bool) -> str | None:
    """Read ``PUBLIC_SITE_URL``: the public site's address, with no trailing slash.

    The address is the scheme and host only, such as ``https://example.org``. A
    local ``http://localhost`` or ``http://127.0.0.1`` (with a port) is allowed.

    Args:
        required: Whether a missing value stops the start (the operations
            service, which builds invite links from it).

    Returns:
        The address, or ``None`` when it is not set and not required.

    Raises:
        RuntimeError: If it is required and missing, not https (outside
            local), or has a path, query, fragment or user part.
    """
    value = _url("PUBLIC_SITE_URL")
    if value is None:
        if required:
            raise RuntimeError("PUBLIC_SITE_URL environment variable is required")
        return None
    parts = urlsplit(value)
    local = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1")
    if (
        (parts.scheme != "https" and not local)
        or not parts.hostname
        or parts.username is not None
        or parts.path
        or parts.query
        or parts.fragment
        or value.endswith(("?", "#"))
    ):
        raise RuntimeError(
            "PUBLIC_SITE_URL must be an https address with no path, query or fragment"
        )
    return value


def service_role_from_env() -> Literal["api", "ops"]:
    """Read the service role, defaulting to the public API process.

    Returns:
        ``api`` or ``ops``.

    Raises:
        RuntimeError: If the configured role is not one of the two process roles.
    """
    value = _optional("POLICY_ATLAS_SERVICE_ROLE")
    if value is None or value == "api":
        return "api"
    if value == "ops":
        return "ops"
    raise RuntimeError("POLICY_ATLAS_SERVICE_ROLE must be api or ops")


def ingest_mode_from_env() -> IngestMode:
    """Read ``POLICY_ATLAS_INGEST_MODE``: ``in_process`` (default) or ``queued``.

    Returns:
        The ingest mode.

    Raises:
        RuntimeError: The variable names another mode.
    """
    value = _optional("POLICY_ATLAS_INGEST_MODE")
    if value is None or value == "in_process":
        return "in_process"
    if value == "queued":
        return "queued"
    raise RuntimeError("POLICY_ATLAS_INGEST_MODE must be in_process or queued")


def ingest_queue_url_from_env(mode: IngestMode) -> str | None:
    """Read ``POLICY_ATLAS_INGEST_QUEUE_URL``, which ``queued`` mode needs.

    Args:
        mode: The ingest mode (:func:`ingest_mode_from_env`).

    Returns:
        The queue URL, or None when unset (allowed only in process).

    Raises:
        RuntimeError: ``queued`` mode without a queue URL, so a misconfigured
            deployment fails at startup, not at its first run.
    """
    url = _optional("POLICY_ATLAS_INGEST_QUEUE_URL")
    if mode == "queued" and url is None:
        raise RuntimeError(
            "POLICY_ATLAS_INGEST_MODE=queued needs POLICY_ATLAS_INGEST_QUEUE_URL"
        )
    return url


def _required(name: str) -> str:
    """Return a non-blank environment value or raise a startup error."""
    value = _optional(name)
    if value is None:
        raise RuntimeError(f"{name} environment variable is required")
    return value


def _optional(name: str) -> str | None:
    """Return a stripped environment value, treating blanks as absent."""
    value = os.environ.get(name)
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _url(name: str) -> str | None:
    """Return an optional address with any trailing slash removed."""
    value = _optional(name)
    return value.rstrip("/") if value is not None else None


def _positive_int(name: str, *, default: int) -> int:
    """Load a positive integer environment value with a safe default."""
    value = _optional(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive integer") from exc
    if parsed < 1:
        raise RuntimeError(f"{name} must be a positive integer")
    return parsed


def _nonnegative_int(name: str, *, default: int) -> int:
    """Load a non-negative integer environment value with a safe default."""
    value = _optional(name)
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a non-negative integer") from exc
    if parsed < 0:
        raise RuntimeError(f"{name} must be a non-negative integer")
    return parsed


def _flag(name: str) -> bool:
    """Load an on/off environment value: ``1`` for on, ``0`` or unset for off."""
    value = _optional(name)
    if value is None or value == "0":
        return False
    if value == "1":
        return True
    raise RuntimeError(f"{name} must be 1 (on) or 0 (off)")


def lease_seconds() -> float:
    """How long a run stays its worker's after the worker's last heartbeat (``LEASE_SECONDS``).

    Returns:
        The seconds; 60 when the variable is not set.
    """
    return _positive_float("LEASE_SECONDS", default=60.0)


def _positive_float(name: str, *, default: float) -> float:
    """Load a positive finite floating-point environment value."""
    value = _optional(name)
    if value is None:
        return default
    try:
        parsed = float(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive number") from exc
    if not isfinite(parsed) or parsed <= 0:
        raise RuntimeError(f"{name} must be a positive number")
    return parsed
