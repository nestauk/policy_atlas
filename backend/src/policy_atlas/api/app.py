"""FastAPI application factory and shared HTTP boundary behaviour."""

from __future__ import annotations

import asyncio
import atexit
import contextvars
import os
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import structlog
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from posthog import Posthog
from posthog import contexts as posthog_contexts
from posthog.integrations.asgi import PosthogASGIMiddleware
from psycopg.errors import LockNotAvailable
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SqlPoolTimeout
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware, GZipResponder
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from policy_atlas.api.auth import JwtAuthenticator
from policy_atlas.api.body_limit import BodyLimitMiddleware
from policy_atlas.api.contract import ErrorBody, ErrorEnvelope
from policy_atlas.api.deps import Identity
from policy_atlas.api.settings import Settings, load_settings
from policy_atlas.api.streams import StreamLimit, StreamRegistry, chain_stop_signal, listen
from policy_atlas.core import db, otel, posthog_ai, tracing
from policy_atlas.core.logging import configure_logging
from policy_atlas.core.posthog_logs import (
    configure_posthog_log_exporter,
    log_api_ready,
    log_api_stopping,
)
from policy_atlas.core.uploads import DIR_ENV, LocalUploadStore, S3UploadStore, UploadStore
from policy_atlas.labs.store import LabsError
from policy_atlas.ops.mail import MailSettings
from policy_atlas.theory_of_change.edits import EditRefused

if TYPE_CHECKING:
    from policy_atlas.runtime.worker import Worker

log = structlog.get_logger()

_CONFLICT_CODES = {
    "no_completed_run",
    "run_active",
    "already_answered",
    "task_agent_turn_in_progress",
    "chat_turn_in_progress",
    "stale_turn",
    # 028 strand 3: the approved plan predates the newest completed task_agent
    # turn — review the demoted draft, re-approve, then start.
    "plan_stale",
    # A task in a project carries that project's
    # visibility, so setting the task's own visibility has no honest
    # answer — the two ways out are changing the Project's visibility and
    # leaving the Task out of the Project.
    "visibility_conflict",
    # A task can only start from a task it shares a
    # project with, and only from one whose latest walk has finished — and
    # only from an Evidence search, whose report is what inheritance reads.
    "link_project_mismatch",
    "link_source_unfinished",
    "link_source_capability",
    # An edit made against an old revision, two boxes
    # already connected, an Undo already applied.
    "toc_stale_revision",
    "toc_duplicate",
    "toc_already_undone",
    "toc_not_running",
    # The plan is fixed once the theory is drafted (plan edits, uploads).
    "toc_plan_fixed",
    # Suggest more when every included option already holds a
    # place or was set aside; a shortlist place for an excluded or merged option.
    "nothing_to_propose",
    "not_included",
    # The caller's tasks already hold `runs_per_user` walks.
    "user_capacity",
    # The caller created `task_quota_per_year` tasks in 365 days.
    "task_quota",
    # A free-text preview's confirm token is gone; compile again.
    "confirm_expired",
    # Ops-host command refusals.
    "ops_refused",
    "enrolled_elsewhere",
    # A change to the baseline's measures once its check-in is answered (or before it opens).
    "check_in_not_open",
    # Assess: the shortlist holds more than the run takes, or every
    # shortlisted option is already assessed at its current design.
    "too_many_options",
    "nothing_to_assess",
    # Rewrite the report: fewer than two shortlisted options, or one still
    # needs assessing (Assess is the action then).
    "nothing_to_rewrite",
    "options_not_assessed",
    # The list of people an announcement goes to changed after the preview;
    # the details carry the new list.
    "recipients_changed",
    # A draft was saved by someone else since the caller read it (the details
    # name who and when), or was already sent or deleted.
    "draft_changed",
    "draft_gone",
    # A people-file run met a deactivated person and may not turn them back on.
    "deactivated",
}

_CAPACITY_CODES = {"chat_capacity", "resend_cooldown"}

#: Seconds a browser over the stream limit waits before it opens a stream again.
STREAM_RETRY_AFTER_SECONDS = 60
#: Seconds a browser told "busy" waits before it tries again.
BUSY_RETRY_AFTER_SECONDS = 5
#: Seconds a request may wait for a lock (a task's row or its event log) before it
#: answers "busy".
REQUEST_LOCK_WAIT_SECONDS = 5.0
#: The lock wait a connection's session gets, in milliseconds: the request's
#: own limit while a request runs, else every session's (``db.LOCK_TIMEOUT_MS``).
_request_lock_wait_ms: contextvars.ContextVar[int] = contextvars.ContextVar(
    "policy_atlas_request_lock_wait", default=db.LOCK_TIMEOUT_MS
)


