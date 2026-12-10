"""Tests for the task_agent backend seam."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from types import TracebackType
from typing import Any, Literal, cast

import pytest

from policy_atlas.core import tracing
from policy_atlas.evidence_search.extract.extract import KNOWN_PROFILE_IDS
from policy_atlas.runtime.task_agent import (
    OpenAITaskAgentBackend,
    StubTaskAgentBackend,
    TaskAgentBackend,
    _degrade_suggestions,
)
from policy_atlas.runtime.task_agent_prompt import (
    OECD_SETTING_CRITERION,
    PLANNER_PROMPT_VERSION,
    PLANNER_SYSTEM_PROMPT,
    PlanDraftWire,
    PlannerTurnWire,
)
from policy_atlas.runtime.task_plan import TaskPlan, compose
from tests.helpers import (
    FakeResponsesClient,
    FakeStream,
    response_usage,
    spy_calls,
    structured_response,
    text_stream_events,
)


def _turn(text: str, role: str = "user") -> dict[str, str]:
    return {"role": role, "text": text}


def _plan_from_draft(draft: PlanDraftWire) -> TaskPlan:
    """Build an TaskPlan from a stub draft's non-null fields.

    Unset draft fields fall back to TaskPlan's own defaults (e.g.
    ``scoping_notes``); derived fields (``expected_artefact_shape``,
    ``time_band``) are always computed code-side by the model validator.
    """
    data = {key: value for key, value in draft.model_dump().items() if value is not None}
    return TaskPlan(**data)


# --- Stub turn shapes -------------------------------------------------------


def test_task_agent_prompt_version_pinned() -> None:
    # planner_v12 (task 058 review): plain thoroughness copy, bands from task_plan.TIME_BANDS.
    assert PLANNER_PROMPT_VERSION == "planner_v12"


def test_task_agent_prompt_teaches_apo_source_restriction() -> None:
    assert 'publisher_source: "apo"' in PLANNER_SYSTEM_PROMPT
    assert "Australian Policy Online" in PLANNER_SYSTEM_PROMPT
    assert "backend_scope: grey_lit_only" in PLANNER_SYSTEM_PROMPT
    assert "never the way to express APO" in PLANNER_SYSTEM_PROMPT
    assert "Never invent other collection values" in PLANNER_SYSTEM_PROMPT


def test_task_agent_prompt_screening_cap_wording() -> None:
    assert "at most 1000 characters" in PLANNER_SYSTEM_PROMPT
    assert "under 200 characters" not in PLANNER_SYSTEM_PROMPT


def test_task_agent_prompt_defaults_source_origin_to_oecd_members() -> None:
    assert 'set country_group to the pinned label "OECD members"' in PLANNER_SYSTEM_PROMPT
    assert "publisher / author-affiliation" in PLANNER_SYSTEM_PROMPT
    assert "not study setting" in PLANNER_SYSTEM_PROMPT
    assert "Do NOT add a UK or high-income screening criterion" in PLANNER_SYSTEM_PROMPT
    assert OECD_SETTING_CRITERION in PLANNER_SYSTEM_PROMPT
    assert OECD_SETTING_CRITERION == (
        "Study, programme, or policy setting is in an OECD member country."
    )


def test_task_agent_prompt_plain_language_and_ready_update() -> None:
    assert "## How to talk" in PLANNER_SYSTEM_PROMPT
    assert "Never name internals" in PLANNER_SYSTEM_PROMPT
    assert 'Never say "nothing runs until you start it"' in PLANNER_SYSTEM_PROMPT
    assert "on an update" in PLANNER_SYSTEM_PROMPT


def test_task_agent_prompt_thoroughness_screen_words_and_caps() -> None:
    assert 'label "Standard report"' in PLANNER_SYSTEM_PROMPT
    assert 'label "Detailed report"' in PLANNER_SYSTEM_PROMPT
    # The subs name the total documents kept (owner, 2026-11-05).
    for total in ("Up to 150 documents", "Up to 300 documents", "Up to 600 documents"):
        assert total in PLANNER_SYSTEM_PROMPT
    assert "relevant results per database" not in PLANNER_SYSTEM_PROMPT
    assert "Evidence overview / Full-text synthesis / Findings synthesis" in PLANNER_SYSTEM_PROMPT
    assert "Standard review" not in PLANNER_SYSTEM_PROMPT
    assert "Detailed review" not in PLANNER_SYSTEM_PROMPT


def test_stub_first_turn_asks_shape_question_with_three_suggestions() -> None:
    backend = StubTaskAgentBackend()
    turn = backend.plan_turn([_turn("Do school meals improve attainment?")], None)

    assert turn.ready is False
    assert turn.question == "What decision should this evidence review inform?"
    assert turn.suggested_answers is not None
    assert len(turn.suggested_answers) == 3
    assert turn.plan_draft.question == "Do school meals improve attainment?"
    assert turn.plan_draft.backend_scope == "both"


def test_stub_second_turn_returns_complete_ready_draft() -> None:
    backend = StubTaskAgentBackend()
    turns = [
        _turn("Do school meals improve attainment?"),
        _turn("A one-off briefing", role="planner"),
    ]
    turn = backend.plan_turn(turns, None)

    assert turn.ready is True
    assert turn.question is None
    assert turn.suggested_answers is None
    draft = turn.plan_draft
    assert draft.title == "Evidence review"
    assert draft.question == "Do school meals improve attainment?"
    assert draft.search_effort == "standard"
    assert draft.analysis_depth == "deep"
    assert draft.components == ["characterise", "screen_full", "select", "extract", "group"]
    assert draft.component_rationale is not None
    assert set(draft.component_rationale) == set(draft.components)
    assert draft.steering_mode == "unattended"
    assert draft.grouping_facets == ["outcome"]
    assert draft.assumptions == ["Stub task_agent: deterministic fixture proposal."]


def test_stub_landscape_sentinel_yields_landscape_draft() -> None:
    backend = StubTaskAgentBackend()
    turns = [
        _turn("Map the evidence base on school meals."),
        _turn("landscape only", role="user"),
    ]
    turn = backend.plan_turn(turns, None)

    assert turn.ready is True
    draft = turn.plan_draft
    assert draft.analysis_depth == "landscape"
    assert draft.components == ["characterise"]
    assert draft.grouping_facets is None


def test_stub_is_deterministic() -> None:
    backend = StubTaskAgentBackend()
    turns = [_turn("Do school meals improve attainment?")]

    first = backend.plan_turn(turns, None)
    second = backend.plan_turn(turns, None)

    assert first.model_dump() == second.model_dump()


def test_stub_satisfies_protocol() -> None:
    backend: TaskAgentBackend = StubTaskAgentBackend()
    assert isinstance(backend, StubTaskAgentBackend)


# --- Stub draft round-trips into a valid TaskPlan -----------------


def test_stub_ready_draft_round_trips_into_task_plan() -> None:
    backend = StubTaskAgentBackend()
    turns = [
        _turn("Do school meals improve attainment?"),
        _turn("A one-off briefing", role="planner"),
    ]
    turn = backend.plan_turn(turns, None)

    plan = _plan_from_draft(turn.plan_draft)

    assert plan.components == ["characterise", "screen_full", "select", "extract", "group"]
    assert plan.grouping_facets == ["outcome"]
    assert plan.time_band
    assert plan.expected_artefact_shape


def test_stub_landscape_draft_round_trips_into_task_plan() -> None:
    backend = StubTaskAgentBackend()
    turns = [
        _turn("Map the evidence base on school meals."),
        _turn("landscape only", role="user"),
    ]
    turn = backend.plan_turn(turns, None)

    plan = _plan_from_draft(turn.plan_draft)

    assert plan.analysis_depth == "landscape"
    assert plan.components == ["characterise"]
    assert plan.grouping_facets is None


def test_task_agent_draft_with_select_at_standard_round_trips_into_task_plan() -> None:
    """019 select-at-standard regrade: a task_agent draft may compose select at
    standard depth (without the findings chain) and still validate.
    """
    draft = PlanDraftWire(
        title="Evidence review",
        question="Do school meals improve attainment?",
        backend_scope="both",
        search_effort="standard",
        analysis_depth="standard",
        components=["characterise", "select"],
        component_rationale={
            "characterise": "Maps the corpus landscape before deeper analysis.",
            "select": "Selects the strongest-fit documents to guide synthesis emphasis.",
        },
        steering_mode="moderate",
    )

    plan = _plan_from_draft(draft)

    assert plan.analysis_depth == "standard"
    assert plan.components == ["characterise", "select"]
    assert "extract" not in plan.components
    assert "group" not in plan.components


def test_task_agent_draft_extract_profiles_round_trips_into_task_plan() -> None:
    draft = PlanDraftWire(
        title="Evidence review",
        question="Do school meals improve attainment?",
        backend_scope="both",
        search_effort="standard",
        analysis_depth="deep",
        components=["characterise", "select", "extract"],
        component_rationale={
            "characterise": "Maps the corpus landscape before deeper analysis.",
            "select": "Selects the strongest-fit documents for extraction.",
            "extract": "Extracts structured effect findings from selected documents.",
        },
        extract_profiles=["iof"],
        steering_mode="moderate",
    )

    plan = _plan_from_draft(draft)
    extract_step = next(step for step in compose(plan).steps if step.component == "extract")

    assert plan.extract_profiles == ["iof"]
    assert extract_step.directive_delta == {"extraction": {"profiles": [KNOWN_PROFILE_IDS[0]]}}


# --- Suggestion degrade ------------------------------------------------------


def _turn_wire(
    *,
    question: str | None,
    suggested_answers: list[str] | None,
) -> PlannerTurnWire:
    return PlannerTurnWire(
        reply="reply",
        plan_draft=PlanDraftWire(),
        question=question,
        suggested_answers=suggested_answers,
        ready=False,
    )


def test_degrade_one_suggestion_forces_none() -> None:
    turn = _turn_wire(question="q?", suggested_answers=["only one"])

    result = _degrade_suggestions(turn)

    assert result.suggested_answers is None
    assert result.question == "q?"


def test_degrade_six_suggestions_forces_none() -> None:
    turn = _turn_wire(question="q?", suggested_answers=[f"answer {i}" for i in range(6)])

    result = _degrade_suggestions(turn)

    assert result.suggested_answers is None


def test_degrade_empty_string_entry_forces_none() -> None:
    turn = _turn_wire(question="q?", suggested_answers=["a", "", "b"])

    result = _degrade_suggestions(turn)

    assert result.suggested_answers is None


def test_degrade_three_good_suggestions_kept() -> None:
    turn = _turn_wire(question="q?", suggested_answers=["a", "b", "c"])

    result = _degrade_suggestions(turn)

    assert result.suggested_answers == ["a", "b", "c"]


def test_degrade_no_question_forces_suggestions_none() -> None:
    turn = _turn_wire(question=None, suggested_answers=["a", "b", "c"])

    result = _degrade_suggestions(turn)

    assert result.suggested_answers is None
    assert result.question is None


# --- OpenAI backend key resolution (no network) -----------------------------


def test_openai_task_agent_backend_satisfies_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    backend: TaskAgentBackend = OpenAITaskAgentBackend(api_key="sk-test")
    assert isinstance(backend, OpenAITaskAgentBackend)


def test_openai_task_agent_backend_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAITaskAgentBackend()


class _FakeSpan:
    def update(self, **payload: Any) -> None:
        del payload


class _FakeObservation:
    def __enter__(self) -> _FakeSpan:
        return _FakeSpan()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        del exc_type, exc, traceback
        return False


class _FakeLangfuse:
    def start_as_current_observation(self, *, name: str, as_type: str) -> _FakeObservation:
        del name, as_type
        return _FakeObservation()


def test_openai_task_agent_turn_propagates_session_before_opening_the_span(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The installed SDK (4.13.0) has no ``update_current_trace`` — the real seam is
    ``propagate_attributes``, and the whole observation must open INSIDE its scope
    (attributes only reach observations opened while the scope is active)."""
    session_id = uuid.uuid4()
    events: list[str] = []

    @contextmanager
    def fake_propagate_attributes(*, session_id: str) -> Iterator[None]:
        events.append(f"session_enter:{session_id}")
        yield
        events.append("session_exit")

    monkeypatch.setattr(tracing, "propagate_attributes", fake_propagate_attributes)

    parsed = PlannerTurnWire(
        reply="Ready.",
        plan_draft=PlanDraftWire(title="Session test", question="Q?"),
        question=None,
        suggested_answers=None,
        ready=False,
    )
    backend: OpenAITaskAgentBackend = object.__new__(OpenAITaskAgentBackend)
    fake_langfuse = _FakeLangfuse()
    original_start = fake_langfuse.start_as_current_observation

    def recording_start(*, name: str, as_type: str) -> _FakeObservation:
        events.append(f"observation:{name}")
        return original_start(name=name, as_type=as_type)

    fake_langfuse.start_as_current_observation = recording_start  # type: ignore[method-assign]
    cast("Any", backend)._client = FakeResponsesClient(structured_response(parsed))
    cast("Any", backend)._langfuse_client = fake_langfuse

    backend.plan_turn([_turn("Q?")], None, session_id=session_id)

    enter_index = events.index(f"session_enter:{session_id}")
    exit_index = events.index("session_exit")
    observation_indexes = [i for i, event in enumerate(events) if event.startswith("observation:")]
    assert observation_indexes
    assert all(enter_index < index < exit_index for index in observation_indexes)


