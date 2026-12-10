"""Pure tests for synthesis backends and grounding judge stubs."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from types import TracebackType
from typing import Any, Literal, cast

import pytest
from structlog.testing import capture_logs

from policy_atlas.core import tracing
from policy_atlas.core.model_routes import route
from policy_atlas.core.usage import TokenUsage
from policy_atlas.evidence_search.synthesis.grounding_judge import (
    StubGroundingJudgeBackend,
    build_envelope,
)
from policy_atlas.evidence_search.synthesis.section_prompt import (
    SECTION_WRITE_TURN_MESSAGE,
    ClaimWire,
    GapPayloadWire,
    RepairItemWire,
    SectionProposalWire,
    SectionProseWire,
    SectionRepairWire,
    build_section_messages,
    build_section_repair_messages,
    section_request_tools,
)
from policy_atlas.evidence_search.synthesis.synthesis_backend import (
    CLAIM_TEXT_MAX,
    EMISSION_CLAIMS_MAX,
    SYNTHESIS_MODEL,
    OpenAISynthesisBackend,
    SectionTurn,
    StubSynthesisBackend,
    _salvage_section,
)
from policy_atlas.evidence_search.synthesis.synthesis_tools import ToolExchange, run_section_loop
from tests.helpers import (
    FakeResponsesClient,
    FakeStream,
    cut_off_response,
    response_usage,
    spy_calls,
    text_stream_events,
    tool_call_response,
)


def _seed(
    *,
    intent: str = "What does evidence say?",
    available_tools: list[str] | None = None,
    available_claim_types: list[str] | None = None,
    substrate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "section_index": 0,
        "intent": intent,
        "section": {
            "title": "Housing outcomes",
            "focus": "Evidence on housing outcomes.",
            "group_ids": ["g1"],
        },
        "corpus": {"screened": 2, "ingested": 1, "appraised": 1},
        "available_tools": available_tools or ["search_chunks", "query_findings", "lookup"],
        "available_claim_types": available_claim_types
        or ["chunk", "finding", "pattern", "theme", "gap", "reasoning"],
        "substrate": substrate
        or {
            "characterisation": {"themes": [{"theme_id": "theme-1"}]},
            "grouping": {"groups": [{"group_id": "g1"}]},
        },
        "computed_spread": {"increase": 2, "mixed": 1},
    }


def _message_json(content: str) -> Any:
    return json.loads(content.split(":\n", 1)[1])


def _repair_message_json(content: str) -> Any:
    start = content.index("{")
    end = content.index("\n\nRewrite ONLY", start)
    return json.loads(content[start:end])


def _search_exchange(content: str = "Alpha evidence content for citation.") -> ToolExchange:
    return {
        "tool": "search_chunks",
        "arguments": {"query": "Housing outcomes"},
        "result": {
            "chunks": [
                {
                    "chunk_record_id": "chunk-1",
                    "content": content,
                    "origin": "selected",
                }
            ]
        },
    }


def _finding_exchange() -> ToolExchange:
    return {
        "tool": "query_findings",
        "arguments": {},
        "result": {
            "iof_findings": [{"finding_id": "finding-1"}, {"finding_id": "finding-2"}],
            "icf_findings": [{"finding_id": "finding-3"}],
        },
    }


def test_section_messages_split_run_and_section_seed_deterministically() -> None:
    transcript = [_search_exchange("Transcript-only content.")]
    first = build_section_messages(_seed(), transcript, force_emit=True)
    second = build_section_messages(_seed(), transcript, force_emit=True)

    assert first == second
    assert [item.get("role") or item.get("type") for item in first] == [
        "system",
        "user",
        "user",
        "function_call",
        "function_call_output",
        "user",
    ]
    # Task 056 D8: the run message is one text content part carrying the
    # explicit cache breakpoint; its text is unchanged.
    [run_part] = first[1]["content"]
    assert run_part["type"] == "input_text"
    assert run_part["prompt_cache_breakpoint"] == {"mode": "explicit"}
    run_payload = _message_json(run_part["text"])
    section_payload = _message_json(first[2]["content"])
    assert set(run_payload) == {
        "intent",
        "substrate",
        "corpus",
        "available_tools",
        "available_claim_types",
    }
    assert run_payload["corpus"] == {"screened": 2, "ingested": 1, "appraised": 1}
    assert "corpus" not in run_payload["substrate"]
    assert set(section_payload) == {
        "section",
        "member_findings",
        "computed_spread",
        "ledger",
    }
    assert section_payload["section"]["title"] == "Housing outcomes"
    assert "section_index" not in section_payload
    assert first[-1]["content"].startswith("This is your final turn")


def test_repair_messages_start_with_section_prefix_without_transcript_and_with_dependencies(
) -> None:
    seed = _seed()
    transcript = [_search_exchange("Transcript-only source text should not be resent.")]
    repair_input = [
        {
            "claim_id": "s0c0",
            "claim": {
                "claim_type": "chunk",
                "text": "Too strong.",
                "citations": [{"chunk_record_id": "chunk-1", "quote": "wrong"}],
            },
            "failure_reason": "quote_not_found",
            "replacement_span": {"start": 0, "end": 11, "text": "Too strong."},
            "paragraph_context": {"start": 0, "end": 11, "text": "Too strong."},
            "dependencies": {
                "chunks": {
                    "chunk-1": {
                        "chunk_record_id": "chunk-1",
                        "content": "Dependency source text.",
                    }
                }
            },
        }
    ]

    loop_messages = build_section_messages(seed, transcript, force_emit=False)
    repair_messages = build_section_repair_messages(seed, failing=repair_input)

    # Task 056 D10: the repair starts with the section's own first-turn prefix
    # (system, run, section task), then appends the repair instruction.
    assert len(repair_messages) == 4
    assert [message["role"] for message in repair_messages] == [
        "system",
        "user",
        "user",
        "user",
    ]
    assert repair_messages[:3] == loop_messages[:3]
    assert all(message["role"] not in {"assistant", "tool"} for message in repair_messages)
    serialized = json.dumps(repair_messages, ensure_ascii=False)
    assert "Transcript-only source text should not be resent." not in serialized
    payload = _repair_message_json(repair_messages[3]["content"])
    failing = payload["failing_claims"][0]
    assert failing["claim_id"] == "s0c0"
    assert failing["dependencies"]["chunks"]["chunk-1"]["content"] == (
        "Dependency source text."
    )


def test_stub_proposal_default_shape_and_group_assignment() -> None:
    backend = StubSynthesisBackend()
    proposal, usage = backend.propose_sections(
        intent="Housing\u0007 support for families",
        substrate={
            "grouping": {
                "groups": [
                    {"group_id": "intervention:g01"},
                    # Unqualified/legacy ids are never carried into proposals.
                    {"id": "g2"},
                ]
            }
        },
    )

    assert usage is None
    assert isinstance(proposal, SectionProposalWire)
    assert len(proposal.sections) == 2
    assert proposal.sections[0].title == "Evidence on: Housing support for families"
    assert proposal.sections[0].group_ids == ["intervention:g01"]
    assert proposal.sections[1].title == "Coverage and gaps in the assembled evidence"


def test_stub_section_turn_default_tool_ordering_is_gated() -> None:
    backend = StubSynthesisBackend()
    seed = _seed(available_tools=["lookup", "search_chunks"])

    first, first_usage = backend.section_turn(seed, [], force_emit=False)
    assert first_usage is None
    assert first == {
        "tool_calls": [{"tool": "search_chunks", "arguments": {"query": "Housing outcomes"}}],
        "claims": None,
    }

    second, second_usage = backend.section_turn(seed, [_search_exchange()], force_emit=False)
    assert second_usage is None
    assert second == {
        "tool_calls": [{"tool": "lookup", "arguments": {"kind": "characterisation_summary"}}],
        "claims": None,
    }


# --- Live section-turn parsing: multi-read-tool-call turns (018 C2 round 3) ---


#: The token usage ``tool_call_response`` and ``text_stream_events`` report by default.
_DEFAULT_USAGE = TokenUsage(prompt=10, completion=5, total=15, cached=0, reasoning=0)


def _backend_with_fake_client(tool_calls: list[tuple[str, str]]) -> OpenAISynthesisBackend:
    """A backend whose model answers every turn with ``tool_calls`` (a plain reply when none)."""
    backend: OpenAISynthesisBackend = object.__new__(OpenAISynthesisBackend)
    answer = tool_call_response(*tool_calls, text="" if tool_calls else "Ready.")
    cast("Any", backend)._client = FakeResponsesClient(answer)
    return backend


def test_live_section_turn_parses_two_read_tool_calls_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_atlas.evidence_search.synthesis import synthesis_backend as sb

    calls = spy_calls(monkeypatch, sb, "send_turn")
    backend = _backend_with_fake_client([
        ("search_chunks", json.dumps({"query": "housing"})),
        ("query_findings", json.dumps({})),
    ])

    turn, usage = cast("Any", backend)._create_section_turn_once([], force_emit=False)

    assert usage == _DEFAULT_USAGE
    assert turn["claims"] is None
    assert turn["tool_calls"] == [
        {"tool": "search_chunks", "arguments": {"query": "housing"}},
        {"tool": "query_findings", "arguments": {}},
    ]
    [kwargs] = calls
    assert kwargs["parallel_tool_calls"] is True
    # Task 056 D10, task 058: allowed_tools over the three reads and the ready
    # signal (never emit_section on an open turn, never emit_repairs).
    assert kwargs["tool_choice"] == {
        "type": "allowed_tools",
        "mode": "required",
        "tools": [
            {"type": "function", "name": name}
            for name in ("search_chunks", "query_findings", "lookup", "write_section")
        ],
    }
    assert kwargs["model"] == SYNTHESIS_MODEL
    assert kwargs["reasoning"] == {"effort": route().effort_for("synthesise_section_turn")}
    assert kwargs["reasoning"] == {"effort": "low"}


def test_live_section_turn_drops_emit_section_alongside_reads() -> None:
    backend = _backend_with_fake_client([
        ("emit_section", json.dumps({"prose": "x", "claims": []})),
        ("search_chunks", json.dumps({"query": "housing"})),
    ])

    with capture_logs() as logs:
        turn, usage = cast("Any", backend)._create_section_turn_once([], force_emit=False)

    assert usage == _DEFAULT_USAGE
    assert turn["claims"] is None
    assert turn["tool_calls"] == [
        {"tool": "search_chunks", "arguments": {"query": "housing"}},
    ]
    assert any(entry["event"] == "synthesis.emit_with_reads_deferred" for entry in logs)


@pytest.mark.parametrize(
    "tool_calls",
    [
        pytest.param([("write_section", "{}")], id="single-write-section"),
        pytest.param(
            [("write_section", "{}"), ("write_section", "{}")],
            id="every-parallel-call-write-section",
        ),
        pytest.param([], id="bare-reply-no-tool-call"),
    ],
)
def test_live_section_turn_ready_signal(tool_calls: list[tuple[str, str]]) -> None:
    """Task 058: write_section alone, or a reply with no tool call, means ready."""
    backend = _backend_with_fake_client(tool_calls)

    turn, usage = cast("Any", backend)._create_section_turn_once([], force_emit=False)

    assert usage == _DEFAULT_USAGE
    assert turn == {"tool_calls": [], "claims": None, "ready": True}


def test_live_section_turn_drops_write_section_alongside_reads() -> None:
    """write_section beside reads: the reads run, the write is dropped and logged."""
    backend = _backend_with_fake_client([
        ("search_chunks", json.dumps({"query": "housing"})),
        ("write_section", "{}"),
    ])

    with capture_logs() as logs:
        turn, _usage = cast("Any", backend)._create_section_turn_once([], force_emit=False)

    # ``carried`` is the in-memory model turn the loop sends back; not part of this check.
    turn.pop("carried")
    assert turn == {
        "tool_calls": [{"tool": "search_chunks", "arguments": {"query": "housing"}}],
        "claims": None,
    }
    [entry] = [e for e in logs if e["event"] == "synthesis.write_with_reads_deferred"]
    assert entry["read_tool_count"] == 1


def test_step_kwargs_send_the_steps_model_and_effort() -> None:
    """Each synthesis call site's kwargs come from its own route-file step."""
    from policy_atlas.evidence_search.synthesis import synthesis_backend as sb

    assert sb._step_kwargs("synthesise_section_turn") == {
        "model": route().model_for("synthesise_section_turn"),
        "reasoning": {"effort": "low"},
        "timeout": route().timeout_for("synthesise_section_turn"),
        "max_output_tokens": sb.SYNTHESIS_MAX_OUTPUT_TOKENS,
    }
    # A "breakpoint" step also sends the body that turns the provider's own storing off.
    assert sb._step_kwargs("synthesise_write_source_note") == {
        "model": route().model_for("synthesise_write_source_note"),
        "reasoning": {"effort": "medium"},
        "timeout": route().timeout_for("synthesise_write_source_note"),
        "extra_body": {"prompt_cache_options": {"mode": "explicit"}},
        "max_output_tokens": sb.SYNTHESIS_MAX_OUTPUT_TOKENS,
    }


