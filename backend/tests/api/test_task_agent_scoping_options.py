"""The scoping plan's new slots over HTTP (task 045, D19, D22; deliverable 2).

- **Options you already have in mind.** The Task Agent records the user's words;
  the approving turn (and a direct plan edit) proposes a design back for each
  option through ``option_design_v1`` — once per new or reworded option, never
  again for words that did not change.
- **The default transferability preference.** On every plan, assumed, checked at
  assessment; follows Where until edited; a direct edit that omits it removes
  it, and no later version mints it again.
- **The baseline-state line** names the longlist states.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.deps import get_agent_backend, get_task_agent_backend
from policy_atlas.api.routers import sse
from policy_atlas.core.schema import (
    capability_run,
    longlist_result,
    model_job,
    runs,
    task,
    task_plan,
)
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.capability_registry import TaskAgentProfile
from policy_atlas.runtime.option_design_prompt import OptionDesignWire
from policy_atlas.runtime.task_agent import TaskAgentTurnWire
from policy_atlas.runtime.task_agent_scoping import (
    NO_BASELINE_STATE,
    StubScopingTaskAgentBackend,
    read_baseline_state,
)
from policy_atlas.runtime.task_agent_scoping_prompt import (
    ScopingTurnWire,
    YourOptionWire,
)
from tests.api.resource_support import (
    api_client,
    create_scoping_task,
    remove_committed_tasks,  # noqa: F401 — autouse
    task_agent_turn_ok,
    to_ready,
)
from tests.api.test_sse import _api_session
from tests.helpers import seed_walk


class _OptionsScopingAgent(StubScopingTaskAgentBackend):
    """The stub scoping Task Agent, with the user's options on every draft."""

    def __init__(self) -> None:
        self.options: list[str] | None = None

    def turn(
        self,
        profile: TaskAgentProfile,
        turns: list[dict[str, str]],
        previous_draft: dict[str, object] | None,
        *,
        inputs: Any = None,
        session_id: uuid.UUID | None = None,
        conversation_id: uuid.UUID | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> TaskAgentTurnWire:
        turn = super().turn(
            profile,
            turns,
            previous_draft,
            inputs=inputs,
            session_id=session_id,
            conversation_id=conversation_id,
            on_delta=on_delta,
        )
        assert isinstance(turn, ScopingTurnWire)
        if self.options is not None:
            turn.plan_draft.your_options = [YourOptionWire(text=t) for t in self.options]
        return turn


def _overrides(
    scoping: _OptionsScopingAgent, agent: StubAgentBackend
) -> dict[Callable[..., object], Callable[..., object]]:
    return {
        get_task_agent_backend: lambda: scoping,
        get_agent_backend: lambda: agent,
    }


def _plan(client: TestClient, headers: dict[str, str], task_id: str) -> dict[str, Any]:
    response = client.get(f"/api/v1/tasks/{task_id}/plan", headers=headers)
    assert response.status_code == 200, response.text
    return dict(response.json()["scoping"])


def _patch(
    client: TestClient, headers: dict[str, str], task_id: str, scoping: dict[str, Any]
) -> dict[str, Any]:
    response = client.patch(
        f"/api/v1/tasks/{task_id}/plan", headers=headers, json={"scoping": scoping}
    )
    assert response.status_code == 200, response.text
    return dict(response.json()["scoping"])


def _job_status(engine: Engine, job_id: str) -> str:
    """Wait for a job the route answered 202 for to end, and return how it ended."""
    deadline = time.monotonic() + 30
    while True:
        with engine.connect() as conn:
            status = conn.execute(
                select(model_job.c.status).where(model_job.c.job_id == uuid.UUID(job_id))
            ).scalar_one()
        if status != "pending" or time.monotonic() > deadline:
            return str(status)
        time.sleep(0.05)


def _defaults(scoping: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in scoping["constraints"] if c.get("default") == "transferability"]


def _latest_source_turn(engine: Engine, task_id: str) -> int:
    with engine.connect() as conn:
        payload = conn.execute(
            select(task_plan.c.payload)
            .where(task_plan.c.task_id == uuid.UUID(task_id))
            .order_by(task_plan.c.version.desc())
            .limit(1)
        ).scalar_one()
    return int(payload["source_turn_index"])


# --- Options you already have in mind -----------------------------------------


def test_the_approving_turn_proposes_a_design_for_each_option(
    engine: Engine, tmp_path: Path
) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    scoping.options = ["  a youth guarantee  ", "wage subsidies"]
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        ready = to_ready(client, owner, task_id)
        options = ready["scoping_plan"]["your_options"]
        assert [o["text"] for o in options] == ["  a youth guarantee  ", "wage subsidies"]
        assert all(o["design"] is not None for o in options)
        assert options[1]["design"]["name"] == "wage subsidies"
        turn = _latest_source_turn(engine, task_id)
        assert {o["turn_index"] for o in options} == {turn}
        # The design calls run in parallel: the stub records them in any order.
        assert sorted(agent.option_design_words) == ["  a youth guarantee  ", "wage subsidies"]
        assert _plan(client, owner, task_id)["your_options"] == options


def test_a_reworded_option_is_proposed_again_and_the_others_keep_their_design(
    engine: Engine, tmp_path: Path
) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    scoping.options = ["a youth guarantee", "wage subsidies"]
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        first = to_ready(client, owner, task_id)["scoping_plan"]["your_options"]
        scoping.options = ["a youth guarantee", "wage subsidies for employers"]
        again = task_agent_turn_ok(client, owner, task_id, "make it wage subsidies for employers")
        options = again["scoping_plan"]["your_options"]
        assert options[0] == first[0]
        assert options[1]["design"]["name"] == "wage subsidies for employers"
        assert agent.option_design_calls == 3


def test_no_options_is_a_plan_and_calls_nothing(engine: Engine, tmp_path: Path) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        ready = to_ready(client, owner, task_id)
        assert ready["scoping_plan"]["your_options"] == []
        assert agent.option_design_calls == 0


def test_an_unready_draft_shows_the_options_without_a_design(
    engine: Engine, tmp_path: Path
) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    scoping.options = ["a youth guarantee"]
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        draft = task_agent_turn_ok(
            client, owner, task_id, "Young people are not getting into work."
        )
        assert draft["scoping_plan"]["ready"] is False
        assert draft["scoping_plan"]["your_options"] == [
            {"text": "a youth guarantee", "design": None, "turn_index": None}
        ]
        assert agent.option_design_calls == 0


def test_a_patch_rewording_an_option_drops_and_re_proposes_its_design(
    engine: Engine, tmp_path: Path
) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    scoping.options = ["a youth guarantee", "wage subsidies"]
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        first = to_ready(client, owner, task_id)["scoping_plan"]["your_options"]
        accepted = client.patch(
            f"/api/v1/tasks/{task_id}/plan",
            headers=owner,
            json={
                "scoping": {
                    "your_options": [
                        {"text": "a youth guarantee"},
                        {"text": "apprenticeship levy"},
                    ]
                }
            },
        )
        assert accepted.status_code == 202, accepted.text
        assert _job_status(engine, accepted.json()["job_id"]) == "completed"
        patched = client.get(f"/api/v1/tasks/{task_id}/plan", headers=owner).json()["scoping"]
        assert patched["your_options"][0] == first[0]
        assert patched["your_options"][1]["design"]["name"] == "apprenticeship levy"
        assert agent.option_design_words[-1] == "apprenticeship levy"
        assert agent.option_design_calls == 3


def test_the_plan_update_from_a_patch_job_names_the_job(engine: Engine, tmp_path: Path) -> None:
    """``plan.updated`` carries the job id of the 202 edit that made it, and null otherwise."""
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    scoping.options = ["a youth guarantee"]
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        to_ready(client, owner, task_id)
        accepted = client.patch(
            f"/api/v1/tasks/{task_id}/plan",
            headers=owner,
            json={"scoping": {"your_options": [{"text": "apprenticeship levy"}]}},
        )
        assert accepted.status_code == 202, accepted.text
        job_id = accepted.json()["job_id"]
        assert _job_status(engine, job_id) == "completed"

    async def replay() -> list[Any]:
        async with _api_session(tmp_path / "stream") as api:
            with engine.begin() as conn:
                conn.execute(
                    update(task)
                    .where(task.c.task_id == uuid.UUID(task_id))
                    .values(owner_user_id=api.owner_id)
                )
            stream = await api.open_stream(uuid.UUID(task_id))
            items = await stream.collect_until(lambda item: item.comment == "replay.done")
            await stream.aclose()
            return [item.data for item in items if item.event == "plan.updated"]

    updates = asyncio.run(replay())
    assert [update_["job_id"] for update_ in updates][-2:] == [None, job_id]


class _HeldDesigns(StubAgentBackend):
    """A stub agent whose option design waits until the test lets it go."""

    def __init__(self) -> None:
        super().__init__()
        self.called = threading.Event()
        self.release = threading.Event()

    def propose_option_design(self, words: str, **kwargs: Any) -> OptionDesignWire:
        """Say the call started, wait for the test, then design as the stub does."""
        self.called.set()
        assert self.release.wait(timeout=30)
        return super().propose_option_design(words, **kwargs)


def test_a_patch_job_is_stored_pending_before_its_design_ends(
    engine: Engine, tmp_path: Path
) -> None:
    """The job row is there, pending, with its kind and asker, while the design is held."""
    scoping, agent = _OptionsScopingAgent(), _HeldDesigns()
    scoping.options = ["a youth guarantee"]
    agent.release.set()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        to_ready(client, owner, task_id)
        agent.called.clear()
        agent.release.clear()
        try:
            accepted = client.patch(
                f"/api/v1/tasks/{task_id}/plan",
                headers=owner,
                json={"scoping": {"your_options": [{"text": "apprenticeship levy"}]}},
            )
            assert accepted.status_code == 202, accepted.text
            job_id = accepted.json()["job_id"]
            assert agent.called.wait(timeout=30)
            with engine.connect() as conn:
                stored = conn.execute(
                    select(model_job.c.kind, model_job.c.status, model_job.c.caller).where(
                        model_job.c.job_id == uuid.UUID(job_id)
                    )
                ).one()
                asker = conn.execute(
                    select(task.c.owner_user_id).where(task.c.task_id == uuid.UUID(task_id))
                ).scalar_one()
            assert tuple(stored) == ("plan_patch", "pending", asker)
        finally:
            agent.release.set()
        assert _job_status(engine, job_id) == "completed"


def test_a_patch_refused_after_its_design_sends_the_failure_frame_and_keeps_the_plan(
    engine: Engine, tmp_path: Path
) -> None:
    """A walk that starts while the design is written refuses the edit: ``plan.patch_failed``."""
    scoping, agent = _OptionsScopingAgent(), _HeldDesigns()
    scoping.options = ["a youth guarantee"]
    agent.release.set()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        to_ready(client, owner, task_id)
        before = _plan(client, owner, task_id)
        agent.called.clear()
        agent.release.clear()
        accepted = client.patch(
            f"/api/v1/tasks/{task_id}/plan",
            headers=owner,
            json={"scoping": {"your_options": [{"text": "apprenticeship levy"}]}},
        )
        assert accepted.status_code == 202, accepted.text
        assert agent.called.wait(timeout=30)
        with engine.begin() as conn:
            seed_walk(conn, uuid.UUID(task_id), status="running")
        agent.release.set()
        job_id = accepted.json()["job_id"]
        assert _job_status(engine, job_id) == "failed"
        with engine.connect() as conn:
            rows = sse._event_rows(conn, task_id=uuid.UUID(task_id), after=0, through=None)
            frames = sse._map_rows(conn, task_id=uuid.UUID(task_id), rows=rows, through=None)
        failed = [frame for frame in frames if frame["type"] == "plan.patch_failed"]
        assert [(f["job_id"], f["code"]) for f in failed] == [(job_id, "run_active")]
        assert failed[0]["message"]
        assert _plan(client, owner, task_id) == before


def test_a_patch_may_not_edit_another_users_options(engine: Engine, tmp_path: Path) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, other):
        task_id = create_scoping_task(client, owner)
        to_ready(client, owner, task_id)
        response = client.patch(
            f"/api/v1/tasks/{task_id}/plan",
            headers=other,
            json={"scoping": {"your_options": [{"text": "anything"}]}},
        )
        assert response.status_code in (403, 404)
        assert agent.option_design_calls == 0


