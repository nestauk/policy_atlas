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

from policy_atlas.core.hashing import content_hash
from policy_atlas.core.schema import (
    artefact,
    block,
    chat_turn,
    conversation,
    scoping_report,
    synthesis_result,
)
from tests.api.resource_support import create_scoping_task, create_task
from tests.api.test_feedback import URL, _row, feedback_client
from tests.feedback_support import (
    remove_tasks_and_feedback,  # noqa: F401 — autouse
    seed_component_run,
)
from tests.helpers import now, seed_walk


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
        first, second, other, loose = _seed_blocks(conn, artefact_id, ["One.", "Two.", "Three.", "Four."])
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


SURFACE = {"chat_answer": "chat_answer", "section": "report_section"}
#: For each type of output: its feature flag, and the function that seeds one.
OUTPUTS: dict[str, tuple[str, Callable[[Engine, Any, Any], dict[str, Any]]]] = {
    "chat_answer": ("rating_chat", _seed_chat_answer),
    "section": ("rating_section", _seed_section),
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
            return client.post(URL, headers=owner, json=body).status_code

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
