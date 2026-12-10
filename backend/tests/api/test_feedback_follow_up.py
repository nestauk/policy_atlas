"""In-app feedback routes: the three-week follow-up ("Did you use this in your work?").

The read of the due follow-ups, the mark that one was shown, and the
``use_outcome`` kind. A test moves an output into the past by its stored
"completed" time; no test changes the clock.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine

from policy_atlas.api.identity import provision_user
from policy_atlas.core.schema import (
    app_user,
    artefact,
    follow_up_shown,
    organisation,
    synthesis_result,
    task,
)
from tests.api.org_support import make_org
from tests.api.resource_support import create_scoping_task, create_task
from tests.api.test_feedback import URL, Headers, _row, feedback_client
from tests.api.test_feedback_use_intent_capabilities import _seed_check, _seed_scoping
from tests.feedback_support import (
    remove_tasks_and_feedback,  # noqa: F401 — autouse
    seed_component_run,
)
from tests.helpers import now, seed_walk

FOLLOW_UPS = f"{URL}/follow-ups"
SHOWN = f"{FOLLOW_UPS}/shown"
#: A release date before every seeded output.
RELEASED = {"follow_up_release_date": date(2020, 1, 1)}
MINUTES_IN_A_DAY = 24 * 60


def _seed_search(engine: Engine, task_id: str, *, age_days: int) -> str:
    """Give an Evidence search task one report that was completed ``age_days`` ago.

    Returns:
        The ``artefact_id`` of the report.
    """
    task_uuid = uuid.UUID(task_id)
    artefact_id = uuid.uuid4()
    completed = now() - timedelta(days=age_days)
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
                created_at=completed,
            )
        )
        conn.execute(
            synthesis_result.insert().values(
                synthesis_result_id=uuid.uuid4(),
                task_id=task_uuid,
                evidence_scope_id=walk.scope_id,
                run_id=run_id,
                artefact_id=artefact_id,
                synthesis_provenance={},
                blocks=[],
                counts={},
                flags={},
                created_at=completed,
            )
        )
    return str(artefact_id)


def _outcome(
    task_id: str, use_outcome: str, artefact_id: str | None = None, **overrides: Any
) -> dict[str, Any]:
    """Build a follow-up answer. A theory of change has no ``artefact_id``."""
    body = {
        "kind": "use_outcome",
        "surface": "tasks_list_follow_up",
        "task_id": task_id,
        "use_outcome": use_outcome,
        **overrides,
    }
    if artefact_id is not None:
        body["artefact_id"] = artefact_id
    return body


def _due(client: TestClient, headers: Headers, **params: str) -> list[dict[str, Any]]:
    """Read the caller's due follow-ups."""
    response = client.get(FOLLOW_UPS, headers=headers, params=params)
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()["data"]
    return rows


def _subject(headers: Headers) -> str:
    """Read the user id (the token's ``sub``) from bearer headers."""
    payload = headers["Authorization"].split(".")[1]
    subject: str = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["sub"]
    return subject


@pytest.mark.parametrize(("age_days", "due"), [(20, False), (21, True), (59, True), (60, False)])
def test_a_follow_up_is_due_from_21_days_until_60_days(
    tmp_path: Path, engine: Engine, age_days: int, due: bool
) -> None:
    """The list and the submit use one rule: not due at 20 days, due at 21, not due at 60."""
    with feedback_client(tmp_path, "use_follow_up", **RELEASED) as (client, owner, _other, _lf):
        task_id = create_task(client, owner, name="School meals")
        artefact_id = _seed_search(engine, task_id, age_days=age_days)

        listed = _due(client, owner)
        answer = client.post(URL, headers=owner, json=_outcome(task_id, "as_is", artefact_id))

    assert [row["target_id"] for row in listed] == ([artefact_id] if due else [])
    assert answer.status_code == (201 if due else 404), answer.text
    if due:
        assert listed[0] == {
            "task_id": task_id,
            "task_name": "School meals",
            "capability": "evidence_search",
            "target_type": "report",
            "target_id": artefact_id,
            "completed_at": listed[0]["completed_at"],
            "outcome_event_id": None,
        }