# --- the default transferability preference -----------------------------------


def test_every_scoping_plan_carries_the_default_preference(
    engine: Engine, tmp_path: Path
) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        draft = task_agent_turn_ok(
            client, owner, task_id, "Young people are not getting into work."
        )
        assert _defaults(draft["scoping_plan"])[0]["text"] == "Transferable to United Kingdom"
        to_ready(client, owner, task_id, fresh=False)
        [default] = _defaults(_plan(client, owner, task_id))
        assert default["kind"] == "preference"
        assert default["origin"] == "assumed"
        assert default["checked_at"] == "assessment"
        assert default["setting"] is False


def test_the_default_follows_where_until_the_user_edits_it(
    engine: Engine, tmp_path: Path
) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        to_ready(client, owner, task_id)
        moved = _patch(client, owner, task_id, {"where": {"text": "Wales", "origin": "your_call"}})
        assert [d["text"] for d in _defaults(moved)] == ["Transferable to Wales"]

        edited = [
            {**c, "text": "Transferable to a small nation"} if c.get("default") else c
            for c in moved["constraints"]
        ]
        _patch(client, owner, task_id, {"constraints": edited})
        after = _patch(
            client, owner, task_id, {"where": {"text": "Scotland", "origin": "your_call"}}
        )
        assert [d["text"] for d in _defaults(after)] == ["Transferable to a small nation"]


