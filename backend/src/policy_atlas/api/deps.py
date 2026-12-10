"""FastAPI dependency composition root for shared API infrastructure."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, cast

import structlog
from fastapi import HTTPException, Request
from langfuse import Langfuse
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.auth import get_current_user, get_optional_user
from policy_atlas.api.settings import IngestMode, Settings
from policy_atlas.api.titles import TitleWriter
from policy_atlas.core import tracing
from policy_atlas.core.embeddings import (
    EmbeddingBackend,
    StubEmbeddingBackend,
    live_embedding_backend,
)
from policy_atlas.core.model_routes import live_api_key, route
from policy_atlas.core.uploads import UploadStore, store_from_env
from policy_atlas.evidence_search.sourcing.search_live import OpenAlexLiveBackend
from policy_atlas.evidence_search.synthesis.grounding_judge import (
    GroundingJudgeBackend,
    OpenAIGroundingJudgeBackend,
    StubGroundingJudgeBackend,
)
from policy_atlas.ops.mail import Mailer, MailSettings
from policy_atlas.runtime.agent import live_task_agent_and_backends
from policy_atlas.runtime.agent_backend import (
    AgentBackend,
    OpenAIAgentBackend,
    StubAgentBackend,
)
from policy_atlas.runtime.chat_backend import ChatBackend, StubChatBackend
from policy_atlas.runtime.chat_backend_openai import OpenAIChatBackend
from policy_atlas.runtime.runner import RunnerBackends, with_ingest_queue
from policy_atlas.runtime.task_agent import (
    OpenAITaskAgentBackend,
    StubTaskAgentBackend,
    TaskAgentTurnBackend,
)
from policy_atlas.stubs.load import load_test_backends

log = structlog.get_logger()


@dataclass(frozen=True)
class Identity:
    """The operations service's optional Cognito identity-provider client.

    Args:
        cognito: Cognito Identity Provider client, when the issuer names a pool.
        pool_id: Cognito user-pool identifier, when configured.
        region: AWS region that owns the user pool, when configured.
    """

    cognito: Any | None
    pool_id: str | None
    region: str | None


#: Product-egress keys a fully-live deployment is expected to carry; missing
#: entries degrade coverage silently (the pinned live check ran with
#: OVERTON_API_KEY absent and produced an honest-but-thin evidence base).
_LIVE_SEARCH_KEYS = ("OVERTON_API_KEY", "OPENALEX_API_KEY")


def _live() -> bool:
    """Whether API seams compose live provider backends.

    ``PA_BACKEND_MODE`` makes the posture explicit: ``live`` demands the
    core key and fails loud without it,
    ``stub`` pins stubs even on a keyed box (demos, load tests, scans),
    and the default ``auto`` preserves the key-presence switch that
    ``agent`` uses.
    """
    mode = os.environ.get("PA_BACKEND_MODE", "auto").strip().lower()
    if mode == "stub":
        return False
    if mode == "live":
        if not live_api_key():
            raise RuntimeError(
                f"PA_BACKEND_MODE=live requires {route().api_key_env} to be configured"
            )
        return True
    return bool(live_api_key())


def warn_on_partial_live_keys() -> None:
    """Log loudly at boot when live mode runs with an incomplete search key set."""
    if not _live():
        return
    missing = [key for key in _LIVE_SEARCH_KEYS if not os.environ.get(key)]
    if missing:
        log.warning(
            "api.live_backends_missing_search_keys",
            missing=missing,
            consequence="searches degrade to the keyed subset; coverage will be thin",
        )


def get_settings(request: Request) -> Settings:
    """Return app-scoped settings validated during application creation.

    Args:
        request: Incoming request whose application owns the settings.

    Returns:
        The lifespan-independent application configuration.
    """
    return cast(Settings, request.app.state.settings)


def get_identity(request: Request) -> Identity:
    """Return the identity-provider seam owned by the operations lifespan.

    Args:
        request: Incoming request whose application owns the identity seam.

    Returns:
        The configured Cognito identity, or an empty identity in development.
    """
    return cast(Identity, request.app.state.identity)


def require_feedback(element: str) -> Callable[[Request], None]:
    """Build a route dependency that hides a feedback element when its flag is off.

    Args:
        element: A name from ``settings.FEEDBACK_ELEMENTS``.

    Returns:
        A dependency that raises a 404 when the element is off, so the API
        surface with the flag off is the same as before the element.
    """

    def check(request: Request) -> None:
        """Raise a 404 when the element's flag is off."""
        if element not in get_settings(request).feedback_elements:
            raise HTTPException(status_code=404, detail="Not found")

    return check