def test_scripted_turns_drive_real_loop_and_cap_forcing_falls_through() -> None:
    scripted_tool: SectionTurn = {
        "tool_calls": [{"tool": "search_chunks", "arguments": {"query": "scripted"}}],
        "claims": None,
    }
    forced_tool: SectionTurn = {
        "tool_calls": [{"tool": "query_findings", "arguments": {}}],
        "claims": None,
    }
    backend = StubSynthesisBackend(script=[[scripted_tool, forced_tool]])
    seed = _seed(available_tools=["search_chunks"], available_claim_types=["chunk", "gap"])

    result = run_section_loop(
        backend,
        seed=seed,
        tools={
            "search_chunks": lambda _arguments: {
                "chunks": [
                    {
                        "chunk_record_id": "chunk-1",
                        "content": "Scripted chunk content.",
                        "origin": "selected",
                    }
                ]
            }
        },
        turn_cap=2,
    )

    assert result["turn_cap_hit"] is True
    assert result["tool_call_counts"] == {"search_chunks": 1}
    claims = result["claims"]
    assert claims is not None
    assert [claim.claim_type for claim in claims.claims] == ["chunk", "gap"]
    assert claims.claims[0].citations[0].quote == "Scripted chunk content."


def test_stub_emission_respects_available_claim_types() -> None:
    backend = StubSynthesisBackend()
    seed = _seed(available_claim_types=["finding", "gap"])

    turn, usage = backend.section_turn(
        seed,
        [_search_exchange(), _finding_exchange()],
        force_emit=True,
    )

    assert usage is None
    assert turn["claims"] is not None
    assert [claim.claim_type for claim in turn["claims"].claims] == ["finding", "gap"]


