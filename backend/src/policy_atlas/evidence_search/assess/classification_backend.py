"""Classification backend seam for the classify_v2 call."""

from __future__ import annotations

from typing import Any, Protocol, cast

from langfuse import Langfuse
from openai.types.responses import EasyInputMessageParam

from policy_atlas.core import tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.openai_client import parse_structured, resolve_openai_client
from policy_atlas.core.prompt_fields import confidence_is_valid, scrub_nul
from policy_atlas.core.usage import UsageResult, usage_details, usage_metadata
from policy_atlas.evidence_search.assess.classify_prompt import (
    CLASSIFY_EFFORT,
    CLASSIFY_MAX_OUTPUT_TOKENS,
    CLASSIFY_MODEL,
    CLASSIFY_PROMPT_VERSION,
    ClassifyEnvelopePayload,
    ClassifyWire,
    EvidenceType,
    build_classify_messages,
)
from policy_atlas.evidence_search.synthesis.cache_modes import cache_mode_for


class ClassificationBackend(Protocol):
    """The classification seam for document evidence-type calls.

    Backends return structurally parsed output only; a transport, parse, or
    code-side validation failure raises so the caller can apply retry and
    per-document failure policy.
    """

    @property
    def mode(self) -> str:
        """``"live"`` or ``"stub"``; read-only so wrappers can proxy it."""
        ...

    def classify(self, payload: ClassifyEnvelopePayload) -> UsageResult[ClassifyWire]:
        """Classify one document envelope.

        Args:
            payload: The document envelope plus provider priors.

        Returns:
            Raw structurally parsed classification output plus token usage.

        Raises:
            RuntimeError: If the backend cannot produce a valid classification.
        """
        ...


def _scrub_classification(wire: ClassifyWire) -> ClassifyWire:
    return wire.model_copy(
        update={
            "reason": scrub_nul(wire.reason),
            "tags": [scrub_nul(tag) for tag in wire.tags],
        }
    )


class OpenAIClassificationBackend:
    """Live OpenAI implementation of the classification seam.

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
        self._client = resolve_openai_client(api_key, backend_name="OpenAIClassificationBackend")
        self._langfuse_client = langfuse_client

    def _classify_once(
        self,
        messages: list[EasyInputMessageParam],
    ) -> UsageResult[ClassifyWire]:
        parsed, usage = parse_structured(
            self._client,
            input=messages,
            text_format=ClassifyWire,
            usage_event="classification.classify.usage",
            label="classification",
            max_output_tokens=CLASSIFY_MAX_OUTPUT_TOKENS,
            model=CLASSIFY_MODEL,
            effort=CLASSIFY_EFFORT,
            prompt_cache=cache_mode_for("classify_document"),
            timeout_s=route().timeout_for("classify_document"),
        )
        return _scrub_classification(parsed), usage

    def classify(self, payload: ClassifyEnvelopePayload) -> UsageResult[ClassifyWire]:
        """Classify one document envelope through structured OpenAI output.

        Args:
            payload: The document envelope plus provider priors.

        Returns:
            Raw structurally parsed classification output plus token usage.

        Raises:
            RuntimeError: If the response cannot be parsed or has invalid confidence.
        """
        messages = build_classify_messages(payload)
        langfuse_client = self._langfuse_client

        def _update(
            span: Any,
            result: UsageResult[ClassifyWire],
        ) -> None:
            wire, usage = result
            span.update(
                usage_details=usage_details(usage),
                input={"messages": messages},
                output=wire.model_dump(),
                model=CLASSIFY_MODEL,
                metadata={
                    "prompt_version": CLASSIFY_PROMPT_VERSION,
                    "tss_id": payload.tss_id,
                    "tag_count": len(wire.tags),
                    **usage_metadata(usage),
                },
            )

        def _score_trace(
            _span: Any,
            result: UsageResult[ClassifyWire],
        ) -> None:
            if langfuse_client is None:
                return
            wire, _usage = result
            confidence = float(wire.confidence)
            tracing.score_trace(
                langfuse_client,
                name="classify_valid",
                value=1.0 if confidence_is_valid(confidence) else 0.0,
                data_type="NUMERIC",
            )
            tracing.score_trace(
                langfuse_client,
                name="classify_confidence",
                value=confidence,
                data_type="NUMERIC",
            )

        wire, usage = tracing.traced_attempts(
            langfuse_client,
            name="classify:document",
            step="classify_document",
            call=lambda: self._classify_once(messages),
            update=_update,
            after=_score_trace,
        )
        if not confidence_is_valid(wire.confidence):
            raise RuntimeError(
                "OpenAI classification response confidence out of range "
                f"for tss_id={payload.tss_id!r}: {wire.confidence}."
            )
        return wire, usage


# Maps metadata sentinel keys to evidence types; first matching sentinel wins.
# Values are taken from EVIDENCE_TYPES (the authoritative list in schema.py).
_STUB_MAP: tuple[tuple[str, EvidenceType], ...] = (
    ("_stub_non_evidence", "Other (Non-evidence documents)"),
    ("_stub_systematic_review", "Systematic Review and Meta-Analysis"),
    ("_stub_rct", "RCTs and Quasi-Experimental Studies"),
    ("_stub_observational", "Observational Research Studies"),
    ("_stub_modelling", "Modelling & Simulation"),
    ("_stub_policy_guidance", "Policy Syntheses & Guidance Documents"),
    ("_stub_qualitative", "Qualitative & Contextual Evidence"),
    ("_stub_expert_opinion", "Expert Opinion and Commentary"),
)
_UNKNOWN_EVIDENCE_TYPE: EvidenceType = "Unknown / Insufficient information"


def _stub_tags(metadata: dict[str, Any]) -> list[str]:
    if "_stub_tags" not in metadata:
        return []
    tags = metadata["_stub_tags"]
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise RuntimeError("_stub_tags sentinel must be a list of strings.")
    return cast(list[str], tags)


class StubClassificationBackend:
    """Deterministic zero-egress classification backend for tests and local runs."""

    mode = "stub"

    def classify(self, payload: ClassifyEnvelopePayload) -> UsageResult[ClassifyWire]:
        """Return sentinel-driven classification output.

        Args:
            payload: The document envelope. ``metadata`` carries stub sentinels;
                it never enters live prompts.

        Returns:
            Deterministic classification output plus no token usage.

        Raises:
            RuntimeError: If ``_stub_classify_failed`` is truthy.
        """
        metadata = payload.metadata
        if metadata.get("_stub_classify_failed"):
            raise RuntimeError("Stub classification failure sentinel.")

        tags = _stub_tags(metadata)
        for sentinel, evidence_type in _STUB_MAP:
            if metadata.get(sentinel):
                return (
                    ClassifyWire(
                        primary_evidence_type=evidence_type,
                        tags=tags,
                        confidence=0.9,
                        reason="Deterministic stub classification.",
                    ),
                    None,
                )
        return (
            ClassifyWire(
                primary_evidence_type=_UNKNOWN_EVIDENCE_TYPE,
                tags=tags,
                confidence=0.9,
                reason="Deterministic stub classification.",
            ),
            None,
        )