def test_scrub_turn_removes_nul_from_nested_plan_draft() -> None:
    from policy_atlas.runtime.task_agent import _scrub_turn
    from policy_atlas.runtime.task_agent_prompt import PlanDraftWire, PlannerTurnWire

    turn = PlannerTurnWire(
        reply="ok\x00",
        plan_draft=PlanDraftWire(
            title="T\x00itle",
            scoping_notes=["a\x00b"],
            component_rationale={"characterise": "c\x00d"},
        ),
        question=None,
        suggested_answers=None,
        ready=False,
    )
    scrubbed = _scrub_turn(turn)
    assert scrubbed.reply == "ok"
    assert scrubbed.plan_draft.title == "Title"
    assert scrubbed.plan_draft.scoping_notes == ["ab"]
    assert scrubbed.plan_draft.component_rationale == {"characterise": "cd"}


def test_scrub_turn_removes_nul_from_part() -> None:
    import json

    from policy_atlas.runtime.task_agent import _scrub_turn
    from policy_atlas.runtime.task_agent_prompt import (
        PartChipWire,
        PartOptionWire,
        PartProposalWire,
        PlanDraftWire,
        PlannerTurnWire,
    )

    turn = PlannerTurnWire(
        reply="ok",
        plan_draft=PlanDraftWire(title="Title", question="Q?"),
        question=None,
        suggested_answers=None,
        ready=False,
        part=PartProposalWire(
            id="scope",
            step_label="Plan \x00· 2 of 3",
            title="Focus\x00 on the UK",
            chips=[
                PartChipWire(label="Since\x00 2016", kind="date_range", value='{"after": "2016"}')
            ],
            options=[
                PartOptionWire(id="confirm", label="Use\x00 this scope", primary=True),
                PartOptionWire(id="refine", label="Refine it", primary=False),
            ],
        ),
    )
    scrubbed = _scrub_turn(turn)
    assert scrubbed.part is not None
    assert "\\u0000" not in json.dumps(scrubbed.part.model_dump())