def test_stub_chunk_quote_is_verbatim_and_fabrication_sentinel_breaks_it() -> None:
    backend = StubSynthesisBackend()
    content = "A" * 150

    normal, normal_usage = backend.section_turn(
        _seed(available_claim_types=["chunk"]),
        [_search_exchange(content)],
        force_emit=True,
    )
    assert normal_usage is None
    assert normal["claims"] is not None
    quote = normal["claims"].claims[0].citations[0].quote
    assert quote == content[:120]
    assert quote in content

    fabricated, fabricated_usage = backend.section_turn(
        _seed(intent="stubfabricate this quote", available_claim_types=["chunk"]),
        [_search_exchange(content)],
        force_emit=True,
    )
    assert fabricated_usage is None
    assert fabricated["claims"] is not None
    fabricated_quote = fabricated["claims"].claims[0].citations[0].quote
    assert fabricated_quote == "This quote is fabricated entirely and appears nowhere."
    assert fabricated_quote not in content


def test_stub_repair_rewords_down_and_repairs_or_keeps_fabricated_quote() -> None:
    backend = StubSynthesisBackend()
    transcript = [_search_exchange("Repairable source text that is safely quotable.")]
    failing = [
        {
            "claim_id": "s0c0",
            # F2 re-pin: repair inputs now carry the original claim plus
            # dependency records instead of relying on transcript position.
            "claim": {
                "claim_type": "chunk",
                "text": "Too strong.",
                "citations": [{"chunk_record_id": "chunk-1", "quote": "wrong"}],
            },
            "failure_reason": "Quote not found.",
            "dependencies": {
                "chunks": {
                    "chunk-1": {
                        "chunk_record_id": "chunk-1",
                        "content": transcript[0]["result"]["chunks"][0]["content"],
                    }
                }
            },
        }
    ]

    repaired, repair_usage = backend.repair_section(_seed(), transcript, failing=failing)
    assert repair_usage is None
    repaired_claim = repaired.repairs[0].claim
    assert repaired_claim is not None
    assert repaired_claim.text == "Reworded down: Too strong."
    # The claim text is an exact substring of the spliced replacement segment.
    assert repaired_claim.text in repaired.repairs[0].replacement_segment
    assert repaired_claim.citations[0].quote == transcript[0]["result"]["chunks"][0][
        "content"
    ][:60]

    fabricated = [
        {
            "claim_id": "s0c0",
            # F2 re-pin: repair inputs are id-keyed and dependency-complete.
            "claim": {
                "claim_type": "chunk",
                "text": "Too strong.",
                "citations": [
                    {
                        "chunk_record_id": "chunk-1",
                        "quote": "This fabricated quote is absent.",
                    }
                ],
            },
            "failure_reason": "Quote not found.",
            "dependencies": {
                "chunks": {
                    "chunk-1": {
                        "chunk_record_id": "chunk-1",
                        "content": transcript[0]["result"]["chunks"][0]["content"],
                    }
                }
            },
        }
    ]
    unrepaired, unrepaired_usage = backend.repair_section(
        _seed(), transcript, failing=fabricated
    )
    assert unrepaired_usage is None
    unrepaired_claim = unrepaired.repairs[0].claim
    assert unrepaired_claim is not None
    assert unrepaired_claim.citations[0].quote == "This fabricated quote is absent."

    repairable, repairable_usage = backend.repair_section(
        _seed(intent="stubrepairable"),
        transcript,
        failing=fabricated,
    )
    assert repairable_usage is None
    repairable_claim = repairable.repairs[0].claim
    assert repairable_claim is not None
    assert repairable_claim.citations[0].quote == transcript[0]["result"]["chunks"][0][
        "content"
    ][:60]


