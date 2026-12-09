"""The analyst: one working paper on one question, written with the read tools.

An analyst opens with the shared analyst prompt and the caller's brief, then
works as a tool loop (the shared ``run_tool_loop``) over the documents the
caller holds: a document's notes, a word search, a line read, the catalogue.
It ends by emitting its paper, checked against the wire model the caller
passes. The first
:data:`~policy_atlas.options_scoping.reads.limits.ANALYST_CALLS_PER_TURN` tool
calls of a turn run; the rest come back to the model as not run. After
:data:`~policy_atlas.options_scoping.reads.limits.ANALYST_TOOL_CALLS` tool calls,
or on turn :data:`~policy_atlas.options_scoping.reads.limits.ANALYST_TURNS`, one
last turn offers no tools and asks for the paper from what was read; the result
then says the tool calls ran out.

The same function serves the baseline's papers and, later, an option's.
"""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable, Hashable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from typing import Any

import structlog

from policy_atlas.evidence_search.synthesis.synthesis_tools import (
    CarriedHistory,
    ToolExchange,
    ToolValidationError,
    run_tool_loop,
)
from policy_atlas.options_scoping.reads.analyst_prompt import (
    ANALYST_LAST_TURN,
    AnalystBrief,
    AnalystPaperWire,
    build_analyst_messages,
)
from policy_atlas.options_scoping.reads.limits import (
    ANALYST_CALLS_PER_TURN,
    ANALYST_TOOL_CALLS,
    ANALYST_TURNS,
)
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.tools import DocumentTools

log = structlog.get_logger()

#: Added to the paper text of an analyst whose tool calls ran out. "Own reading:"
#: is the marker the writers treat as the analyst's own sentence.
RAN_OUT_PARAGRAPH = (
    "Own reading: The limit on tool calls was reached before this paper was written, "
    "so it may leave out material that the documents hold."
)


@dataclass(frozen=True)
class AnalystResult:
    """One analyst's paper and how it was made.

    Attributes:
        paper: The emitted paper, checked against the caller's wire model.
        tool_calls_ran_out: True when the tool-call limit was reached and the
            paper was asked for without tools.
        tool_calls: Tool calls requested, rejected ones included.
        tool_call_counts: Tool calls run, by tool.
        rejected_tool_calls: Calls refused (unknown tool, bad arguments, over
            the per-turn limit, a malformed paper).
        turns: Model turns taken.
        usage_totals: Token usage over every turn.
    """

    paper: AnalystPaperWire
    tool_calls_ran_out: bool
    tool_calls: int
    tool_call_counts: dict[str, int]
    rejected_tool_calls: int
    turns: int
    usage_totals: dict[str, int]

    def meta(self) -> dict[str, Any]:
        """The paper's emission fields other than its text, with the tool-call counts.

        Returns:
            A JSON-ready dict for ``scoping_paper.meta``.
        """
        return {
            **self.paper.model_dump(mode="json", exclude={"paper_markdown"}),
            "tool_calls_ran_out": self.tool_calls_ran_out,
            "tool_calls": self.tool_calls,
            "tool_call_counts": self.tool_call_counts,
            "rejected_tool_calls": self.rejected_tool_calls,
            "turns": self.turns,
        }