class _RecordingObservation:
    def __init__(self, updates: list[dict[str, Any]]) -> None:
        self._updates = updates

    def __enter__(self) -> _RecordingObservation:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        del exc_type, exc, traceback
        return False

    def update(self, **payload: Any) -> None:
        self._updates.append(payload)


class _RecordingLangfuse:
    def __init__(self) -> None:
        self.names: list[str] = []
        self.updates: list[dict[str, Any]] = []

    def start_as_current_observation(self, *, name: str, as_type: str) -> _RecordingObservation:
        del as_type
        self.names.append(name)
        return _RecordingObservation(self.updates)


def test_scoping_turns_trace_usage_details_under_a_static_name() -> None:
    """The scoping turn goes through the shared backend, so Langfuse gets its tokens."""
    from policy_atlas.runtime.task_agent_scoping import (
        OPTIONS_SCOPING_TASK_AGENT,
        ScopingInputs,
    )
    from policy_atlas.runtime.task_agent_scoping_prompt import (
        ScopingPlanDraftWire,
        ScopingTurnWire,
    )

    parsed = ScopingTurnWire(
        reply="Who should change?\x00",
        plan_draft=ScopingPlanDraftWire(question="Q?"),
        ready=False,
    )
    backend: OpenAITaskAgentBackend = object.__new__(OpenAITaskAgentBackend)
    langfuse = _RecordingLangfuse()
    cast("Any", backend)._client = FakeResponsesClient(
        structured_response(parsed, usage=response_usage(input_tokens=120, output_tokens=30))
    )
    cast("Any", backend)._langfuse_client = langfuse

    turn = backend.turn(
        OPTIONS_SCOPING_TASK_AGENT,
        [_turn("Q?"), _turn("Reply.", role="planner"), _turn("Young people")],
        None,
        inputs=ScopingInputs(linked_context=[], linked_task_ids=[]),
    )

    assert isinstance(turn, ScopingTurnWire)
    assert turn.reply == "Who should change?"
    assert langfuse.names == ["task_agent_scoping:turn"]
    # Task 057 D12: the attempt is stamped before the request, then the result is recorded.
    # traced_parse's ``before`` hook records the input as its own update, and the
    # attempt's request id (here its start time: the fake answer carries no id) follows.
    pre_call, _input, request_id, update = langfuse.updates
    assert set(request_id["metadata"]) == {"started_at"}
    assert pre_call["metadata"]["step"] == "task_agent_scoping_turn"
    assert pre_call["metadata"]["attempt"] == 1
    assert update["usage_details"] == {
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "total_tokens": 150,
    }
    assert update["metadata"]["turn_number"] == 3


