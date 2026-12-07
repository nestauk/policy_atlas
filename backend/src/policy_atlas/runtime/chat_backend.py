"""The chat moment's backend seam and its deterministic stub.

The live OpenAI adapter arrives with the streaming phase behind the
provider-neutral wire pin; until then every test path runs on the stub. The
loop mechanics live in the shared bounded tool-loop kernel
(``run_tool_loop``) with ``emit_answer`` as the chat moment's final emitter.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NotRequired, Protocol, TypedDict

from policy_atlas.core.usage import TokenUsage, UsageResult
from policy_atlas.evidence_search.synthesis.synthesis_tools import CarriedCall, ToolExchange
from policy_atlas.runtime.chat_prompt import ChatAnswerWire, ChatCitationWire, ChatClaimWire

_NO_USAGE = TokenUsage(prompt=None, completion=None, total=None)


class ChatTurn(TypedDict):
    """One backend turn: exactly one of ``tool_calls`` or ``answer``.

    ``carried`` (live backend only) is parallel to ``tool_calls``: for each
    call, the model turn it came from, which the answer's loop keeps in memory
    to send back on its next request. Traces leave it out (:func:`traceable_turn`).
    """

    answer: ChatAnswerWire | None
    tool_calls: list[dict[str, Any]]
    carried: NotRequired[list[CarriedCall]]


def traceable_turn(turn: Mapping[str, object]) -> dict[str, object]:
    """The turn without its ``carried`` entries: the form a trace may record.

    Args:
        turn: One chat turn as a backend returned it.

    Returns:
        A copy of the turn with no ``carried`` key.
    """
    return {key: value for key, value in turn.items() if key != "carried"}


class ChatBackend(Protocol):
    """The chat writer seam — one schema-constrained provider call per turn."""

    @property
    def mode(self) -> str:
        """``"live"`` or ``"stub"``; read-only so wrappers can proxy it."""
        ...

    def chat_turn(
        self,
        messages: list[dict[str, str]],
        transcript: list[ToolExchange],
        *,
        force_emit: bool,
        max_output_tokens: int | None = None,
        on_delta: Callable[[str], None] | None = None,
        carried: Sequence[CarriedCall | None] | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> UsageResult[ChatTurn]:
        """Produce one loop turn: read-tool calls, or the answer emission.

        Args:
            messages: Assembled chat messages (frame + window + question).
            transcript: Executed tool exchanges so far this turn.
            force_emit: True on the final turn — the backend must emit.
            max_output_tokens: Generated-answer ceiling the provider call
                must honour (plan pin 4096); the stub records it only.
            on_delta: Optional provider-neutral prose callback for the final
                emission only.
            carried: One entry per exchange: the model turn it came from, to
                send back instead of the rebuilt messages on the next tool
                turn, the reply and its parse (a backend with no model may
                ignore it).
            tools: The read tools' definitions the model is offered, or
                ``None`` for chat's standard set (passage search, findings,
                lookup).

        Returns:
            The turn plus token usage.
        """
        ...


class StubChatBackend:
    """Deterministic chat backend for tests: one search, then a cited answer.

    Turn 1 issues one ``search_chunks`` call for the question text (a
    ``search_text`` call when offered the document tools); the next turn emits
    a one-claim answer citing the first chunk the loop returned.
    With no returned chunks it emits an honest evidence-not-held answer with
    zero citations. No provider, no network.
    """

    mode = "stub"

    def chat_turn(
        self,
        messages: list[dict[str, str]],
        transcript: list[ToolExchange],
        *,
        force_emit: bool,
        max_output_tokens: int | None = None,
        on_delta: Callable[[str], None] | None = None,
        carried: Sequence[CarriedCall | None] | None = None,
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> UsageResult[ChatTurn]:
        del max_output_tokens, on_delta, carried  # no provider to cap or send back to
        question = messages[-1]["content"] if messages else ""
        if not transcript and not force_emit:
            # Offered the document tools in place of passage search, it searches
            # the documents' text for the question's last word.
            words = re.findall(r"\w+", question)
            call = (
                {"tool": "search_text", "arguments": {"words": words[-1] if words else ""}}
                if tools is not None
                else {"tool": "search_chunks", "arguments": {"query": question[:200]}}
            )
            return {"answer": None, "tool_calls": [call]}, _NO_USAGE
        chunk_id = _first_chunk_id(transcript)
        if chunk_id is None:
            answer = ChatAnswerWire(
                prose="The evidence base does not hold material on this question.",
                citations=[],
                claims=[],
                evidence_not_held=True,
            )
        else:
            claim_text = "The committed evidence addresses this question"
            answer = ChatAnswerWire(
                prose=f"{claim_text} [1].",
                citations=[ChatCitationWire(id=chunk_id, quote="stub quote")],
                claims=[ChatClaimWire(text=claim_text, citation_indexes=[1])],
            )
        return {"answer": answer, "tool_calls": []}, _NO_USAGE


def _first_chunk_id(transcript: list[ToolExchange]) -> str | None:
    """Return the first chunk id a ``search_chunks`` or ``search_text`` exchange returned."""
    for exchange in transcript:
        if exchange["tool"] == "search_text":
            for hit in exchange["result"].get("hits", []):
                for group in hit.get("chunks", []):
                    return str(group["chunk_id"])
        if exchange["tool"] != "search_chunks":
            continue
        chunks = exchange["result"].get("chunks", [])
        if isinstance(chunks, list):
            for chunk in chunks:
                if (
                    isinstance(chunk, dict)
                    and isinstance(chunk.get("chunk_record_id"), str)
                    and not chunk.get("skipped_over_budget")
                ):
                    return str(chunk["chunk_record_id"])
    return None