def loop_tool(
    method: Callable[..., dict[str, Any]], lock: threading.Lock | None = None
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Adapt one read tool to the loop's ``tool(arguments)`` shape.

    Arguments that do not fit the tool come back to the model as an error. The
    lock serialises tools that share one database connection across threads.

    Args:
        method: A :class:`DocumentTools` method.
        lock: Held around each call, or ``None``.

    Returns:
        The tool, taking the call's arguments as one mapping.
    """
    signature = inspect.signature(method)

    def call(arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            signature.bind(**arguments)
        except TypeError as exc:
            raise ToolValidationError(f"arguments do not fit the tool: {exc}") from exc
        with lock if lock is not None else nullcontext():
            return method(**arguments)

    return call


def run_analyst[P: AnalystPaperWire](
    *,
    step: str,
    brief: AnalystBrief,
    wire: type[P],
    tools: DocumentTools,
    backend: ReadsBackend,
    prompt_version: str,
    lock: threading.Lock | None = None,
    tool_call_limit: int = ANALYST_TOOL_CALLS,
    turn_limit: int = ANALYST_TURNS,
    on_first_turn: Callable[[], None] | None = None,
) -> AnalystResult:
    """Run one analyst to its paper.

    Args:
        step: The route step of this analyst's calls (one for each call site).
        brief: The user message in its parts: what the paper is for and what
            has been collected, then the paper's own question.
        wire: The paper's model (``AnalystPaperWire`` or a subclass).
        tools: The read tools, bound to the documents the caller holds.
        backend: The reads model seam.
        prompt_version: The caller's prompt version, for the trace.
        lock: Held around each tool call when several analysts share one
            database connection.
        tool_call_limit: Tool calls before the paper is asked for without tools.
        turn_limit: Model turns, the last of which asks for the paper.
        on_first_turn: Called once, when the first model turn has returned.

    Returns:
        The paper and its accounting.

    Raises:
        RuntimeError: If the loop ends without a paper (the backend broke the
            loop's protocol), or a call failed after the client's retries.
    """
    opening = build_analyst_messages(brief=brief)
    carried = CarriedHistory()
    ran_out = False
    mapping = {name: loop_tool(method, lock) for name, method in tools.as_mapping().items()}

    turns_back = 0

    def turn_fn(transcript: list[ToolExchange], *, force_emit: bool) -> Any:
        nonlocal ran_out, turns_back
        carried.catch_up(transcript)
        forced = force_emit or len(transcript) >= tool_call_limit
        ran_out = ran_out or forced
        turn, usage = backend.analyst_turn(
            step=step,
            opening=opening,
            transcript=list(transcript),
            wire=wire,
            final_message=ANALYST_LAST_TURN if forced else None,
            prompt_version=prompt_version,
            **carried.kwargs(),
        )
        carried.expect(turn.get("carried"), calls=len(turn["tool_calls"]))
        if on_first_turn is not None and not turns_back:
            on_first_turn()
        turns_back += 1
        return {"emission": turn["paper"], "tool_calls": turn["tool_calls"], "malformed": 0}, usage

    loop = run_tool_loop(
        turn_fn,
        tools=mapping,
        turn_cap=turn_limit,
        emit_label="emit_paper",
        calls_per_turn=ANALYST_CALLS_PER_TURN,
    )
    emission = loop["emission"]
    if not isinstance(emission, AnalystPaperWire):
        raise RuntimeError(f"the {step} loop ended without a paper")
    paper = wire.model_validate(emission.model_dump())
    if ran_out:
        paper = paper.model_copy(
            update={"paper_markdown": f"{paper.paper_markdown}\n\n{RAN_OUT_PARAGRAPH}"}
        )
    result = AnalystResult(
        paper=paper,
        tool_calls_ran_out=ran_out,
        tool_calls=len(loop["transcript"]),
        tool_call_counts=loop["tool_call_counts"],
        rejected_tool_calls=loop["rejected_tool_calls"],
        turns=loop["turns_used"],
        usage_totals=loop["usage_totals"],
    )
    log.info(
        "analyst.paper",
        step=step,
        tool_calls=result.tool_calls,
        ran_out=ran_out,
        turns=result.turns,
    )
    return result


#: Seconds a follower waits for its leader's first turn before it starts anyway.
FOLLOWER_WAIT_S = 30.0

#: One paper's start: the event it waits on before it starts (``None``: at
#: once), and the event it sets once its first model turn has returned
#: (``None``: it leads no one).
Gate = tuple[threading.Event | None, threading.Event | None]


def leader_gates[K: Hashable](
    kinds: Sequence[K], group_of: Callable[[K], Hashable]
) -> dict[K, Gate]:
    """Stagger papers that share a cached start: a leader first, the others after its first turn.

    Papers are grouped by ``group_of`` (their response format, which is part of
    the cached start). The first paper of each group is its leader and starts at
    once; the others wait until the leader's first model turn has returned, so
    that they read the start the leader stored.

    Args:
        kinds: The papers still to write, in order.
        group_of: The group of a paper.

    Returns:
        Each paper's gate, for :func:`staggered_start`.
    """
    leaders: dict[Hashable, threading.Event] = {}
    gates: dict[K, Gate] = {}
    for kind in kinds:
        group = group_of(kind)
        if group in leaders:
            gates[kind] = (leaders[group], None)
        else:
            leaders[group] = threading.Event()
            gates[kind] = (None, leaders[group])
    return gates


@contextmanager
def staggered_start(gate: Gate) -> Iterator[Callable[[], None] | None]:
    """Wait for this paper's leader, then yield the callback for its own first turn.

    A follower waits at most :data:`FOLLOWER_WAIT_S` seconds, then starts
    anyway. A leader's event is also set when its run ends, so a leader that
    fails before its first turn still frees the others.

    Args:
        gate: The paper's gate from :func:`leader_gates`.

    Yields:
        The ``on_first_turn`` callback for :func:`run_analyst`, or ``None``.
    """
    wait, lead = gate
    if wait is not None:
        wait.wait(timeout=FOLLOWER_WAIT_S)
    try:
        yield lead.set if lead is not None else None
    finally:
        if lead is not None:
            lead.set()