# --- The streamed turn (task 058, N9) ------------------------------------------


def _streaming_backend(attempts: list[Any]) -> tuple[OpenAITaskAgentBackend, FakeResponsesClient]:
    """A backend whose client plays one scripted attempt per request."""
    client = FakeResponsesClient(*attempts)
    backend: OpenAITaskAgentBackend = object.__new__(OpenAITaskAgentBackend)
    cast("Any", backend)._client = client
    cast("Any", backend)._langfuse_client = None
    return backend, client


@pytest.fixture
def retry_waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the streamed turn's waits before a retry instead of sleeping."""
    from types import SimpleNamespace

    from policy_atlas.runtime import task_agent as task_agent_module

    waits: list[float] = []
    monkeypatch.setattr(task_agent_module, "time", SimpleNamespace(sleep=waits.append))
    return waits


def _status_error(code: int) -> Exception:
    import httpx
    import openai

    request = httpx.Request("POST", "https://example.invalid")
    response = httpx.Response(code, request=request)
    if code == 429:
        return openai.RateLimitError("rate limited", response=response, body=None)
    return openai.APIStatusError(f"status {code}", response=response, body=None)


def _connection_error() -> Exception:
    import httpx
    import openai

    return openai.APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))


def _wire_json() -> str:
    wire = PlannerTurnWire(
        reply='Line one\nsaid "hi" é 😀\x00',
        plan_draft=PlanDraftWire(question="Q?"),
        question="What decision?",
        suggested_answers=["A briefing", "A comparison"],
        ready=False,
    )
    import json

    return json.dumps(wire.model_dump(mode="json"))