def test_stub_grounding_judge_emits_unspanned_per_stubunspanned_line() -> None:
    """ADR 0015 §5: the stub judge flags one unspanned assertion per prose line
    containing ``stubunspanned`` (excerpt = the full line)."""
    backend = StubGroundingJudgeBackend()
    prose = "A grounded sentence.\nAn ungrounded stubunspanned assertion.\nAnother line."
    envelope = build_envelope(
        claims=[{"claim_id": "c1", "claim_type": "reasoning", "text": "t"}],
        chunks=[],
        section_prose=prose,
        span_map=[{"claim_id": "c1", "start": 0, "end": 1}],
    )

    result, _usage = backend.judge_block(envelope)

    assert [a.excerpt for a in result.unspanned_assertions] == [
        "An ungrounded stubunspanned assertion."
    ]
    assert result.unspanned_assertions[0].rationale == "Stub unspanned assertion."


def test_stub_grounding_judge_verdict_routing() -> None:
    backend = StubGroundingJudgeBackend()
    envelope = build_envelope(
        claims=[
            {
                "claim_id": "chunk",
                "claim_type": "chunk",
                "text": "Direct source claim.",
                "citations": [{"chunk_record_id": "chunk-1", "quote": "source"}],
            },
            {
                "claim_id": "fabricated",
                "claim_type": "chunk",
                "text": "Direct source claim.",
                "citations": [{"chunk_record_id": "chunk-1", "quote": "fabricated"}],
            },
            {
                "claim_id": "finding",
                "claim_type": "finding",
                "text": "Finding-backed claim.",
                "cited_finding_ids": ["finding-1"],
            },
            {
                "claim_id": "smuggle",
                "claim_type": "reasoning",
                "text": "stubsmuggle causal assertion.",
            },
            {
                "claim_id": "reasoning",
                "claim_type": "reasoning",
                "text": "Background context.",
            },
            {
                "claim_id": "weak-theme",
                "claim_type": "theme",
                "text": "stubweak broad theme.",
            },
        ],
        chunks=[{"chunk_record_id": "chunk-1", "content": "source"}],
    )

    result, usage = backend.judge_block(envelope)

    assert usage is None
    assert [verdict.claim_id for verdict in result.verdicts] == [
        "chunk",
        "fabricated",
        "finding",
        "smuggle",
        "reasoning",
        "weak-theme",
    ]
    assert [verdict.verdict for verdict in result.verdicts] == [
        "tier_1",
        "unsupported_mis_cited",
        "tier_2",
        "unsupported_mis_cited",
        "tier_4",
        "tier_3",
    ]
    assert result.verdicts[-1].weakly_grounded is True
    assert result.verdicts[0].rationale == "Stub verdict for chunk."


def test_stub_failure_sentinels_raise() -> None:
    synthesis = StubSynthesisBackend(fail=True)
    judge = StubGroundingJudgeBackend(fail=True)

    with pytest.raises(RuntimeError, match="Stub synthesis failure sentinel."):
        synthesis.propose_sections(intent="x", substrate={})
    with pytest.raises(RuntimeError, match="Stub synthesis failure sentinel."):
        synthesis.section_turn(_seed(), [], force_emit=True)
    with pytest.raises(RuntimeError, match="Stub synthesis failure sentinel."):
        synthesis.repair_section(_seed(), [], failing=[])
    with pytest.raises(RuntimeError, match="Stub grounding judge failure sentinel."):
        judge.judge_block(build_envelope(claims=[], chunks=[]))


def test_custom_stub_payloads_are_returned() -> None:
    proposal = SectionProposalWire.model_validate(
        {"sections": [{"title": "Custom", "focus": "Custom focus."}]}
    )
    repair = SectionRepairWire(
        repairs=[
            RepairItemWire(
                claim_id="s0c0",
                replacement_segment="Custom repair.",
                claim=ClaimWire(
                    claim_type="gap",
                    text="Custom repair.",
                    gap=GapPayloadWire(grade="inferred", coverage_base="screened"),
                ),
            )
        ]
    )
    backend = StubSynthesisBackend(proposal=proposal, repair=repair)

    returned_proposal, proposal_usage = backend.propose_sections(intent="x", substrate={})
    returned_repair, repair_usage = backend.repair_section(_seed(), [], failing=[])

    assert returned_proposal is proposal
    assert proposal_usage is None
    assert returned_repair is repair
    assert repair_usage is None


def test_traced_call_no_client_path_calls_through() -> None:
    calls: list[str] = []

    def _call() -> int:
        calls.append("called")
        return 7

    assert tracing.traced_call(None, name="noop", as_type="generation", call=_call) == 7
    assert calls == ["called"]


class _FakeSpan:
    def __init__(self) -> None:
        self.closed = False
        self.updates: list[dict[str, Any]] = []

    def update(self, **payload: Any) -> None:
        self.updates.append(payload)


class _FakeObservation:
    def __init__(self, span: _FakeSpan) -> None:
        self._span = span

    def __enter__(self) -> _FakeSpan:
        return self._span

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        del exc_type, exc, traceback
        self._span.closed = True
        return False


class _FakeLangfuse:
    def __init__(self) -> None:
        self.spans: list[tuple[str, str, _FakeSpan]] = []

    def start_as_current_observation(self, *, name: str, as_type: str) -> _FakeObservation:
        span = _FakeSpan()
        self.spans.append((name, as_type, span))
        return _FakeObservation(span)


def test_traced_call_after_hook_runs_inside_span() -> None:
    fake_client = _FakeLangfuse()
    events: list[tuple[str, bool]] = []

    result = tracing.traced_call(
        cast(Any, fake_client),
        name="generated",
        as_type="generation",
        call=lambda: "result",
        update=lambda span, value: events.append(("update", span.closed)),
        after=lambda span, value: events.append(("after", span.closed)),
    )

    assert result == "result"
    assert events == [("update", False), ("after", False)]
    assert fake_client.spans[0][0:2] == ("generated", "generation")
    assert fake_client.spans[0][2].closed is True


