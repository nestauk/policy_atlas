"""The reads package's model seam.

One call today: the first read of one document
(:mod:`~policy_atlas.options_scoping.reads.first_read_prompt`), on the
``first_read`` route step. The backend takes the assembled messages, so the
step owns the prompt assembly and the stub can record exactly what was sent.
:class:`StubReadsBackend` is deterministic and makes no call.
"""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Callable
from typing import Any, Protocol

from langfuse import Langfuse
from openai.types.chat import ChatCompletionMessageParam

from policy_atlas.core.model_routes import route
from policy_atlas.core.openai_client import resolve_openai_client, traced_parse
from policy_atlas.core.usage import UsageResult
from policy_atlas.evidence_search.synthesis.cache_modes import cache_mode_for
from policy_atlas.options_scoping.reads.first_read_prompt import (
    FIRST_READ_MAX_OUTPUT_TOKENS,
    FIRST_READ_PROMPT_VERSION,
    FirstReadWire,
    OutlinePart,
    ReadNote,
)

#: The route step of the first-read call.
FIRST_READ_STEP = "first_read"


class ReadsBackend(Protocol):
    """The reads package's model seam."""

    @property
    def mode(self) -> str:
        """``"live"`` or ``"stub"``."""
        ...

    def first_read(
        self, messages: list[ChatCompletionMessageParam]
    ) -> UsageResult[FirstReadWire]:
        """Make one document's first-read call.

        Called from a thread pool: one call for each document, several at once.

        Args:
            messages: The assembled first-read messages.

        Returns:
            The parsed first read and token usage.
        """
        ...


class OpenAIReadsBackend:
    """Live implementation of the reads seam, through ``core/openai_client.py``.

    Args:
        api_key: Optional API key; the route's key variable otherwise.
        langfuse_client: Optional Langfuse client; tracing is a no-op without one.
        session_id: Optional Langfuse session id.

    Raises:
        RuntimeError: If no API key is provided or configured.
    """

    mode = "live"

    def __init__(
        self,
        api_key: str | None = None,
        langfuse_client: Langfuse | None = None,
        session_id: uuid.UUID | None = None,
    ) -> None:
        self._client = resolve_openai_client(api_key, backend_name="OpenAIReadsBackend")
        self._langfuse_client = langfuse_client
        self._session_id = session_id

    def first_read(
        self, messages: list[ChatCompletionMessageParam]
    ) -> UsageResult[FirstReadWire]:
        """One first-read call on its route step (see :class:`ReadsBackend`)."""
        return traced_parse(
            self._client,
            self._langfuse_client,
            messages=messages,
            response_format=FirstReadWire,
            model=route().model_for(FIRST_READ_STEP),
            step=FIRST_READ_STEP,
            reasoning_effort=route().effort_for(FIRST_READ_STEP),
            timeout_s=route().timeout_for(FIRST_READ_STEP),
            prompt_cache=cache_mode_for(FIRST_READ_STEP),
            max_output_tokens=FIRST_READ_MAX_OUTPUT_TOKENS,
            usage_event="first_read.usage",
            label=FIRST_READ_STEP,
            name=FIRST_READ_STEP,
            prompt_version=FIRST_READ_PROMPT_VERSION,
            session_id=self._session_id,
        )


_FIRST_LINE = re.compile(r"^(\d+)\| (.+)$", re.MULTILINE)


def _stub_first_read(messages: list[ChatCompletionMessageParam]) -> FirstReadWire:
    """A first read whose one note quotes the first numbered line it was sent."""
    content = str(messages[-1].get("content", ""))
    first = _FIRST_LINE.search(content.split("THE TEXT, with line numbers (data):", 1)[-1])
    notes = (
        [
            ReadNote(
                topic="problem",
                note="Stub note.",
                basis="measured",
                quote=" ".join(first.group(2).split()[:40]),
                line_from=int(first.group(1)),
                line_to=int(first.group(1)),
            )
        ]
        if first
        else []
    )
    last = int(first.group(1)) if first else 1
    return FirstReadWire(
        card="Stub card.",
        kind="other",
        publisher_kind="other",
        schemes=[],
        data_years=None,
        notes=notes,
        outline=[OutlinePart(line_from=1, line_to=last, holds="Stub outline.")],
        not_covered="Stub.",
    )


class StubReadsBackend:
    """Deterministic zero-egress reads backend for tests and local runs.

    ``first_read`` answers with ``responder(messages)`` when one is given (a
    raised exception fails the call), else with one note quoting the first
    numbered line it was sent, the card ``"Stub card."`` and one outline part.
    Every call's messages are recorded in :attr:`calls` under a lock.

    Args:
        responder: Optional answer for each call.
    """

    mode = "stub"

    def __init__(
        self, responder: Callable[[list[ChatCompletionMessageParam]], FirstReadWire] | None = None
    ) -> None:
        self._responder = responder or _stub_first_read
        self._lock = threading.Lock()
        self.calls: list[list[Any]] = []

    def first_read(
        self, messages: list[ChatCompletionMessageParam]
    ) -> UsageResult[FirstReadWire]:
        """Answer one first read (see the class docstring)."""
        with self._lock:
            self.calls.append(list(messages))
        return self._responder(messages), None
