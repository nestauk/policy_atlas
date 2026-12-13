"""In-app feedback routes: a ``rating`` of each smaller output.

The claim's cases are in ``test_feedback_claim_flag.py``. For each other type
of output these tests cover: the rating is stored with its pin and joins to
the named trace; a reason of another type of output and a reason with a
thumbs-up are refused; the flag off gives 404; a user with no access to the
task is refused.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.engine import Engine

from policy_atlas.api.rated_outputs import evidence_version
from policy_atlas.core import events, otel
from policy_atlas.core.hashing import content_hash
from policy_atlas.core.schema import (
    artefact,
    block,
    chat_turn,
    conversation,
    feedback_event,
    intervention_outcome_finding,
    option,
    option_assessment,
    scoping_report,
    source_extraction_record,
    synthesis_result,
    toc_box,
    toc_link,
)
from tests.api.resource_support import create_scoping_task, create_task
from tests.api.test_feedback import DOCUMENT, URL, _row, feedback_client
from tests.feedback_support import (
    remove_tasks_and_feedback,  # noqa: F401 — autouse
    seed_component_run,
)
from tests.helpers import now, seed_source, seed_walk


def _rating(task_id: str, target_type: str, target_id: str, **overrides: Any) -> dict[str, Any]:
    """Build the body of a rating of one output."""
    return {
        "kind": "rating",
        "surface": SURFACE[target_type],
        "task_id": task_id,
        "target_type": target_type,
        "target_id": target_id,
        "rating": "down",
        **overrides,
    }


def _seed_chat_answer(engine: Engine, client: Any, owner: Any) -> dict[str, Any]:
    """Give a task one chat with a completed answer, a pending turn and its trace."""
    task_id = create_task(client, owner)
    ids = {"chat": uuid.uuid4(), "answer": uuid.uuid4(), "pending": uuid.uuid4()}
    with engine.begin() as conn:
        conn.execute(
            conversation.insert().values(
                id=ids["chat"],
                task_id=uuid.UUID(task_id),
                kind="chat",
                title="A chat",
                status="active",
                created_at=now(),
            )
        )
        for index, (name, status) in enumerate((("answer", "completed"), ("pending", "pending"))):
            conn.execute(
                chat_turn.insert().values(
                    id=ids[name],
                    conversation_id=ids["chat"],
                    turn_index=index,
                    client_turn_id=uuid.uuid4(),
                    user_message="What works?",
                    answer="Tutoring works.",
                    answer_payload={
                        "trace_id": "trace-chat",
                        # The answer's span: inside a Task Agent turn it is not the root.
                        "trace_observation_id": "00000000000000aa",
                        "model_id": "model-1",
                        "prompt_version": "chat_v1",
                    },
                    status=status,
                    created_at=now(),
                )
            )
    return {
        "task_id": task_id,
        "target_id": str(ids["answer"]),
        "not_rateable": str(ids["pending"]),
        "trace_id": "trace-chat",
        "observation_id": "00000000000000aa",
        "run_id": None,
        "pin": {
            "task_id": task_id,
            "content_hash": content_hash("Tutoring works."),
            "model_id": "model-1",
            "prompt_version": "chat_v1",
        },
        "reason": "misses_question",
        "foreign_reason": "wrong_direction",
    }


def _seed_blocks(conn: Any, artefact_id: uuid.UUID, texts: list[str]) -> list[str]:
    """Insert one block for each text and return the block ids."""
    block_ids = [uuid.uuid4() for _ in texts]
    for block_id, text in zip(block_ids, texts, strict=True):
        conn.execute(
            block.insert().values(
                block_id=block_id,
                artefact_id=artefact_id,
                content=text,
                content_hash=content_hash(text),
                created_at=now(),
            )
        )
    return [str(block_id) for block_id in block_ids]


def _seed_section(engine: Engine, client: Any, owner: Any) -> dict[str, Any]:
    """Give an Evidence search task a report with a two-block section and one more block."""
    task_id = create_task(client, owner)
    task_uuid = uuid.UUID(task_id)
    artefact_id = uuid.uuid4()
    written = {"models": {"synthesis": "model-1"}, "prompt_versions": {"section": "section_v1"}}
    with engine.begin() as conn:
        walk = seed_walk(conn, task_uuid, capability="evidence_search")
        run_id = seed_component_run(
            conn, task_uuid, walk.walk_id, "synthesise", trace_id="trace-synthesise"
        )
        conn.execute(
            artefact.insert().values(
                artefact_id=artefact_id,
                task_id=task_uuid,
                capability_run_id=walk.walk_id,
                title="Report",
                created_at=now(),
            )
        )
        texts = ["One.", "Two.", "Three.", "Four."]
        first, second, other, loose = _seed_blocks(conn, artefact_id, texts)
        heading = {"title": "What works", "role": "standard", "focus": None}
        conn.execute(
            synthesis_result.insert().values(
                synthesis_result_id=uuid.uuid4(),
                task_id=task_uuid,
                evidence_scope_id=walk.scope_id,
                run_id=run_id,
                artefact_id=artefact_id,
                synthesis_provenance=written,
                blocks=[
                    {**heading, "block_id": first},
                    {"title": "Other", "role": "standard", "block_id": other},
                    {**heading, "block_id": second},
                ],
                counts={},
                flags={},
                created_at=now(),
            )
        )
    return {
        "task_id": task_id,
        # The second block of the section: the stored target is the first.
        "target_id": second,
        "stored_target_id": first,
        # A block of the report that is in no section.
        "not_rateable": loose,
        "trace_id": "trace-synthesise",
        "run_id": walk.walk_id,
        "pin": {
            "task_id": task_id,
            "artefact_id": str(artefact_id),
            "blocks": [
                {"block_id": first, "content_hash": content_hash("One.")},
                {"block_id": second, "content_hash": content_hash("Two.")},
            ],
            "section_role": "standard",
            **written,
        },
        "reason": "wrong_emphasis",
        "foreign_reason": "wrong_direction",
    }


def _seed_finding(engine: Engine, client: Any, owner: Any) -> dict[str, Any]:
    """Give a task one finding, made by an extract run with a trace."""
    task_id = create_task(client, owner)
    task_uuid = uuid.UUID(task_id)
    record_id, finding_id = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        walk = seed_walk(conn, task_uuid, capability="evidence_search")
        # The extract step in its walk's own trace: the score names the step.
        run_id = seed_component_run(
            conn, task_uuid, walk.walk_id, "extract", trace_id=otel.run_trace_id(walk.walk_id)
        )
        snapshot_id, source_id = seed_source(conn, task_uuid, DOCUMENT)
        conn.execute(
            source_extraction_record.insert().values(
                extraction_record_id=record_id,
                task_id=task_uuid,
                source_snapshot_id=snapshot_id,
                task_source_snapshot_id=source_id,
                extraction_fingerprint="fingerprint-1",
                status="extracted",
                basis="full_text",
                finding_count=1,
                run_id=run_id,
                created_at=now(),
            )
        )
        conn.execute(
            intervention_outcome_finding.insert().values(
                finding_id=finding_id,
                task_id=task_uuid,
                extraction_record_id=record_id,
                intervention="Tutoring",
                outcome="Attendance",
                effect_direction="increase",
                stratum_qualifiers=[],
                statistics={},
                effect_basis="observed",
                field_coverage={},
                grounding=[],
                created_at=now(),
            )
        )
    return {
        "task_id": task_id,
        "target_id": str(finding_id),
        "not_rateable": str(record_id),
        "trace_id": otel.run_trace_id(walk.walk_id),
        "observation_id": otel.step_span_id(run_id),
        "run_id": walk.walk_id,
        "pin": {
            "task_id": task_id,
            "profile": "iof",
            "extraction_record_id": str(record_id),
            "extraction_fingerprint": "fingerprint-1",
        },
        "reason": "wrong_direction",
        "foreign_reason": "misses_question",
    }


def _summarise(engine: Engine, task_id: str, link_id: str, sentence: str, trace_id: str) -> Any:
    """Write a link's evidence sentence as one check does, and return the check's walk."""
    task_uuid = uuid.UUID(task_id)
    with engine.begin() as conn:
        walk = seed_walk(
            conn,
            task_uuid,
            capability="theory_of_change",
            purpose="toc",
            context={"toc_walk": "check"},
        )
        run_id = seed_component_run(
            conn, task_uuid, walk.walk_id, "toc_summarise", trace_id=trace_id
        )
        conn.execute(
            toc_link.update()
            .where(toc_link.c.link_id == uuid.UUID(link_id))
            .values(evidence_sentence=sentence, counted_hash="h1")
        )
        events.append(
            conn,
            task_id=task_uuid,
            run_id=run_id,
            event_type="toc.changed",
            payload={
                "step": "toc_summarise",
                "created": [],
                "before": [{"table": "toc_link", "row": {"link_id": link_id}}],
            },
        )
    return walk.walk_id


def _seed_toc_link(engine: Engine, client: Any, owner: Any) -> dict[str, Any]:
    """Give a theory two links: one that a check gave evidence, and one with none."""
    task_id = create_task(client, owner, capability="theory_of_change")
    stamp = {"task_id": uuid.UUID(task_id), "created_at": now(), "updated_at": now()}
    boxes = [uuid.uuid4(), uuid.uuid4(), uuid.uuid4()]
    links = [uuid.uuid4(), uuid.uuid4()]
    with engine.begin() as conn:
        for box_id in boxes:
            conn.execute(
                toc_box.insert().values(
                    box_id=box_id,
                    layer="input",
                    text="A box",
                    result_criteria=[],
                    origin="drafted",
                    **stamp,
                )
            )
        for link_id, target in zip(links, boxes[1:], strict=True):
            conn.execute(
                toc_link.insert().values(
                    link_id=link_id,
                    source_box_id=boxes[0],
                    target_box_id=target,
                    if_text="if",
                    for_text="for",
                    then_text="then",
                    because_text="because",
                    origin="drafted",
                    **stamp,
                )
            )
    checked = str(links[0])
    walk_id = _summarise(engine, task_id, checked, "It holds.", "trace-summarise-1")
    version = evidence_version("It holds.", "h1")
    return {
        "task_id": task_id,
        "target_id": checked,
        "stored_target_id": f"{checked}:{version}",
        # No check has given this link evidence.
        "not_rateable": str(links[1]),
        "trace_id": "trace-summarise-1",
        "run_id": walk_id,
        "pin": {
            "task_id": task_id,
            "link_id": checked,
            "evidence_version": version,
            "counted_hash": "h1",
            "revision": 1,
        },
        "reason": "verdict_too_strong",
        "foreign_reason": "wrong_number",
    }


def _seed_assessment(engine: Engine, client: Any, owner: Any) -> dict[str, Any]:
    """Give an options task one assessed page, and one assessment that failed."""
    task_id = create_scoping_task(client, owner)
    task_uuid = uuid.UUID(task_id)
    stamp = {"task_id": task_uuid, "created_at": now(), "updated_at": now()}
    ids = {name: uuid.uuid4() for name in ("option", "artefact", "assessed", "failed")}
    with engine.begin() as conn:
        walk = seed_walk(conn, task_uuid)
        seed_component_run(conn, task_uuid, walk.walk_id, "page_write", trace_id="trace-page")
        conn.execute(
            option.insert().values(
                option_id=ids["option"],
                name="A youth guarantee",
                description="A job or training for every young person.",
                design={},
                outcomes=[],
                origin="suggested",
                state="included",
                secondary_lever_types=[],
                **stamp,
            )
        )
        conn.execute(
            artefact.insert().values(
                artefact_id=ids["artefact"],
                task_id=task_uuid,
                capability_run_id=walk.walk_id,
                title="A youth guarantee",
                created_at=now(),
            )
        )
        [page_block] = _seed_blocks(conn, ids["artefact"], ["The page."])
        for generation, (name, state) in enumerate(
            (("assessed", "assessed"), ("failed", "failed")), start=1
        ):
            conn.execute(
                option_assessment.insert().values(
                    option_assessment_id=ids[name],
                    option_id=ids["option"],
                    design_version=1,
                    generation=generation,
                    state=state,
                    failure_reason="It broke." if state == "failed" else None,
                    artefact_id=ids["artefact"],
                    plan_version=1,
                    **stamp,
                )
            )
    return {
        "task_id": task_id,
        "target_id": str(ids["assessed"]),
        "not_rateable": str(ids["failed"]),
        "trace_id": "trace-page",
        "run_id": walk.walk_id,
        "pin": {
            "task_id": task_id,
            "artefact_id": str(ids["artefact"]),
            "generation": 1,
            "design_version": 1,
            "blocks": [{"block_id": page_block, "content_hash": content_hash("The page.")}],
        },
        "reason": "wrong_rating",
        "foreign_reason": "wrong_number",
    }


SURFACE = {
    "chat_answer": "chat_answer",
    "section": "report_section",
    "finding": "findings_row",
    "toc_link": "toc_link_panel",
    "assessment": "scoping_assessment",
    "source": "source_dossier",
}
#: For each type of output: its feature flag, and the function that seeds one.
OUTPUTS: dict[str, tuple[str, Callable[[Engine, Any, Any], dict[str, Any]]]] = {
    "chat_answer": ("rating_chat", _seed_chat_answer),
    "section": ("rating_section", _seed_section),
    "finding": ("rating_finding", _seed_finding),
    "toc_link": ("rating_toc_link", _seed_toc_link),
    "assessment": ("rating_assessment", _seed_assessment),
}


@pytest.mark.parametrize("target_type", OUTPUTS)
def test_a_rating_is_stored_with_its_pin_and_joins_to_the_trace(
    tmp_path: Path, engine: Engine, target_type: str
) -> None:
    """The row says which version the user saw; the score is on the writing step's trace."""
    flag, seed = OUTPUTS[target_type]
    with feedback_client(tmp_path, flag) as (client, owner, other, langfuse):
        seeded = seed(engine, client, owner)
        body = _rating(
            seeded["task_id"],
            target_type,
            seeded["target_id"],
            reasons=[seeded["reason"]],
            note="Not right.",
        )
        response = client.post(URL, headers=owner, json=body)

        assert response.status_code == 201, response.text
        row = _row(engine, response.json()["feedback_event_id"])
        assert (row["surface"], row["kind"]) == (SURFACE[target_type], "rating")
        assert row["target_type"] == target_type
        assert row["target_id"] == seeded.get("stored_target_id", seeded["target_id"])
        assert (row["capability_run_id"], row["trace_id"]) == (seeded["run_id"], seeded["trace_id"])
        assert row["payload"] == {
            "rating": "down",
            **seeded["pin"],
            "reasons": [seeded["reason"]],
            "note": "Not right.",
        }
        [score] = langfuse.scores
        assert (score["name"], score["value"]) == ("rating", -1.0)
        assert (score["trace_id"], score["comment"]) == (seeded["trace_id"], "Not right.")
        assert score.get("observation_id") == seeded.get("observation_id")
        assert score["metadata"]["target_type"] == target_type
        assert score["metadata"]["reasons"] == [seeded["reason"]]
        # The list finds the rating, with or without a run.
        params = {"task_id": seeded["task_id"], "kind": "rating"}
        listing = client.get(URL, headers=owner, params=params).json()["data"]
        assert [record["feedback_event_id"] for record in listing] == [
            response.json()["feedback_event_id"]
        ]
        # A user with no access to the task is refused.
        assert client.post(URL, headers=other, json=body).status_code == 404