def test_a_removed_default_is_never_minted_again(engine: Engine, tmp_path: Path) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        ready = to_ready(client, owner, task_id)
        kept = [c for c in ready["scoping_plan"]["constraints"] if not c.get("default")]
        removed = _patch(client, owner, task_id, {"constraints": kept})
        assert _defaults(removed) == []
        # A later Task Agent turn builds a new version from its draft.
        task_agent_turn_ok(client, owner, task_id, "one more thing")
        assert _defaults(_plan(client, owner, task_id)) == []
        with engine.connect() as conn:
            payload = conn.execute(
                select(task_plan.c.payload)
                .where(task_plan.c.task_id == uuid.UUID(task_id))
                .order_by(task_plan.c.version.desc())
                .limit(1)
            ).scalar_one()
        assert payload["removed_defaults"] == ["transferability"]


def test_a_patch_that_carries_a_removed_default_back_restores_it(
    engine: Engine, tmp_path: Path
) -> None:
    """L4: removing the default records it; sending it back restores it (not a 422)."""
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = create_scoping_task(client, owner)
        ready = to_ready(client, owner, task_id)
        constraints = ready["scoping_plan"]["constraints"]
        kept = [c for c in constraints if not c.get("default")]
        assert _defaults(_patch(client, owner, task_id, {"constraints": kept})) == []
        restored = _patch(client, owner, task_id, {"constraints": constraints})
        assert [d["default"] for d in _defaults(restored)] == ["transferability"]
        with engine.connect() as conn:
            payload = conn.execute(
                select(task_plan.c.payload)
                .where(task_plan.c.task_id == uuid.UUID(task_id))
                .order_by(task_plan.c.version.desc())
                .limit(1)
            ).scalar_one()
        assert payload["removed_defaults"] == []


