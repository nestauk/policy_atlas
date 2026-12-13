"""The worker process: ``python -m policy_atlas.worker``.

It takes runs from the queue (the ``capability_run`` table) and walks them,
with the same backends and limits the API process uses. It reads only the
settings a worker needs: no sign-in settings.

``python -m policy_atlas.worker --healthy`` is the container's health check:
it exits 0 when this host's worker row has a heartbeat younger than the
lease, and 1 otherwise, within 10 seconds.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import platform
import signal
import sys
import threading
import uuid
from collections.abc import Callable
from contextlib import suppress

import structlog
from sqlalchemy import create_engine, text

from policy_atlas.api.settings import load_worker_settings
from policy_atlas.core import otel
from policy_atlas.core.logging import configure_logging

log = structlog.get_logger()

#: The namespace this host's worker id is derived in.
_WORKER_ID_NAMESPACE = uuid.UUID("6f1c2a4e-0d8b-4a57-9a43-2f74d1b0c074")


def host_worker_id() -> uuid.UUID:
    """This host's worker id: the same for the worker and for its health check.

    Derived from the container's metadata address when the container service
    (ECS) sets one, which is unique to the container, else from the host name.
    """
    identity = os.environ.get("ECS_CONTAINER_METADATA_URI_V4") or platform.node()
    return uuid.uuid5(_WORKER_ID_NAMESPACE, identity)


def healthy() -> int:
    """Exit code of the health check: 0 when this host's heartbeat is fresh, else 1."""
    try:
        settings = load_worker_settings()
        engine = create_engine(
            settings.database_url, connect_args={"connect_timeout": 5}, hide_parameters=True
        )
        try:
            with engine.connect() as conn:
                conn.execute(text("SET statement_timeout = 4000"))
                fresh = conn.execute(
                    text(
                        "SELECT 1 FROM worker WHERE worker_id = :id "
                        "AND heartbeat_at > now() - make_interval(secs => :lease)"
                    ),
                    {"id": host_worker_id(), "lease": settings.lease_seconds},
                ).first()
        finally:
            engine.dispose()
    except Exception:  # noqa: BLE001 - any failure is "not healthy"
        return 1
    return 0 if fresh is not None else 1


def start_run_notice_listener(database_url: str, wake: Callable[[], None]) -> Callable[[], None]:
    """Wake the worker as soon as a run is queued, instead of at its next timed scan.

    The database sends a short notice when a run is queued or ends (only when
    the ``EVENTS_NOTIFY`` setting is on). This starts a background thread that
    listens for those notices, using the same listener as the API process
    (:func:`policy_atlas.api.streams.listen`): it checks the connection every
    few seconds and connects again after any failure, logging it. A lost
    connection never stops the worker; its timed scan still finds every run.

    Args:
        database_url: The database (SQLAlchemy form).
        wake: Called for each notice of a run queued or ended (the worker's
            :meth:`~policy_atlas.runtime.worker.Worker.wake`).

    Returns:
        A function that stops the listener. It returns at once in practice,
        and waits at most two seconds.
    """
    from policy_atlas.api.streams import StreamRegistry, listen

    loop = asyncio.new_event_loop()
    # The registry holds no streams: a worker process serves none, it only wakes.
    task = loop.create_task(listen(StreamRegistry(), database_url, on_run_status=wake))

    def run() -> None:
        with suppress(asyncio.CancelledError):
            loop.run_until_complete(task)
        loop.close()

    thread = threading.Thread(target=run, name="policy-atlas-run-notices", daemon=True)
    thread.start()

    def stop() -> None:
        with suppress(RuntimeError):  # the loop already closed
            loop.call_soon_threadsafe(task.cancel)
        thread.join(timeout=2.0)

    return stop


def main(argv: list[str] | None = None) -> int:
    """Run the worker until a stop signal, or answer the health check.

    Args:
        argv: Command-line arguments (``--healthy``); ``None`` reads ``sys.argv``.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(prog="python -m policy_atlas.worker")
    parser.add_argument(
        "--healthy", action="store_true", help="exit 0 when this worker's heartbeat is fresh"
    )
    args = parser.parse_args(argv)
    if args.healthy:
        return healthy()
    configure_logging()
    otel.configure()
    # Imported here: the health check needs none of the walk machinery.
    from policy_atlas.core import posthog_ai
    from policy_atlas.runtime.process import build_runtime, build_worker

    settings = load_worker_settings()
    # Installed before the runtime: building the backends turns on the Bedrock spans.
    posthog_ai.install(
        posthog_ai.build_client(
            settings.posthog_project_token, settings.posthog_host, settings.posthog_environment
        )
    )
    runtime = build_runtime(settings)
    worker = build_worker(
        runtime, settings, kind="worker", runs_walks=True, worker_id=host_worker_id()
    )
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    worker.register()
    worker.start()
    stop_listener = (
        start_run_notice_listener(settings.database_url, worker.wake)
        if settings.events_notify
        else None
    )
    log.info("worker.ready", worker_id=str(worker.worker_id), release=settings.release)
    stop.wait()
    log.info("worker.stopping", worker_id=str(worker.worker_id))
    if stop_listener is not None:
        stop_listener()
    # The runs it holds stop at their step end and go back to the queue; one
    # still in its step after the wait is taken over by another worker.
    worker.shutdown()
    runtime.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
