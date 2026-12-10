"""PostHog OTLP log export for lifecycle milestones added by this integration only."""

from __future__ import annotations

import contextlib
import logging
from typing import Protocol


class _FlushableLogProvider(Protocol):
    """The portion of the OTel logger provider used at shutdown."""

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        """Flush queued records.

        Args:
            timeout_millis: The longest wait, in milliseconds.

        Returns:
            Whether every record was sent in time.
        """


#: The longest wait at shutdown for queued PostHog logs, and for queued Bedrock
#: spans (:mod:`policy_atlas.core.posthog_ai`), in milliseconds.
POSTHOG_FLUSH_TIMEOUT_MS = 5_000

_LOGGER_NAME = "policy_atlas.posthog_export"
_logger = logging.getLogger(_LOGGER_NAME)
_logger.setLevel(logging.INFO)
_logger.propagate = False

_log_provider: _FlushableLogProvider | None = None


def configure_posthog_log_exporter(project_token: str, host: str) -> bool:
    """Attach an OTLP handler to the dedicated PostHog logger when available.

    This deliberately does not attach to the root logger or the application's
    structlog output: only lifecycle lines emitted by this module leave for
    PostHog Logs.

    Args:
        project_token: The PostHog project token.
        host: The PostHog host address.

    Returns:
        Whether the exporter is attached. False when the OpenTelemetry packages
        are missing or the setup failed.
    """
    global _log_provider
    if _log_provider is not None:
        return True

    try:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor

        provider = LoggerProvider()
        exporter = OTLPLogExporter(
            endpoint=f"{host.rstrip('/')}/i/v1/logs",
            headers={"Authorization": f"Bearer {project_token}"},
        )
        provider.add_log_record_processor(BatchLogRecordProcessor(exporter))
        _logger.addHandler(LoggingHandler(logger_provider=provider))
        _log_provider = provider
    except Exception:
        # Optional observability setup must not prevent the API from serving.
        return False

    _logger.info("posthog_log_exporter_configured", extra={"service_name": "policy-atlas"})
    return True


def log_api_ready(*, ingest_mode: str) -> None:
    """Record that the API has finished creating its process resources.

    Args:
        ingest_mode: The API's ingest mode, sent with the log line.
    """
    if _log_provider is not None:
        _logger.info("api_resources_ready", extra={"ingest_mode": ingest_mode})


def log_api_stopping() -> None:
    """Record the beginning of the API's orderly shutdown."""
    if _log_provider is not None:
        _logger.info("api_shutdown_started")


def flush_posthog_logs() -> None:
    """Flush the dedicated log exporter during application shutdown.

    Waits up to :data:`POSTHOG_FLUSH_TIMEOUT_MS`. Never raises.
    """
    if _log_provider is None:
        return
    # Log delivery must never interfere with process shutdown.
    with contextlib.suppress(Exception):
        _log_provider.force_flush(timeout_millis=POSTHOG_FLUSH_TIMEOUT_MS)
