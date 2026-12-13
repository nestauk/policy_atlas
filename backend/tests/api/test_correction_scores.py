"""Langfuse scores for the corrections that users make (``correction_scores``).

For each score name: the score is written after the route's commit, with the
model's value and the user's value, on the trace of the step that wrote the
corrected thing; a second correction replaces it; an undo deletes it; a thing
that the user made gets none. Also: a score that fails does not fail the
route, the setting off writes nothing, and each route declares the score
dependency before its connection.
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import jwt
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from policy_atlas.api.correction_scores import score_id
from policy_atlas.api.deps import get_langfuse_client
from policy_atlas.core import events, otel
from policy_atlas.core.schema import (
    baseline_measure,
    event_log,
    longlist_result,
    option,
    runs,
    task,
    toc_box,
    toc_item_evidence,
    toc_proposal,
)
from tests.api.resource_support import api_client
from tests.api.test_api_conformance import _flatten_api_routes
from tests.api.test_baseline_gate_checkin import _park_at_gate
from tests.api.test_baseline_routes import _measure
from tests.api.test_longlist_routes import _build
from tests.feedback_support import (
    FakeLangfuse,
    remove_tasks_and_feedback,  # noqa: F401 — autouse
    seed_component_run,
)
from tests.helpers import now, seed_toc_task

#: Every route that makes a correction. A new one must be added here, and
#: must declare ``corrections`` before its connection.
ROUTES = {
    "patch_toc_box",
    "delete_toc_box",
    "patch_toc_link",
    "delete_toc_link",
    "undo_toc_edit",
    "patch_toc_evidence",
    "decide_toc_pending",
    "decide_toc_proposal",
    "post_exclude",
    "post_include",
    "post_shortlist",
    "post_unshortlist",
    "patch_measure",
    "delete_measure",
}


def _sid(row_id: uuid.UUID, name: str) -> str:
    return str(score_id(row_id, name))


@contextmanager
def _client(
    tmp_path: Path, langfuse: FakeLangfuse, *, on: bool = True
) -> Iterator[tuple[TestClient, dict[str, str], str]]:
    """Yield a client with the fake Langfuse, the owner's headers and user id."""
    with api_client(
        tmp_path,
        overrides={get_langfuse_client: lambda: langfuse},
        settings_values={"correction_scores": on},
    ) as (client, owner, _other):
        token = owner["Authorization"].split(" ", 1)[1]
        yield client, owner, jwt.decode(token, options={"verify_signature": False})[
            "sub"
        ]


def _theory(engine: Engine, user_id: str) -> dict[str, uuid.UUID]:
    """Seed a theory that the user owns, with the traces of its judge and draft steps."""
    with engine.begin() as conn:
        ids = seed_toc_task(conn)
        task_id = ids["task_id"]
        conn.execute(
            update(task).where(task.c.task_id == task_id).values(owner_user_id=user_id)
        )
        seed_component_run(
            conn,
            task_id,
            ids["walk"],
            "toc_judge",
            trace_id="trace-judge",
            age_minutes=5,
        )
        draft = seed_component_run(
            conn,
            task_id,
            ids["walk"],
            "toc_draft",
            trace_id="trace-draft",
            age_minutes=9,
        )
        events.append(
            conn,
            task_id=task_id,
            run_id=draft,
            event_type="toc.changed",
            payload={
                "step": "toc_draft",
                "created": [
                    {"table": "toc_box", "id": str(ids["source"])},
                    {"table": "toc_link", "id": str(ids["link"])},
                ],
                "before": [],
            },
        )
    return ids


def _revision(engine: Engine, table: Any, key: str, row_id: uuid.UUID) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                select(table.c.revision).where(table.c[key] == row_id)
            ).scalar_one()
        )


def _evidence(
    client: TestClient,
    engine: Engine,
    ids: dict[str, uuid.UUID],
    owner: Any,
    **body: Any,
) -> None:
    """Send one action on the theory's judged document."""
    revision = _revision(engine, toc_item_evidence, "evidence_id", ids["evidence"])
    response = client.patch(
        f"/api/v1/tasks/{ids['task_id']}/toc/evidence/{ids['evidence']}",
        headers=owner,
        json={"expected_revision": revision, **body},
    )
    assert response.status_code == 200, response.text


def _undo_last(
    client: TestClient, engine: Engine, task_id: uuid.UUID, owner: Any
) -> None:
    """Undo the task's newest theory-of-change edit."""
    with engine.connect() as conn:
        event_id = conn.execute(
            select(event_log.c.event_id)
            .where(
                event_log.c.task_id == task_id, event_log.c.event_type == "toc.changed"
            )
            .order_by(event_log.c.sequence.desc())
            .limit(1)
        ).scalar_one()
    response = client.post(
        f"/api/v1/tasks/{task_id}/toc/events/{event_id}/undo", headers=owner
    )
    assert response.status_code == 200, response.text