@pytest.mark.parametrize("target_type", OUTPUTS)
def test_a_rating_is_refused_when_it_breaks_the_rules_of_its_output(
    tmp_path: Path, engine: Engine, target_type: str
) -> None:
    """A foreign reason, a reason with a thumbs-up, and a thing that takes no rating."""
    flag, seed = OUTPUTS[target_type]
    with feedback_client(tmp_path, flag) as (client, owner, _other, _langfuse):
        seeded = seed(engine, client, owner)

        def status(target_id: str = seeded["target_id"], **overrides: Any) -> int:
            body = _rating(seeded["task_id"], target_type, target_id, **overrides)
            return int(client.post(URL, headers=owner, json=body).status_code)

        assert status(reasons=[seeded["foreign_reason"]]) == 422
        assert status(rating="up", reasons=[seeded["reason"]]) == 422
        assert status(surface="report_claim_sidebar") == 422
        assert status(seeded["not_rateable"]) == 404
        assert status(str(uuid.uuid4())) == 404
        assert status(rating="up") == 201


@pytest.mark.parametrize("target_type", OUTPUTS)
def test_a_rating_is_off_without_the_flag_of_its_output(
    tmp_path: Path, engine: Engine, target_type: str
) -> None:
    """Each type of output has its own flag: the flags of the others do not open it."""
    flag, seed = OUTPUTS[target_type]
    others = {"claim_flag"} | {other for other, _ in OUTPUTS.values()} - {flag}
    with feedback_client(tmp_path, *others) as (client, owner, _other, _langfuse):
        seeded = seed(engine, client, owner)
        body = _rating(seeded["task_id"], target_type, seeded["target_id"])

        assert client.post(URL, headers=owner, json=body).status_code == 404