def get_langfuse_client() -> Langfuse | None:
    """Return the Langfuse client that mirrors feedback events as scores.

    Returns:
        The client, or None when the Langfuse keys are unset. Tests override
        this seam with a fake client to assert the score call.
    """
    return tracing.get_langfuse()


def get_paper_lookup() -> OpenAlexLiveBackend | None:
    """Return the OpenAlex client that resolves a reported missing paper.

    Data source: OpenAlex Works API (publisher: OurResearch; worldwide coverage).

    Returns:
        The live client when the API runs live and ``OPENALEX_API_KEY`` is
        set, else None. With None, only an identifier (a DOI or an OpenAlex
        address) or an exact title of a task document resolves. Tests
        override this seam with a fake.
    """
    key = os.environ.get("OPENALEX_API_KEY")
    if not _live() or not key:
        return None
    return OpenAlexLiveBackend(key, email=os.environ.get("OPENALEX_EMAIL"))


def get_optional_mailer(request: Request) -> Mailer | None:
    """Return the mailer the operations lifespan built, or ``None``.

    Args:
        request: Incoming request whose application may own a mailer.

    Returns:
        The mailer, or ``None`` when the sender settings are absent.
    """
    return cast("Mailer | None", getattr(request.app.state, "mailer", None))


def get_optional_mail_settings(request: Request) -> MailSettings | None:
    """Return the email settings the lifespan built, or ``None``.

    Args:
        request: Incoming request whose application may own the settings.

    Returns:
        The sender, reply and public addresses, or ``None`` when any is unset.
    """
    return cast("MailSettings | None", getattr(request.app.state, "mail_settings", None))


def get_mailer(request: Request) -> Mailer:
    """Return the mailer the operations lifespan built.

    Args:
        request: Incoming request whose application may own a mailer.

    Returns:
        The mailer.

    Raises:
        HTTPException: 503 when the sender settings are absent, so no mailer exists.
    """
    mailer = get_optional_mailer(request)
    if mailer is None:
        raise HTTPException(503, "email sending is not configured")
    return mailer


def get_mail_settings(request: Request) -> MailSettings:
    """Return the announcement email settings the operations lifespan built.

    Args:
        request: Incoming request whose application may own the settings.

    Returns:
        The sender, reply and public addresses.

    Raises:
        HTTPException: 503 when the sender settings are absent.
    """
    mail_settings = getattr(request.app.state, "mail_settings", None)
    if mail_settings is None:
        raise HTTPException(503, "email sending is not configured")
    return cast(MailSettings, mail_settings)


def get_announcement_image_store(request: Request) -> UploadStore:
    """Where announcement pictures go: the store the operations lifespan built.

    Tests override this.

    Args:
        request: Incoming request whose application may own the store.

    Returns:
        The store.

    Raises:
        HTTPException: 503 when neither a bucket nor local development applies.
    """
    store = getattr(request.app.state, "announcement_image_store", None)
    if store is None:
        raise HTTPException(503, "picture storage is not configured")
    return cast(UploadStore, store)


def get_engine(request: Request) -> Engine:
    """Return the process-owned SQLAlchemy engine.

    Args:
        request: Incoming request whose application owns the engine.

    Returns:
        The lifespan-owned SQLAlchemy engine.
    """
    return cast(Engine, request.app.state.engine)


def get_conn(request: Request) -> Generator[Connection, None, None]:
    """Yield a short transaction with atomic commit/rollback semantics.

    Args:
        request: Incoming request whose application owns the engine.

    Yields:
        An open SQLAlchemy connection inside one transaction.
    """
    conn = get_engine(request).connect()
    transaction = conn.begin()
    try:
        yield conn
    except BaseException:
        transaction.rollback()
        raise
    else:
        transaction.commit()
    finally:
        conn.close()


def get_executor(request: Request) -> ThreadPoolExecutor:
    """Return the API process's small pool for work off the request that is not a walk.

    Walks run on the worker (:mod:`policy_atlas.runtime.worker`); this pool
    runs the Theory of change review.

    Args:
        request: Incoming request whose application owns the executor.

    Returns:
        The lifespan-owned pool.
    """
    return cast(ThreadPoolExecutor, request.app.state.run_executor)


def get_job_executor(request: Request) -> ThreadPoolExecutor:
    """Return the API process's pool for model jobs a route answered 202 for.

    Args:
        request: Incoming request whose application owns the pool.

    Returns:
        The lifespan-owned pool.
    """
    return cast(ThreadPoolExecutor, request.app.state.job_executor)