class _ReadsCommitted(FakeLangfuse):
    """A fake that reads the corrected row in its own connection at each score.

    What it reads is what the database has committed: the proof that the
    score is written after the route's transaction.
    """

    def __init__(self, engine: Engine, evidence_id: Callable[[], uuid.UUID]) -> None:
        super().__init__()
        self.engine, self.evidence_id = engine, evidence_id
        self.seen: list[str | None] = []

    def create_score(self, **kwargs: Any) -> None:
        with self.engine.connect() as conn:
            self.seen.append(
                conn.execute(
                    select(toc_item_evidence.c.support_override).where(
                        toc_item_evidence.c.evidence_id == self.evidence_id()
                    )
                ).scalar_one()
            )
        super().create_score(**kwargs)


def test_every_correcting_route_declares_the_scores_before_its_connection(
    tmp_path: Path,
) -> None:
    # FastAPI leaves dependencies in reverse order: declared first, left last,
    # so after the connection's commit.
    with _client(tmp_path, FakeLangfuse()) as (client, _owner, _user):
        found = set()
        for route in _flatten_api_routes(client.app.routes):  # type: ignore[attr-defined]
            names = list(inspect.signature(route.endpoint).parameters)
            if "corrections" in names:
                found.add(route.endpoint.__name__)
                later = [name for name in ("conn", "engine") if name in names]
                assert later, route.endpoint.__name__
                assert names.index("corrections") < names.index(
                    later[0]
                ), route.endpoint.__name__
        assert found == ROUTES


def test_an_override_is_scored_after_the_commit_replaced_and_deleted(
    engine: Engine, tmp_path: Path
) -> None:
    ids: dict[str, uuid.UUID] = {}
    langfuse = _ReadsCommitted(engine, lambda: ids["evidence"])
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        ids.update(_theory(engine, user_id))
        sid = _sid(ids["evidence"], "toc_evidence_override")

        _evidence(
            client, engine, ids, owner, action="score", support="strong", relevance=3
        )
        assert langfuse.seen == ["strong"]  # committed when the score is written
        assert langfuse.scores == [
            {
                "score_id": sid,
                "trace_id": "trace-judge",
                "name": "toc_evidence_override",
                "value": "strong",
                "data_type": "CATEGORICAL",
                "metadata": {
                    "model_support": "weak",
                    "model_relevance": 2,
                    "user_relevance": 3,
                    "link_id": str(ids["link"]),
                    "document_id": str(ids["tss"]),
                },
            }
        ]
        # A second correction has the same id: Langfuse replaces the score.
        _evidence(
            client, engine, ids, owner, action="score", support="refutes", relevance=1
        )
        assert [(s["score_id"], s["value"]) for s in langfuse.scores] == [
            (sid, "strong"),
            (sid, "refutes"),
        ]
        _evidence(client, engine, ids, owner, action="unscore")
        assert langfuse.score_api.deleted == [sid]