def test_a_section_of_a_comparison_report_takes_a_rating_and_a_baseline_does_not(
    tmp_path: Path, engine: Engine
) -> None:
    """Options scoping: the trace is the ``scoping_report`` step's. A baseline is refused."""
    with feedback_client(tmp_path, "rating_section") as (client, owner, _other, _langfuse):
        task_id = create_scoping_task(client, owner)
        task_uuid = uuid.UUID(task_id)
        ids = {"baseline": uuid.uuid4(), "report": uuid.uuid4()}
        blocks = {}
        with engine.begin() as conn:
            for name, component in (("baseline", "baseline_write"), ("report", "scoping_report")):
                walk = seed_walk(conn, task_uuid)
                seed_component_run(
                    conn, task_uuid, walk.walk_id, component, trace_id=f"trace-{component}"
                )
                conn.execute(
                    artefact.insert().values(
                        artefact_id=ids[name],
                        task_id=task_uuid,
                        capability_run_id=walk.walk_id,
                        title=name,
                        created_at=now(),
                    )
                )
                [blocks[name]] = _seed_blocks(conn, ids[name], [f"The {name}."])
            conn.execute(
                scoping_report.insert().values(
                    scoping_report_id=uuid.uuid4(),
                    task_id=task_uuid,
                    generation=1,
                    covers=[],
                    artefact_id=ids["report"],
                    sections=[{"key": "trade_offs", "block_id": blocks["report"]}],
                    capability_run_id=walk.walk_id,
                    created_at=now(),
                )
            )

        rated = client.post(URL, headers=owner, json=_rating(task_id, "section", blocks["report"]))
        baseline = client.post(
            URL, headers=owner, json=_rating(task_id, "section", blocks["baseline"])
        )

        assert rated.status_code == 201, rated.text
        row = _row(engine, rated.json()["feedback_event_id"])
        assert row["trace_id"] == "trace-scoping_report"
        assert row["payload"]["section_key"] == "trade_offs"
        assert row["payload"]["blocks"] == [
            {"block_id": blocks["report"], "content_hash": content_hash("The report.")}
        ]
        assert baseline.status_code == 404