def get_process_id(request: Request) -> uuid.UUID:
    """Return the id of this API process's ``worker`` row, which owns the jobs it runs.

    Args:
        request: Incoming request whose application registered the row.

    Returns:
        The process's worker id.
    """
    return cast(uuid.UUID, request.app.state.worker.worker_id)


def get_task_agent_backend() -> TaskAgentTurnBackend:
    """Build the Task Agent backend for both capabilities, key-driven like `agent`.

    Returns:
        The live OpenAI Task Agent (Langfuse-traced) when `PA_BACKEND_MODE`
        resolves live, else the deterministic stub. Tests override this
        dependency with a scripted backend before creating a client.
    """
    if _live():
        return OpenAITaskAgentBackend(langfuse_client=tracing.get_langfuse())
    return StubTaskAgentBackend()


def get_upload_store() -> UploadStore:
    """Where uploaded files live: S3 when a bucket is configured, else a local folder.

    Tests override this seam with a temporary folder.
    """
    return store_from_env()


def runner_backends_for(
    engine: Engine, *, ingest_mode: IngestMode, ingest_queue_url: str | None = None
) -> RunnerBackends:
    """Build the runner backend bundle, key-driven exactly like `agent`.

    Shared by the request path (:func:`get_runner_backends`) and the startup
    re-execution of interrupted walks (``app._claim_and_execute``).

    Args:
        engine: The process engine; the full-text ingest queue's workers take
            their connections from it.
        ingest_mode: Where full-text ingestion runs (``Settings.ingest_mode``).
        ingest_queue_url: The SQS queue for ``queued`` (``Settings.ingest_queue_url``).

    Returns:
        The full live backend set (search transports, OpenAI components,
        document fetcher, tracing) when the route's key is configured, else
        the egress-free harness defaults; either way with the ingest queue for
        ``ingest_mode`` attached.
    """
    if _live():
        _, backends = live_task_agent_and_backends(tracing.get_langfuse())
    else:
        # STUB_PROFILE set: stubs that take recorded time (load tests).
        backends = load_test_backends() or RunnerBackends()
    return with_ingest_queue(
        backends, engine, ingest_mode=ingest_mode, queue_url=ingest_queue_url
    )


def get_runner_backends(request: Request) -> RunnerBackends:
    """Build the runner backend bundle for a request (see :func:`runner_backends_for`).

    Args:
        request: Incoming request whose application owns the engine and settings.

    Returns:
        The runner backend bundle. Tests override this seam with deterministic
        component doubles.
    """
    settings = get_settings(request)
    return runner_backends_for(
        get_engine(request),
        ingest_mode=settings.ingest_mode,
        ingest_queue_url=settings.ingest_queue_url,
    )


def get_agent_backend() -> AgentBackend:
    """Return the steering-router/watch backend, key-driven like `agent`.

    Returns:
        The live OpenAI agent (the 024 router/watch — free-text
        compilation must go through the real router in live deployments) when
        the route's key is configured, else the deterministic stub.
    """
    if _live():
        return OpenAIAgentBackend(langfuse_client=tracing.get_langfuse())
    return StubAgentBackend()


def get_title_backend() -> TitleWriter:
    """Return the backend that writes task and chat titles.

    Returns:
        The live OpenAI agent backend when the route's key is configured,
        else the deterministic stub (which writes no title).
    """
    if _live():
        return OpenAIAgentBackend(langfuse_client=tracing.get_langfuse())
    return StubAgentBackend()


def get_chat_backend() -> ChatBackend:
    """Return the live streaming chat adapter or deterministic local stub.

    Returns:
        The key-selected chat backend. The component-level chat span owns
        session and trace recording, so this provider stays stateless.
    """
    if _live():
        return OpenAIChatBackend(langfuse_client=tracing.get_langfuse())
    return StubChatBackend()


def get_chat_embedding_backend() -> EmbeddingBackend:
    """Return the retrieval embedder matching the chat provider posture."""
    if _live():
        return live_embedding_backend()
    return StubEmbeddingBackend()


def get_grounding_judge_backend() -> GroundingJudgeBackend:
    """Return the key-selected existing grounding judge backend for chat enrichment."""
    if _live():
        return OpenAIGroundingJudgeBackend(langfuse_client=tracing.get_langfuse())
    return StubGroundingJudgeBackend()


__all__ = [
    "get_conn",
    "get_chat_backend",
    "get_chat_embedding_backend",
    "get_current_user",
    "get_optional_user",
    "get_engine",
    "get_executor",
    "get_langfuse_client",
    "get_paper_lookup",
    "get_grounding_judge_backend",
    "get_agent_backend",
    "get_task_agent_backend",
    "get_runner_backends",
    "runner_backends_for",
    "get_settings",
    "require_feedback",
]