def limit_request_lock_waits(engine: Engine) -> None:
    """Make a connection taken for a request wait at most a few seconds for a lock.

    A walk's or another request's open transaction can hold a task's row (the
    task lock); a request must not wait on it for long. When a connection leaves the pool
    for a request, its session gets ``lock_timeout`` of a few seconds; for any
    other use (a walk on the in-process worker) it goes back to every session's
    limit, ``db.LOCK_TIMEOUT_MS``, which the connection starts with. Past the
    limit the database refuses the wait and the request answers 503 ``busy``.
    The value is set only when it changes for that connection.

    Args:
        engine: The process's engine.
    """

    @event.listens_for(engine, "checkout")
    def set_lock_wait(dbapi_connection: Any, record: Any, _proxy: Any) -> None:
        wanted = _request_lock_wait_ms.get()
        if record.info.get("lock_timeout_ms", db.LOCK_TIMEOUT_MS) == wanted:
            return
        # Outside any transaction, so a rollback cannot undo it.
        dbapi_connection.autocommit = True
        try:
            dbapi_connection.execute(f"SET lock_timeout = {int(wanted)}")
        finally:
            dbapi_connection.autocommit = False
        record.info["lock_timeout_ms"] = wanted

#: A readable task that is not a theory of change.
_NOT_FOUND_CODES = {"toc_not_found"}

#: A capability this deployment has switched off.
_UNPROCESSABLE_CODES = {
    "capability_not_enabled",
    "toc_invalid",
    # A refused upload, or an image that is no theory.
    "upload_type",
    "upload_size",
    "upload_not_theory",
    # An announcement field broke a rule; the details name the field.
    "invalid_message",
    # The chosen option is on none of the tasks the new task starts from.
    "link_option_unknown",
}