def test_a_rating_of_a_links_old_evidence_survives_a_new_check(
    tmp_path: Path, engine: Engine
) -> None:
    """After a new check the old rating is still a label, and the link reads as not rated."""
    with feedback_client(tmp_path, "rating_toc_link") as (client, owner, _other, langfuse):
        seeded = _seed_toc_link(engine, client, owner)
        task_id, link_id = seeded["task_id"], seeded["target_id"]
        toc_url = f"/api/v1/tasks/{task_id}/toc"

        def shown_version() -> str:
            links = client.get(toc_url, headers=owner).json()["links"]
            [link] = [link for link in links if link["link_id"] == link_id]
            return f"{link_id}:{link['evidence_version']}"

        def rated_targets() -> list[str]:
            params = {"task_id": task_id, "kind": "rating"}
            listing = client.get(URL, headers=owner, params=params).json()["data"]
            return [record["target_id"] for record in listing]

        old = client.post(URL, headers=owner, json=_rating(task_id, "toc_link", link_id)).json()
        assert rated_targets() == [shown_version()]

        _summarise(engine, task_id, link_id, "It holds less.", "trace-summarise-2")

        # The link that the page shows now has no rating of the caller.
        assert shown_version() not in rated_targets()
        # The old rating is active, on the old trace, and its score was not deleted.
        assert _row(engine, old["feedback_event_id"])["retracted_at"] is None
        assert langfuse.score_api.deleted == []

        new = client.post(
            URL, headers=owner, json=_rating(task_id, "toc_link", link_id, rating="up")
        ).json()
        assert _row(engine, new["feedback_event_id"])["trace_id"] == "trace-summarise-2"
        assert _row(engine, old["feedback_event_id"])["retracted_at"] is None
        assert [score["trace_id"] for score in langfuse.scores] == [
            "trace-summarise-1",
            "trace-summarise-2",
        ]
        with engine.connect() as conn:
            active = conn.execute(
                feedback_event.select().where(
                    feedback_event.c.target_type == "toc_link",
                    feedback_event.c.retracted_at.is_(None),
                    feedback_event.c.payload["link_id"].astext == link_id,
                )
            ).all()
        assert len(active) == 2


