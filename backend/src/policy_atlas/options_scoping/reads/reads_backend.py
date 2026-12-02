"""The reads package's model seam.

Three kinds of call:

- the first read of one document
  (:mod:`~policy_atlas.options_scoping.reads.first_read_prompt`), on the
  ``first_read`` route step;
- one structured answer on a route step the caller names (a search plan, a
  ledger part or merge, a writer, a repair): :meth:`ReadsBackend.structured`;
- one turn of an analyst's tool loop on a route step the caller names:
  :meth:`ReadsBackend.analyst_turn`.

The backend takes the assembled messages, so each step owns its prompt
assembly and the stub can record exactly what was sent.
:class:`StubReadsBackend` is deterministic and makes no call.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Literal, NotRequired, Protocol, TypedDict, get_args, get_origin

from langfuse import Langfuse
from openai.lib._parsing._completions import type_to_response_format_param
from openai.types.chat import ChatCompletionMessageParam
from pydantic import BaseModel, ValidationError

from policy_atlas.core import tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.openai_client import (
    AnswerCutOff,
    openai_kwargs,
    resolve_openai_client,
    send_turn,
    traced_parse,
    with_system_breakpoint,
)
from policy_atlas.core.usage import UsageResult, usage_details, usage_metadata
from policy_atlas.evidence_search.synthesis.cache_modes import cache_mode_for
from policy_atlas.evidence_search.synthesis.section_prompt import tool_history_messages
from policy_atlas.evidence_search.synthesis.synthesis_tools import (
    CarriedCall,
    MalformedEmissionError,
    ToolExchange,
)
from policy_atlas.options_scoping.reads.analyst_prompt import (
    ANALYST_MAX_OUTPUT_TOKENS,
    ANALYST_TOOL_DESCRIPTIONS,
    AnalystPaperWire,
)
from policy_atlas.options_scoping.reads.first_read_prompt import (
    FIRST_READ_MAX_OUTPUT_TOKENS,
    FIRST_READ_PROMPT_VERSION,
    FirstReadWire,
    OutlinePart,
    ReadNote,
)

#: The route step of the first-read call.
FIRST_READ_STEP = "first_read"

#: The analyst's tools as the model sees them; the descriptions are the prompt's.
_TOOL_PARAMETERS: dict[str, dict[str, Any]] = {
    "catalogue": {"type": "object", "properties": {}, "additionalProperties": False},
    "document_notes": {
        "type": "object",
        "properties": {"document": {"type": "string"}},
        "required": ["document"],
        "additionalProperties": False,
    },
    "search_text": {
        "type": "object",
        "properties": {"words": {"type": "string"}},
        "required": ["words"],
        "additionalProperties": False,
    },
    "read_lines": {
        "type": "object",
        "properties": {
            "document": {"type": "string"},
            "line_from": {"type": "integer"},
            "line_to": {"type": "integer"},
        },
        "required": ["document", "line_from", "line_to"],
        "additionalProperties": False,
    },
}
ANALYST_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": ANALYST_TOOL_DESCRIPTIONS[name],
            "parameters": parameters,
        },
    }
    for name, parameters in _TOOL_PARAMETERS.items()
]


class AnalystTurn(TypedDict):
    """One analyst turn: the paper, or the tool calls to run.

    Attributes:
        paper: The emitted paper, checked against the caller's wire, or ``None``.
        tool_calls: ``{"tool": name, "arguments": {...}}`` for each call.
        carried: One entry per tool call: the model turn to send back next time.
    """

    paper: AnalystPaperWire | None
    tool_calls: list[dict[str, Any]]
    carried: NotRequired[list[CarriedCall | None]]


def analyst_request_messages(
    messages: Sequence[ChatCompletionMessageParam],
    transcript: Sequence[ToolExchange],
    *,
    final_message: str | None,
    carried: Sequence[CarriedCall | None] | None = None,
) -> list[Any]:
    """The analyst's request: its opening messages, the tool exchanges, a final word.

    Args:
        messages: The analyst's opening messages.
        transcript: The tool exchanges so far.
        final_message: Appended as a user message on the turn that must emit.
        carried: One entry per exchange (the model turn it came from), or ``None``.

    Returns:
        The request messages.
    """
    rendered: list[Any] = [dict(message) for message in messages]
    rendered.extend(tool_history_messages(transcript, carried))
    if final_message is not None:
        rendered.append({"role": "user", "content": final_message})
    return rendered


def _tool_arguments(value: str) -> dict[str, Any]:
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


class ReadsBackend(Protocol):
    """The reads package's model seam."""

    def structured[T: BaseModel](
        self,
        *,
        step: str,
        messages: list[ChatCompletionMessageParam],
        wire: type[T],
        max_output_tokens: int,
        prompt_version: str,
    ) -> UsageResult[T]:
        """Make one call whose answer must fit ``wire``, on the caller's route step.

        Args:
            step: The route step (one for each call site).
            messages: The assembled messages.
            wire: The answer's model.
            max_output_tokens: The answer's token ceiling.
            prompt_version: Recorded on the trace.

        Returns:
            The parsed answer and token usage.
        """
        ...

    def analyst_turn(
        self,
        *,
        step: str,
        opening: list[ChatCompletionMessageParam],
        transcript: list[ToolExchange],
        wire: type[AnalystPaperWire],
        final_message: str | None,
        prompt_version: str,
        carried: Sequence[CarriedCall | None] | None = None,
    ) -> UsageResult[AnalystTurn]:
        """Make one turn of an analyst's tool loop.

        On an open turn the model may call the analyst's tools or emit its
        paper. A turn given ``final_message`` offers no tools: the message is
        added after the exchanges and the paper must come.

        Args:
            step: The route step (one for each call site).
            opening: The analyst's opening messages.
            transcript: The tool exchanges so far.
            wire: The paper's model (``AnalystPaperWire`` or a subclass).
            final_message: The last word on a forced turn; ``None`` on an open one.
            prompt_version: Recorded on the trace.
            carried: One entry per exchange: the model turn it came from.

        Returns:
            The turn and its token usage.

        Raises:
            MalformedEmissionError: If an open turn's paper does not fit ``wire``.
        """
        ...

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

    def structured[T: BaseModel](
        self,
        *,
        step: str,
        messages: list[ChatCompletionMessageParam],
        wire: type[T],
        max_output_tokens: int,
        prompt_version: str,
    ) -> UsageResult[T]:
        """One structured call on the caller's route step (see :class:`ReadsBackend`)."""
        return traced_parse(
            self._client,
            self._langfuse_client,
            messages=messages,
            response_format=wire,
            model=route().model_for(step),
            step=step,
            reasoning_effort=route().effort_for(step),
            timeout_s=route().timeout_for(step),
            prompt_cache=cache_mode_for(step),
            stream=route().streams(step),
            max_output_tokens=max_output_tokens,
            usage_event=f"{step}.usage",
            label=step,
            name=step,
            prompt_version=prompt_version,
            session_id=self._session_id,
        )

    def analyst_turn(
        self,
        *,
        step: str,
        opening: list[ChatCompletionMessageParam],
        transcript: list[ToolExchange],
        wire: type[AnalystPaperWire],
        final_message: str | None,
        prompt_version: str,
        carried: Sequence[CarriedCall | None] | None = None,
    ) -> UsageResult[AnalystTurn]:
        """One analyst turn on the Responses endpoint (see :class:`ReadsBackend`).

        The paper's schema rides every turn as the structured-output format,
        so the model either calls tools or writes the paper. A turn cut off at
        the output limit while calling tools keeps its calls and is not carried.
        The trace records the rebuilt messages, never the carried items.
        """
        force_emit = final_message is not None
        traced = analyst_request_messages(opening, transcript, final_message=final_message)
        messages = (
            analyst_request_messages(
                opening, transcript, final_message=final_message, carried=carried
            )
            if carried is not None
            else traced
        )
        request = openai_kwargs(
            route().model_for(step),
            reasoning_effort=route().effort_for(step),
            prompt_cache=cache_mode_for(step),
            timeout_s=route().timeout_for(step),
        )
        sent = (
            with_system_breakpoint(messages) if cache_mode_for(step) == "breakpoint" else messages
        )
        tools: dict[str, Any] = (
            {}
            if force_emit
            else {"tools": ANALYST_TOOL_SCHEMAS, "tool_choice": "auto", "parallel_tool_calls": True}
        )

        def once() -> UsageResult[AnalystTurn]:
            try:
                turn = send_turn(
                    self._client,
                    label=step,
                    **request,
                    messages=sent,
                    response_format=type_to_response_format_param(wire),
                    max_completion_tokens=ANALYST_MAX_OUTPUT_TOKENS,
                    **tools,
                )
            except AnswerCutOff as exc:
                if force_emit or exc.turn is None or not exc.turn.tool_calls:
                    raise
                turn = replace(exc.turn, carried=None)
            if turn.tool_calls and not force_emit:
                result: AnalystTurn = {
                    "paper": None,
                    "tool_calls": [
                        {"tool": call.name, "arguments": _tool_arguments(call.arguments)}
                        for call in turn.tool_calls
                    ],
                }
                if turn.carried is not None:
                    result["carried"] = [
                        CarriedCall(turn.carried, call.call_id) for call in turn.tool_calls
                    ]
                return result, turn.usage
            try:
                paper = wire.model_validate_json(turn.text)
            except ValidationError as exc:
                if force_emit:
                    raise
                raise MalformedEmissionError(str(exc)) from exc
            return {"paper": paper, "tool_calls": []}, turn.usage

        def update(span: Any, result: UsageResult[AnalystTurn]) -> None:
            turn, usage = result
            span.update(
                usage_details=usage_details(usage),
                input={"messages": traced},
                output=(
                    turn["paper"].model_dump()
                    if turn["paper"] is not None
                    else {"tool_calls": turn["tool_calls"]}
                ),
                model=route().model_for(step),
                metadata={
                    "prompt_version": prompt_version,
                    "force_emit": force_emit,
                    **usage_metadata(usage),
                },
            )

        return tracing.traced_attempts(
            self._langfuse_client, name=step, step=step, call=once, update=update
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


def _stub_paper[P: AnalystPaperWire](wire: type[P]) -> P:
    """A paper that fits ``wire``: added lists empty, choices their first, texts "Stub."."""
    values: dict[str, Any] = {
        "paper_markdown": "Stub paper.",
        "how_sure": "Stub.",
        "looked_for_not_found": [],
        "read_closely": [],
        "used_from_notes": [],
        "reading_cut_short": "no",
    }
    for name, field in wire.model_fields.items():
        origin = get_origin(field.annotation)
        if origin is list:
            values.setdefault(name, [])
        elif origin is Literal:
            values.setdefault(name, get_args(field.annotation)[0])
        else:
            values.setdefault(name, "Stub.")
    return wire.model_validate(values)


def _data_after(messages: list[ChatCompletionMessageParam], marker: str) -> Any:
    content = str(messages[-1].get("content", ""))
    return json.loads(content.split(marker, 1)[1].strip())


def _stub_structured(step: str, messages: list[ChatCompletionMessageParam]) -> BaseModel:
    """The stub's answer for each structured step of the baseline chain and the status."""
    # Imported here: the baseline package builds on this one.
    from policy_atlas.options_scoping.baseline.ledger_prompt import (
        MeasuresLedgerWire,
        MeasuresMergeWire,
    )
    from policy_atlas.options_scoping.baseline.search_plan_prompt import (
        BaselineSearchPlanWire,
    )
    from policy_atlas.options_scoping.baseline.write_prompt import (
        BASELINE_SECTIONS,
        BaselineWire,
    )
    from policy_atlas.options_scoping.reads.repair_prompt import (
        SummaryRepairWire,
        WrittenRepairWire,
    )
    from policy_atlas.options_scoping.status.longlist_status_prompt import LonglistStatusWire

    if step == "baseline_search_plan":
        return BaselineSearchPlanWire.model_validate(
            {
                "groups": [
                    {
                        "covers": "Lead department",
                        "need": "policy",
                        "queries": [
                            {
                                "source": source,
                                "query": "stub query",
                                "government_sources_only": source == "overton",
                                "from_year": None,
                            }
                            for source in ("overton", "openalex")
                        ],
                    }
                ]
            }
        )
    if step == "measures_ledger_part":
        return MeasuresLedgerWire(measures=[])
    if step == "measures_ledger_merge":
        return MeasuresMergeWire(joins=[], drops=[], state_fixes=[])
    if step == "baseline_write":
        return BaselineWire.model_validate(
            {
                "sections": [
                    {
                        "key": key,
                        "summary": None if index == 0 else "Stub summary.",
                        "paragraphs": [
                            {
                                "form": "paragraph",
                                "sentences": [
                                    {"text": f"Stub {heading}.", "kind": "own", "cites": []}
                                ],
                                "bullets": [],
                                "step": None,
                            }
                        ],
                    }
                    for index, (key, heading) in enumerate(BASELINE_SECTIONS)
                ],
                "driver_links": [],
            }
        )
    repair_steps = ("baseline_write_repair", "page_write_repair", "scoping_report_repair")
    summary_steps = (
        "baseline_write_summary_repair",
        "page_write_summary_repair",
        "scoping_report_summary_repair",
    )
    if step in summary_steps:
        summaries = _data_after(messages, "the section's sentences):")
        return SummaryRepairWire.model_validate(
            {"repaired": [{"key": item["key"], "summary": item["summary"]} for item in summaries]}
        )
    if step in repair_steps:
        sentences = _data_after(messages, "before and after it):")
        return WrittenRepairWire.model_validate(
            {
                "repaired": [
                    {
                        "id": item["id"],
                        "sentence": {
                            "text": item["text"],
                            "kind": item["kind"],
                            "cites": item["cites"],
                        },
                    }
                    for item in sentences
                ]
            }
        )
    if step == "longlist_status":
        options = _data_after(messages, "THE LONGLIST (data; id, name, description):")
        return LonglistStatusWire.model_validate(
            {
                "options": [
                    {
                        "id": item["id"],
                        "home_government": "The government of the place",
                        "status": "none_found",
                        "matched_measures": [],
                        "where": None,
                        "date": None,
                        "phrase": None,
                        "also_in_place_in": [],
                        "would_be_new": "It would be new here.",
                    }
                    for item in options
                ]
            }
        )
    return _stub_option_step(step, messages)


def _stub_option_step(step: str, messages: list[ChatCompletionMessageParam]) -> BaseModel:
    """The stub's answer for each structured step of an option's assessment."""
    from policy_atlas.options_scoping.assess.map_prompt import OptionMapWire
    from policy_atlas.options_scoping.assess.placement_prompt import OptionPlacementWire
    from policy_atlas.options_scoping.assess.preferences_prompt import OptionPreferencesWire
    from policy_atlas.options_scoping.assess.scheme_ledger_prompt import SchemeLedgerWire
    from policy_atlas.options_scoping.assess.screen_prompt import OptionScreenWire
    from policy_atlas.options_scoping.assess.search_plan_prompt import (
        LANES,
        OptionSearchPlanWire,
    )

    if step == "option_search_plan":
        return OptionSearchPlanWire.model_validate(
            {
                "mechanism": "A stub mechanism.",
                "lanes": [
                    {
                        "lane": lane,
                        "searches": [
                            {
                                "search": {
                                    "source": "openalex",
                                    "query": f"stub {lane}",
                                    "government_sources_only": False,
                                    "from_year": None,
                                },
                                "why": "Stub.",
                            }
                        ],
                    }
                    for lane in LANES
                ],
                "named_schemes": [],
                "relatives": [],
            }
        )
    if step == "option_screen":
        documents = _data_after(messages, "the lane\nthat found it):")
        return OptionScreenWire.model_validate(
            {
                "decisions": [
                    {"id": item["id"], "keep": True, "about": "option", "worth": 2, "why": "Stub."}
                    for item in documents
                ]
            }
        )
    if step == "scheme_ledger":
        return SchemeLedgerWire(schemes=[], named_not_held=[], unsure=[])
    if step == "option_map":
        return OptionMapWire(questions=[], core=[], splits=[], thin=[])
    if step == "option_chain_repair":
        return _stub_chain_repair()
    if step == "option_placement":
        documents = _data_after(messages, "and its notes with quotes and line numbers):")
        return OptionPlacementWire.model_validate(
            {
                "placements": [
                    {
                        "document": item["id"],
                        "support": "not_about",
                        "quote": None,
                        "relevance": 0,
                        "relevance_reason": None,
                        "robust_model": None,
                    }
                    for item in documents
                ]
            }
        )
    if step == "page_write":
        return stub_option_page(messages)
    if step == "scoping_report":
        return stub_scoping_report(messages)
    if step == "option_preferences":
        preferences = json.loads(
            str(messages[-1].get("content", ""))
            .split("the preference in the user's words):", 1)[1]
            .split("WHAT THE ASSESSMENT FOUND", 1)[0]
        )
        return OptionPreferencesWire.model_validate(
            {
                "checks": [
                    {"id": item["id"], "result": "cannot_check", "reason": "Stub."}
                    for item in preferences
                ]
            }
        )
    raise RuntimeError(f"no stub answer for step {step!r}")


def _stub_chain_repair() -> BaseModel:
    """A chain of one box in each layer, from the option to the impact."""
    from policy_atlas.options_scoping.assess.chain_repair_prompt import OptionChainRepairWire

    layers = ("input", "output", "outcome_short", "outcome_long", "impact")
    return OptionChainRepairWire.model_validate(
        {
            "boxes": [
                {"ref": f"b{i}", "layer": layer, "text": f"Stub {layer}."}
                for i, layer in enumerate(layers, start=1)
            ],
            "links": [
                {
                    "ref": f"s{i}",
                    "source": f"b{i}",
                    "target": f"b{i + 1}",
                    "sentence": "If this, then that, because stub.",
                    "known": "Stub.",
                    "conditions": [],
                    "documents": [],
                }
                for i in range(1, len(layers))
            ],
            "leap": "s2",
        }
    )


def stub_option_page(
    messages: list[ChatCompletionMessageParam], *, skip_step: str | None = None
) -> BaseModel:
    """A page with one own sentence in each section and one evidence paragraph for each step.

    Args:
        messages: The page writer's messages; the chain's step ids are read from them.
        skip_step: A step to leave without a paragraph (a malformed answer).

    Returns:
        An ``OptionPageWire``.
    """
    from policy_atlas.options_scoping.assess.page_prompt import (
        OPTION_PAGE_SECTIONS,
        OptionPageWire,
    )

    chain = json.loads(
        str(messages[-1].get("content", ""))
        .split("against it):", 1)[1]
        .split("THE SIX PAPERS (data):", 1)[0]
    )

    def paragraph(text: str, step: str | None = None) -> dict[str, Any]:
        return {
            "form": "paragraph",
            "sentences": [{"text": text, "kind": "own", "cites": []}],
            "bullets": [],
            "step": step,
        }

    sections = []
    for key, heading in OPTION_PAGE_SECTIONS:
        paragraphs = [paragraph(f"Stub {heading}.")]
        if key == "evidence":
            paragraphs = [
                paragraph(f"Stub step {item['id']}.", item["id"])
                for item in chain["steps"]
                if item["id"] != skip_step
            ]
        sections.append({"key": key, "summary": "Stub summary.", "paragraphs": paragraphs})
    return OptionPageWire.model_validate(
        {
            "headline": "The option may help.",
            "ratings": {
                "potential_impact": "Small",
                "how_sure": "Not sure",
                "tried": "Not tried",
                "in_place_now": "Nothing in place",
                "cost": "Not reported",
                "main_condition": "Staff",
            },
            "tried_heading": "tried",
            "sections": sections,
            "schemes": [],
            "conditions": [],
            "takes": [],
        }
    )


def stub_scoping_report(
    messages: list[ChatCompletionMessageParam], *, rows: list[str] | None = None
) -> BaseModel:
    """A report with one own sentence in each section, a row and a next step for each option.

    Args:
        messages: The report writer's messages; the options' ids are read from them.
        rows: The comparison rows' ids to give in place of current policy
            then every option in order (a malformed answer).

    Returns:
        A ``ScopingReportWire``.
    """
    from policy_atlas.options_scoping.assess.report_prompt import (
        CURRENT_POLICY_ROW,
        SCOPING_REPORT_SECTIONS,
        ScopingReportWire,
    )

    ids = re.findall(r'<option id="(O\d+)"', str(messages[-1].get("content", "")))
    cells = {
        "potential_impact": "Small",
        "strength_of_evidence": "Schemes not evaluated",
        "cost": "Not found",
        "deliverability_and_timescale": "Two years",
        "main_risk": "Take-up",
    }
    return ScopingReportWire.model_validate(
        {
            "scope_line": f"Compares {len(ids)} options.",
            "sections": [
                {
                    "key": key,
                    "summary": None if key == "key_findings" else "Stub summary.",
                    "paragraphs": [
                        {
                            "form": "paragraph",
                            "sentences": [{"text": f"Stub {heading}.", "kind": "own", "cites": []}],
                            "bullets": [],
                            "step": None,
                        }
                    ],
                }
                for key, heading in SCOPING_REPORT_SECTIONS
            ],
            "comparison": [
                {"option": row, **cells}
                for row in (rows if rows is not None else [CURRENT_POLICY_ROW, *ids])
            ],
            "next_steps": [{"option": item, "step": "full_appraisal"} for item in ids],
        }
    )


#: A stub answer for one structured call: given the messages, the parsed answer.
StructuredResponder = Callable[[list[ChatCompletionMessageParam]], BaseModel]
#: A stub analyst: given the step, the wire, the tool exchanges so far and the
#: final message (``None`` on an open turn), the turn.
AnalystResponder = Callable[
    [str, type[AnalystPaperWire], list[ToolExchange], str | None], AnalystTurn
]


class StubReadsBackend:
    """Deterministic zero-egress reads backend for tests and local runs.

    ``first_read`` answers with ``responder(messages)`` when one is given (a
    raised exception fails the call), else with one note quoting the first
    numbered line it was sent, the card ``"Stub card."`` and one outline part.
    ``structured`` answers with ``answers[step](messages)`` when given, else
    with a small valid answer for each step of the baseline chain and of an
    option's assessment (the option screen keeps every document).
    ``analyst_turn`` answers with ``analyst(...)`` when given, else emits a
    paper at once. Every call is recorded under a lock: first reads in
    :attr:`calls`, structured calls as ``(step, messages)`` in
    :attr:`structured_calls`, analyst turns as ``(step, opening, final_message)`` in
    :attr:`analyst_calls`.

    Args:
        responder: Optional answer for each first read.
        answers: Optional answer for each structured call, by route step.
        analyst: Optional answer for each analyst turn.
    """

    mode = "stub"

    def __init__(
        self,
        responder: Callable[[list[ChatCompletionMessageParam]], FirstReadWire] | None = None,
        *,
        answers: Mapping[str, StructuredResponder] | None = None,
        analyst: AnalystResponder | None = None,
    ) -> None:
        self._responder = responder or _stub_first_read
        self._answers = dict(answers or {})
        self._analyst = analyst
        self._lock = threading.Lock()
        self.calls: list[list[Any]] = []
        self.structured_calls: list[tuple[str, list[Any]]] = []
        self.analyst_calls: list[tuple[str, list[Any], str | None]] = []

    def first_read(
        self, messages: list[ChatCompletionMessageParam]
    ) -> UsageResult[FirstReadWire]:
        """Answer one first read (see the class docstring)."""
        with self._lock:
            self.calls.append(list(messages))
        return self._responder(messages), None

    def structured[T: BaseModel](
        self,
        *,
        step: str,
        messages: list[ChatCompletionMessageParam],
        wire: type[T],
        max_output_tokens: int,
        prompt_version: str,
    ) -> UsageResult[T]:
        """Answer one structured call (see the class docstring)."""
        del max_output_tokens, prompt_version
        with self._lock:
            self.structured_calls.append((step, list(messages)))
        responder = self._answers.get(step)
        answer = responder(messages) if responder is not None else _stub_structured(step, messages)
        return wire.model_validate(answer.model_dump()), None

    def analyst_turn(
        self,
        *,
        step: str,
        opening: list[ChatCompletionMessageParam],
        transcript: list[ToolExchange],
        wire: type[AnalystPaperWire],
        final_message: str | None,
        prompt_version: str,
        carried: Sequence[CarriedCall | None] | None = None,
    ) -> UsageResult[AnalystTurn]:
        """Answer one analyst turn (see the class docstring)."""
        del prompt_version, carried
        with self._lock:
            self.analyst_calls.append((step, list(opening), final_message))
        if self._analyst is not None:
            return self._analyst(step, wire, list(transcript), final_message), None
        return {"paper": _stub_paper(wire), "tool_calls": []}, None