def _pieces(text: str, size: int = 3) -> FakeStream:
    pieces = [text[start : start + size] for start in range(0, len(text), size)]
    return FakeStream(text_stream_events(pieces, usage=response_usage(input_tokens=10)))


def _drops_after(pieces: list[str]) -> FakeStream:
    """A stream that sends ``pieces`` and then loses its connection."""
    events = text_stream_events(pieces)
    # Event 0 opens the stream; the drop comes after the pieces.
    return FakeStream(events, fail_after=1 + len(pieces), error=_connection_error())


def test_streamed_turn_sends_a_strict_schema_stream_and_deltas_join_to_the_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_atlas.runtime import task_agent as task_agent_module
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    stream_calls = spy_calls(monkeypatch, task_agent_module, "stream_turn")
    backend, client = _streaming_backend([_pieces(_wire_json())])
    deltas: list[str] = []
    turn = backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=deltas.append)

    assert len(deltas) > 1
    assert "".join(deltas) == turn.reply == 'Line one\nsaid "hi" é 😀'
    assert turn.question == "What decision?"
    (sent,) = client.calls
    assert sent["stream"] is True
    (request,) = stream_calls
    assert request["stream_options"] == {"include_usage": True}
    schema = request["response_format"]
    assert schema["type"] == "json_schema"
    assert schema["json_schema"]["name"] == "turn"
    assert schema["json_schema"]["strict"] is True
    assert list(schema["json_schema"]["schema"]["properties"])[0] == "reply"
    assert "timeout" in request and "reasoning_effort" in request