@pytest.mark.parametrize("release_date", [None, date.today()])
def test_an_output_from_before_the_release_date_is_never_due(
    tmp_path: Path, engine: Engine, release_date: date | None
) -> None:
    """With no release date nothing is due. An output older than the date is not due."""
    settings = {"follow_up_release_date": release_date}
    with feedback_client(tmp_path, "use_follow_up", **settings) as (client, owner, _other, _lf):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=30)

        assert _due(client, owner) == []
        answer = client.post(URL, headers=owner, json=_outcome(task_id, "no", artefact_id))
        assert answer.status_code == 404


def test_with_no_delay_a_new_output_is_due_at_once(tmp_path: Path, engine: Engine) -> None:
    """Staging sets the delay to 0 to test the question on a new output."""
    settings = {**RELEASED, "follow_up_delay_days": 0}
    with feedback_client(tmp_path, "use_follow_up", **settings) as (client, owner, _other, _lf):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=0)

        assert [row["target_id"] for row in _due(client, owner)] == [artefact_id]


def test_only_the_owner_of_the_task_is_asked(tmp_path: Path, engine: Engine) -> None:
    """A colleague who can read the task sees no follow-up and cannot answer or mark it."""
    with feedback_client(tmp_path, "use_follow_up", **RELEASED) as (client, owner, other, lf):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=30)
        users = [_subject(owner), _subject(other)]
        with engine.begin() as conn:
            org_id = make_org(conn)
            provision_user(conn, users[1])
            conn.execute(
                app_user.update().where(app_user.c.user_id.in_(users)).values(org_id=org_id)
            )
            conn.execute(
                task.update()
                .where(task.c.task_id == uuid.UUID(task_id))
                .values(org_id=org_id, visibility="org")
            )
        try:
            # The colleague can read the task, so only the owner rule refuses them.
            assert client.get(f"/api/v1/tasks/{task_id}", headers=other).status_code == 200

            assert _due(client, other) == []
            assert _due(client, other, task_id=task_id) == []
            answer = client.post(URL, headers=other, json=_outcome(task_id, "as_is", artefact_id))
            assert answer.status_code == 404
            target = {"target_type": "report", "target_id": artefact_id}
            assert client.post(SHOWN, headers=other, json={"targets": [target]}).status_code == 204
            with engine.connect() as conn:
                assert conn.execute(
                    select(follow_up_shown).where(follow_up_shown.c.target_id == artefact_id)
                ).all() == []
            assert lf.scores == []

            assert [row["target_id"] for row in _due(client, owner)] == [artefact_id]
        finally:
            with engine.begin() as conn:
                conn.execute(
                    task.update()
                    .where(task.c.task_id == uuid.UUID(task_id))
                    .values(org_id=None, visibility="private")
                )
                conn.execute(
                    app_user.update().where(app_user.c.user_id.in_(users)).values(org_id=None)
                )
                conn.execute(organisation.delete().where(organisation.c.org_id == org_id))


def test_an_answer_stores_the_first_show_and_the_paired_intent(
    tmp_path: Path, engine: Engine
) -> None:
    """The payload pairs the outcome with the intent; the score is on the intent's trace."""
    flags = ("use_follow_up", "use_intent")
    with feedback_client(tmp_path, *flags, **RELEASED) as (client, owner, _other, langfuse):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=21)
        intent = client.post(
            URL,
            headers=owner,
            json={
                "kind": "use_intent",
                "surface": "report_key_findings",
                "task_id": task_id,
                "artefact_id": artefact_id,
                "use_intent": "with_edits",
                "shown_at": "2026-11-12T09:00:00+00:00",
            },
        )
        assert intent.status_code == 201, intent.text
        # The card showed the question. A second show does not change the stored time.
        target = {"target_type": "report", "target_id": artefact_id}
        assert client.post(SHOWN, headers=owner, json={"targets": [target]}).status_code == 204
        with engine.connect() as conn:
            first_show = conn.execute(
                select(follow_up_shown.c.shown_at).where(follow_up_shown.c.target_id == artefact_id)
            ).scalar_one()
        assert client.post(SHOWN, headers=owner, json={"targets": [target]}).status_code == 204

        body = _outcome(
            task_id, "as_is", artefact_id, how_used=["shared", "background"], note="In a briefing."
        )
        response = client.post(URL, headers=owner, json=body)

        assert response.status_code == 201, response.text
        row = _row(engine, response.json()["feedback_event_id"])
        assert (row["kind"], row["surface"]) == ("use_outcome", "tasks_list_follow_up")
        assert (row["target_type"], row["target_id"]) == ("report", artefact_id)
        assert row["trace_id"] == _row(engine, intent.json()["feedback_event_id"])["trace_id"]
        payload = dict(row["payload"])
        assert payload.pop("answered_at") > payload["shown_at"]
        assert payload == {
            "use_outcome": "as_is",
            "how_used": ["shared", "background"],
            "note": "In a briefing.",
            "shown_at": first_show.isoformat(),
            "days_since_completed": 21,
            "use_intent_event_id": intent.json()["feedback_event_id"],
        }
        score = langfuse.scores[-1]
        assert (score["name"], score["value"], score["trace_id"], score["comment"]) == (
            "use_outcome",
            2.0,
            "trace-synthesise",
            "In a briefing.",
        )