def _write_toc_report(engine: Engine, task_id: str, summary: str, trace_id: str) -> None:
    """Store a theory-of-change report as the report step of one check does."""
    task_uuid = uuid.UUID(task_id)
    with engine.begin() as conn:
        walk = seed_walk(
            conn,
            task_uuid,
            capability="theory_of_change",
            purpose="toc",
            context={"toc_walk": "check"},
        )
        run_id = seed_component_run(conn, task_uuid, walk.walk_id, "toc_report", trace_id=trace_id)
        events.append(
            conn,
            task_id=task_uuid,
            run_id=run_id,
            event_type="component.completed",
            payload={"component": "toc_report", "report": {"summary": summary}},
        )


def test_a_section_of_a_theory_of_change_report_takes_a_rating(
    tmp_path: Path, engine: Engine
) -> None:
    """The stored id names the section and the report version; a new check starts again."""
    with feedback_client(tmp_path, "rating_section") as (client, owner, _other, _langfuse):
        task_id = create_task(client, owner, capability="theory_of_change")
        body = {
            **_rating(task_id, "section", task_id),
            "target_type": "toc_section",
            "section_key": "pathways",
        }
        # No check has written a report.
        assert client.post(URL, headers=owner, json=body).status_code == 404
        _write_toc_report(engine, task_id, "First.", "trace-report-1")

        first = client.post(URL, headers=owner, json=body)

        assert first.status_code == 201, first.text
        row = _row(engine, first.json()["feedback_event_id"])
        assert row["target_type"] == "toc_section"
        assert row["trace_id"] == "trace-report-1"
        assert row["payload"]["section_key"] == "pathways"
        assert row["target_id"] == f"{task_id}:pathways:{row['payload']['report_version']}"
        # A section key is needed, and it belongs to this output only.
        without = {key: value for key, value in body.items() if key != "section_key"}
        assert client.post(URL, headers=owner, json=without).status_code == 422
        # A new report is a new output: its rating does not replace the old one.
        _write_toc_report(engine, task_id, "Second.", "trace-report-2")
        second = client.post(URL, headers=owner, json=body).json()
        assert second["feedback_event_id"] != first.json()["feedback_event_id"]