def test_streamed_turn_retries_once_on_a_connection_error_before_the_first_piece(
    monkeypatch: pytest.MonkeyPatch, retry_waits: list[float]
) -> None:
    from policy_atlas.runtime import task_agent as task_agent_module
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    warnings: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        task_agent_module.log,
        "warning",
        lambda event, **kwargs: warnings.append((event, kwargs)),
    )

    backend, client = _streaming_backend([_drops_after([]), _pieces(_wire_json())])
    deltas: list[str] = []
    turn = backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=deltas.append)

    assert len(client.calls) == 2
    assert "".join(deltas) == turn.reply
    assert [event for event, _ in warnings] == ["task_agent.turn.pre_token_retry"]
    assert warnings[0][1]["attempt"] == 1


def test_streamed_turn_is_not_retried_after_the_first_piece() -> None:
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    backend, client = _streaming_backend(
        [_drops_after(['{"reply": "Hal']), _pieces(_wire_json())]
    )
    deltas: list[str] = []
    import openai

    with pytest.raises(openai.APIConnectionError):
        backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=deltas.append)
    assert len(client.calls) == 1
    assert deltas == ["Hal"]


def test_streamed_turn_cut_off_logs_its_tokens_and_fails() -> None:
    from structlog.testing import capture_logs

    from policy_atlas.core.openai_client import AnswerCutOff
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    cut = text_stream_events(
        ['{"reply": "Hal'], ending="incomplete", usage=response_usage(input_tokens=30)
    )
    backend, client = _streaming_backend([FakeStream(cut)])

    with capture_logs() as logs, pytest.raises(AnswerCutOff):
        backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=lambda _t: None)
    assert len(client.calls) == 1
    [logged] = [e for e in logs if e["event"] == EVIDENCE_SEARCH_TASK_AGENT.usage_event]
    assert logged["prompt_tokens"] == 30


def test_streamed_turn_tries_a_dropped_connection_at_most_three_times(
    retry_waits: list[float],
) -> None:
    from policy_atlas.core import tracing
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    backend, client = _streaming_backend(
        [_connection_error(), _connection_error(), _connection_error(), _pieces(_wire_json())]
    )
    import openai

    with pytest.raises(openai.APIConnectionError):
        backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=lambda _t: None)
    assert len(client.calls) == tracing.MODEL_CALL_ATTEMPTS