def test_an_exclusion_is_scored_and_its_undo_deletes_the_score(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        ids = _theory(engine, user_id)
        _evidence(client, engine, ids, owner, action="remove")
        assert [(s["name"], s["value"], s["trace_id"]) for s in langfuse.scores] == [
            ("toc_evidence_excluded", "excluded", "trace-judge")
        ]
        _undo_last(client, engine, ids["task_id"], owner)
        assert (
            _sid(ids["evidence"], "toc_evidence_excluded") in langfuse.score_api.deleted
        )
        assert len(langfuse.scores) == 1


def test_a_decision_on_new_evidence_is_scored_for_each_document(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        ids = _theory(engine, user_id)
        with engine.begin() as conn:
            conn.execute(update(toc_item_evidence).values(status="pending"))
        decided = client.post(
            f"/api/v1/tasks/{ids['task_id']}/toc/links/{ids['link']}/decide",
            headers=owner,
            json={"accept": False},
        )
        assert decided.status_code == 200, decided.text
        assert [(s["score_id"], s["value"]) for s in langfuse.scores] == [
            (_sid(ids["evidence"], "toc_evidence_decision"), "rejected")
        ]


def test_an_edit_of_a_drafted_box_is_scored_and_a_users_box_is_not(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        ids = _theory(engine, user_id)
        task_id = ids["task_id"]
        with engine.begin() as conn:
            conn.execute(
                update(toc_box)
                .where(toc_box.c.box_id == ids["target"])
                .values(origin="user")
            )

        def patch(box: str, text: str) -> None:
            response = client.patch(
                f"/api/v1/tasks/{task_id}/toc/boxes/{ids[box]}",
                headers=owner,
                json={
                    "expected_revision": _revision(engine, toc_box, "box_id", ids[box]),
                    "text": text,
                },
            )
            assert response.status_code == 200, response.text

        patch("target", "The user's own box")
        assert langfuse.scores == []
        patch("source", "A better text")
        sid = _sid(ids["source"], "toc_draft_edit")
        assert langfuse.scores == [
            {
                "score_id": sid,
                "trace_id": "trace-draft",
                "name": "toc_draft_edit",
                "value": "edited",
                "data_type": "CATEGORICAL",
                "metadata": {"kind": "box", "origin": "drafted"},
            }
        ]
        _undo_last(client, engine, task_id, owner)
        assert langfuse.score_api.deleted == [sid]

        # A delete takes the box's link with it: one score for each.
        deleted = client.delete(
            f"/api/v1/tasks/{task_id}/toc/boxes/{ids['source']}",
            headers=owner,
            params={
                "expected_revision": _revision(engine, toc_box, "box_id", ids["source"])
            },
        )
        assert deleted.status_code == 204, deleted.text
        assert {
            (s["score_id"], s["value"], s["trace_id"]) for s in langfuse.scores[1:]
        } == {
            (sid, "deleted", "trace-draft"),
            (_sid(ids["link"], "toc_draft_edit"), "deleted", "trace-draft"),
        }
        _undo_last(client, engine, task_id, owner)
        assert set(langfuse.score_api.deleted) == {
            sid,
            _sid(ids["link"], "toc_draft_edit"),
        }


def test_a_decision_on_a_suggested_edit_is_scored_when_its_step_has_a_trace(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        ids = _theory(engine, user_id)
        proposal_ids = {"draft": uuid.uuid4(), "review": uuid.uuid4()}
        with engine.begin() as conn:
            for source, proposal_id in proposal_ids.items():
                conn.execute(
                    toc_proposal.insert().values(
                        proposal_id=proposal_id,
                        task_id=ids["task_id"],
                        source=source,
                        summary="Two edits",
                        edits=[
                            {
                                "op": "add_box",
                                "text": "One",
                                "layer": "input",
                                "status": "pending",
                            },
                            {
                                "op": "add_box",
                                "text": "Two",
                                "layer": "input",
                                "status": "pending",
                            },
                        ],
                        created_at=now(),
                        updated_at=now(),
                    )
                )
        for proposal_id in proposal_ids.values():
            decided = client.post(
                f"/api/v1/tasks/{ids['task_id']}/toc/proposals/{proposal_id}/decide",
                headers=owner,
                json={"index": 1, "accept": False},
            )
            assert decided.status_code == 200, decided.text
        # The review's suggestion is made outside a step run: no trace, no score.
        assert langfuse.scores == [
            {
                "score_id": _sid(proposal_ids["draft"], "toc_proposal_decision:1"),
                "trace_id": "trace-draft",
                "name": "toc_proposal_decision",
                "value": "rejected",
                "data_type": "CATEGORICAL",
                "metadata": {"source": "draft", "index": 1},
            }
        ]


def test_a_score_that_fails_does_not_fail_the_route(
    engine: Engine, tmp_path: Path
) -> None:
    class Broken(FakeLangfuse):
        def create_score(self, **kwargs: Any) -> None:
            raise RuntimeError("Langfuse is down")

    with _client(tmp_path, Broken()) as (client, owner, user_id):
        ids = _theory(engine, user_id)
        _evidence(
            client, engine, ids, owner, action="score", support="strong", relevance=3
        )
        with engine.connect() as conn:
            assert (
                conn.execute(select(toc_item_evidence.c.support_override)).scalar_one()
                == "strong"
            )


def test_the_setting_off_writes_no_score(engine: Engine, tmp_path: Path) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse, on=False) as (client, owner, user_id):
        ids = _theory(engine, user_id)
        _evidence(
            client, engine, ids, owner, action="score", support="strong", relevance=3
        )
        _evidence(client, engine, ids, owner, action="unscore")
        assert (langfuse.scores, langfuse.score_api.deleted) == ([], [])


def test_an_exclusion_and_a_shortlist_change_of_an_option_are_scored(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        built = _build(engine, owner=user_id, linked=False)
        pick, own = built.options["Mentoring"], built.options["Youth guarantee"]
        with engine.begin() as conn:
            conn.execute(
                runs.update()
                .where(runs.c.run_id == built.run_id)
                .values(trace_id="t-1")
            )
            conn.execute(
                option.update()
                .where(option.c.option_id == pick)
                .values(created_by_run_id=built.run_id, shortlist_state="proposed")
            )
            conn.execute(
                longlist_result.update()
                .where(longlist_result.c.task_id == built.task_id)
                .values(shortlist={"provenance": {"run_id": str(built.run_id)}})
            )

        def post(option_id: uuid.UUID, verb: str) -> None:
            response = client.post(
                f"/api/v1/tasks/{built.task_id}/options/{option_id}/{verb}",
                headers=owner,
            )
            assert response.status_code == 200, response.text

        post(pick, "unshortlist")  # the model's pick, set aside
        post(pick, "shortlist")  # back: no correction now
        post(pick, "exclude")
        post(pick, "include")
        post(own, "exclude")  # the user's own option: no score
        shortlist, excluded = _sid(pick, "shortlist_correction"), _sid(
            pick, "option_excluded"
        )
        assert [
            (s["score_id"], s["value"], s["trace_id"]) for s in langfuse.scores
        ] == [
            (shortlist, "set_aside", "t-1"),
            (excluded, "excluded", "t-1"),
        ]
        assert "reason" not in langfuse.scores[1]["metadata"]
        assert langfuse.score_api.deleted == [shortlist, excluded]


def test_a_place_that_the_user_gives_an_unpicked_option_is_scored_as_added(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        built = _build(engine, owner=user_id, linked=False)
        unpicked = built.options["Guarantee package"]
        with engine.begin() as conn:
            conn.execute(
                runs.update()
                .where(runs.c.run_id == built.run_id)
                .values(trace_id="t-1")
            )
            conn.execute(
                longlist_result.update()
                .where(longlist_result.c.task_id == built.task_id)
                .values(shortlist={"provenance": {"run_id": str(built.run_id)}})
            )
        for verb in ("shortlist", "unshortlist"):
            response = client.post(
                f"/api/v1/tasks/{built.task_id}/options/{unpicked}/{verb}",
                headers=owner,
            )
            assert response.status_code == 200, response.text
        sid = _sid(unpicked, "shortlist_correction")
        assert [(s["score_id"], s["value"]) for s in langfuse.scores] == [
            (sid, "added")
        ]
        assert langfuse.score_api.deleted == [sid]


def test_a_corrected_and_a_removed_baseline_measure_are_scored(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        task_id, walk_id, _check_in, _plan = _park_at_gate(engine)
        with engine.begin() as conn:
            conn.execute(
                update(task)
                .where(task.c.task_id == task_id)
                .values(owner_user_id=user_id)
            )
            seed_component_run(
                conn, task_id, walk_id, "measures_ledger", trace_id="trace-ledger"
            )
        measure_id = _measure(engine, task_id, walk_id, "Youth guarantee")
        mine = _measure(engine, task_id, walk_id, "My measure")
        with engine.begin() as conn:
            conn.execute(
                update(baseline_measure)
                .where(baseline_measure.c.baseline_measure_id == mine)
                .values(origin="user")
            )
        base = f"/api/v1/tasks/{task_id}/baseline/measures"
        assert (
            client.patch(
                f"{base}/{mine}", headers=owner, json={"state": "ended"}
            ).status_code
            == 200
        )
        assert langfuse.scores == []

        changed = client.patch(
            f"{base}/{measure_id}", headers=owner, json={"state": "ended"}
        )
        assert changed.status_code == 200, changed.text
        assert client.delete(f"{base}/{measure_id}", headers=owner).status_code == 204
        sid = _sid(measure_id, "baseline_measure_correction")
        assert [
            (s["score_id"], s["value"], s["trace_id"], s["metadata"])
            for s in langfuse.scores
        ] == [
            (sid, "corrected", "trace-ledger", {"fields": ["state"]}),
            (sid, "removed", "trace-ledger", {"fields": ["state"]}),
        ]


def test_a_correction_score_names_the_step_in_its_walks_trace(
    engine: Engine, tmp_path: Path
) -> None:
    langfuse = FakeLangfuse()
    with _client(tmp_path, langfuse) as (client, owner, user_id):
        task_id, walk_id, _check_in, _plan = _park_at_gate(engine)
        with engine.begin() as conn:
            conn.execute(
                update(task).where(task.c.task_id == task_id).values(owner_user_id=user_id)
            )
            ledger_run = seed_component_run(
                conn, task_id, walk_id, "measures_ledger", trace_id=otel.run_trace_id(walk_id)
            )
        measure_id = _measure(engine, task_id, walk_id, "Youth guarantee")
        base = f"/api/v1/tasks/{task_id}/baseline/measures"
        changed = client.patch(f"{base}/{measure_id}", headers=owner, json={"state": "ended"})
        assert changed.status_code == 200, changed.text

        (score,) = langfuse.scores
        assert score["trace_id"] == otel.run_trace_id(walk_id)
        assert score["observation_id"] == otel.step_span_id(ledger_run)