def test_a_rating_of_a_source_is_stored_with_no_trace_and_no_score(
    tmp_path: Path, engine: Engine
) -> None:
    """A source's pane has no one trace: the row names the document, and no score is sent."""
    with feedback_client(tmp_path, "rating_source") as (client, owner, other, langfuse):
        task_id = create_task(client, owner)
        with engine.begin() as conn:
            _snapshot_id, source_id = seed_source(conn, uuid.UUID(task_id), DOCUMENT)

        def body(target_id: str = str(source_id), **overrides: Any) -> dict[str, Any]:
            return _rating(task_id, "source", target_id, **overrides)

        response = client.post(URL, headers=owner, json=body(reasons=["wrong_strength"]))

        assert response.status_code == 201, response.text
        row = _row(engine, response.json()["feedback_event_id"])
        assert (row["surface"], row["target_type"]) == ("source_dossier", "source")
        assert row["target_id"] == str(source_id)
        assert (row["capability_run_id"], row["trace_id"]) == (None, None)
        assert row["payload"] == {
            "rating": "down",
            "task_id": task_id,
            "document": DOCUMENT,
            "reasons": ["wrong_strength"],
        }
        assert langfuse.scores == []
        # The list finds the rating, though it has no run.
        listing = client.get(URL, headers=owner, params={"task_id": task_id, "kind": "rating"})
        assert [record["target_id"] for record in listing.json()["data"]] == [str(source_id)]
        # The rules of the output, and a user with no access to the task.
        foreign = body(reasons=["wrong_number"])
        assert client.post(URL, headers=owner, json=foreign).status_code == 422
        assert client.post(URL, headers=owner, json=body(str(uuid.uuid4()))).status_code == 404
        assert client.post(URL, headers=other, json=body()).status_code == 404
    with feedback_client(tmp_path, "rating_section") as (client, owner, _other, _langfuse):
        assert client.post(URL, headers=owner, json=body()).status_code == 404