@pytest.mark.parametrize("code", [429, 503], ids=["rate-limited", "server-error"])
def test_streamed_turn_retries_a_passing_status_error_before_the_first_piece(
    code: int, retry_waits: list[float]
) -> None:
    """Task 058 review: the same failures every other model call retries."""
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    backend, client = _streaming_backend([_status_error(code), _pieces(_wire_json())])
    deltas: list[str] = []
    turn = backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=deltas.append)

    assert len(client.calls) == 2
    assert "".join(deltas) == turn.reply
    [wait] = retry_waits
    assert 0 <= wait <= 2.0


def test_streamed_turn_does_not_retry_a_bad_request(retry_waits: list[float]) -> None:
    import openai

    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    backend, client = _streaming_backend([_status_error(400), _pieces(_wire_json())])
    with pytest.raises(openai.APIStatusError):
        backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=lambda _t: None)
    assert len(client.calls) == 1
    assert retry_waits == []


def test_streamed_turn_retries_a_drop_before_the_first_word_of_the_reply(
    retry_waits: list[float],
) -> None:
    """Pieces that carried no reply text showed the user nothing, so a retry is safe."""
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    backend, client = _streaming_backend(
        [_drops_after(['{"reply": "']), _pieces(_wire_json())]
    )
    deltas: list[str] = []
    turn = backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=deltas.append)

    assert len(client.calls) == 2
    assert "".join(deltas) == turn.reply


def test_turn_without_on_delta_keeps_the_parse_path() -> None:
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    parsed = PlannerTurnWire(reply="Hi", plan_draft=PlanDraftWire(question="Q?"), ready=False)
    backend: OpenAITaskAgentBackend = object.__new__(OpenAITaskAgentBackend)
    cast("Any", backend)._client = FakeResponsesClient(structured_response(parsed))
    cast("Any", backend)._langfuse_client = None
    assert backend.turn(EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None).reply == "Hi"


def test_stub_backend_sends_its_whole_reply_as_one_delta() -> None:
    from policy_atlas.runtime.task_agent import EVIDENCE_SEARCH_TASK_AGENT

    deltas: list[str] = []
    turn = StubTaskAgentBackend().turn(
        EVIDENCE_SEARCH_TASK_AGENT, [_turn("Q?")], None, on_delta=deltas.append
    )
    assert deltas == [turn.reply]


# --- JsonStringFieldDecoder ------------------------------------------------------


@pytest.mark.parametrize("ensure_ascii", [True, False])
@pytest.mark.parametrize("size", [1, 2, 3, 5, 7])
def test_decoder_matches_json_across_every_split(ensure_ascii: bool, size: int) -> None:
    import json

    from policy_atlas.core.openai_client import JsonStringFieldDecoder

    value = 'q "x" \\ / \n\t\b\f\r é 😀 𝄞 \x00 end'
    payload = {
        "plan_draft": {"reply": "nested, not ours"},
        "decoy": '"reply": "inside a string"',
        "list": [{"reply": "deeper"}, 1, None],
        "n": 3,
        "reply": value,
        "after": "ignored",
    }
    text = json.dumps(payload, ensure_ascii=ensure_ascii)
    decoder = JsonStringFieldDecoder("reply")
    out = "".join(decoder.feed(text[i : i + size]) for i in range(0, len(text), size))
    assert out == value
    assert decoder.done
    assert decoder.feed('"more"') == ""


def test_decoder_holds_a_split_surrogate_pair() -> None:
    from policy_atlas.core.openai_client import JsonStringFieldDecoder

    decoder = JsonStringFieldDecoder("reply")
    assert decoder.feed('{"reply": "a\\ud8') == "a"
    assert decoder.feed("3d\\u") == ""
    assert decoder.feed('de00b"}') == "😀b"