# --- the baseline-state line ----------------------------------------------------

_T0 = datetime(2026, 9, 22, 9, 0, tzinfo=UTC)


def _walk(
    engine: Engine, task_id: uuid.UUID, *, purpose: str, status: str
) -> tuple[uuid.UUID, uuid.UUID]:
    with engine.begin() as conn:
        walk = seed_walk(
            conn,
            task_id,
            purpose=purpose,
            status=status,
            plan_version=2,
            intent="intent",
            scope_created_at=_T0,
            started_at=_T0 + timedelta(minutes=5),
            ended_at=_T0,
        )
    return walk.scope_id, walk.walk_id


def test_the_baseline_state_names_the_longlist_states(engine: Engine, tmp_path: Path) -> None:
    scoping, agent = _OptionsScopingAgent(), StubAgentBackend()
    with api_client(tmp_path, _overrides(scoping, agent)) as (client, owner, _other):
        task_id = uuid.UUID(create_scoping_task(client, owner))
        with engine.connect() as conn:
            assert read_baseline_state(conn, task_id) == NO_BASELINE_STATE

        scope_id, walk_id = _walk(engine, task_id, purpose="longlist", status="running")
        with engine.connect() as conn:
            assert read_baseline_state(conn, task_id) == "a longlist is being built"

        run_id = uuid.uuid4()
        with engine.begin() as conn:
            conn.execute(
                capability_run.update()
                .where(capability_run.c.capability_run_id == walk_id)
                .values(status="succeeded", ended_at=_T0)
            )
            conn.execute(
                runs.insert().values(
                    run_id=run_id,
                    task_id=task_id,
                    status="succeeded",
                    started_at=_T0,
                    capability_run_id=walk_id,
                )
            )
            conn.execute(
                longlist_result.insert().values(
                    longlist_result_id=uuid.uuid4(),
                    task_id=task_id,
                    evidence_scope_id=scope_id,
                    run_id=run_id,
                    plan_version=2,
                    themes=[],
                    coverage={},
                    judgements={},
                    guesses=[],
                    option_profile={},
                    counts={},
                    provenance={},
                    created_at=_T0,
                )
            )
        with engine.connect() as conn:
            line = read_baseline_state(conn, task_id)
        assert line == "a longlist exists, built from plan version 2"