@pytest.mark.parametrize(
    ("answer", "score"), [("no", 0.0), ("not_yet", "not_yet"), ("dismissed", "dismissed")]
)
def test_an_answered_or_dismissed_follow_up_is_not_listed_again(
    tmp_path: Path, engine: Engine, answer: str, score: float | str
) -> None:
    """The list leaves it out. The output page still reads it, and the owner can change it."""
    with feedback_client(tmp_path, "use_follow_up", **RELEASED) as (client, owner, _other, lf):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=25)
        assert len(_due(client, owner)) == 1

        first = client.post(URL, headers=owner, json=_outcome(task_id, answer, artefact_id))

        assert first.status_code == 201, first.text
        first_id = first.json()["feedback_event_id"]
        assert lf.scores[-1]["value"] == score
        # An answer with no show before it stores its own show, and no paired intent.
        payload = _row(engine, first_id)["payload"]
        assert payload["shown_at"] <= payload["answered_at"]
        assert payload["use_intent_event_id"] is None
        assert _due(client, owner) == []
        assert [row["outcome_event_id"] for row in _due(client, owner, task_id=task_id)] == [
            first_id
        ]

        changed = client.post(
            URL,
            headers=owner,
            json=_outcome(task_id, "with_edits", artefact_id, surface="output_follow_up"),
        )

        assert changed.status_code == 201, changed.text
        assert _row(engine, first_id)["retracted_at"] is not None
        stored = client.get(URL, headers=owner, params={"task_id": task_id, "kind": "use_outcome"})
        assert [record["feedback_event_id"] for record in stored.json()["data"]] == [
            changed.json()["feedback_event_id"]
        ]


def test_a_theory_and_an_options_report_have_a_follow_up(tmp_path: Path, engine: Engine) -> None:
    """Each capability has its own target, its own trace and its own "Why not?" reasons."""
    with feedback_client(tmp_path, "use_follow_up", **RELEASED) as (client, owner, _other, lf):
        theory = create_task(client, owner, capability="theory_of_change")
        _seed_check(
            engine, theory, age_minutes=30 * MINUTES_IN_A_DAY, report_trace="trace-toc-report"
        )
        options = create_scoping_task(client, owner)
        seeded = _seed_scoping(engine, options, age_days=25)

        # Newest output first.
        assert [
            (row["capability"], row["target_type"], row["target_id"]) for row in _due(client, owner)
        ] == [
            ("options_scoping", "report", seeded["report"]),
            ("theory_of_change", "task", theory),
        ]

        why_not = ["missing_steps", "no_longer_needed"]
        answer = client.post(URL, headers=owner, json=_outcome(theory, "no", why_not=why_not))
        assert answer.status_code == 201, answer.text
        row = _row(engine, answer.json()["feedback_event_id"])
        assert (row["target_type"], row["target_id"]) == ("task", theory)
        assert (row["trace_id"], row["payload"]["why_not"]) == ("trace-toc-report", why_not)

        # A baseline is not the output of an options task.
        baseline = _outcome(options, "as_is", seeded["baseline"])
        assert client.post(URL, headers=owner, json=baseline).status_code == 404
        why_not = ["missing_options", "used_another_source"]
        answer = client.post(
            URL, headers=owner, json=_outcome(options, "no", seeded["report"], why_not=why_not)
        )
        assert answer.status_code == 201, answer.text
        row = _row(engine, answer.json()["feedback_event_id"])
        assert (row["target_type"], row["target_id"]) == ("report", seeded["report"])
        assert row["trace_id"] == "trace-scoping_report"
        assert len(lf.scores) == 2


