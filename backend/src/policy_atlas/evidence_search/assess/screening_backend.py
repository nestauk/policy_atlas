"""Screening backend seam for the abstract-screen and full-text-screen calls.

Prompt versions live in screen_prompt.py.
"""

from __future__ import annotations

from typing import Any, Protocol

from langfuse import Langfuse
from openai.types.responses import EasyInputMessageParam

from policy_atlas.core import tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.openai_client import parse_structured, resolve_openai_client
from policy_atlas.core.prompt_fields import confidence_is_valid, scrub_nul
from policy_atlas.core.usage import UsageResult, usage_details, usage_metadata
from policy_atlas.evidence_search.assess.screen_prompt import (
    SCREEN_EFFORT,
    SCREEN_FULL_EFFORT,
    SCREEN_FULL_MODEL,
    SCREEN_FULLTEXT_PROMPT_VERSION,
    SCREEN_MAX_OUTPUT_TOKENS,
    SCREEN_MODEL,
    SCREEN_PROMPT_VERSION,
    ScreenEnvelopePayload,
    ScreenFullTextPayload,
    ScreenRepWire,
    build_screen_fulltext_messages,
    build_screen_messages,
)
from policy_atlas.evidence_search.synthesis.cache_modes import PromptCache, cache_mode_for


class ScreeningBackend(Protocol):
    """The screening seam for metadata and full-text relevance calls.

    Backends return one structurally parsed rep per call; transport, parse, and
    code-side validation failures raise so the caller can apply retry and
    per-document failure policy.
    """

    @property
    def mode(self) -> str:
        """``"live"`` or ``"stub"``; read-only so wrappers can proxy it."""
        ...

    def screen_envelope(
        self,
        payload: ScreenEnvelopePayload,
        *,
        rep_index: int = 0,
    ) -> UsageResult[ScreenRepWire]:
        """Screen one document metadata envelope.

        Args:
            payload: The document envelope plus scope intent for one screen rep.
            rep_index: Zero-based consensus rep index, recorded in traces only.

        Returns:
            One parsed screening rep plus token usage.

        Raises:
            RuntimeError: If the backend cannot produce a valid rep.
        """
        ...

    def screen_fulltext(
        self, payload: ScreenFullTextPayload
    ) -> UsageResult[ScreenRepWire]:
        """Screen one full-text window for stage-2 confirmation.

        Args:
            payload: The document title, scope intent, and full-text segments.

        Returns:
            One parsed screening rep plus token usage.

        Raises:
            RuntimeError: If the backend cannot produce a valid rep.
        """
        ...


def _scrub_rep(rep: ScreenRepWire) -> ScreenRepWire:
    return rep.model_copy(update={"reason": scrub_nul(rep.reason)})


class OpenAIScreeningBackend:
    """Live OpenAI implementation of the screening seam.

    Args:
        api_key: Optional OpenAI API key. If omitted, the route's key variable is read
            from the environment; keys are never read from persistent config.
        langfuse_client: Optional Langfuse client. When omitted, tracing is a
            no-op and no Langfuse object is created.

    Raises:
        RuntimeError: If no OpenAI API key is provided or configured.
    """

    mode = "live"

    def __init__(
        self,
        api_key: str | None = None,
        langfuse_client: Langfuse | None = None,
    ) -> None:
        self._client = resolve_openai_client(api_key, backend_name="OpenAIScreeningBackend")
        self._langfuse_client = langfuse_client

    def _parse_once(
        self,
        *,
        messages: list[EasyInputMessageParam],
        usage_event: str,
        model: str,
        effort: str,
        prompt_cache: PromptCache,
        step: str,
    ) -> UsageResult[ScreenRepWire]:
        parsed, usage = parse_structured(
            self._client,
            input=messages,
            text_format=ScreenRepWire,
            usage_event=usage_event,
            label="screening",
            model=model,
            effort=effort,
            prompt_cache=prompt_cache,
            timeout_s=route().timeout_for(step),
            max_output_tokens=SCREEN_MAX_OUTPUT_TOKENS,
        )
        return _scrub_rep(parsed), usage

    def screen_envelope(
        self,
        payload: ScreenEnvelopePayload,
        *,
        rep_index: int = 0,
    ) -> UsageResult[ScreenRepWire]:
        """Screen one document envelope through structured OpenAI output.

        Args:
            payload: The document envelope plus scope intent for one screen rep.
            rep_index: Zero-based consensus rep index, recorded in traces only.

        Returns:
            One parsed screening rep plus token usage.

        Raises:
            RuntimeError: If the response cannot be parsed or has invalid confidence.
        """
        messages = build_screen_messages(payload)
        langfuse_client = self._langfuse_client

        def _update(
            span: Any,
            result: UsageResult[ScreenRepWire],
        ) -> None:
            rep, usage = result
            span.update(
                usage_details=usage_details(usage),
                input={"messages": messages},
                output=rep.model_dump(),
                model=SCREEN_MODEL,
                metadata={
                    "prompt_version": SCREEN_PROMPT_VERSION,
                    "tss_id": payload.tss_id,
                    "rep_index": rep_index,
                    **usage_metadata(usage),
                },
            )

        def _score_trace(
            _span: Any,
            result: UsageResult[ScreenRepWire],
        ) -> None:
            if langfuse_client is None:
                return
            rep, _usage = result
            confidence = float(rep.confidence)
            tracing.score_trace(
                langfuse_client,
                name="screen_rep_valid",
                value=1.0 if confidence_is_valid(confidence) else 0.0,
                data_type="NUMERIC",
            )
            tracing.score_trace(
                langfuse_client,
                name="screen_rep_confidence",
                value=confidence,
                data_type="NUMERIC",
            )

        rep, usage = tracing.traced_attempts(
            langfuse_client,
            name="screen:abstract",
            step="screen_abstract",
            call=lambda: self._parse_once(
                messages=messages,
                usage_event="screening.screen.usage",
                model=SCREEN_MODEL,
                effort=SCREEN_EFFORT,
                prompt_cache=cache_mode_for("screen_abstract"),
                step="screen_abstract",
            ),
            update=_update,
            after=_score_trace,
        )
        if not confidence_is_valid(rep.confidence):
            raise RuntimeError(
                "OpenAI screening response confidence out of range "
                f"for tss_id={payload.tss_id!r}, rep_index={rep_index}: {rep.confidence}."
            )
        return rep, usage

    def screen_fulltext(
        self, payload: ScreenFullTextPayload
    ) -> UsageResult[ScreenRepWire]:
        """Screen one full-text window through structured OpenAI output.

        Args:
            payload: The document title, scope intent, and full-text segments.

        Returns:
            One parsed screening rep plus token usage.

        Raises:
            RuntimeError: If the response cannot be parsed or has invalid confidence.
        """
        messages = build_screen_fulltext_messages(payload)
        langfuse_client = self._langfuse_client

        def _update(
            span: Any,
            result: UsageResult[ScreenRepWire],
        ) -> None:
            rep, usage = result
            span.update(
                usage_details=usage_details(usage),
                input={"messages": messages},
                output=rep.model_dump(),
                model=SCREEN_FULL_MODEL,
                metadata={
                    "prompt_version": SCREEN_FULLTEXT_PROMPT_VERSION,
                    "tss_id": payload.tss_id,
                    "window_index": payload.window_index,
                    **usage_metadata(usage),
                },
            )

        def _score_trace(
            _span: Any,
            result: UsageResult[ScreenRepWire],
        ) -> None:
            if langfuse_client is None:
                return
            rep, _usage = result
            confidence = float(rep.confidence)
            tracing.score_trace(
                langfuse_client,
                name="screen_rep_valid",
                value=1.0 if confidence_is_valid(confidence) else 0.0,
                data_type="NUMERIC",
            )
            tracing.score_trace(
                langfuse_client,
                name="screen_rep_confidence",
                value=confidence,
                data_type="NUMERIC",
            )

        rep, usage = tracing.traced_attempts(
            langfuse_client,
            name="screen:full",
            step="screen_full",
            call=lambda: self._parse_once(
                messages=messages,
                usage_event="screening.screen.usage",
                model=SCREEN_FULL_MODEL,
                effort=SCREEN_FULL_EFFORT,
                prompt_cache=cache_mode_for("screen_full"),
                step="screen_full",
            ),
            update=_update,
            after=_score_trace,
        )
        if not confidence_is_valid(rep.confidence):
            raise RuntimeError(
                "OpenAI full-text screening response confidence out of range "
                f"for tss_id={payload.tss_id!r}, window_index={payload.window_index}: "
                f"{rep.confidence}."
            )
        return rep, usage


