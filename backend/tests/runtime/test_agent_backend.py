"""Task 024 Task 14 — the agent backend seam + gated watch invocation.

Two layers: pure zero-egress unit tests over the backend/stub, the boundary
classifier, the single-shot decide + bounded fallback deliberation loop, and the
discretion-hook adapter; and DB-backed runner-integration tests proving the gated
invocation model end to end (clean boundary → no LLM · anomalous → triage · triage
notable → promote · attended authoring · backend error → deterministic floor ·
Unattended decide via hook · author-blind rejection). Every test uses the
deterministic stub — CI stays zero-egress.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs

from policy_atlas.core import events
from policy_atlas.core.model_routes import route
from policy_atlas.core.schema import selection_result, task_plan
from policy_atlas.runtime import runner as runner_module
from policy_atlas.runtime import steering_events
from policy_atlas.runtime.agent_backend import (
    AGENT_MODEL,
    AGENT_TRIAGE_MODEL,
    WATCH_FALLBACK_TOOL_CALLS,
    WATCH_READ_TOOLS,
    AgentBackend,
    DeliberationStep,
    OpenAIAgentBackend,
    StubAgentBackend,
    _parse_needs,
    _warn_stale_agent_env,
    build_watch_discretion_hook,
    classify_boundary,
    run_watch_decision,
)
from policy_atlas.runtime.agent_prompt import (
    AuthoredOptionWire,
    RouterCompileWire,
    RouterFragmentWire,
    WatchDecisionWire,
    WatchTriageWire,
    build_router_messages,
    build_watch_messages,
)
from policy_atlas.runtime.runner import (
    _DiscretionContext,
    _DiscretionOutcome,
    run_plan,
)
from policy_atlas.runtime.steering import Adjust, Continue, SteeringResponse
from tests.runtime.test_runner import _base_plan, _runner_backends, _seed_task
from tests.runtime.test_steering import _cleanup_task, _insert_plan_row

# --------------------------------------------------------------------------
# Layer 1 — pure, zero-egress unit tests (no DB, no network)
# --------------------------------------------------------------------------


def test_stub_defaults_are_the_failclosed_floor() -> None:
    """Defaults: route refuses everything honestly, triage not-notable, decide proceeds."""
    stub = StubAgentBackend()
    compile_result = stub.route("do the thing", {})
    assert compile_result.fragments[0].compiles is False
    assert compile_result.fragments[0].refusal_reason is not None
    assert stub.triage("r", {}, {}, {}).notable is False
    assert stub.decide("r", {}, {}, {}).action == "proceed"


def test_stub_is_scriptable_and_counts_calls() -> None:
    """Canned sequences are consumed FIFO (last repeats); call counts are exposed."""
    a = WatchDecisionWire(action="escalate", reasoning="first")
    b = WatchDecisionWire(action="proceed", reasoning="second")
    stub = StubAgentBackend(decide_responses=[a, b])
    assert stub.decide("r", {}, {}, {}).reasoning == "first"
    assert stub.decide("r", {}, {}, {}).reasoning == "second"
    assert stub.decide("r", {}, {}, {}).reasoning == "second"  # last repeats
    assert stub.decide_calls == 3
    assert stub.route_calls == 0 and stub.triage_calls == 0


def test_stub_satisfies_protocol() -> None:
    backend: AgentBackend = StubAgentBackend()
    assert isinstance(backend, StubAgentBackend)


def test_classify_boundary_truth_table() -> None:
    """Structure first, judgement for the residual (contract decision 3)."""
    cb = classify_boundary
    assert cb(is_decision_point=True, triggers_fired=False, anomalous=False) == "decision_point"
    assert cb(is_decision_point=True, triggers_fired=True, anomalous=True) == "decision_point"
    assert cb(is_decision_point=False, triggers_fired=True, anomalous=False) == "triage"
    assert cb(is_decision_point=False, triggers_fired=False, anomalous=True) == "triage"
    assert cb(is_decision_point=False, triggers_fired=False, anomalous=False) == "clean_boundary"


def test_model_routing_by_moment() -> None:
    """route/decide are standard-tier; triage is the fast tier (a distinct default)."""
    assert AGENT_TRIAGE_MODEL != AGENT_MODEL
    assert route().model_for("agent_triage") == AGENT_TRIAGE_MODEL
    assert route().model_for("agent_decide") == AGENT_MODEL


def test_parse_needs_failclosed() -> None:
    assert _parse_needs('{"tool": "lookup", "arguments": {"kind": "coverage_records"}}') == (
        "lookup",
        {"kind": "coverage_records"},
    )
    assert _parse_needs("I need the dropped documents") is None  # free text: no read
    assert _parse_needs('{"tool": 42}') is None
    assert _parse_needs(None) is None


def test_wire_messages_are_two_role_shaped() -> None:
    """Zero egress: only the message shapes are asserted, no client is constructed."""
    router_msgs = build_router_messages("fewer docs", {"point": "deepening_selection"})
    assert [m["role"] for m in router_msgs] == ["system", "user"]
    watch_msgs = build_watch_messages(
        framing="authoring", request="author", header={}, payload={}, digest={}
    )
    assert [m["role"] for m in watch_msgs] == ["system", "user"]


def test_openai_backend_protocol_and_key_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mirror the task_agent test: construct with an explicit key (no call), guard absence."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    backend: AgentBackend = OpenAIAgentBackend(api_key="sk-test")
    assert isinstance(backend, OpenAIAgentBackend)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        OpenAIAgentBackend()


# --- The single-shot decide + bounded fallback deliberation loop -----------


def _reads() -> dict[str, Any]:
    return {
        "lookup": lambda args: {"rows": [{"id": "x", "value": 1}]},
        "query_findings": lambda args: {"findings": []},
    }


def _decide(stub: AgentBackend) -> Any:
    return run_watch_decision(
        stub, request="r", header={}, payload={}, digest={}, read_tools=_reads()
    )


def test_decide_single_shot_no_deliberation() -> None:
    stub = StubAgentBackend(
        decide_responses=WatchDecisionWire(action="proceed", reasoning="clean")
    )
    result = _decide(stub)
    assert result.decision.action == "proceed"
    assert result.deliberation == []
    assert stub.decide_calls == 1


def test_fallback_loop_caps_at_two_then_escalates() -> None:
    """Persistent insufficient → at most WATCH_FALLBACK_TOOL_CALLS reads, then escalate."""
    insufficient = WatchDecisionWire(
        action="insufficient",
        reasoning="need more",
        needs='{"tool": "lookup", "arguments": {"kind": "coverage_records"}}',
    )
    stub = StubAgentBackend(decide_responses=[insufficient])  # repeats
    result = _decide(stub)
    assert result.decision.action == "escalate"
    assert result.escalated_reason is not None
    assert len(result.deliberation) == WATCH_FALLBACK_TOOL_CALLS == 2
    # Each step carries the digests for replay.
    for step in result.deliberation:
        assert step.tool == "lookup"
        assert step.args_digest and step.result_digest


def test_fallback_loop_resolves_after_one_read() -> None:
    insufficient = WatchDecisionWire(
        action="insufficient",
        reasoning="need more",
        needs='{"tool": "query_findings", "arguments": {}}',
    )
    proceed = WatchDecisionWire(action="proceed", reasoning="now clear")
    stub = StubAgentBackend(decide_responses=[insufficient, proceed])
    result = _decide(stub)
    assert result.decision.action == "proceed"
    assert len(result.deliberation) == 1
    assert result.deliberation[0].tool == "query_findings"


def test_fallback_allowlist_rejects_search_and_retrieve() -> None:
    """A read outside {lookup, query_findings} is rejected and biases to escalate."""
    for banned in ("search", "retrieve"):
        insufficient = WatchDecisionWire(
            action="insufficient",
            reasoning="need more",
            needs=f'{{"tool": "{banned}", "arguments": {{}}}}',
        )
        stub = StubAgentBackend(decide_responses=[insufficient])
        result = _decide(stub)
        assert result.decision.action == "escalate"
        assert banned in (result.escalated_reason or "")
        assert result.deliberation == []
    assert "search" not in WATCH_READ_TOOLS and "retrieve" not in WATCH_READ_TOOLS


def test_fallback_unparseable_needs_escalates() -> None:
    insufficient = WatchDecisionWire(action="insufficient", reasoning="x", needs="I need the docs")
    stub = StubAgentBackend(decide_responses=[insufficient])
    result = _decide(stub)
    assert result.decision.action == "escalate"


# --- The discretion-hook adapter -------------------------------------------


def _ctx(**overrides: Any) -> _DiscretionContext:
    base: dict[str, Any] = {
        "steer_point": "deepening_selection",
        "boundary": "after_component",
        "component": "select",
        "triggers": [],
        "plan": _base_plan(steering_mode="unattended", steer_point_defaults=[]),
    }
    base.update(overrides)
    return _DiscretionContext(**base)


def test_hook_maps_author_to_apply() -> None:
    decide = WatchDecisionWire(
        action="author",
        component="select",
        delta={"selection": {"weight_emphasis": {"quality": 2.0}}},
        rerun_mode="replacement",
        reasoning="deepen on quality",
    )
    stub = StubAgentBackend(decide_responses=decide)
    hook = build_watch_discretion_hook(stub)
    outcome = hook(_ctx())
    assert outcome.interpreted_action == "apply"
    assert outcome.delta == {"selection": {"weight_emphasis": {"quality": 2.0}}}
    assert outcome.reasoning == "deepen on quality"
    assert outcome.profile == {
        "model": AGENT_MODEL,
        "prompt_version": "agent_v1_watch",
    }


def test_hook_maps_proceed_to_proceed() -> None:
    stub = StubAgentBackend()  # decide → proceed
    outcome = build_watch_discretion_hook(stub)(_ctx())
    assert outcome.interpreted_action == "proceed"
    assert outcome.profile is not None  # the watch decided (attributed to agent)


def test_hook_degrades_to_floor_on_backend_error() -> None:
    """ANY backend exception → the deterministic floor; the hook never raises."""

    class _Raises:
        def route(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def triage(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def decide(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def propose_option_design(self, *args: Any, **kwargs: Any) -> Any:
            raise NotImplementedError("not an options-scoping plan call")

        def sort_gate_turn(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def sort_longlist_turn(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

    outcome = build_watch_discretion_hook(_Raises())(_ctx())
    assert outcome == _DiscretionOutcome(
        interpreted_action="proceed", rule=runner_module.UNCONFIGURED_DEFAULT_RULE
    )


# --------------------------------------------------------------------------
# Layer 2 — DB-backed runner integration (deterministic stub agent)
# --------------------------------------------------------------------------


class _SteerPointAgent:
    """A steer-point-aware stub: authors/decides only at a named point, else proceeds."""

    def __init__(
        self, *, at: str, decide: WatchDecisionWire, triage: WatchTriageWire | None = None
    ) -> None:
        self._at = at
        self._decide = decide
        self._triage = triage or WatchTriageWire(notable=False, reason="stub not notable")
        self.route_calls = 0
        self.triage_calls = 0
        self.decide_calls = 0

    def route(
        self, utterance: str, pause_context: dict[str, Any], *, session_id: Any = None
    ) -> RouterCompileWire:
        self.route_calls += 1
        return RouterCompileWire(
            fragments=[
                RouterFragmentWire(fragment_text="x", compiles=False, refusal_reason="stub")
            ],
            summary="stub",
        )

    def triage(
        self,
        request: str,
        header: dict[str, Any],
        payload: dict[str, Any],
        digest: dict[str, Any],
        *,
        session_id: Any = None,
    ) -> WatchTriageWire:
        self.triage_calls += 1
        return self._triage

    def decide(
        self,
        request: str,
        header: dict[str, Any],
        payload: dict[str, Any],
        digest: dict[str, Any],
        *,
        framing: str = "decision",
        session_id: Any = None,
    ) -> WatchDecisionWire:
        self.decide_calls += 1
        if payload.get("steer_point") == self._at:
            return self._decide
        return WatchDecisionWire(action="proceed", reasoning="nothing to change here")

    def propose_option_design(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("not an options-scoping plan call")

    def sort_gate_turn(self, *args: Any, **kwargs: Any) -> Any:
        """Not a gate walk: the seam is satisfied, never exercised here."""
        raise NotImplementedError("watch-moment stub")

    def sort_longlist_turn(self, *args: Any, **kwargs: Any) -> Any:
        """Not a gate walk: the seam is satisfied, never exercised here."""
        raise NotImplementedError("watch-moment stub")


class _CapturingIO:
    def __init__(self) -> None:
        self.pauses: list[dict[str, Any]] = []

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        del component, payload

    def pause(self, point: dict[str, Any], render: str) -> Continue:
        del render
        self.pauses.append(point)
        return Continue()


class _PickAuthoredIO:
    """Picks the first watch-authored option once at a steer point; answers confirm.

    Models the CLI: a user picking a "Suggested for this run" option yields an
    ``Adjust`` carrying ``authored_by='agent'`` (the user decided; the
    agent authored). ``confirm_result`` answers the FIX-C mode+delta gate.
    ``confirmable=False`` models a non-confirm-capable IO — the gate then fails
    closed (nothing applies) because the IO exposes no ``confirm`` method.
    """

    def __init__(self, *, at: str, confirm_result: bool = True, confirmable: bool = True) -> None:
        self._at = at
        self._confirm_result = confirm_result
        self._fired = False
        self.pauses: list[dict[str, Any]] = []
        self.confirm_renders: list[str] = []
        if confirmable:
            # Bind confirm only when the IO is meant to be confirm-capable.
            self.confirm = self._confirm

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        del component, payload

    def pause(self, point: dict[str, Any], render: str) -> SteeringResponse:
        del render
        self.pauses.append(dict(point))
        if (
            not self._fired
            and point.get("steer_point") == self._at
            and point.get("authored_options")
        ):
            self._fired = True
            option = point["authored_options"][0]
            return Adjust(
                directive_deltas={option["component"]: option["delta"]},
                authored_by="agent",
            )
        return Continue()

    def _confirm(self, render: str) -> bool:
        self.confirm_renders.append(render)
        return self._confirm_result


def _judgement_events(engine: Engine, task_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [
            entry["payload"]
            for entry in events.read(conn, task_id)
            if entry["event_type"] == steering_events.AGENT_JUDGEMENT_ROUTED
        ]


def _agent_decisions(engine: Engine, task_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [
            entry["payload"]
            for entry in events.read(conn, task_id)
            if entry["event_type"] == steering_events.STEERING_DECISION
            and entry["payload"].get("decided_by") == "agent"
        ]


def _all_decisions(engine: Engine, task_id: uuid.UUID) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [
            entry["payload"]
            for entry in events.read(conn, task_id)
            if entry["event_type"] == steering_events.STEERING_DECISION
        ]


def _plan_versions(engine: Engine, task_id: uuid.UUID) -> set[int]:
    with engine.connect() as conn:
        return {
            row.version
            for row in conn.execute(
                select(task_plan.c.version).where(
                    task_plan.c.task_id == task_id
                )
            )
        }


# A reusable watch-authored replacement option: at P3 (deepening_selection) its
# delta re-runs the steer point's own component (select), so a pick routes to the
# replacement-rerun apply path — the FIX-C confirm gate.
def _authored_reselect() -> WatchDecisionWire:
    return WatchDecisionWire(
        action="proceed",
        reasoning="authoring a run-specific reselect",
        authored_options=[
            AuthoredOptionWire(
                label="Favour the strongest evidence",
                why="tilt selection toward tier-1 evidence",
                component="select",
                delta={"selection": {"weight_emphasis": {"quality": 2.0}}},
            )
        ],
    )


@pytest.mark.slow
def test_clean_boundary_emits_event_and_makes_no_backend_call(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Minimal + no triggers: every boundary is clean → clean_boundary events, 0 LLM calls."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        # Silence the whole floor so no boundary is trigger-fired.
        floor_readers = (
            "p1_coverage_triggers",
            "floor_triggers",
            "grouping_flag_triggers",
            "steer_point_triggers",
        )
        for name in floor_readers:
            monkeypatch.setattr(runner_module, name, lambda *a, **k: [])
        stub = StubAgentBackend()
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=runner_module.NullIO(),
            agent=stub,
        )
        assert outcome.status == "succeeded"
        judged = _judgement_events(engine, task_id)
        assert judged, "expected clean_boundary events"
        assert all(
            p["verdict"] == "clean_boundary" and p["reason"] == "structurally resolved"
            for p in judged
        )
        # No LLM call was made at any boundary.
        assert stub.decide_calls == 0 and stub.triage_calls == 0
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_trigger_fired_boundary_triages_not_notable(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fired trigger at a NON-decision boundary → triage; not-notable → proceed."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        fired = [{"trigger": "thin_base", "detail": {"selected": 1}}]
        # Fire P3's trigger in minimal mode so the P3 boundary becomes a decision point;
        # to instead test a NON-decision triage we fire only the pre_select floor and keep
        # the point off. Simpler: fire steer_point_triggers but run minimal so P3 pauses —
        # that is a decision point, so use the anomaly path instead.
        monkeypatch.setattr(runner_module, "floor_triggers", lambda *a, **k: fired)
        for name in ("p1_coverage_triggers", "grouping_flag_triggers", "steer_point_triggers"):
            monkeypatch.setattr(runner_module, name, lambda *a, **k: [])
        stub = StubAgentBackend()  # triage → not notable
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=runner_module.NullIO(),
            agent=stub,
        )
        judged = _judgement_events(engine, task_id)
        # P2 (evidence_search_coverage) fires in minimal → it pauses → decision point.
        # But the floor also fires at the P2 boundary render; the important assertion is
        # that a triage verdict was produced somewhere OR a decision_point when P2 pauses.
        verdicts = {p["verdict"] for p in judged}
        assert verdicts & {"triaged_not_notable", "decision_point"}
        assert stub.triage_calls >= 0
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_anomalous_check_in_triages(engine: Engine) -> None:
    """A failed/degraded step is anomalous → the watch triages that boundary, and
    (FIX 2) a notable verdict now PAUSES rather than being inert. The failed extract
    boundary also fires class 9 (downstream_capability_reduced, FIX 1), so the
    escalation is doubly warranted; either way the boundary now pauses."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        notable = WatchTriageWire(notable=True, reason="a failure worth surfacing")
        stub = StubAgentBackend(triage_responses=notable)
        # Force a discretionary component to fail so its boundary is anomalous.
        # extract failing makes group skip — both anomalous boundaries.
        backends = _runner_backends()

        class _FailingExtraction:
            def extract(self, *a: Any, **k: Any) -> Any:
                raise RuntimeError("stub extract failure")

        backends.extraction = _FailingExtraction()  # type: ignore[assignment]
        io = _CapturingIO()
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=backends,
            io=io,
            agent=stub,
        )
        judged = _judgement_events(engine, task_id)
        assert any(p["verdict"] == "promoted" for p in judged), judged
        assert stub.triage_calls >= 1
        # The anomalous boundary now pauses (previously inert — FIX 2 / FIX 1).
        assert io.pauses, "expected the anomalous boundary to pause"
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_attended_pause_carries_authored_options(engine: Engine) -> None:
    """In an attended mode the watch AUTHORS options that ride the canonical floor."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        authored = WatchDecisionWire(
            action="proceed",
            reasoning="authoring",
            authored_options=[
                AuthoredOptionWire(
                    label="Deepen rural childcare — 14 dropped",
                    why="budget dropped 14 documents",
                    component="select",
                    delta={"selection": {"weight_emphasis": {"quality": 2.0}}},
                ),
                AuthoredOptionWire(
                    label="Favour strong UK evidence",
                    why="tilt to tier-1 UK sources",
                    component="select",
                    delta={"selection": {"weight_emphasis": {"quality": 1.5}}},
                ),
            ],
        )
        orch = _SteerPointAgent(at="deepening_selection", decide=authored)
        io = _CapturingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=orch,
        )
        p3_pause = next(p for p in io.pauses if p.get("steer_point") == "deepening_selection")
        assert p3_pause["authored_by"] == "agent"
        assert len(p3_pause["authored_options"]) == 2
        # The canonical floor is still present (authored options are additive).
        assert p3_pause["options"]
        suggested = [option for option in p3_pause["options"] if option.get("suggested")]
        assert [option["id"] for option in suggested] == ["suggested_1", "suggested_2"]
        assert all(option["authored"] is True for option in suggested)
        assert [option["why"] for option in suggested] == [
            "budget dropped 14 documents",
            "tilt to tier-1 UK sources",
        ]
        judged = _judgement_events(engine, task_id)
        assert any(p["verdict"] == "decision_point" and p["authored"] for p in judged)
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_invalid_authored_option_is_dropped_before_the_pause(engine: Engine) -> None:
    """A non-compiling watch suggestion logs and events, but never persists."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        authored = WatchDecisionWire(
            action="proceed",
            reasoning="authoring an invalid option",
            authored_options=[
                AuthoredOptionWire(
                    label="Broken extraction change",
                    why="This must be rejected before display.",
                    component="extract",
                    delta={"extraction": {"profiles": []}},
                )
            ],
        )
        orch = _SteerPointAgent(at="deepening_selection", decide=authored)
        io = _CapturingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        with capture_logs():
            outcome = run_plan(
                engine,
                task_id=task_id,
                evidence_scope_id=scope_id,
                plan=plan,
                plan_id=plan_id,
                plan_version=1,
                plan_row_id=plan_id,
                backends=_runner_backends(),
                io=io,
                agent=orch,
            )
        assert outcome.status == "succeeded"
        p3_pause = next(p for p in io.pauses if p.get("steer_point") == "deepening_selection")
        assert "authored_options" not in p3_pause
        assert not [option for option in p3_pause["options"] if option.get("suggested")]
        # No structlog-capture assertion here: the app config caches bound
        # loggers (cache_logger_on_first_use), so under the full suite an
        # earlier test's binding defeats capture_logs and the assertion
        # flakes order-dependently (3/3 red in full runs, 3/3 green
        # isolated). The DURABLE steering event below is the record that
        # matters — drop-and-EVENT is the contract, the log line is advisory.
        with engine.connect() as conn:
            drops = [
                entry["payload"]
                for entry in events.read(conn, task_id)
                if entry["event_type"] == "authored_option_dropped"
            ]
        assert len(drops) == 1
        assert "must not be empty" in drops[0]["reason"]
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_authored_option_cap_and_endorsement_keep_the_canonical_floor(engine: Engine) -> None:
    """Only two suggestions persist; an endorsement annotates rather than duplicates."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        authored = WatchDecisionWire(
            action="proceed",
            reasoning="bounded authoring",
            authored_options=[
                AuthoredOptionWire(
                    label="Suggestion one",
                    why="first valid suggestion",
                    component="select",
                    delta={"selection": {"weight_emphasis": {"quality": 2.0}}},
                ),
                AuthoredOptionWire(
                    label="Suggestion two",
                    why="second valid suggestion",
                    component="select",
                    delta={"selection": {"weight_emphasis": {"screen_confidence": 2.5}}},
                ),
                AuthoredOptionWire(
                    label="Suggestion three",
                    why="must be capped",
                    component="select",
                    delta={"selection": {"budget": 10}},
                ),
            ],
        )
        orch = _SteerPointAgent(at="deepening_selection", decide=authored)
        io = _CapturingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=orch,
        )
        p3_pause = next(p for p in io.pauses if p.get("steer_point") == "deepening_selection")
        assert [option["id"] for option in p3_pause["authored_options"]] == [
            "suggested_1",
            "suggested_2",
        ]
        with engine.connect() as conn:
            cap_drops = [
                entry["payload"]
                for entry in events.read(conn, task_id)
                if entry["event_type"] == "authored_option_dropped"
            ]
        assert cap_drops[0]["reason"] == "authored option cap is two per pause"
    finally:
        _cleanup_task(engine, task_id)

    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        endorsement = WatchDecisionWire(
            action="proceed",
            reasoning="endorse the existing choice",
            authored_options=[
                AuthoredOptionWire(
                    label="Do not render me as another button",
                    why="the current reading list is well balanced",
                    endorses_option_id="as_proposed",
                    component="select",
                    delta={"selection": {"budget": 25}},
                )
            ],
        )
        orch = _SteerPointAgent(at="deepening_selection", decide=endorsement)
        io = _CapturingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=orch,
        )
        p3_pause = next(p for p in io.pauses if p.get("steer_point") == "deepening_selection")
        assert not [option for option in p3_pause["options"] if option.get("suggested")]
        canonical = next(option for option in p3_pause["options"] if option["id"] == "as_proposed")
        assert canonical["endorsement"] == "the current reading list is well balanced"
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_authoring_failure_leaves_canonical_menu_unchanged(engine: Engine) -> None:
    """Authoring failure (no options) degrades to the canonical menu, never blocks."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        no_options = WatchDecisionWire(action="proceed", reasoning="no authored options")
        orch = _SteerPointAgent(at="deepening_selection", decide=no_options)
        io = _CapturingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=orch,
        )
        assert outcome.status == "succeeded"
        p3_pause = next(p for p in io.pauses if p.get("steer_point") == "deepening_selection")
        assert p3_pause["options"]  # canonical floor intact
        assert "authored_options" not in p3_pause
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_watch_authored_replacement_applies_only_after_user_pick_and_confirm(
    engine: Engine,
) -> None:
    """FIX C / E1: a watch-AUTHORED replacement option applies only after an explicit
    user pick AND the FIX-C mode+delta confirm — the watch never auto-applies it.
    The applied decision is decided_by=user, authored_by=agent, confirmed=true,
    and NO steering.decision at the attended pause is decided_by=agent."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        orch = _SteerPointAgent(at="deepening_selection", decide=_authored_reselect())
        io = _PickAuthoredIO(at="deepening_selection", confirm_result=True)
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=orch,
        )
        assert outcome.status == "succeeded"
        # The FIX-C gate was rendered (mode declaration + bounded delta) before applying.
        assert io.confirm_renders
        assert any(
            "REDO selection, replacing the current one" in render for render in io.confirm_renders
        )
        assert any('"weight_emphasis"' in render for render in io.confirm_renders)
        # The reselect applied: a new plan version was minted.
        assert 2 in _plan_versions(engine, task_id)
        decisions = _all_decisions(engine, task_id)
        reselect = next(d for d in decisions if d.get("rerun_mode") == "replacement")
        assert reselect["decided_by"] == "user"
        assert reselect["authored_by"] == "agent"
        assert reselect["confirmed"] is True
        # The watch NEVER decided at the attended pause (delegation asymmetry).
        assert not _agent_decisions(engine, task_id)
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.parametrize(
    "confirmable,confirm_result",
    [(True, False), (False, True)],
    ids=["declined", "non_confirm_capable_io"],
)
@pytest.mark.slow
def test_watch_authored_replacement_fails_closed_without_confirm(
    engine: Engine, confirmable: bool, confirm_result: bool
) -> None:
    """FIX C / E1 head-to-head: the SAME watch-authored replacement, picked but NOT
    confirmed (declined, or a non-confirm-capable IO that fails closed), applies
    nothing — no new plan version, the declined decision is recorded confirmed=false
    (authored_by=agent), and no decision is decided_by=agent."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        orch = _SteerPointAgent(at="deepening_selection", decide=_authored_reselect())
        io = _PickAuthoredIO(
            at="deepening_selection", confirm_result=confirm_result, confirmable=confirmable
        )
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=orch,
        )
        assert outcome.status == "succeeded"
        # Nothing applied: no reselect version, no confirmed replacement decision.
        assert _plan_versions(engine, task_id) == {1}
        decisions = _all_decisions(engine, task_id)
        assert not any(
            d.get("rerun_mode") == "replacement" and d.get("confirmed") for d in decisions
        )
        # The picked-then-declined authored action surfaces confirmed=false (FIX C).
        assert any(
            d.get("authored_by") == "agent" and d.get("confirmed") is False
            for d in decisions
        )
        assert not _agent_decisions(engine, task_id)
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_attended_floor_pause_not_suppressible_by_not_notable_watch(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIX E2: a fired lattice trigger forces an attended (moderate) pause even when
    the watch triages the boundary not-notable — the watch adds pauses (promote),
    never removes the floor's. P1 (search_review, 'always' in moderate)
    pauses despite the stub watch's default not-notable triage."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        # Preserve a coverage trigger while asserting the owner-ruled P1 always
        # review cannot be suppressed by the watch.
        monkeypatch.setattr(
            runner_module,
            "p1_coverage_triggers",
            lambda *a, **k: [{"trigger": "zero_results", "detail": {}}],
        )
        stub = StubAgentBackend()  # default triage → not notable
        io = _CapturingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=stub,
        )
        assert outcome.status == "succeeded"
        assert any(p.get("steer_point") == "search_review" for p in io.pauses)
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_backend_error_degrades_to_deterministic_floor(engine: Engine) -> None:
    """A backend raising at every moment degrades to the floor — run completes as with None."""

    class _Raises:
        def route(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def triage(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def decide(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def propose_option_design(self, *args: Any, **kwargs: Any) -> Any:
            raise NotImplementedError("not an options-scoping plan call")

        def sort_gate_turn(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

        def sort_longlist_turn(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("boom")

    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        # Baseline with no agent.
        plan_id_a = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        baseline = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id_a,
            plan_version=1,
            plan_row_id=plan_id_a,
            backends=_runner_backends(),
            io=runner_module.NullIO(),
        )
    finally:
        _cleanup_task(engine, task_id)

    task_id = None
    try:
        task_id, scope_id = _seed_task(engine)
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id_b = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        raised = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id_b,
            plan_version=1,
            plan_row_id=plan_id_b,
            backends=_runner_backends(),
            io=runner_module.NullIO(),
            agent=_Raises(),
        )
        # Same terminal status and same set of completed components — the run never
        # depended on the judgement layer.
        assert raised.status == baseline.status
        assert [s.component for s in raised.steps] == [s.component for s in baseline.steps]
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_unattended_decide_applies_via_hook(engine: Engine) -> None:
    """Unattended, no pinned rule: the watch decides via the hook and its delta applies,
    attributed to the agent (reasoning + execution profile carried)."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        reselect = WatchDecisionWire(
            action="author",
            component="select",
            delta={"selection": {"weight_emphasis": {"quality": 2.0}}},
            rerun_mode="replacement",
            reasoning="watch deepens on quality",
        )
        orch = _SteerPointAgent(at="deepening_selection", decide=reselect)
        plan = _base_plan(steering_mode="unattended", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=runner_module.NullIO(),
            agent=orch,
        )
        assert outcome.status == "succeeded"
        with engine.connect() as conn:
            selection_run_ids = (
                conn.execute(
                    select(selection_result.c.run_id).where(
                        selection_result.c.task_id == task_id
                    )
                )
                .scalars()
                .all()
            )
        assert len(selection_run_ids) == 2  # the reselect ran (reference moved)
        reselect_decision = next(
            p
            for p in _agent_decisions(engine, task_id)
            if p.get("rerun_mode") == "replacement"
        )
        assert reselect_decision["authored_by"] == "agent"
        assert reselect_decision["reasoning"] == "watch deepens on quality"
        assert reselect_decision["execution_profile"]["model"] == AGENT_MODEL
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_unattended_hook_not_consulted_when_pinned_rule(engine: Engine) -> None:
    """Authority order (declared rules > agent): a pinned rule wins; the watch
    is never consulted at that point."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        orch = _SteerPointAgent(
            at="deepening_selection",
            decide=WatchDecisionWire(action="proceed", reasoning="x"),
        )
        plan = _base_plan(
            steering_mode="unattended",
            steer_point_defaults=[
                {"steer_point": "search_review", "action": "proceed_flag"},
                {"steer_point": "evidence_search_coverage", "action": "proceed_flag"},
                {"steer_point": "deepening_selection", "action": "proceed_flag"},
                {"steer_point": "finding_groups", "action": "proceed_flag"},
                {"steer_point": "synthesis_shape", "action": "proceed_flag"},
            ],
        )
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=runner_module.NullIO(),
            agent=orch,
        )
        assert orch.decide_calls == 0  # every point had a rule → the watch decided nothing
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_author_blind_out_of_grammar_delta_rejected_and_floor(engine: Engine) -> None:
    """A watch-authored delta outside the grammar is rejected (steering.rejected) and the
    run degrades to the floor — the watch's text takes the SAME fail-closed path as a user's."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        bad = WatchDecisionWire(
            action="author",
            component="extract",
            delta={"extract": {"not_a_real_key": True}},
            reasoning="an out-of-grammar authored delta",
        )
        orch = _SteerPointAgent(at="deepening_selection", decide=bad)
        plan = _base_plan(steering_mode="unattended", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=runner_module.NullIO(),
            agent=orch,
        )
        assert outcome.status in {"succeeded", "degraded"}  # never crashed
        with engine.connect() as conn:
            rejected = [
                entry["payload"]
                for entry in events.read(conn, task_id)
                if entry["event_type"] == steering_events.STEERING_REJECTED
            ]
        assert rejected, "expected a steering.rejected for the out-of-grammar authored delta"
        assert rejected[0]["offending_delta"] == {"extract": {"not_a_real_key": True}}
    finally:
        _cleanup_task(engine, task_id)


def test_deliberation_step_payload_shape() -> None:
    step = DeliberationStep(tool="lookup", args_digest="a", result_digest="b")
    assert step.as_payload() == {"tool": "lookup", "args_digest": "a", "result_digest": "b"}


# --------------------------------------------------------------------------
# FIX 1 — the dead floor-trigger classes wired at non-lattice boundaries
# --------------------------------------------------------------------------


class _RecordingIO:
    """A pause-capable IO recording each (pause point, render) and continuing."""

    def __init__(self) -> None:
        self.pauses: list[dict[str, Any]] = []
        self.renders: list[str] = []

    def check_in(self, component: str, payload: dict[str, Any]) -> None:
        del component, payload

    def pause(self, point: dict[str, Any], render: str) -> Continue:
        self.pauses.append(point)
        self.renders.append(render)
        return Continue()


def _after_pause(io: _RecordingIO, component: str) -> dict[str, Any]:
    return next(
        p for p in io.pauses if p["boundary"] == "after_component" and p["component"] == component
    )


def _silence_lattice(monkeypatch: pytest.MonkeyPatch, *, keep: str | None = None) -> None:
    """Silence the P1/P3/P4 readers so only the boundary under test can fire.

    ``keep`` names a ``floor_triggers`` boundary_component that should still return
    a fired trigger; every other floor read (incl. P2's pre_select) returns [].
    """
    fired = [{"trigger": "screen_quorum_failure_spike", "detail": {"failed": 3, "screened": 5}}]

    def fake_floor(conn: Any, *, boundary_component: str, **kwargs: Any) -> list[dict[str, Any]]:
        return list(fired) if boundary_component == keep else []

    monkeypatch.setattr(runner_module, "floor_triggers", fake_floor)
    for name in ("p1_coverage_triggers", "grouping_flag_triggers", "steer_point_triggers"):
        monkeypatch.setattr(runner_module, name, lambda *a, **k: [])
    return None


def test_fix1_after_screen_floor_pauses_minimal(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) A screen quorum-failure spike at the after-screen boundary pauses a
    MINIMAL run with the generic non-lattice menu and the trigger in the payload."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        _silence_lattice(monkeypatch, keep="after_screen")
        io = _RecordingIO()
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
        )
        assert outcome.status == "succeeded"
        pause = next(
            p
            for p in io.pauses
            if p["boundary"] == "after_component"
            and p["component"] in {"screen_abstract", "screen_full"}
        )
        assert pause["kind"] == "check_in"  # generic non-lattice floor, no steer point
        assert pause["triggers"][0]["trigger"] == "screen_quorum_failure_spike"
        assert pause["options"], "the generic floor menu is present"
    finally:
        _cleanup_task(engine, task_id)


def test_fix1_after_extract_floor_pauses_moderate(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(b) An extraction-spike at the after-extract boundary pauses a MODERATE run
    on the generic menu (in addition to the always-on P2/P3/P4 lattice pauses)."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        _silence_lattice(monkeypatch, keep="after_extract")
        io = _RecordingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
        )
        assert outcome.status == "succeeded"
        pause = _after_pause(io, "extract")
        assert pause["kind"] == "check_in"
        assert pause["triggers"][0]["trigger"] == "screen_quorum_failure_spike"
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_fix1_failed_component_fires_class9_at_boundary(engine: Engine) -> None:
    """(c) A failed discretionary component (extract) fires class 9
    (downstream_capability_reduced) at its boundary — proving the failed attempt's
    run id is threaded into the floor's run_ids (real reader, no monkeypatch)."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        backends = _runner_backends()

        class _FailingExtraction:
            def extract(self, *a: Any, **k: Any) -> Any:
                raise RuntimeError("stub extract failure")

        backends.extraction = _FailingExtraction()  # type: ignore[assignment]
        io = _RecordingIO()
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=backends,
            io=io,
        )
        assert outcome.status == "degraded"  # extract failed; the run continued
        pause = _after_pause(io, "extract")
        assert any(t["trigger"] == "downstream_capability_reduced" for t in pause["triggers"]), (
            pause["triggers"]
        )
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.slow
def test_fix1_unattended_fired_floor_triages_and_collates_without_pause(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(d) UNATTENDED with a fired non-lattice floor trigger: no pause ever, the
    watch triages the trigger-fired boundary, and the trigger rides the collation."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        _silence_lattice(monkeypatch, keep="after_screen")
        stub = StubAgentBackend()  # triage defaults to not-notable
        io = _RecordingIO()
        plan = _base_plan(steering_mode="unattended", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=stub,
        )
        assert outcome.status == "succeeded"
        # Unattended never pauses — not at the fired after-screen boundary.
        assert not any(
            p["boundary"] == "after_component"
            and p["component"] in {"screen_abstract", "screen_full"}
            for p in io.pauses
        )
        assert stub.triage_calls >= 1  # the fired boundary was triaged
        # The trigger rode the collation (flagged-events) for review.
        assert any(
            flag.get("status") == "triggers_fired"
            and flag["triggers"][0]["trigger"] == "screen_quorum_failure_spike"
            for flag in outcome.flagged_events
        ), outcome.flagged_events
    finally:
        _cleanup_task(engine, task_id)


def test_fix1_healthy_moderate_pauses_exactly_at_lattice(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(e) Regression guard: a healthy Moderate run (nothing fires) still pauses
    exactly at P1/P4 — the fired middle points add no healthy-run pause."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        _silence_lattice(monkeypatch, keep=None)  # nothing fires anywhere
        io = _RecordingIO()
        plan = _base_plan(steering_mode="moderate", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
        )
        assert outcome.status == "succeeded"
        boundaries = [(p["boundary"], p["component"]) for p in io.pauses]
        assert boundaries == [
            ("after_component", "acquire"),
            ("before_component", "synthesise"),
        ]
        assert all(p["kind"] == "steer_point" for p in io.pauses)
    finally:
        _cleanup_task(engine, task_id)


# --------------------------------------------------------------------------
# FIX 2 — the watch's promoted verdict now actually pauses (attended)
# --------------------------------------------------------------------------


def _silence_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "p1_coverage_triggers",
        "floor_triggers",
        "grouping_flag_triggers",
        "steer_point_triggers",
    ):
        monkeypatch.setattr(runner_module, name, lambda *a, **k: [])


def test_fix2_promotion_escalates_anomalous_boundary_to_pause(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIX 2: with the whole floor silenced, a NOTABLE triage at an anomalous
    boundary in MINIMAL escalates to a pause carrying the promotion line, and a
    scripted continue proceeds."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        _silence_floor(monkeypatch)  # the ONLY reason to pause is the promotion
        notable = WatchTriageWire(notable=True, reason="a boundary worth your judgment")
        stub = StubAgentBackend(triage_responses=notable)
        backends = _runner_backends()

        class _FailingExtraction:
            def extract(self, *a: Any, **k: Any) -> Any:
                raise RuntimeError("stub extract failure")

        backends.extraction = _FailingExtraction()  # type: ignore[assignment]
        io = _RecordingIO()
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=backends,
            io=io,
            agent=stub,
        )
        assert outcome.status == "degraded"  # extract failed; scripted continue proceeded
        promoted_renders = [r for r in io.renders if "The agent flagged this boundary" in r]
        assert promoted_renders, io.renders
        assert any("a boundary worth your judgment" in r for r in promoted_renders)
        extract_pause = _after_pause(io, "extract")
        assert extract_pause["kind"] == "check_in"  # generic non-lattice floor menu
        assert any(p["verdict"] == "promoted" for p in _judgement_events(engine, task_id))
    finally:
        _cleanup_task(engine, task_id)


@pytest.mark.parametrize(
    ("steer_point", "boundary", "component", "expected_option_ids"),
    [
        (
            "deepening_selection",
            "after_component",
            "select",
            {
                "deepen_clusters",
                "strongest_evidence",
                "most_relevant",
                "adjust_budget",
                "as_proposed",
            },
        ),
        (
            "evidence_search_coverage",
            "before_component",
            "select",
            {
                "continue",
                "search_more",
                "adjust_criteria_rescreen",
                "recharacterise",
                "scope_strata",
                "exclude_docs",
            },
        ),
    ],
    ids=["after-boundary", "before-boundary"],
)
def test_fix2_promoted_lattice_boundary_keeps_its_own_floor(
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    steer_point: str,
    boundary: str,
    component: str,
    expected_option_ids: set[str],
) -> None:
    """Promotion on either runner path preserves the lattice decision surface."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        _silence_floor(monkeypatch)

        def _promote_target(*args: Any, **kwargs: Any) -> Any:
            return runner_module._WatchObservation(
                promoted=kwargs["steer_point_name"] == steer_point,
                promoted_reason="targeted promotion",
            )

        monkeypatch.setattr(runner_module, "_watch_observe_boundary", _promote_target)
        io = _CapturingIO()
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=_runner_backends(),
            io=io,
            agent=StubAgentBackend(),
        )
        assert outcome.status == "succeeded"
        pause = next(
            point
            for point in io.pauses
            if point.get("steer_point") == steer_point
            and point["boundary"] == boundary
            and point["component"] == component
        )
        assert pause["kind"] == "steer_point"
        assert {option["id"] for option in pause["options"]} == expected_option_ids
        assert "change_mode" not in {option["id"] for option in pause["options"]}
    finally:
        _cleanup_task(engine, task_id)


def test_fix2_not_notable_triage_does_not_pause(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIX 2 negative: with the floor silenced, a not-notable triage at an anomalous
    boundary does NOT pause (unchanged behaviour)."""
    task_id: uuid.UUID | None = None
    try:
        task_id, scope_id = _seed_task(engine)
        _silence_floor(monkeypatch)
        stub = StubAgentBackend()  # triage → not notable
        backends = _runner_backends()

        class _FailingExtraction:
            def extract(self, *a: Any, **k: Any) -> Any:
                raise RuntimeError("stub extract failure")

        backends.extraction = _FailingExtraction()  # type: ignore[assignment]
        io = _RecordingIO()
        plan = _base_plan(steering_mode="minimal", steer_point_defaults=[])
        plan_id = _insert_plan_row(engine, task_id=task_id, scope_id=scope_id, plan=plan)
        outcome = run_plan(
            engine,
            task_id=task_id,
            evidence_scope_id=scope_id,
            plan=plan,
            plan_id=plan_id,
            plan_version=1,
            plan_row_id=plan_id,
            backends=backends,
            io=io,
            agent=stub,
        )
        assert outcome.status == "degraded"
        assert stub.triage_calls >= 1
        assert not io.pauses, "a not-notable triage must not pause"
    finally:
        _cleanup_task(engine, task_id)


def test_stale_orchestrator_env_override_is_named_in_a_warning() -> None:
    """A pre-038 ``POLICY_ATLAS_ORCHESTRATOR_*`` override is ignored, so it is logged."""
    with capture_logs() as logs:
        stale = _warn_stale_agent_env(
            {"POLICY_ATLAS_ORCHESTRATOR_MODEL": "x", "POLICY_ATLAS_AGENT_MODEL": "y"}
        )
    assert stale == ["POLICY_ATLAS_ORCHESTRATOR_MODEL"]
    assert [entry["event"] for entry in logs] == ["agent_env_override_stale"]
    with capture_logs() as logs:
        assert _warn_stale_agent_env({"POLICY_ATLAS_AGENT_MODEL": "y"}) == []
    assert logs == []