def test_a_field_that_does_not_fit_the_answer_or_the_task_is_refused(
    tmp_path: Path, engine: Engine
) -> None:
    """Chips of the other answer and a reason of another capability are a 422."""
    with feedback_client(tmp_path, "use_follow_up", **RELEASED) as (client, owner, _other, lf):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=25)
        theory = create_task(client, owner, capability="theory_of_change")
        _seed_check(engine, theory, age_minutes=25 * MINUTES_IN_A_DAY, report_trace="trace-report")
        refused = {
            422: [
                _outcome(task_id, "no", artefact_id, how_used=["shared"]),
                _outcome(task_id, "as_is", artefact_id, why_not=["length"]),
                _outcome(task_id, "not_yet", artefact_id, why_not=["no_longer_needed"]),
                # A reason of a theory of change, on an Evidence search report.
                _outcome(task_id, "no", artefact_id, why_not=["missing_steps"]),
                _outcome(theory, "no", why_not=["length"]),
            ],
            404: [
                # A theory has no report id; a report answer needs the report's id.
                _outcome(theory, "no", artefact_id),
                _outcome(task_id, "no"),
            ],
        }

        for status, bodies in refused.items():
            for body in bodies:
                response = client.post(URL, headers=owner, json=body)
                assert response.status_code == status, (body, response.text)
        assert lf.scores == []
        assert len(_due(client, owner)) == 2


def test_only_the_latest_output_of_a_task_has_a_follow_up(tmp_path: Path, engine: Engine) -> None:
    """A newer report that is not yet due hides the due follow-up of the report before it."""
    with feedback_client(tmp_path, "use_follow_up", **RELEASED) as (client, owner, _other, _lf):
        task_id = create_task(client, owner)
        old_report = _seed_search(engine, task_id, age_days=30)
        assert [row["target_id"] for row in _due(client, owner)] == [old_report]

        _seed_search(engine, task_id, age_days=5)

        assert _due(client, owner) == []
        answer = client.post(URL, headers=owner, json=_outcome(task_id, "as_is", old_report))
        assert answer.status_code == 404


def test_an_archived_task_has_no_follow_up(tmp_path: Path, engine: Engine) -> None:
    """The owner archived the task: nothing is asked and an answer is refused."""
    with feedback_client(tmp_path, "use_follow_up", **RELEASED) as (client, owner, _other, _lf):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=30)
        assert len(_due(client, owner)) == 1

        assert client.post(f"/api/v1/tasks/{task_id}/archive", headers=owner).status_code == 200

        assert _due(client, owner) == []
        assert _due(client, owner, task_id=task_id) == []
        answer = client.post(URL, headers=owner, json=_outcome(task_id, "as_is", artefact_id))
        assert answer.status_code == 404


def test_with_the_flag_off_the_follow_up_is_a_404(tmp_path: Path, engine: Engine) -> None:
    """The read, the mark and the kind are all absent. Another flag does not turn them on."""
    with feedback_client(tmp_path, "use_intent", **RELEASED) as (client, owner, _other, _lf):
        task_id = create_task(client, owner)
        artefact_id = _seed_search(engine, task_id, age_days=30)
        target = {"target_type": "report", "target_id": artefact_id}

        responses = [
            client.get(FOLLOW_UPS, headers=owner),
            client.get(FOLLOW_UPS, headers=owner, params={"task_id": task_id}),
            client.post(SHOWN, headers=owner, json={"targets": [target]}),
            client.post(URL, headers=owner, json=_outcome(task_id, "as_is", artefact_id)),
            client.get(URL, headers=owner, params={"task_id": task_id, "kind": "use_outcome"}),
        ]

        assert [response.status_code for response in responses] == [404] * 5