class ApiConflict(Exception):
    """A contract-defined conflict response raised by API service adapters.

    Args:
        code: One of the contract-defined 409 codes.
        message: Human-readable explanation for the caller.
        details: Optional structured detail sent in the envelope's ``details``.
    """

    def __init__(self, code: str, message: str, details: Any | None = None) -> None:
        """Validate and retain the public conflict information.

        Args:
            code: Contract-defined conflict code.
            message: Human-readable response text.
            details: Optional structured detail for the caller.

        Raises:
            ValueError: If the code is not a declared 409 contract code.
        """
        if code not in _CONFLICT_CODES:
            raise ValueError(f"unsupported API conflict code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class ApiUnprocessable(Exception):
    """A contract-defined 422 with its own error code, raised by API service adapters.

    Args:
        code: One of the contract-defined 422 codes.
        message: Human-readable explanation for the caller.
        details: Optional structured detail sent in the envelope's ``details``.
    """

    def __init__(self, code: str, message: str, details: Any | None = None) -> None:
        if code not in _UNPROCESSABLE_CODES:
            raise ValueError(f"unsupported API unprocessable code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class ApiNotFound(Exception):
    """A contract-defined 404 with its own code, for a resource of the wrong kind.

    Raised only after the caller has passed the read check, so it never tells
    an outsider anything (an unreadable task keeps the generic ``not_found``).

    Args:
        code: One of the contract-defined 404 codes.
        message: Human-readable explanation for the caller.
    """

    def __init__(self, code: str, message: str) -> None:
        if code not in _NOT_FOUND_CODES:
            raise ValueError(f"unsupported API not-found code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message


class ApiCapacity(Exception):
    """A contract-defined capacity response raised by API service adapters.

    Args:
        code: One of the contract-defined 429 codes.
        message: Human-readable explanation for the caller.
    """

    def __init__(self, code: str, message: str) -> None:
        if code not in _CAPACITY_CODES:
            raise ValueError(f"unsupported API capacity code: {code}")
        super().__init__(message)
        self.code = code
        self.message = message


_REMOVED_EXCEPTION_MESSAGE = "[message removed]"


def _remove_exception_messages(event: dict[str, Any]) -> dict[str, Any]:
    """Replace the message of each exception in a PostHog ``$exception`` event.

    A message can quote what a person typed (a rejected value, the parameters of a
    failed database write), and the privacy notice says no content of a person's
    work goes to PostHog. The exception type and the stack trace stay.

    Args:
        event: One event that the PostHog client is about to send.

    Returns:
        The same event, with each exception message replaced.
    """
    if event.get("event") == "$exception":
        for exception in event["properties"].get("$exception_list", []):
            exception["value"] = _REMOVED_EXCEPTION_MESSAGE
    return event


def _before_send(event: dict[str, Any]) -> dict[str, Any]:
    """Take out of one PostHog event what the privacy notice says PostHog does not get.

    The request middleware adds the person's IP address to each API event as
    ``$ip``, and the notice says PostHog does not store it. Without the property,
    PostHog sees only the address of our own server.

    Args:
        event: One event that the PostHog client is about to send.

    Returns:
        The same event, with no ``$ip`` and no exception message.
    """
    event.get("properties", {}).pop("$ip", None)
    return _remove_exception_messages(event)


class _JsonOnlyGZipResponder(GZipResponder):
    """Compresses a JSON answer and passes every other answer through unchanged.

    A streamed answer (the event stream, a chat turn's lines) must reach the
    browser line by line; compressing it would hold lines back.
    """

    async def send_with_compression(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            content_type = Headers(raw=message["headers"]).get("content-type", "")
            await super().send_with_compression(message)
            self.content_type_is_excluded = not content_type.startswith("application/json")
            return
        await super().send_with_compression(message)


class _JsonGZip(GZipMiddleware):
    """Starlette's gzip middleware, for JSON answers only (see :class:`_JsonOnlyGZipResponder`)."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and "gzip" in Headers(scope=scope).get("Accept-Encoding", ""):
            responder = _JsonOnlyGZipResponder(
                self.app, self.minimum_size, compresslevel=self.compresslevel
            )
            await responder(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


class _NoClientIpMiddleware:
    """Take the caller's IP address out of what PostHog knows about a request.

    PostHog's request middleware keeps the caller's address with each request, as
    the tag ``$ip``. ``_before_send`` removes it from an event. A model-call span
    (``core/posthog_ai.py``) also copies the tags of the request, and it goes to
    PostHog by a different route that ``_before_send`` does not see. This class
    empties the tag for the whole request, and a span leaves out an empty tag.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Empty the ``$ip`` tag, then pass the request on unchanged."""
        posthog_contexts.tag("$ip", "")
        await self.app(scope, receive, send)


def _add_posthog_middleware(app: FastAPI, client: Posthog) -> None:
    """Give each request a PostHog context that does not hold the caller's IP address.

    Args:
        app: The application to add the two middlewares to.
        client: The PostHog client that receives the events of a request.
    """
    # Starlette puts a later middleware outside an earlier one. So PostHog's
    # middleware runs first and tags the request, and then ours empties ``$ip``.
    app.add_middleware(_NoClientIpMiddleware)
    app.add_middleware(PosthogASGIMiddleware, client=client)


def _configure_posthog(app: FastAPI, settings: Settings) -> Posthog | None:
    """Create and expose the process-scoped PostHog client when configured.

    Args:
        app: The application. ``app.state.posthog`` gets the client, or ``None``.
        settings: The application settings (the PostHog token and host).

    Returns:
        The client, or ``None`` when the token or the host is not set.
    """
    app.state.posthog = None
    project_token = settings.posthog_project_token
    host = settings.posthog_host
    missing = tuple(
        name
        for name, value in (
            ("POSTHOG_PROJECT_TOKEN", project_token),
            ("POSTHOG_HOST", host),
        )
        if value is None
    )
    if missing:
        if os.environ.get("ENVIRONMENT", "development") != "production":
            for name in missing:
                log.warning(
                    "posthog.configuration_missing",
                    message=(
                        f"{name} variable required by PostHog is missing or un-configured, "
                        f"this causes events to be silently missed. This error stops appearing "
                        f"once {name} is configured"
                    ),
                )
        return None

    assert project_token is not None
    assert host is not None
    client = Posthog(
        project_token,
        host=host,
        enable_exception_autocapture=True,
        # privacy_mode covers model calls only, so exception messages and the
        # person's IP address need their own hook.
        before_send=_before_send,
        # The privacy notice says no content of a person's work goes to PostHog:
        # model calls send their usage figures, not their prompts and answers.
        privacy_mode=True,
        super_properties={"environment": settings.posthog_environment},
    )
    app.state.posthog = client
    configure_posthog_log_exporter(project_token, host)
    atexit.register(client.shutdown)
    return client


def create_app(*, settings: Settings | None = None, routers: Iterable[APIRouter] = ()) -> FastAPI:
    """Create the Policy Atlas HTTP application.

    Args:
        settings: Explicit settings for tests, or validated environment settings.
        routers: Additional authenticated or public routers composed by later tasks.

    Returns:
        A configured FastAPI application factory result.
    """
    # The container starts uvicorn against create_app directly (backend
    # Makefile's `dev` target and the deployed image both use
    # `uvicorn ... --factory`), so this is the deployed entrypoint —
    # runtime/agent.py's main() only covers the local CLI path. Must
    # run before anything below can log.
    configure_logging()
    app_settings = settings if settings is not None else load_settings()
    lifespan = (
        _ops_lifespan(app_settings)
        if app_settings.service_role == "ops"
        else _lifespan(app_settings)
    )
    app = FastAPI(
        title="Policy Atlas API",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        # Every route, including any a later slice adds: the request's log
        # context gains the route template the router just resolved. See
        # `bind_route_template`.
        dependencies=[Depends(bind_route_template)],
    )
    app.state.settings = app_settings
    # Traces (staging): added first, so it sits innermost and sees the route.
    otel.configure()
    if otel.sends_to_cloudwatch():
        app.add_middleware(otel.RequestSpans)
    # Added first, so it runs inside every middleware added after it (Starlette puts
    # a later middleware outside an earlier one): its 413 then carries the CORS and
    # security headers, and a browser can read it. Both service roles get it.
    app.add_middleware(BodyLimitMiddleware)
    posthog_client = _configure_posthog(app, app_settings)
    posthog_ai.install(posthog_client)
    if posthog_client is not None:
        _add_posthog_middleware(app, posthog_client)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[app_settings.app_origin],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        # x-aws-waf-token: the waitlist form's CAPTCHA token;
        # read by the firewall, never by the API.
        allow_headers=["Authorization", "Content-Type", "x-aws-waf-token"],
        # The browser may read when to try again, and which release answered.
        expose_headers=["Retry-After", "X-Release"],
        # The browser keeps the permission answer for 2 hours (its own cap may be lower).
        max_age=7200,
    )
    # JSON answers are compressed; streams (events, chat lines) are not.
    app.add_middleware(_JsonGZip, minimum_size=500, compresslevel=6)
    _install_exception_handlers(app)

    @app.middleware("http")
    async def request_context(request: Request, call_next: Any) -> Any:
        """Bind the request's identity onto every log line the request emits.

        The admin trace is the only control the privileged read has while the
        privacy notice stands unedited, and until this
        existed an `admin_read` line carried a row id and nothing about the
        request that produced it — so opening a task card and reading a
        colleague's whole chat transcript were indistinguishable in the log.
        Two `admin_read` lines with the same `kind` and `row_id` are still two
        different actions, and this is what says which.

        Bound here rather than passed to each emission site: `merge_contextvars`
        is already first in the processor chain (`core/logging.py`), so every
        line emitted anywhere under this request — including from the worker
        threads the runner and the SSE tail use, which inherit the context —
        carries these keys with no edit to any log call. That is also why a
        future trace shape gets the context for free.

        The **route template** is bound too, but not here: the router resolves
        the route inside the application, after every middleware has run, so
        `bind_route_template` adds it as an app-level dependency. This binds
        the literal path, which is available now and is the only thing a
        request that never reaches a route (a 404, a 401) can carry.

        Cleared on the way out so a pooled worker task cannot inherit the
        previous request's identity. The streaming responses keep theirs: the
        downstream app runs in its own task with a copied context, and a
        `ContextVar` reset here does not reach it.
        """
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=str(uuid.uuid4()),
            http_method=request.method,
            http_path=request.url.path,
        )
        try:
            # A person is waiting for whatever this request asks a model:
            # such calls get the short throttle budget. Walks run on their own
            # threads and do not inherit it.
            # A request waits at most a few seconds for a lock.
            wait = _request_lock_wait_ms.set(int(REQUEST_LOCK_WAIT_SECONDS * 1000))
            try:
                with tracing.person_waiting():
                    return await call_next(request)
            finally:
                _request_lock_wait_ms.reset(wait)
        finally:
            structlog.contextvars.clear_contextvars()

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        """Defense-in-depth response headers on the JSON API and the ops pages."""
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        # The browser reloads a tab that sees a newer release than its own code.
        response.headers.setdefault("X-Release", str(app_settings.release))
        if app_settings.service_role == "ops":
            # The ops pages are never embedded; refuse framing (clickjacking).
            response.headers.setdefault("X-Frame-Options", "DENY")
            # CloudFront gives the public site its headers; nothing sits in
            # front of the ops pages, so this service sends its own. Until the
            # full policy is enforced, the framing ban stays enforced and the
            # full policy is only reported in the browser console.
            csp = app_settings.ops_csp
            if csp and app_settings.ops_csp_enforced:
                response.headers.setdefault("Content-Security-Policy", csp)
            else:
                response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
                if csp:
                    response.headers.setdefault("Content-Security-Policy-Report-Only", csp)
        # Ignored by browsers over plain HTTP (dev); load-bearing behind TLS.
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=63072000; includeSubDomains"
        )
        return response

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Report process liveness without touching external dependencies."""
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(request: Request) -> dict[str, str]:
        """Report readiness after verifying the database connection is usable."""
        try:
            with request.app.state.engine.connect() as conn:
                conn.exec_driver_sql("SELECT 1")
        except SQLAlchemyError:
            # Mapped to code "unavailable" by the envelope handler — a DB-down
            # readiness probe is not an "internal server error".
            raise HTTPException(status_code=503, detail="database is unavailable") from None
        return {"status": "ok"}

    if app_settings.service_role == "ops":
        from policy_atlas.api.routers.ops import router as ops_router
        from policy_atlas.api.routers.ops_announcements import (
            router as ops_announcements_router,
        )
        from policy_atlas.api.routers.ops_features import router as ops_features_router

        app.include_router(ops_router)
        app.include_router(ops_announcements_router)
        app.include_router(ops_features_router)
        _mount_ops_ui(app, app_settings.ops_ui_dir)
        return app

    # Imported here so resource routers can use ApiConflict without an import
    # cycle during module initialisation.
    from policy_atlas.api.routers.baseline import router as baseline_router
    from policy_atlas.api.routers.check_ins import router as check_ins_router
    from policy_atlas.api.routers.conversations import router as conversations_router
    from policy_atlas.api.routers.conversations import (
        task_router as task_conversations_router,
    )
    from policy_atlas.api.routers.email_preferences import (
        router as email_preferences_router,
    )
    from policy_atlas.api.routers.feedback import router as feedback_router
    from policy_atlas.api.routers.labs import home_router as labs_home_router
    from policy_atlas.api.routers.labs import router as labs_router
    from policy_atlas.api.routers.longlist import router as longlist_router
    from policy_atlas.api.routers.me import router as me_router
    from policy_atlas.api.routers.profile import router as profile_router
    from policy_atlas.api.routers.projects import router as projects_router
    from policy_atlas.api.routers.read_models import router as read_models_router
    from policy_atlas.api.routers.runs import router as runs_router
    from policy_atlas.api.routers.sse import router as sse_router
    from policy_atlas.api.routers.sse import user_router as user_events_router
    from policy_atlas.api.routers.task_agent import router as task_agent_router
    from policy_atlas.api.routers.tasks import (
        public_read_router as tasks_public_read_router,
    )
    from policy_atlas.api.routers.tasks import router as tasks_router
    from policy_atlas.api.routers.toc import router as toc_router
    from policy_atlas.api.routers.waitlist import router as waitlist_router

    for router in (
        me_router,
        profile_router,
        feedback_router,
        tasks_router,
        tasks_public_read_router,
        projects_router,
        task_conversations_router,
        task_agent_router,
        runs_router,
        check_ins_router,
        conversations_router,
        sse_router,
        user_events_router,
        read_models_router,
        longlist_router,
        baseline_router,
        toc_router,
        waitlist_router,
        email_preferences_router,
        labs_router,
        labs_home_router,
        *routers,
    ):
        app.include_router(router)
    if app_settings.labs_enabled and app_settings.labs_mcp_enabled:
        from policy_atlas.labs.mcp_server import mount_mcp

        mount_mcp(app)
    return app


def _mount_ops_ui(app: FastAPI, ops_ui_dir: Path | None) -> None:
    """Mount an operations SPA bundle when its built files are available.

    Args:
        app: The operations FastAPI application.
        ops_ui_dir: Directory carrying the built operations UI, if configured.
    """
    if ops_ui_dir is None:
        return
    index = ops_ui_dir / "index.html"
    assets = ops_ui_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="ops-assets")
    if not index.is_file():
        return

    ui_root = ops_ui_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def ops_page(path: str) -> FileResponse:
        """Serve a bundle file or the SPA entry point for browser routes."""
        if path.startswith("api/"):
            raise HTTPException(404)
        candidate = (ui_root / path).resolve()
        # Any file inside the bundle (fonts/, brand/, favicon.svg); never a
        # path that resolves outside it.
        if candidate.is_relative_to(ui_root) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)


async def bind_route_template(request: Request) -> None:
    """Add the matched route's path template to the request's log context.

    The other half of :func:`create_app`'s ``request_context`` middleware, and
    a dependency rather than more middleware for one reason: the router
    resolves the route *inside* the application, which is after every HTTP
    middleware has already run. A middleware can only see the literal path
    (which it binds); the template is knowable only once ``scope["route"]``
    exists, and an app-level dependency is the first code that runs with it.

    Pre-matching the route table from the middleware instead would mean
    reimplementing the router's own dispatch against FastAPI's private
    inclusion internals — the included routers are not flat in ``app.routes``
    and carry no public path — so this reads the answer the framework already
    computed.

    Declared on the application (``FastAPI(dependencies=…)``), so it applies to
    every route including ones a later slice adds, adds no request parameter
    and therefore nothing to the OpenAPI document. It writes to the context the
    middleware opened and cleared; nothing here needs to clean up.

    **`async` is load-bearing.** FastAPI runs a *sync* dependency in a worker
    thread, and `anyio` gives that thread a **copy** of the request's context —
    so a `ContextVar` bound there is bound on the copy and the endpoint's own
    log lines never see it. An async dependency runs in the request's task, and
    the binding is what every line under it inherits.

    Args:
        request: The inbound request, after routing.
    """
    template = getattr(request.scope.get("route"), "path", None)
    if isinstance(template, str):
        structlog.contextvars.bind_contextvars(route=template)


def _lifespan(settings: Settings) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build the lifespan handler that owns process-wide API resources."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from policy_atlas.runtime.process import build_runtime, build_worker
        from policy_atlas.runtime.worker import STOP_SIGNAL_STEP_END_S

        runtime = build_runtime(settings)
        engine = runtime.engine
        limit_request_lock_waits(engine)
        # In ``in_process`` mode this process runs the worker loop; in
        # ``service`` mode it only keeps a heartbeat row and starts no walk.
        # A process that starts marks no run interrupted: the leases cover it.
        worker = build_worker(
            runtime,
            settings,
            kind="api",
            runs_walks=settings.worker_mode == "in_process",
        )
        worker.register()
        if settings.worker_loop:
            worker.start()
        app.state.worker = worker
        http_client = httpx.Client(timeout=httpx.Timeout(5.0), follow_redirects=False)
        # Built once at boot so a bad Langfuse configuration fails the start,
        # not the first traced request. Per-request get_langfuse() calls return
        # this same client (the SDK keeps one client per public key).
        tracing.get_langfuse()
        app.state.engine = engine
        from policy_atlas.api import model_jobs

        job_executor = app.state.job_executor = model_jobs.new_executor()
        app.state.http_client = http_client
        app.state.authenticator = JwtAuthenticator(settings, http_client)
        # The problem report email (ADR 0051, amendment of 2026-12-03). Without
        # the four sender settings there is no mailer, and a report is stored
        # and not emailed.
        app.state.mail_settings = mail_settings = mail_settings_from(settings)
        app.state.mailer = None
        if mail_settings is not None:
            from policy_atlas.ops.mail import SesMailer, ses_client

            # Credentials come from the task role; the region is the pool's.
            app.state.mailer = SesMailer(
                ses_client(identity_from_issuer(settings.oidc_issuer).region), mail_settings
            )
        streams = app.state.streams = StreamRegistry()
        # On the stop signal every stream ends at once, before the server waits
        # for open responses (it would wait for ever on a stream).
        signalled: list[float] = []

        def on_stop_signal() -> None:
            signalled.append(time.monotonic())
            streams.stop()

        put_back_signals = chain_stop_signal(on_stop_signal)
        listener: asyncio.Task[None] | None = None
        # Jobs of a process that died are failed by every live process's sweep.
        sweeper = (
            asyncio.create_task(_lost_job_loop(engine, settings, worker))
            if settings.worker_loop
            else None
        )
        if settings.events_notify:
            from policy_atlas.runtime.worker import wake_local_workers

            listener = asyncio.create_task(
                listen(streams, settings.database_url, on_run_status=wake_local_workers)
            )
        try:
            from policy_atlas.api.deps import warn_on_partial_live_keys

            warn_on_partial_live_keys()
            log_api_ready(ingest_mode=settings.ingest_mode)
            yield
        finally:
            log_api_stopping()
            streams.stop()
            put_back_signals()
            for background in (listener, sweeper):
                if background is not None:
                    background.cancel()
                    with suppress(asyncio.CancelledError):
                        await background
            # First no new run, and the held runs told to stop at their step
            # end, so a long model job does not use up their time.
            worker.close_claims()
            # The jobs finish next, while the heartbeat still runs: a sweep
            # elsewhere must not fail a job this process is finishing.
            job_executor.shutdown(wait=True)
            # Its runs stop at their step end and go back to the queue, inside
            # the time the stop signal left.
            waited = time.monotonic() - signalled[0] if signalled else 0.0
            worker.shutdown(step_end_s=max(0.0, STOP_SIGNAL_STEP_END_S - waited))
            http_client.close()
            runtime.close()

    return lifespan


def _ops_lifespan(
    settings: Settings,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build the isolated operations-service lifespan.

    The operations service owns the identity provider and optional signup sweep,
    but never starts the API process's executor, worker or ingest consumer.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # A database error's traceback must not carry bound parameters: on
        # this host they can be email addresses (``db.create`` hides them).
        engine = db.create(
            settings.database_url,
            pool_pre_ping=True,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
        )
        http_client = httpx.Client(timeout=httpx.Timeout(5.0), follow_redirects=False)
        app.state.engine = engine
        app.state.http_client = http_client
        app.state.authenticator = JwtAuthenticator(settings, http_client)
        identity = identity_from_issuer(settings.oidc_issuer)
        app.state.identity = identity
        app.state.mail_settings = mail_settings = mail_settings_from(settings)
        app.state.mailer = None
        # Announcement pictures: the bucket when one is set, a local folder in
        # local development (no Cognito client), else none (the route answers 503).
        image_store: UploadStore | None = None
        if settings.announcement_image_bucket:
            image_store = S3UploadStore(settings.announcement_image_bucket)
        elif identity.cognito is None:
            image_store = LocalUploadStore(Path(os.environ.get(DIR_ENV, ".uploads")))
        app.state.announcement_image_store = image_store
        if mail_settings is not None:
            from policy_atlas.ops.announcements import resume_all
            from policy_atlas.ops.mail import SesMailer, ses_client

            # Credentials come from the task role; the region is the pool's (or
            # the default when there is none).
            mailer = SesMailer(
                ses_client(identity.region), mail_settings,
                reader=ses_client(identity.region, retry=True),
            )
            app.state.mailer = mailer
            # Finish any send a stop cut short.
            resume_all(engine, mailer, mail_settings)
        if settings.ops_ui_dir is None or not settings.ops_ui_dir.is_dir():
            log.info("ops.ui_absent", ops_ui_dir=str(settings.ops_ui_dir))
        # Always running: each tick reads the self-signup switch, so an operator
        # turns the sweep on or off from the ops pages without a deploy.
        task = asyncio.create_task(_sweep_loop(engine, identity, settings))
        app.state.sweep_task = task
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            http_client.close()
            engine.dispose()

    return lifespan


def mail_settings_from(settings: Settings) -> MailSettings | None:
    """Build the announcement email settings when all four are configured.

    Args:
        settings: The application settings.

    Returns:
        The sender, the reply address and the two public addresses, or ``None``
        when any is missing (then the operations service sends no email).
    """
    from_address = settings.announcement_from_address
    reply_to = settings.announcement_reply_to
    site_url = settings.public_site_url
    api_url = settings.public_api_url
    if from_address is None or reply_to is None or site_url is None or api_url is None:
        return None
    return MailSettings(
        from_address=from_address, reply_to=reply_to, site_url=site_url, api_url=api_url
    )


def identity_from_issuer(issuer: str) -> Identity:
    """Build the optional Cognito seam encoded by an OIDC issuer URL.

    Args:
        issuer: The configured OIDC issuer.

    Returns:
        A Cognito client and its pool metadata for a Cognito issuer, otherwise
        an empty identity for the local development issuer.
    """
    match = re.fullmatch(
        r"https://cognito-idp\.([a-z0-9-]+)\.amazonaws\.com/([^/?#]+)", issuer
    )
    if match is None:
        return Identity(None, None, None)
    region, pool_id = match.groups()
    import boto3

    return Identity(boto3.client("cognito-idp", region_name=region), pool_id, region)


async def _lost_job_loop(engine: Engine, settings: Settings, worker: Worker) -> None:
    """Fail, every heartbeat interval, the jobs of processes that died; a failing pass is logged."""
    from policy_atlas.api import model_jobs

    while True:
        await asyncio.sleep(settings.heartbeat_seconds)
        try:
            await asyncio.to_thread(model_jobs.sweep_lost, engine, worker)
        except Exception:
            log.exception("model_job.sweep_failed")


async def _sweep_loop(engine: Engine, identity: Identity, settings: Settings) -> None:
    """Run the self-signup sweep every minute; a failing tick is logged, never fatal.

    A tick does nothing while the self-signup switch is off.

    The sweep itself lives in :mod:`policy_atlas.ops.sweep` and takes the clock,
    so its tests call it directly and never sleep (plan P10).
    """
    while True:
        await asyncio.sleep(60)
        try:
            from policy_atlas.ops.sweep import sweep_once

            await asyncio.to_thread(sweep_once, engine, identity, settings)
        except Exception:
            log.exception("ops.sweep_failed")


def _install_exception_handlers(app: FastAPI) -> None:
    """Install the one contract error-envelope implementation on an app."""

    @app.exception_handler(ApiConflict)
    async def api_conflict_handler(_: Request, exc: ApiConflict) -> JSONResponse:
        return _error_response(409, exc.code, exc.message, exc.details)

    @app.exception_handler(ApiUnprocessable)
    async def api_unprocessable_handler(_: Request, exc: ApiUnprocessable) -> JSONResponse:
        return _error_response(422, exc.code, exc.message, exc.details)

    @app.exception_handler(ApiNotFound)
    async def api_not_found_handler(_: Request, exc: ApiNotFound) -> JSONResponse:
        return _error_response(404, exc.code, exc.message)

    @app.exception_handler(ApiCapacity)
    async def api_capacity_handler(_: Request, exc: ApiCapacity) -> JSONResponse:
        return _error_response(429, exc.code, exc.message)

    @app.exception_handler(SqlPoolTimeout)
    async def pool_timeout_handler(_: Request, exc: SqlPoolTimeout) -> JSONResponse:
        # No database connection came free in time: the server is busy, not broken.
        log.warning("api.busy", reason="pool_timeout")
        return _busy()

    @app.exception_handler(OperationalError)
    async def operational_error_handler(_: Request, exc: OperationalError) -> JSONResponse:
        if isinstance(exc.orig, LockNotAvailable):
            # A walk holds the task's event log longer than a request may wait.
            log.warning("api.busy", reason="lock_timeout")
            return _busy()
        log.exception("api.unhandled_exception", exception_type=type(exc).__name__)
        return _error_response(500, "internal", "internal server error")

    @app.exception_handler(StreamLimit)
    async def stream_limit_handler(_: Request, exc: StreamLimit) -> JSONResponse:
        # The browser falls back to a slow timer and tries a stream again later.
        return _error_response(
            429,
            "stream_limit",
            "too many open event streams",
            headers={"Retry-After": str(STREAM_RETRY_AFTER_SECONDS)},
        )

    @app.exception_handler(EditRefused)
    async def edit_refused_handler(_: Request, exc: EditRefused) -> JSONResponse:
        # A theory-of-change edit that cannot apply.
        if exc.status == 404:
            return _error_response(404, "toc_not_found", exc.message)
        if exc.status == 422:
            return _error_response(422, "toc_invalid", exc.message)
        return _error_response(409, exc.code, exc.message)

    @app.exception_handler(LabsError)
    async def labs_error_handler(_: Request, exc: LabsError) -> JSONResponse:
        # A Labs refusal raised after the task's access check passed.
        return _error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"loc": error["loc"], "type": error["type"]} for error in exc.errors()]
        return _error_response(422, "validation_error", "request validation failed", details)

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 401:
            return _error_response(
                401,
                "unauthenticated",
                "authentication is required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if exc.status_code == 404:
            # Deliberately generic: cross-owner and absent must stay
            # byte-identical (BOLA pin) — never pass router detail through.
            return _error_response(404, "not_found", "resource not found")
        # This spends the 403 that web-api.md § Auth boundary pre-reserved: the
        # row is readable, the action is not. Distinct from 404 by design —
        # hiding a colleague's row from a colleague who can already see it
        # would be theatre. A 502 is a service this one calls (the email
        # service) that refused or failed.
        code = _HTTP_CODES.get(exc.status_code, "internal")
        return _error_response(exc.status_code, code, http_error_message(exc))

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
        log.exception("api.unhandled_exception", exception_type=type(exc).__name__)
        return _error_response(500, "internal", "internal server error")


#: The error code the answer gives for each HTTP status a router raises.
_HTTP_CODES = {
    400: "malformed",
    403: "forbidden",
    422: "validation_error",
    502: "upstream_failed",
    503: "unavailable",
}
#: The message for each such status when the router gave no detail of its own.
_HTTP_DEFAULT_MESSAGES = {
    400: "malformed request",
    403: "action is not permitted",
    422: "request validation failed",
    502: "an outside service failed",
    503: "service unavailable",
}


def http_error_message(exc: StarletteHTTPException) -> str:
    """The message the error answer shows for an HTTP exception a router raised.

    Router-authored 400, 403, 422, 502 and 503 details are user-actionable
    ("change_mode requires a supported new_mode"); surfacing them is the point
    of raising with a message. A 401 and a 404 are fixed (a 404 must stay
    byte-identical for a row that is absent and one that is hidden).

    Args:
        exc: The exception.

    Returns:
        The message.
    """
    if exc.status_code == 401:
        return "authentication is required"
    if exc.status_code == 404:
        return "resource not found"
    if exc.status_code not in _HTTP_DEFAULT_MESSAGES:
        return "internal server error"
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail else None
    return detail or _HTTP_DEFAULT_MESSAGES[exc.status_code]


def _busy() -> JSONResponse:
    """The 503 "busy, try again" answer, with ``Retry-After``."""
    return _error_response(
        503,
        "busy",
        "the service is busy; try again shortly",
        headers={"Retry-After": str(BUSY_RETRY_AFTER_SECONDS)},
    )


def _error_response(
    status_code: int,
    code: str,
    message: str,
    details: Any | None = None,
    *,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Serialize a contract error envelope without exposing implementation details."""
    envelope = ErrorEnvelope(error=ErrorBody(code=code, message=message, details=details))
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(envelope.model_dump(exclude_none=True)),
        headers=headers,
    )