class StubScreeningBackend:
    """Deterministic zero-egress screening backend for tests and local runs."""

    mode = "stub"

    def screen_envelope(
        self,
        payload: ScreenEnvelopePayload,
        *,
        rep_index: int = 0,
    ) -> UsageResult[ScreenRepWire]:
        """Return sentinel-driven metadata screening output.

        Args:
            payload: The document envelope. ``metadata`` carries stub sentinels;
                it never enters live prompts.
            rep_index: Accepted for protocol compatibility; ignored by the stub.

        Returns:
            Deterministic screening output plus no token usage.

        Raises:
            RuntimeError: If ``_stub_failed`` is truthy.
        """
        del rep_index
        metadata = payload.metadata
        if metadata.get("_stub_failed"):
            raise RuntimeError("Stub screening failure sentinel.")
        if metadata.get("_stub_not_relevant"):
            return (
                ScreenRepWire(
                    decision="not_relevant",
                    confidence=0.95,
                    reason="Deterministic stub exclusion.",
                ),
                None,
            )
        if metadata.get("_stub_unsure"):
            return (
                ScreenRepWire(
                    decision="unsure",
                    confidence=0.6,
                    reason="Deterministic stub unsure.",
                ),
                None,
            )

        confidence = (
            0.9
            if isinstance(payload.abstract, str) and bool(payload.abstract.strip())
            else 0.7
        )
        return (
            ScreenRepWire(
                decision="relevant",
                confidence=confidence,
                reason="Deterministic stub inclusion.",
            ),
            None,
        )

    def screen_fulltext(
        self, payload: ScreenFullTextPayload
    ) -> UsageResult[ScreenRepWire]:
        """Return sentinel-driven full-text screening output.

        Args:
            payload: The full-text screen payload. ``metadata`` carries stub
                sentinels; it never enters live prompts.

        Returns:
            Deterministic stage-2 screening output plus no token usage.

        Raises:
            RuntimeError: If ``_stub_stage2_failed`` is truthy.
        """
        metadata = payload.metadata
        if metadata.get("_stub_stage2_failed"):
            raise RuntimeError("Stub screening stage-2 failure sentinel.")
        if metadata.get("_stub_stage2_demote"):
            return (
                ScreenRepWire(
                    decision="not_relevant",
                    confidence=0.95,
                    reason="Deterministic stub stage-2 demotion.",
                ),
                None,
            )
        if metadata.get("_stub_stage2_unsure"):
            return (
                ScreenRepWire(
                    decision="unsure",
                    confidence=0.6,
                    reason="Deterministic stub stage-2 unsure.",
                ),
                None,
            )
        return (
            ScreenRepWire(
                decision="relevant",
                confidence=0.9,
                reason="Deterministic stub stage-2 confirmation.",
            ),
            None,
        )