def test_component_span_opens_the_root_span_inside_the_session_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real seam is ``propagate_attributes`` (SDK 4.13 has no ``update_current_trace``):
    the whole root-span creation must sit inside its scope, since attributes only reach
    observations OPENED while the scope is active — updating after opening is a no-op."""
    fake_client = _FakeLangfuse()
    session_id = uuid.uuid4()
    events: list[str] = []

    @contextmanager
    def fake_propagate_attributes(*, session_id: str) -> Iterator[None]:
        events.append(f"session_enter:{session_id}")
        yield
        events.append("session_exit")

    monkeypatch.setattr(tracing, "propagate_attributes", fake_propagate_attributes)
    original_start = fake_client.start_as_current_observation

    def recording_start(*, name: str, as_type: str) -> _FakeObservation:
        events.append(f"observation:{name}")
        return original_start(name=name, as_type=as_type)

    fake_client.start_as_current_observation = recording_start  # type: ignore[method-assign]

    with tracing.component_span(
        cast(Any, fake_client),
        run_id=uuid.uuid4(),
        task_id=uuid.uuid4(),
        component="synthesise",
        session_id=session_id,
    ):
        pass

    enter_index = events.index(f"session_enter:{session_id}")
    exit_index = events.index("session_exit")
    observation_indexes = [i for i, event in enumerate(events) if event.startswith("observation:")]
    assert observation_indexes
    assert all(enter_index < index < exit_index for index in observation_indexes)
    assert fake_client.spans[0][0] == "run:synthesise"
    assert [span[1] for span in fake_client.spans] == ["span", "span"]
    assert fake_client.spans[1][0] == "component:synthesise"


def test_session_scope_propagates_session_id_into_the_real_otel_context() -> None:
    """Exercises the REAL ``propagate_attributes`` (no stub, no client): the SDK carries
    the session id via OpenTelemetry context, which the pre-fix ``update_current_trace``
    seam never reached because the installed SDK (4.13.0) has no such method."""
    from opentelemetry import context as otel_context_api

    session_id = uuid.uuid4()
    context_key = "langfuse.propagated.session_id"
    assert otel_context_api.get_value(context_key) is None

    with tracing._session_scope(session_id):
        assert otel_context_api.get_value(context_key) == str(session_id)

    assert otel_context_api.get_value(context_key) is None


def test_salvage_section_caps_emission_at_max() -> None:
    """One oversized emission must not drive unbounded writes: overflow claims
    beyond EMISSION_CLAIMS_MAX are salvaged as malformed, never validated."""
    overflow = 7
    total = EMISSION_CLAIMS_MAX + overflow
    arguments = json.dumps({
        "prose": "Prose.",
        "claims": [
            {"claim_type": "reasoning", "text": f"Reasoning claim {index}."}
            for index in range(total)
        ]
    })

    section, malformed = _salvage_section(arguments)

    assert len(section.claims) == EMISSION_CLAIMS_MAX
    assert malformed == overflow


def test_salvage_section_rejects_oversized_claim_text() -> None:
    """A claim whose text exceeds CLAIM_TEXT_MAX is counted malformed and
    dropped, not returned as a valid claim."""
    long_text = "x" * (CLAIM_TEXT_MAX + 1)
    arguments = json.dumps({
        "prose": "Short claim.",
        "claims": [
            {"claim_type": "reasoning", "text": "Short claim."},
            {"claim_type": "reasoning", "text": long_text},
        ]
    })

    section, malformed = _salvage_section(arguments)

    assert [claim.text for claim in section.claims] == ["Short claim."]
    assert malformed == 1


def test_salvage_section_rejects_missing_and_oversized_prose() -> None:
    """Missing/non-str prose and over-cap prose are turn-consuming malformed
    emissions (ADR 0015 §1)."""
    from policy_atlas.evidence_search.synthesis.synthesis_backend import SECTION_PROSE_MAX
    from policy_atlas.evidence_search.synthesis.synthesis_tools import MalformedEmissionError

    with pytest.raises(MalformedEmissionError):
        _salvage_section(json.dumps({"claims": []}))
    with pytest.raises(MalformedEmissionError):
        _salvage_section(json.dumps({"prose": 5, "claims": []}))
    with pytest.raises(MalformedEmissionError):
        _salvage_section(
            json.dumps({"prose": "x" * (SECTION_PROSE_MAX + 1), "claims": []})
        )


# --- The streamed final turn (task 058, N6) -----------------------------------

# Prose with every escape the decoder must hold across fragment boundaries: a
# quote, a backslash, a newline, a tab, an accented letter sent as ``é``
# and an emoji sent as a surrogate pair (``json.dumps`` escapes non-ASCII).
_STREAM_PROSE = 'He said "go" \\ then:\nnext\tstep, café 😀 done.'
_STREAM_JSON = json.dumps(
    {
        "prose": _STREAM_PROSE,
        "claims": [
            {"claim_type": "reasoning", "text": "next"},
            {"claim_type": "not-a-type", "text": "bad"},
        ],
    }
)
_STREAM_USAGE = response_usage(input_tokens=120, output_tokens=40)


def _stream_events(text: str, size: int) -> list[Any]:
    # The usage arrives on the final event.
    pieces = [text[at : at + size] for at in range(0, len(text), size)]
    return text_stream_events(pieces, usage=_STREAM_USAGE)


def _stream_client(
    text: str, size: int, *, fail_after: int | None = None
) -> FakeResponsesClient:
    """A client streaming ``text`` in ``size`` pieces; ``fail_after`` drops it at that event."""
    return FakeResponsesClient(FakeStream(_stream_events(text, size), fail_after=fail_after))


def _streaming_backend(
    client: FakeResponsesClient, *, langfuse: Any | None = None
) -> OpenAISynthesisBackend:
    backend = OpenAISynthesisBackend(api_key="sk-test-stream", langfuse_client=langfuse)
    cast("Any", backend)._client = client
    return backend


@pytest.fixture
def section_deltas(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, str, str]]:
    """Record every ``publish_section_delta`` call as ``(index, text, mode)``."""
    from policy_atlas.evidence_search.synthesis import synthesis_backend as sb

    recorded: list[tuple[int, str, str]] = []

    def _record(index: int, text: str, *, mode: str = "append") -> None:
        recorded.append((index, text, mode))

    monkeypatch.setattr(sb, "publish_section_delta", _record)
    return recorded


def test_section_emit_stream_addresses_deltas_to_the_display_index(
    section_deltas: list[tuple[int, str, str]],
) -> None:
    # The loop counts sections from 0; the page puts the key findings first,
    # so the seed carries the page's index and the deltas use it (owner round
    # 5, 2026-11-05: the first section's text landed on the key-findings slot).
    backend = _streaming_backend(_stream_client(_STREAM_JSON, 50))
    backend.section_emit_stream({**_seed(), "section_index": 0, "display_index": 1}, [])
    assert section_deltas and all(index == 1 for index, _text, _mode in section_deltas)

    # Without a display index (a seed built without the emitter) the loop's
    # index is used, as before.
    section_deltas.clear()
    backend = _streaming_backend(_stream_client(_STREAM_JSON, 50))
    backend.section_emit_stream({**_seed(), "section_index": 0}, [])
    assert section_deltas and all(index == 0 for index, _text, _mode in section_deltas)


def test_section_emit_stream_request_shape(
    monkeypatch: pytest.MonkeyPatch, section_deltas: list[tuple[int, str, str]]
) -> None:
    from policy_atlas.evidence_search.synthesis import synthesis_backend as sb

    calls = spy_calls(monkeypatch, sb, "stream_turn")
    client = _stream_client(_STREAM_JSON, 50)
    backend = _streaming_backend(client)

    backend.section_emit_stream(_seed(), [])

    [kwargs] = calls
    [sent] = client.calls
    assert sent["stream"] is True
    assert "stream_options" not in kwargs
    # Probe 2026-11-05 (shape B): the section turns' tools stay on the request
    # with no tool allowed, so the cached prefix is reused; a structured-output
    # schema would break that prefix, so none is sent.
    assert kwargs["tools"] == section_request_tools(_seed())
    assert kwargs["tool_choice"] == "none"
    assert "text" not in kwargs
    assert kwargs["model"] == route().model_for("synthesise_section_emit")
    assert kwargs["reasoning"] == {"effort": route().effort_for("synthesise_section_emit")}
    assert kwargs["timeout"] == route().timeout_for("synthesise_section_emit")
    assert kwargs["input"][-1] == {"role": "user", "content": SECTION_WRITE_TURN_MESSAGE}


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param("```json\n" + _STREAM_JSON + "\n```", id="json-fence"),
        pytest.param("```\n" + _STREAM_JSON + "\n```\n", id="bare-fence"),
        pytest.param("\n" + _STREAM_JSON + "  ", id="whitespace"),
    ],
)
def test_section_emit_stream_parses_a_fenced_reply(
    reply: str, section_deltas: list[tuple[int, str, str]]
) -> None:
    """A Markdown code fence around the JSON reply is stripped before parsing."""
    backend = _streaming_backend(_stream_client(reply, 9))

    turn, _usage = backend.section_emit_stream(_seed(), [])

    claims = turn["claims"]
    assert claims is not None
    assert claims.prose == _STREAM_PROSE
    assert backend.stream_fallbacks == 0
    assert "".join(text for _index, text, _mode in section_deltas) == _STREAM_PROSE


@pytest.mark.parametrize("size", [1, 2, 3, 7, 50])
def test_section_emit_stream_deltas_decode_to_the_parsed_prose(
    size: int, section_deltas: list[tuple[int, str, str]]
) -> None:
    """N6: the appended deltas, joined, equal ``parsed.prose`` at any chunking."""
    backend = _streaming_backend(_stream_client(_STREAM_JSON, size))

    turn, _usage = backend.section_emit_stream(_seed(), [])

    claims = turn["claims"]
    assert claims is not None
    assert claims.prose == _STREAM_PROSE
    assert {mode for _index, _text, mode in section_deltas} == {"append"}
    assert {index for index, _text, _mode in section_deltas} == {0}
    assert "".join(text for _index, text, _mode in section_deltas) == claims.prose


def test_incremental_decoder_holds_split_escapes_and_lone_surrogates() -> None:
    """Every split point of a tricky string, including two high surrogates in a row."""
    from policy_atlas.core.openai_client import JsonStringFieldDecoder

    prose = 'a\\"b\ud83d😀c\udc00"'
    text = '{ "prose" :\n "' + json.dumps(prose)[1:-1] + '", "claims": []}'
    expected = json.loads(text)["prose"]
    for cut in range(len(text) + 1):
        decoder = JsonStringFieldDecoder("prose")
        assert decoder.feed(text[:cut]) + decoder.feed(text[cut:]) == expected, cut


def test_section_emit_stream_turn_matches_the_forced_tool_parse(
    section_deltas: list[tuple[int, str, str]],
) -> None:
    """The streamed turn is what ``_emit_turn`` returns for the same JSON."""
    streamed, usage = _streaming_backend(
        _stream_client(_STREAM_JSON, 7)
    ).section_emit_stream(_seed(), [])
    forced, _forced_usage = cast(
        "Any", _backend_with_fake_client([("emit_section", _STREAM_JSON)])
    )._create_section_turn_once([], force_emit=True)

    assert streamed == forced
    assert streamed["malformed_claims"] == 1
    claims = streamed["claims"]
    assert claims is not None
    assert [claim.text for claim in claims.claims] == ["next"]
    # The usage comes from the final event.
    assert usage is not None
    assert (usage.prompt, usage.completion, usage.total) == (120, 40, 160)


def test_section_emit_stream_records_one_generation(
    section_deltas: list[tuple[int, str, str]],
) -> None:
    langfuse = _FakeLangfuse()
    backend = _streaming_backend(_stream_client(_STREAM_JSON, 50), langfuse=langfuse)

    backend.section_emit_stream(_seed(), [])

    [(name, as_type, span)] = langfuse.spans
    assert (name, as_type) == ("synthesise:section_emit", "generation")
    assert "input" in span.updates[0]
    assert span.updates[0]["metadata"]["step"] == "synthesise_section_emit"
    assert span.updates[0]["metadata"]["attempt"] == 1
    # The last update with output; the request-id scope adds its metadata after it.
    final = next(update for update in reversed(span.updates) if "output" in update)
    assert final["model"] == route().model_for("synthesise_section_emit")
    assert final["usage_details"]


def _spy_section_turn(
    backend: OpenAISynthesisBackend, monkeypatch: pytest.MonkeyPatch
) -> tuple[list[bool], SectionTurn]:
    fallback_turn: SectionTurn = {
        "tool_calls": [],
        "claims": SectionProseWire(prose="Fallback prose.", claims=[]),
    }
    forced: list[bool] = []

    def _section_turn(
        seed: dict[str, Any], transcript: list[ToolExchange], *, force_emit: bool
    ) -> tuple[SectionTurn, None]:
        del seed, transcript
        forced.append(force_emit)
        return fallback_turn, None

    monkeypatch.setattr(backend, "section_turn", _section_turn)
    return forced, fallback_turn


def test_section_emit_stream_failure_midway_falls_back_once(
    monkeypatch: pytest.MonkeyPatch, section_deltas: list[tuple[int, str, str]]
) -> None:
    # Event 0 opens the stream, so the drop comes after four text pieces.
    backend = _streaming_backend(_stream_client(_STREAM_JSON, 7, fail_after=5))
    forced, fallback_turn = _spy_section_turn(backend, monkeypatch)

    with capture_logs() as logs:
        turn, usage = backend.section_emit_stream(_seed(), [])

    assert turn is fallback_turn
    assert usage is None
    assert forced == [True]
    assert backend.stream_fallbacks == 1
    # Some prose went out before the drop; one empty replace resets the draft,
    # then one replace carries the fallback's prose (task 058 review).
    assert section_deltas[-2:] == [(0, "", "replace"), (0, "Fallback prose.", "replace")]
    assert [mode for _i, _t, mode in section_deltas].count("replace") == 2
    [entry] = [e for e in logs if e["event"] == "synthesis.section_emit_stream.fallback"]
    assert entry["error"] == "ConnectionError"


def test_section_emit_stream_unparseable_text_falls_back_once(
    monkeypatch: pytest.MonkeyPatch, section_deltas: list[tuple[int, str, str]]
) -> None:
    backend = _streaming_backend(_stream_client('{"prose": "Cut short', 5))
    forced, fallback_turn = _spy_section_turn(backend, monkeypatch)

    turn, _usage = backend.section_emit_stream(_seed(), [])

    assert turn is fallback_turn
    assert forced == [True]
    assert backend.stream_fallbacks == 1
    assert section_deltas[-2:] == [(0, "", "replace"), (0, "Fallback prose.", "replace")]


def test_section_emit_stream_cut_off_counts_its_tokens_with_the_fallbacks(
    monkeypatch: pytest.MonkeyPatch, section_deltas: list[tuple[int, str, str]]
) -> None:
    pieces = [_STREAM_JSON[:20], _STREAM_JSON[20:40]]
    events = text_stream_events(pieces, ending="incomplete", usage=_STREAM_USAGE)
    backend = _streaming_backend(FakeResponsesClient(events))
    fallback_turn: SectionTurn = {"tool_calls": [], "claims": None}
    fallback_usage = TokenUsage(prompt=1, completion=2, total=3)
    monkeypatch.setattr(
        backend, "section_turn", lambda *_args, **_kwargs: (fallback_turn, fallback_usage)
    )

    with capture_logs() as logs:
        turn, usage = backend.section_emit_stream(_seed(), [])

    assert turn is fallback_turn
    assert usage is not None
    assert (usage.prompt, usage.completion, usage.total) == (121, 42, 163)
    [logged] = [e for e in logs if e["event"] == "synthesis.section_emit_stream.usage"]
    assert logged["total_tokens"] == 160


def _open_calls(task_id: uuid.UUID) -> int:
    from policy_atlas.core import liveness

    memory = liveness.tick_hub._tasks.get(task_id)
    entry = memory.stages.get(("synthesise", None)) if memory is not None else None
    return entry.open_calls if entry is not None else 0


class _CountingStream(FakeStream):
    """Records the hub's open-call count as each event is read."""

    def __init__(self, task_id: uuid.UUID, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._task_id = task_id
        self.open_during: list[int] = []

    def __iter__(self) -> Iterator[Any]:
        for event in super().__iter__():
            self.open_during.append(_open_calls(self._task_id))
            yield event


@pytest.mark.parametrize("fail_after", [None, 5], ids=["streamed", "fallback"])
def test_section_emit_stream_holds_one_open_call_for_the_heartbeats(
    fail_after: int | None,
    monkeypatch: pytest.MonkeyPatch,
    section_deltas: list[tuple[int, str, str]],
) -> None:
    """Task 058 review: the hub sends heartbeats between chunks, so the stream is an open call."""
    from policy_atlas.core import liveness

    task_id = uuid.uuid4()
    stream = _CountingStream(
        task_id, _stream_events(_STREAM_JSON, 7), fail_after=fail_after
    )
    backend = _streaming_backend(FakeResponsesClient(stream))
    open_in_fallback: list[int] = []

    def _section_turn(
        seed: dict[str, Any], transcript: list[ToolExchange], *, force_emit: bool
    ) -> tuple[SectionTurn, None]:
        del seed, transcript, force_emit
        open_in_fallback.append(_open_calls(task_id))
        return {"tool_calls": [], "claims": SectionProseWire(prose="F.", claims=[])}, None

    monkeypatch.setattr(backend, "section_turn", _section_turn)

    with liveness.task_liveness(task_id, stage="synthesise"):
        backend.section_emit_stream(_seed(), [])
        after = _open_calls(task_id)

    assert stream.open_during and set(stream.open_during) == {1}
    assert open_in_fallback == ([] if fail_after is None else [1])
    assert after == 0


class _StreamingLoopBackend:
    """A loop backend with the streamed write turn: one read turn, then
    ``write_section`` (ready), then the stream."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def section_turn(
        self, seed: dict[str, Any], transcript: list[ToolExchange], *, force_emit: bool
    ) -> tuple[SectionTurn, None]:
        del seed
        self.calls.append(f"section_turn(force_emit={force_emit})")
        if transcript:
            return {"tool_calls": [], "claims": None, "ready": True}, None
        return {"tool_calls": [{"tool": "lookup", "arguments": {}}], "claims": None}, None

    def section_emit_stream(
        self, seed: dict[str, Any], transcript: list[ToolExchange]
    ) -> tuple[SectionTurn, None]:
        del seed, transcript
        self.calls.append("section_emit_stream")
        return {"tool_calls": [], "claims": SectionProseWire(prose="Done.", claims=[])}, None


def test_run_section_loop_streams_the_write_turn_after_write_section() -> None:
    """Task 058: write_section (ready) on an open turn runs the streamed write
    in the same loop turn, well before the cap."""
    backend = _StreamingLoopBackend()

    result = run_section_loop(
        backend, seed=_seed(), tools={"lookup": lambda _arguments: {}}, turn_cap=6
    )

    assert backend.calls == [
        "section_turn(force_emit=False)",
        "section_turn(force_emit=False)",
        "section_emit_stream",
    ]
    claims = result["claims"]
    assert claims is not None
    assert claims.prose == "Done."
    assert result["turns_used"] == 2
    assert result["turn_cap_hit"] is False


def test_run_section_loop_streams_the_forced_turn_at_the_cap() -> None:
    backend = _StreamingLoopBackend()

    result = run_section_loop(
        backend, seed=_seed(), tools={"lookup": lambda _arguments: {}}, turn_cap=1
    )

    assert backend.calls == ["section_emit_stream"]
    assert result["turn_cap_hit"] is True


def test_run_section_loop_without_the_stream_method_uses_the_forced_tool() -> None:
    class _ToolOnlyBackend:
        def __init__(self) -> None:
            self.calls: list[bool] = []

        def section_turn(
            self, seed: dict[str, Any], transcript: list[ToolExchange], *, force_emit: bool
        ) -> tuple[SectionTurn, None]:
            del seed, transcript
            self.calls.append(force_emit)
            if force_emit:
                return {
                    "tool_calls": [],
                    "claims": SectionProseWire(prose="Forced.", claims=[]),
                }, None
            return {"tool_calls": [{"tool": "lookup", "arguments": {}}], "claims": None}, None

    backend = _ToolOnlyBackend()

    result = run_section_loop(
        backend, seed=_seed(), tools={"lookup": lambda _arguments: {}}, turn_cap=2
    )

    assert backend.calls == [False, True]
    claims = result["claims"]
    assert claims is not None
    assert claims.prose == "Forced."
    assert result["turn_cap_hit"] is True


def test_a_structured_step_at_the_cap_fails_as_a_cut_answer_logged_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_atlas.core.openai_client import AnswerCutOff
    from policy_atlas.evidence_search.synthesis import synthesis_backend as sb
    from policy_atlas.evidence_search.synthesis.synthesis_backend import (
        SYNTHESIS_MAX_OUTPUT_TOKENS,
    )

    client = FakeResponsesClient(cut_off_response('{"note": "Half'))
    backend = _streaming_backend(client)
    monkeypatch.setattr(sb, "resolve_openai_client", lambda *_args, **_kwargs: client)

    with capture_logs() as logs, pytest.raises(AnswerCutOff):
        backend.write_source_note({"title": "Housing First evaluation"})
    assert [call["max_output_tokens"] for call in client.calls] == [SYNTHESIS_MAX_OUTPUT_TOKENS]
    assert [entry["event"] for entry in logs].count("model_call.at_cap") == 1


def test_a_tool_turn_at_the_cap_is_a_malformed_emission_logged_once() -> None:
    from policy_atlas.evidence_search.synthesis.synthesis_backend import (
        SYNTHESIS_MAX_OUTPUT_TOKENS,
    )
    from policy_atlas.evidence_search.synthesis.synthesis_tools import MalformedEmissionError

    client = FakeResponsesClient(cut_off_response(""))
    backend = _streaming_backend(client)

    with capture_logs() as logs, pytest.raises(MalformedEmissionError):
        backend.section_turn(_seed(), [], force_emit=True)
    assert [call["max_output_tokens"] for call in client.calls] == [SYNTHESIS_MAX_OUTPUT_TOKENS]
    assert [entry["event"] for entry in logs].count("model_call.at_cap") == 1


def test_a_stream_at_the_cap_falls_back_and_a_fallback_at_the_cap_fails_as_a_cut_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_atlas.core.openai_client import AnswerCutOff
    from policy_atlas.evidence_search.synthesis import synthesis_backend as sb
    from policy_atlas.evidence_search.synthesis.synthesis_backend import (
        SYNTHESIS_MAX_OUTPUT_TOKENS,
    )

    client = FakeResponsesClient(
        text_stream_events(['{"intro": "Half'], ending="incomplete"),
        cut_off_response('{"intro": "Half'),
    )
    backend = _streaming_backend(client)
    monkeypatch.setattr(sb, "resolve_openai_client", lambda *_args, **_kwargs: client)

    with capture_logs() as logs, pytest.raises(AnswerCutOff):
        backend.write_full_report_intro_stream({"intent": "I", "sections": []}, index=1)
    assert [call["max_output_tokens"] for call in client.calls] == [
        SYNTHESIS_MAX_OUTPUT_TOKENS,
        SYNTHESIS_MAX_OUTPUT_TOKENS,
    ]
    assert [entry["event"] for entry in logs].count("model_call.at_cap") == 2


def test_a_section_turn_cut_off_at_the_token_limit_is_a_malformed_emission_not_retried() -> None:
    from policy_atlas.evidence_search.synthesis.synthesis_tools import MalformedEmissionError

    client = FakeResponsesClient(cut_off_response(""))
    backend = _streaming_backend(client)

    with pytest.raises(MalformedEmissionError):
        backend.section_turn(_seed(), [], force_emit=True)
    assert len(client.calls) == 1
