"""The longlist read models and routes (task 045 Phase 6.1, S12; deliverable 11).

The contract's API bullet and its records bullet: the two GETs are org-scoped
reads in the ADR 0033 style and public-readable like the artefact; a link
grants no read of options; 404 before a longlist exists; the list's fields
match the stored rows; the card carries every section's data ("checked at
assessment", the in-scope check, the uncollapsed documents with inherited
labels through the resolver) and never the words "how sure"; a user
exclusion carries its reason, is reversible and survives a rebuild's
constrain; *add* proposes a design, mints *added by you* and opens a child
walk with no parent; the three buttons are ``run_active`` while a parentless
walk runs and 422 on an Evidence search task, and each writes one History
event as the user's turn.

The longlist is built by the real component and constrain on scripted
backends (``tests/options_scoping/test_longlist.py``'s fixture), committed so
the application's own connections see it.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.contract import OptionDocumentOut
from policy_atlas.api.deps import get_agent_backend, get_runner_backends
from policy_atlas.api.read_models import repository
from policy_atlas.core import events
from policy_atlas.core.schema import (
    capability_run,
    evidence_scope,
    longlist_result,
    model_job,
    option,
    option_membership,
    option_relation,
    runs,
    source_classification_result,
    task,
    task_link,
    task_plan,
    task_source_snapshot,
)
from policy_atlas.options_scoping.constrain.constrain import (
    constrain_scope,
)
from policy_atlas.options_scoping.constrain.constrain_prompt import ConstrainResponse
from policy_atlas.options_scoping.context import ScopeContext
from policy_atlas.options_scoping.option_profile.lever_types import LEVER_TYPES, TAXONOMY_VERSION
from policy_atlas.options_scoping.scoping_backend import StubLonglistBackend
from policy_atlas.runtime.agent_backend import StubAgentBackend
from policy_atlas.runtime.option_design_prompt import OptionDesignWire
from policy_atlas.runtime.scoping_plan import (
    CHECKED_AT_BY_KIND,
    PROFILE_LINE_KEYS,
    ScopingConstraint,
    ScopingPlan,
)
from policy_atlas.runtime.step_io import StepIO
from tests.api.org_support import (
    Principal,
    make_org,
    make_task,
    ops_enrol,
    seeded,
    tenancy_client,
)
from tests.api.resource_support import (  # noqa: F401 — autouse teardown
    api_client,
    create_task,
    end_walks,
    remove_committed_tasks_after_walks,
)
from tests.api.test_longlist_start import queued_runs
from tests.helpers import now, seed_run, seed_walk
from tests.options_scoping.test_longlist import (
    RCT,
    _current_fingerprint,
    _discovered,
    _extraction,
    _linked_deep_task,
    _record_under,
    _rollup_of,
    _Scripted,
    _Walk,
)
from tests.options_scoping.test_option_profile import _profile
from tests.runtime.test_baseline_gate import scoping_plan
from tests.runtime.test_runner import _runner_backends

# --- the fixture -------------------------------------------------------------------

REQUIREMENT = "Delivered through Jobcentres"
PREFERENCE = "Low cost to run"
RESTRICTION = "Published since 2020"


def _plan() -> ScopingPlan:
    """A plan with a requirement, a preference and a year restriction."""
    base = scoping_plan()
    extra = [
        ScopingConstraint(
            text=REQUIREMENT,
            kind="boundary",
            origin="your_call",
            checked_at=CHECKED_AT_BY_KIND["boundary"],
        ),
        ScopingConstraint(
            text=PREFERENCE,
            kind="preference",
            origin="your_call",
            checked_at=CHECKED_AT_BY_KIND["preference"],
        ),
        ScopingConstraint(
            text=RESTRICTION,
            kind="evidence_restriction",
            origin="your_call",
            checked_at=CHECKED_AT_BY_KIND["evidence_restriction"],
            published_after="2020-01-01",
        ),
    ]
    return base.model_copy(update={"constraints": [*base.constraints, *extra]})


@dataclass
class _Built:
    task_id: uuid.UUID
    walk_id: uuid.UUID
    scope_id: uuid.UUID
    run_id: uuid.UUID
    source_task_id: uuid.UUID
    options: dict[str, uuid.UUID]


class _Breaks(StubLonglistBackend):
    """The stub's constrain, with the first requirement broken for some options."""

    def __init__(self, breaking: set[uuid.UUID]) -> None:
        super().__init__()
        self.breaking = {str(option_id) for option_id in breaking}

    def constrain(
        self,
        *,
        plan: dict[str, object],
        baseline: str,
        requirements: list[dict[str, str]],
        preferences: list[dict[str, str]],
        options: list[dict[str, object]],
    ) -> tuple[ConstrainResponse, Any]:
        response, usage = super().constrain(
            plan=plan,
            baseline=baseline,
            requirements=requirements,
            preferences=preferences,
            options=options,
        )
        for wire in response.options:
            if wire.option_id in self.breaking:
                wire.judgements[0] = wire.judgements[0].model_copy(
                    update={"verdict": "breaks", "reason": "It is not run through Jobcentres."}
                )
        return response, usage


def _constrain(engine: Engine, built: _Built, backend: StubLonglistBackend) -> None:
    """Run the walk's constrain step again (a rebuild's last step)."""
    with engine.begin() as conn:
        run_id = seed_run(conn, built.task_id, capability_run_id=built.walk_id)
        constrain_scope(
            StepIO.over_connection(conn, task_id=built.task_id, run_id=run_id),
            task_id=built.task_id,
            run_id=run_id,
            context=ScopeContext(scope_id=built.scope_id, intent="", context={}),
            backend=backend,
        )


def _inherit_label(conn: Connection, *, target: _Walk, source_task_id: uuid.UUID) -> uuid.UUID:
    """The target holds the linked task's document (inherit copied it); the source classified it.

    Returns:
        The target's own ``task_source_snapshot`` row for the document.
    """
    source_tss = conn.execute(
        select(task_source_snapshot).where(task_source_snapshot.c.task_id == source_task_id)
    ).one()
    source_walk = conn.execute(
        select(capability_run).where(capability_run.c.task_id == source_task_id)
    ).one()
    source_run = conn.execute(
        select(runs.c.run_id).where(runs.c.task_id == source_task_id)
    ).scalar_one()
    conn.execute(
        source_classification_result.insert().values(
            source_classification_result_id=uuid.uuid4(),
            evidence_scope_id=source_walk.evidence_scope_id,
            task_source_snapshot_id=source_tss.task_source_snapshot_id,
            task_id=source_task_id,
            classified_by_run_id=source_run,
            primary_evidence_type=RCT,
            classified_at=now(),
        )
    )
    own = uuid.uuid4()
    conn.execute(
        task_source_snapshot.insert().values(
            task_source_snapshot_id=own,
            task_id=target.task_id,
            source_snapshot_id=source_tss.source_snapshot_id,
            origin="acquired",
            run_id=None,
            ingested_at=now(),
        )
    )
    return own


def _build(
    engine: Engine, *, owner: str, org_id: uuid.UUID | None = None, linked: bool = True
) -> _Built:
    """A built, constrained longlist on a finished longlist walk, owned by ``owner``.

    ``linked=False`` leaves out the linked Evidence search task (an option
    search's walk would otherwise screen the snapshot the two tasks share,
    which the teardown cannot then remove).
    """
    with engine.begin() as conn:
        walk = _Walk(conn, _plan())
        guarantee = walk.option("Youth guarantee", origin="added_by_you")
        uk = walk.doc(
            {"title": "UK guarantee evaluation", "doi": "10.1/uk", "publication_year": 2022}
        )
        preprint = walk.doc(
            {
                "title": "UK guarantee preprint",
                "doi": "https://doi.org/10.1/UK",
                "publication_year": 2022,
            }
        )
        old = walk.doc({"title": "An old Danish study", "publication_year": 2010})
        # Both DOI twins are rated: coverage reads the first twin's labels.
        walk.classify(uk, RCT, 4)
        walk.classify(preprint, RCT, 4)
        walk.record(
            uk,
            "youth guarantee",
            study_geography="England",
            study_country="United Kingdom",
            setting="Jobcentres",
            unit="16 to 24 year olds",
            outcome="employment",
        )
        walk.record(
            preprint,
            "youth guarantee flagged",
            study_geography="United Kingdom",
            study_country="United Kingdom",
        )
        walk.record(
            old,
            "mentoring",
            role="described",
            study_geography="Denmark",
            study_country="Denmark",
        )
        walk.record(
            uk, "guarantee package", is_bundle=True, components=["Youth guarantee", "mentoring"]
        )
        walk.rollup(walk.scope_id, [uk, preprint, old])
        source_task_id = walk.task_id
        if linked:
            source_task_id = _linked_deep_task(conn, walk, "youth guarantee")
            _inherit_label(conn, target=walk, source_task_id=source_task_id)
        backend = _Scripted(
            discovered=[_discovered("Mentoring"), _discovered("Guarantee package")],
            routes={
                "youth guarantee": ("Youth guarantee", False),
                "youth guarantee flagged": ("Youth guarantee", True),
                "mentoring": ("Mentoring", False),
                "guarantee package": ("Guarantee package", False),
            },
            typings={
                "Mentoring": {
                    "primary_lever_type": None,
                    "secondary_lever_types": [],
                    "none_fits_reason": "Mentoring is delivered by volunteers.",
                }
            },
        )
        run_id, _ = walk.build(backend)
        # The walk's next step types the options (task 046, S20).
        _profile(walk, backend)
        # The longlist mints no package (task 046, item 4); ``part_of`` rows
        # are the user's, so the fixture writes the package's two as a user.
        by_name = {
            row.name: row.option_id
            for row in conn.execute(select(option).where(option.c.task_id == walk.task_id))
        }
        for part in ("Mentoring", "Youth guarantee"):
            conn.execute(
                option_relation.insert().values(
                    relation_id=uuid.uuid4(),
                    task_id=walk.task_id,
                    from_option_id=by_name[part],
                    to_option_id=by_name["Guarantee package"],
                    kind="part_of",
                    created_by="user",
                    created_at=now(),
                )
            )
        conn.execute(
            capability_run.update()
            .where(capability_run.c.capability_run_id == walk.walk_id)
            .values(status="succeeded", ended_at=now())
        )
        conn.execute(
            update(task)
            .where(task.c.task_id == walk.task_id)
            .values(owner_user_id=owner, org_id=org_id, visibility="org" if org_id else "private")
        )
        options = {
            row.name: row.option_id
            for row in conn.execute(select(option).where(option.c.task_id == walk.task_id))
        }
        assert options["Youth guarantee"] == guarantee
    built = _Built(
        task_id=walk.task_id,
        walk_id=walk.walk_id,
        scope_id=walk.scope_id,
        run_id=run_id,
        source_task_id=source_task_id,
        options=options,
    )
    _constrain(engine, built, StubLonglistBackend())
    return built


def _org_build(
    engine: Engine, owner: Principal, colleague: Principal, *, linked: bool = True
) -> _Built:
    with seeded(engine) as conn:
        org_id = make_org(conn)
        ops_enrol(conn, user_id=owner.user_id, org_id=org_id, display_name="Owner")
        ops_enrol(conn, user_id=colleague.user_id, org_id=org_id, display_name="Colleague")
    return _build(engine, owner=owner.user_id, org_id=org_id, linked=linked)


def _longlist(client: TestClient, task_id: uuid.UUID, headers: dict[str, str] | None) -> Any:
    return client.get(f"/api/v1/tasks/{task_id}/longlist", headers=headers)


def _card(client: TestClient, built: _Built, name: str, headers: dict[str, str] | None) -> Any:
    return client.get(
        f"/api/v1/tasks/{built.task_id}/options/{built.options[name]}", headers=headers
    )


# --- reads: tenancy, public, links ---------------------------------------------------


def test_the_reads_are_org_scoped_and_public_like_the_artefact(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, stranger)):
        built = _org_build(engine, owner, colleague)
        for caller in (owner, colleague):
            assert _longlist(client, built.task_id, caller.headers).status_code == 200
            assert _card(client, built, "Mentoring", caller.headers).status_code == 200
        absent = client.get(f"/api/v1/tasks/{uuid.uuid4()}/longlist", headers=stranger.headers)
        hidden = _longlist(client, built.task_id, stranger.headers)
        assert hidden.status_code == absent.status_code == 404
        assert hidden.content == absent.content
        assert _card(client, built, "Mentoring", stranger.headers).status_code == 404
        assert _longlist(client, built.task_id, None).status_code == 404

        shared = client.patch(
            f"/api/v1/tasks/{built.task_id}", headers=owner.headers, json={"is_public": True}
        )
        assert shared.status_code == 200, shared.text
        for headers in (None, stranger.headers):
            assert _longlist(client, built.task_id, headers).status_code == 200
            assert _card(client, built, "Mentoring", headers).status_code == 200
        # Public read is a read: the buttons stay the owner's.
        refused = client.post(
            f"/api/v1/tasks/{built.task_id}/options/{built.options['Mentoring']}/exclude",
            headers=stranger.headers,
            json={"reason": "Not mine to decide."},
        )
        assert refused.status_code == 404
        colleague_refused = client.post(
            f"/api/v1/tasks/{built.task_id}/options/{built.options['Mentoring']}/exclude",
            headers=colleague.headers,
            json={"reason": "Not mine to decide."},
        )
        assert colleague_refused.status_code == 403


def test_a_link_grants_no_read_of_the_targets_options(engine: Engine, tmp_path: Path) -> None:
    """A user who can read the linked source task only is refused the target's longlist."""
    with tenancy_client(tmp_path) as (client, (owner, colleague, source_owner)):
        built = _org_build(engine, owner, colleague)
        with engine.begin() as conn:
            conn.execute(
                update(task)
                .where(task.c.task_id == built.source_task_id)
                .values(owner_user_id=source_owner.user_id)
            )
        source = client.get(f"/api/v1/tasks/{built.source_task_id}", headers=source_owner.headers)
        assert source.status_code == 200
        assert _longlist(client, built.task_id, source_owner.headers).status_code == 404
        assert _card(client, built, "Youth guarantee", source_owner.headers).status_code == 404


def test_no_longlist_is_a_404_and_an_unknown_option_too(engine: Engine, tmp_path: Path) -> None:
    with api_client(tmp_path) as (client, owner, _other):
        task_id = create_task(client, owner)
        assert client.get(f"/api/v1/tasks/{task_id}/longlist", headers=owner).status_code == 404
        unknown = client.get(f"/api/v1/tasks/{task_id}/options/{uuid.uuid4()}", headers=owner)
        assert unknown.status_code == 404


# --- the options read (task 058, N22) ------------------------------------------------


def _options(client: TestClient, task_id: uuid.UUID, headers: dict[str, str] | None) -> Any:
    return client.get(f"/api/v1/tasks/{task_id}/options", headers=headers)


def _statuses(client: TestClient, task_id: uuid.UUID, headers: dict[str, str]) -> list[Any]:
    response = _options(client, task_id, headers)
    assert response.status_code == 200, response.text
    return [(row["name"], row["search_status"], row["found"]) for row in response.json()["options"]]


def _suggested(conn: Connection, task_id: uuid.UUID, name: str, minutes: int) -> uuid.UUID:
    """One suggested option row, as the suggest stage writes it, ``minutes`` apart."""
    option_id = uuid.uuid4()
    moment = now()
    conn.execute(
        option.insert().values(
            option_id=option_id,
            task_id=task_id,
            name=name,
            description=f"{name}, as suggested.",
            design={"name": name, "description": f"{name}, as suggested."},
            outcomes=["the NEET rate"],
            origin="suggested",
            state="included",
            secondary_lever_types=[],
            created_at=moment + timedelta(minutes=minutes),
            updated_at=moment,
        )
    )
    return option_id


def _child(
    engine: Engine, task_id: uuid.UUID, parent: uuid.UUID, option_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    """A running option search for ``option_id`` under ``parent``, with one component run."""
    with engine.begin() as conn:
        seeded_walk = seed_walk(
            conn,
            task_id,
            purpose="targeted",
            status="running",
            parent=parent,
            context={"option_id": str(option_id)},
            with_run=True,
        )
    assert seeded_walk.run_id is not None
    return seeded_walk.walk_id, seeded_walk.run_id


def _acquired(engine: Engine, task_id: uuid.UUID, run_id: uuid.UUID, count: int) -> None:
    with engine.begin() as conn:
        events.append(
            conn,
            task_id=task_id,
            run_id=run_id,
            event_type="component.completed",
            payload={"component": "acquire", "registry_component": "acquire", "acquired": count},
        )


def _end(engine: Engine, walk_id: uuid.UUID, status: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(capability_run)
            .where(capability_run.c.capability_run_id == walk_id)
            .values(status=status, ended_at=now())
        )


def test_the_options_read_follows_each_option_search_before_the_longlist(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        with seeded(engine) as conn:
            org_id = make_org(conn)
            ops_enrol(conn, user_id=owner.user_id, org_id=org_id, display_name="Owner")
            ops_enrol(conn, user_id=colleague.user_id, org_id=org_id, display_name="Colleague")
            task_id = make_task(
                conn, owner_user_id=owner.user_id, org_id=org_id, capability="options_scoping"
            )
        # Before suggest: an empty list, not a 404.
        assert _statuses(client, task_id, owner.headers) == []
        with engine.begin() as conn:
            parent = seed_walk(conn, task_id, purpose="longlist", status="running").walk_id
            mentoring = _suggested(conn, task_id, "Mentoring", 1)
            guarantee = _suggested(conn, task_id, "Youth guarantee", 2)
            folded = _suggested(conn, task_id, "Mentors", 3)
            conn.execute(
                update(option)
                .where(option.c.option_id == folded)
                .values(merged_into_option_id=mentoring)
            )
        assert _statuses(client, task_id, owner.headers) == [
            ("Mentoring", "queued", None),
            ("Youth guarantee", "queued", None),
            ("Mentors", "queued", None),
        ]

        child, run_id = _child(engine, task_id, parent, mentoring)
        failed, _ = _child(engine, task_id, parent, guarantee)
        assert _statuses(client, task_id, colleague.headers)[:2] == [
            ("Mentoring", "searching", None),
            ("Youth guarantee", "searching", None),
        ]
        _acquired(engine, task_id, run_id, 12)
        assert _statuses(client, task_id, owner.headers)[0] == ("Mentoring", "searching", 12)
        _end(engine, child, "succeeded")
        _end(engine, failed, "interrupted")
        body = _options(client, task_id, owner.headers).json()["options"]
        assert [(row["name"], row["search_status"], row["found"]) for row in body] == [
            ("Mentoring", "searched", 12),
            ("Youth guarantee", "failed", None),
            ("Mentors", "queued", None),
        ]
        assert body[0] == {
            "option_id": str(mentoring),
            "name": "Mentoring",
            "description": "Mentoring, as suggested.",
            "origin": "suggested",
            "state": "included",
            "merged_into_option_id": None,
            "search_status": "searched",
            "found": 12,
        }
        assert body[2]["merged_into_option_id"] == str(mentoring)

        # The longlist read and the existence flag do not move until the result exists.
        assert _longlist(client, task_id, owner.headers).status_code == 404
        listed = client.get(f"/api/v1/tasks/{task_id}", headers=owner.headers).json()
        assert listed["has_longlist"] is False
        end_walks(engine, task_id)


def test_the_options_read_is_graded_public_and_scoped_to_its_task(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, stranger)):
        built = _org_build(engine, owner, colleague)
        with engine.begin() as conn:
            other = make_task(conn, owner_user_id=owner.user_id, capability="options_scoping")
            _suggested(conn, other, "Another task's option", 1)
        names = {row[0] for row in _statuses(client, built.task_id, owner.headers)}
        assert set(built.options) <= names
        assert "Another task's option" not in names
        assert _statuses(client, built.task_id, colleague.headers)

        absent = _options(client, uuid.uuid4(), stranger.headers)
        hidden = _options(client, built.task_id, stranger.headers)
        assert hidden.status_code == absent.status_code == 404
        assert hidden.content == absent.content
        assert _options(client, built.task_id, None).status_code == 404

        # A link grants no read: the source's owner still gets the 404.
        with engine.begin() as conn:
            conn.execute(
                update(task)
                .where(task.c.task_id == built.source_task_id)
                .values(owner_user_id=stranger.user_id)
            )
        assert (
            client.get(f"/api/v1/tasks/{built.source_task_id}", headers=stranger.headers)
        ).status_code == 200
        assert _options(client, built.task_id, stranger.headers).status_code == 404

        shared = client.patch(
            f"/api/v1/tasks/{built.task_id}", headers=owner.headers, json={"is_public": True}
        )
        assert shared.status_code == 200, shared.text
        for headers in (None, stranger.headers):
            response = _options(client, built.task_id, headers)
            assert response.status_code == 200
            assert {row["name"] for row in response.json()["options"]} == names


# --- the list ----------------------------------------------------------------------


def test_the_list_matches_the_stored_rows(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        body = _longlist(client, built.task_id, owner.headers).json()
        with engine.connect() as conn:
            result = conn.execute(
                select(longlist_result).where(longlist_result.c.task_id == built.task_id)
            ).one()
            rows = {
                row.option_id: row
                for row in conn.execute(select(option).where(option.c.task_id == built.task_id))
            }
            relations = list(
                conn.execute(
                    select(option_relation).where(option_relation.c.task_id == built.task_id)
                )
            )
        assert body["run_id"] == str(built.run_id)
        assert body["capability_run_id"] == str(built.walk_id)
        assert body["plan_version"] == 2
        assert not {"built_from_plan_version", "current_plan_version"} & body.keys()
        assert body["depth_label"] == "scoping pass"
        assert "where_label" not in body  # the facet shows the top levels (R72)
        assert body["lever_types"][0] == "regulate" and len(body["lever_types"]) == 10
        assert "ambition_bands" not in body
        counts = body["counts"]
        assert counts["options"] == len(rows) == 3
        assert counts["themes"] == len(result.themes)
        assert counts["included"] == sum(1 for r in rows.values() if r.state == "included")
        assert counts["excluded"] == sum(1 for r in rows.values() if r.state == "excluded")
        assert counts["no_in_scope"] == 1  # Mentoring: its only document is from 2010
        assert counts["none_fits"] == 1
        assert set(counts) == {
            "options",
            "themes",
            "included",
            "excluded",
            "no_in_scope",
            "none_fits",
        }

        themed = [oid for theme in body["themes"] for oid in theme["option_ids"]]
        assert sorted(themed + body["unthemed_option_ids"]) == sorted(str(o) for o in rows)
        assert [o["option_id"] for o in body["options"]] == themed + body["unthemed_option_ids"]

        by_name = {o["name"]: o for o in body["options"]}
        guarantee = by_name["Youth guarantee"]
        coverage = result.coverage[str(built.options["Youth guarantee"])]
        assert guarantee["origin"] == "added_by_you"
        assert guarantee["state"] == "included" and guarantee["exclusion"] is None
        assert guarantee["document_count"] == coverage["documents"] == 2
        assert guarantee["evaluated_count"] == coverage["role"]["evaluated"]
        # The list serves no where-tried or tried-on field (amendment 4, R84; S36):
        # the tried-on key stays stored for the constraint step.
        assert "where_tried" not in guarantee and "tried_on" not in guarantee
        assert "tried_on" in coverage
        # The evidence signal (task 046, amendment 4, R76; S29): read from the
        # stored coverage; the total is the built-from plan's outcome count.
        assert guarantee["evaluated_countries"] == coverage["evaluated_countries"]
        assert guarantee["outcomes_evaluated"] == coverage["outcomes_evaluated"]
        assert guarantee["outcomes_total"] == 1
        # The list's settings are the option-level setting of its profile (R41), not coverage.
        stored_profile = result.option_profile[str(built.options["Youth guarantee"])]
        (profile_entry,) = stored_profile.values()
        assert guarantee["profile"]["settings"] == [profile_entry["setting"]["main"]]
        assert guarantee["profile"]["settings"] == ["stub setting"]
        assert guarantee["primary_lever_type"] == "subsidise"
        # Ambition is the profile's own call (task 046, R40): the stub marks none.
        assert guarantee["ambition"] is None
        removed = {
            "settings",
            "is_entrant_with_no_documents",
            "restriction_text",
            "design_version",
            "abstract_only",
        }
        assert not removed & guarantee.keys()

        mentoring = by_name["Mentoring"]
        assert mentoring["no_in_scope_evidence"] is True
        assert mentoring["primary_lever_type"] is None
        assert mentoring["lever_none_fits_reason"] == "Mentoring is delivered by volunteers."
        assert "where_tried" not in mentoring

        package = by_name["Guarantee package"]
        expected = {
            (str(r.from_option_id), str(r.to_option_id)) for r in relations if r.kind == "part_of"
        }
        seen = {
            (o["option_id"], rel["other_option_id"])
            for o in body["options"]
            for rel in o["relations"]
            if rel["kind"] == "part_of"
        }
        assert seen == expected
        assert {rel["other_name"] for rel in package["relations"]} == {
            "Mentoring",
            "Youth guarantee",
        }
        assert {rel["kind"] for rel in package["relations"]} == {"has_part"}


# --- the card ----------------------------------------------------------------------


def test_the_card_carries_every_section_and_never_how_sure(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        response = _card(client, built, "Youth guarantee", owner.headers)
        assert response.status_code == 200
        card = response.json()
        assert card["design"]["name"] == "Youth guarantee"
        assert card["design_features"] == ["Youth guarantee feature"]
        # Task 046, amendment 3 (R61, R66): no depth label, transferability or
        # Where label on the card.
        assert not {"transferability", "depth_label", "where_label"} & card.keys()
        assert card["run_id"] == str(built.run_id) and card["plan_version"] == 2
        # Judgements: the requirement, then the three screens; the guess on the
        # preference; no guess for the transferability preference.
        assert [j["constraint_id"] for j in card["judgements"]] == [
            "req-1",
            "relevant",
            "distinct",
            "in_scope",
        ]
        assert card["judgements"][0]["constraint_text"] == REQUIREMENT
        assert [g["constraint_id"] for g in card["guesses"]] == ["pref-1"]
        assert card["guesses"][0]["constraint_text"] == PREFERENCE
        # Every document passes the restriction: the check ran, nothing is marked.
        assert card["in_scope"]["restriction"] == RESTRICTION
        assert card["in_scope"]["in_scope_documents"] == card["in_scope"]["documents"] > 0
        assert card["no_in_scope_evidence"] is False
        evidence = card["evidence"]
        # The evidence profile carries the outcome counts only.
        assert set(evidence) == {"outcome_counts"}
        assert "examples" not in card
        # The documents: one per document, DOI twins collapsed (R67).
        documents = card["documents"]
        with engine.connect() as conn:
            members = conn.execute(
                select(option_membership).where(
                    option_membership.c.option_id == built.options["Youth guarantee"]
                )
            ).all()
        assert len(members) == 4 and len(documents) == 2
        titles = sorted(d["title"] for d in documents)
        assert titles == ["A deep read", "UK guarantee evaluation"]
        inherited = [d for d in documents if d["title"] == "A deep read"]
        assert {d["role"] for d in inherited} == {"evaluated"}
        assert all(
            not {"source_task_id", "design_feature_not_stated"} & d.keys() for d in documents
        )
        # The label came through the link, read by the resolver.
        assert {d["evidence_type"] for d in inherited} == {RCT}
        assert all(d["task_source_snapshot_id"] is not None for d in inherited)
        evaluation = next(d for d in documents if d["title"] == "UK guarantee evaluation")
        assert evaluation["tier"] == "Strong" and evaluation["place"] == "United Kingdom"
        assert "where_tried_group" not in evaluation
        assert evaluation["year"] == 2022
        # The place sentences, as the profile step stored them (task 046,
        # amendment 4, R80; S31): this scripted backend has no sentence call,
        # so the step stored the templates; the plan's Where row first.
        sentences = card["place_sentences"]
        assert sentences[0]["place"] == "United Kingdom"
        assert (sentences[0]["where"], sentences[0]["generated"]) == (True, False)
        assert all(set(s) == {"place", "sentence", "generated", "where"} for s in sentences)

        mentoring = _card(client, built, "Mentoring", owner.headers).json()
        assert mentoring["in_scope"] == {
            "restriction": RESTRICTION,
            "in_scope_documents": 0,
            "documents": 1,
        }
        assert {j["constraint_id"]: j["verdict"] for j in mentoring["judgements"]}[
            "distinct"
        ] == "passes"
        for body in (
            _longlist(client, built.task_id, owner.headers).text,
            *(_card(client, built, name, owner.headers).text for name in built.options),
        ):
            assert "how sure" not in body.lower()


def test_an_option_added_since_the_build_reads_with_an_empty_profile(conn: Connection) -> None:
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    late = walk.option("Wage subsidy", origin="added_by_you")
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert listed.unthemed_option_ids[-1] == late
    card = repository.option_out(conn, walk.task_id, late)
    assert card is not None
    assert card.document_count == 0 and card.documents == []


# --- task 046: the read models gain runner-up, tried on, variants, thinning --------


def test_the_card_and_list_serve_the_lever_reason(conn: Connection) -> None:
    """R29: the reason for the lever type is read like the runner-up."""
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.option("No reason", origin="added_by_you")
    doc = walk.doc()
    walk.record(doc, "youth guarantee")
    walk.rollup(walk.scope_id, [doc])
    backend = _Scripted(
        routes={"youth guarantee": ("Youth guarantee", False)},
        typings={
            "Youth guarantee": {"lever_reason": "The state pays employers to hire."},
            "No reason": {"lever_reason": ""},
        },
    )
    walk.build(backend)
    _profile(walk, backend)
    options = walk.options()

    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    by_id = {o.option_id: o for o in listed.options}
    assert by_id[options["Youth guarantee"].option_id].lever_reason == (
        "The state pays employers to hire."
    )
    assert by_id[options["No reason"].option_id].lever_reason is None

    card = repository.option_out(conn, walk.task_id, options["Youth guarantee"].option_id)
    assert card is not None
    assert card.lever_reason == "The state pays employers to hire."


def test_the_list_serves_the_current_lever_type_taxonomy(conn: Connection) -> None:
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert list(listed.lever_type_definitions_by_version) == [TAXONOMY_VERSION]
    served = listed.lever_type_definitions_by_version[TAXONOMY_VERSION]
    assert [(d.key, d.definition) for d in served] == [
        (lever.key, lever.definition) for lever in LEVER_TYPES
    ]


def test_a_longlist_walk_s_child_search_never_hides_the_option_s_membership_evidence(
    conn: Connection,
) -> None:
    """Item 9: a longlist walk's own child option search is acquire-only
    (task 046 phase 2) — it has no screen rows or records of its own. The
    option card and the list still read the option's evidence through its
    memberships in the longlist scope, never through that child search
    (``_added_searches`` only ever reads a *parentless* targeted scope)."""
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    doc = walk.doc()
    walk.record(doc, "youth guarantee")
    walk.rollup(walk.scope_id, [doc])
    walk.build(_Scripted(routes={"youth guarantee": ("Youth guarantee", False)}))
    option_id = walk.options()["Youth guarantee"].option_id
    # The child acquire-only search this option got during the build: a
    # parented targeted scope naming it, with no screen or extraction rows.
    walk.child_scope(option_id)

    card = repository.option_out(conn, walk.task_id, option_id)
    assert card is not None
    assert card.search_pending is False
    assert card.document_count == 1 and len(card.documents) == 1

    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    summary = next(o for o in listed.options if o.option_id == option_id)
    assert summary.search_pending is False and summary.document_count == 1


def test_the_signal_and_the_document_lines_carry_the_record_fields(conn: Connection) -> None:
    """Task 046, amendment 4 (R76, R81; S29, S30): the build writes the signal with
    the plan's Where country first; each document line takes its first member
    record by role order, the kinds through the stored folds, the plan
    outcome's words when the tag names one; a linked finding has no record."""
    from datetime import timedelta

    walk = _Walk(conn)
    option_id = walk.option("Youth guarantee", origin="added_by_you")
    fingerprint = _current_fingerprint(walk)
    both, scotland = walk.doc({"title": "Both records"}), walk.doc({"title": "In Scotland"})
    danish = [walk.doc({"title": f"Danish {i}"}) for i in range(4)]
    sers = {
        doc: _extraction(walk, doc, fingerprint=fingerprint) for doc in [both, scotland, *danish]
    }
    earlier = now() - timedelta(hours=1)
    # A described record written first, an evaluated one later: role order wins.
    _record_under(
        walk,
        sers[both],
        "kickstart",
        role="described",
        created_at=earlier,
        programme_name="Kickstart",
        unit="school leavers",
        outcome="wages",
        study_geography="London",
        study_country="United Kingdom",
    )
    _record_under(
        walk,
        sers[both],
        "youth guarantee",
        programme_name="  Youth   Guarantee ",
        unit="16 to 24 Year Olds",
        outcome="neet status",
        outcome_tag="The  NEET rate",
        study_geography="Leeds",
        study_country="United Kingdom",
    )
    _record_under(
        walk,
        sers[scotland],
        "youth guarantee",
        unit="employers",
        outcome="earnings",
        outcome_tag="other",
        study_geography="Scotland",
        study_country="UK",
    )
    for doc in danish:
        _record_under(walk, sers[doc], "youth guarantee", study_country="Denmark")
    _rollup_of(walk, walk.scope_id, sers)
    _linked_deep_task(conn, walk, "youth guarantee")
    run_id, _ = walk.build(
        _Scripted(
            routes={
                "youth guarantee": ("Youth guarantee", False),
                "kickstart": ("Youth guarantee", False),
            }
        )
    )
    stored = walk.result(run_id)
    conn.execute(
        update(longlist_result)
        .where(longlist_result.c.run_id == run_id)
        .values(
            option_profile={
                **(stored.option_profile or {}),
                "folds": {
                    "tried_on": {"16 to 24 year olds": "18-24 year-olds"},
                    "measures": {"Earnings": "income"},
                },
            }
        )
    )

    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    summary = next(o for o in listed.options if o.option_id == option_id)
    # The Where (United Kingdom) leads although Denmark has more documents;
    # "UK", "United Kingdom" and the linked finding's "Scotland" (no country:
    # the geography is the country level) are one country.
    assert [(c.country, c.documents) for c in summary.evaluated_countries] == [
        ("United Kingdom", 3),
        ("Denmark", 4),
    ]
    assert summary.outcomes_evaluated == 1 and summary.outcomes_total == 1

    card = repository.option_out(conn, walk.task_id, option_id)
    assert card is not None
    assert card.evaluated_countries == summary.evaluated_countries
    assert (card.outcomes_evaluated, card.outcomes_total) == (1, 1)
    lines = {d.title: d for d in card.documents}
    first = lines["Both records"]
    assert (
        first.programme_name,
        first.tried_on_kind,
        first.measured,
        first.place_detail,
        first.records_count,
    ) == ("Youth Guarantee", "18-24 year-olds", "the NEET rate", "Leeds", 2)
    second = lines["In Scotland"]
    # "Scotland" is the United Kingdom's own name: no place below it (S32);
    # an unmapped unit keeps its word; a tag of "other" reads the Measures fold.
    assert (
        second.programme_name,
        second.tried_on_kind,
        second.measured,
        second.place_detail,
        second.records_count,
    ) == (None, "employers", "income", None, 1)
    assert lines["Danish 0"].measured is None and lines["Danish 0"].records_count == 1
    # The profile step has not run: the place sentences are templates built at
    # read time from these lines, the Where country first (task 046,
    # amendment 4, S31; PA4-15).
    assert [(s.place, s.sentence, s.generated, s.where) for s in card.place_sentences] == [
        ("United Kingdom", "3 documents.", False, True),
        ("Denmark", "4 documents.", False, False),
    ]
    deep = lines["A deep read"]
    assert (
        deep.programme_name,
        deep.tried_on_kind,
        deep.measured,
        deep.place_detail,
        deep.records_count,
    ) == (None, None, None, None, 0)


# --- task 046 phase 14a: the profile, the authority label, the outcome counts ------


def _stored_profile(
    main: str | None = "Jobcentres",
    second: str | None = "Schools",
    acts_on: list[str] | None = None,
) -> dict[str, Any]:
    lines = {
        key: {"sentence": f"The {key} sentence.", "mark": "more" if key == "cost" else None}
        for key in PROFILE_LINE_KEYS
    }
    # A mark on a fact line is never served.
    lines["who_decides"]["mark"] = "less"
    setting: dict[str, Any] = {"main": main, "second": second}
    if acts_on is not None:
        setting["acts_on"] = acts_on
    return {"lines": lines, "setting": setting}


def _profiled(
    conn: Connection, *, profile: dict[str, Any] | None, authority: dict[str, Any] | None = None
) -> tuple[_Walk, uuid.UUID]:
    """One built option with a stored profile and authority entry on its design version."""
    walk = _Walk(conn)
    option_id = walk.option("Youth guarantee", origin="added_by_you")
    run_id, _ = walk.build(_Scripted())
    version = str(walk.options()["Youth guarantee"].design_version)
    stored = walk.result(run_id)
    judgements = {k: dict(v) for k, v in (stored.judgements or {}).items()}
    if authority is not None:
        judgements.setdefault(str(option_id), {}).setdefault(version, {})[
            repository.LONGLIST_AUTHORITY_KEY
        ] = authority
    conn.execute(
        update(longlist_result)
        .where(longlist_result.c.run_id == run_id)
        .values(
            option_profile={str(option_id): {version: profile}} if profile is not None else {},
            judgements=judgements,
        )
    )
    return walk, option_id


def _summary_and_card(conn: Connection, walk: _Walk, option_id: uuid.UUID) -> tuple[Any, Any]:
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    card = repository.option_out(conn, walk.task_id, option_id)
    assert card is not None
    return next(o for o in listed.options if o.option_id == option_id), card


def test_a_stored_profile_is_served_with_its_marks_and_settings(conn: Connection) -> None:
    walk, option_id = _profiled(conn, profile=_stored_profile())
    for out in _summary_and_card(conn, walk, option_id):
        assert out.profile is not None
        assert [line.key for line in out.profile.lines] == list(PROFILE_LINE_KEYS)
        by_key = {line.key: line for line in out.profile.lines}
        assert by_key["cost"].mark == "more"
        assert by_key["time_to_set_up"].mark is None
        assert by_key["who_decides"].mark is None and by_key["dependencies"].mark is None
        assert out.profile.settings == ["Jobcentres", "Schools"]


def test_the_profile_serves_whom_the_option_acts_on(conn: Connection) -> None:
    """Task 058, round 12: the setting call's ``acts_on``, in its order; a
    profile written before it serves none."""
    walk, option_id = _profiled(
        conn, profile=_stored_profile(acts_on=["outlets", "councils", "parents", " "])
    )
    for out in _summary_and_card(conn, walk, option_id):
        assert out.profile is not None
        assert out.profile.acts_on == ["outlets", "councils", "parents"]
    walk, option_id = _profiled(conn, profile=_stored_profile())
    summary, card = _summary_and_card(conn, walk, option_id)
    assert summary.profile is not None and summary.profile.acts_on == []
    assert card.profile is not None and card.profile.acts_on == []


def test_the_settings_follow_what_the_profile_names(conn: Connection) -> None:
    walk, option_id = _profiled(conn, profile=_stored_profile(second=None))
    assert _summary_and_card(conn, walk, option_id)[0].profile.settings == ["Jobcentres"]
    walk, option_id = _profiled(conn, profile=_stored_profile(main=None, second=None))
    summary, card = _summary_and_card(conn, walk, option_id)
    assert summary.profile is not None and summary.profile.settings == []
    assert card.profile.settings == []


def test_the_summary_settings_come_from_the_profile_not_from_coverage(conn: Connection) -> None:
    walk, option_id = _profiled(conn, profile=_stored_profile(main="Libraries", second=None))
    summary, card = _summary_and_card(conn, walk, option_id)
    assert summary.profile.settings == ["Libraries"]
    # The evidence profile has no record-level settings (B13).
    assert "settings" not in card.evidence.model_dump()


def test_an_option_without_a_profile_entry_or_with_an_incomplete_one_has_none(
    conn: Connection,
) -> None:
    walk, option_id = _profiled(conn, profile=None)
    summary, card = _summary_and_card(conn, walk, option_id)
    assert summary.profile is None and card.profile is None
    incomplete = _stored_profile()
    del incomplete["lines"]["coordination"]
    walk, option_id = _profiled(conn, profile=incomplete)
    assert _summary_and_card(conn, walk, option_id)[0].profile is None
    blank = _stored_profile()
    blank["lines"]["cost"]["sentence"] = "  "
    walk, option_id = _profiled(conn, profile=blank)
    assert _summary_and_card(conn, walk, option_id)[1].profile is None


def test_an_eight_line_row_serves_eight_lines_and_a_nine_line_row_nine(
    conn: Connection,
) -> None:
    eight = _stored_profile()
    del eight["lines"]["potential_impact"]
    walk, option_id = _profiled(conn, profile=eight)
    for out in _summary_and_card(conn, walk, option_id):
        assert out.profile is not None
        assert [line.key for line in out.profile.lines] == list(PROFILE_LINE_KEYS[:8])
    blank = _stored_profile()
    blank["lines"]["potential_impact"]["sentence"] = "  "
    walk, option_id = _profiled(conn, profile=blank)
    for out in _summary_and_card(conn, walk, option_id):
        assert out.profile is not None
        assert len(out.profile.lines) == 8
    walk, option_id = _profiled(conn, profile=_stored_profile())
    for out in _summary_and_card(conn, walk, option_id):
        assert out.profile is not None
        assert len(out.profile.lines) == 9
        assert out.profile.lines[-1].key == "potential_impact"
        assert out.profile.lines[-1].mark is None
    # Owner, 2026-10-27 (055 review): the ninth line carries a mark like the six.
    marked = _stored_profile()
    marked["lines"]["potential_impact"]["mark"] = "more"
    walk, option_id = _profiled(conn, profile=marked)
    for out in _summary_and_card(conn, walk, option_id):
        assert out.profile is not None
        assert out.profile.lines[-1].mark == "more"


def test_the_maturity_rung_is_served_from_the_stored_coverage(conn: Connection) -> None:
    walk, option_id = _profiled(conn, profile=None)
    latest = repository._latest_longlist_row(conn, walk.task_id)
    assert latest is not None
    stored = walk.result(latest.run_id)
    coverage = {oid: dict(cov) for oid, cov in stored.coverage.items()}
    # A list written before the rung existed: no key, no rung.
    coverage[str(option_id)].pop("evaluating_evidence_type", None)
    conn.execute(
        update(longlist_result)
        .where(longlist_result.c.run_id == latest.run_id)
        .values(coverage=coverage)
    )
    assert all(out.maturity is None for out in _summary_and_card(conn, walk, option_id))
    coverage[str(option_id)].update(
        {
            "role": {"evaluated": 2, "described": 0, "recommended": 0},
            "evaluating_evidence_type": {"Observational Research Studies": 2},
            "latest_evaluation_year": 2001,
            "evaluated_countries": [],
        }
    )
    conn.execute(
        update(longlist_result)
        .where(longlist_result.c.run_id == latest.run_id)
        .values(coverage=coverage)
    )
    for out in _summary_and_card(conn, walk, option_id):
        assert out.maturity is not None
        assert out.maturity.model_dump() == {
            "rung": "evaluated",
            "design_mix": "2 Observational Research Studies",
            "none_in_your_setting": out.maturity.none_in_your_setting,
            "latest_evaluation_year": 2001,
            "stale": True,
        }


def test_the_authority_label_is_served_and_is_not_a_judgement(conn: Connection) -> None:
    entry = {
        "label": "needs_action_by",
        "body": "the Treasury",
        "reason": "It sets the funding.",
        "consideration_text": "Nothing here.",
    }
    walk, option_id = _profiled(conn, profile=None, authority=entry)
    for out in _summary_and_card(conn, walk, option_id):
        assert out.authority is not None
        assert out.authority.model_dump() == {
            "label": "needs_action_by",
            "body": "the Treasury",
            "reason": "It sets the funding.",
        }
    card = _summary_and_card(conn, walk, option_id)[1]
    assert repository.LONGLIST_AUTHORITY_KEY not in [j.constraint_id for j in card.judgements]


def test_an_option_without_an_authority_entry_has_none(conn: Connection) -> None:
    walk, option_id = _profiled(conn, profile=None)
    for out in _summary_and_card(conn, walk, option_id):
        assert out.authority is None


def test_the_ambition_is_less_more_or_null(conn: Connection) -> None:
    walk, option_id = _profiled(conn, profile=None)
    for stored, served in (("less", "less"), ("more", "more"), (None, None), ("incremental", None)):
        conn.execute(update(option).where(option.c.option_id == option_id).values(ambition=stored))
        summary, card = _summary_and_card(conn, walk, option_id)
        assert summary.ambition == served and card.ambition == served


def test_the_outcome_counts_are_served_on_the_evidence_profile(conn: Connection) -> None:
    walk, option_id = _profiled(conn, profile=None)
    latest = repository._latest_longlist_row(conn, walk.task_id)
    assert latest is not None
    run_id = latest.run_id
    stored = walk.result(run_id)
    coverage = {oid: dict(cov) for oid, cov in stored.coverage.items()}
    coverage[str(option_id)]["outcome_counts"] = {
        "evaluating_documents": 3,
        "by_outcome": [
            {"outcome": "Employment", "documents": 2, "evaluated": 1},
            {"outcome": "Wellbeing", "documents": 0, "evaluated": 0},
        ],
    }
    conn.execute(
        update(longlist_result).where(longlist_result.c.run_id == run_id).values(coverage=coverage)
    )
    card = repository.option_out(conn, walk.task_id, option_id)
    assert card is not None
    assert card.evidence.outcome_counts.model_dump() == {
        "evaluating_documents": 3,
        "by_outcome": [
            {"outcome": "Employment", "documents": 2, "evaluated": 1},
            {"outcome": "Wellbeing", "documents": 0, "evaluated": 0},
        ],
    }
    late = walk.option("Wage subsidy", origin="added_by_you")
    late_card = repository.option_out(conn, walk.task_id, late)
    assert late_card is not None
    assert late_card.evidence.outcome_counts.model_dump() == {
        "evaluating_documents": 0,
        "by_outcome": [],
    }


def test_also_found_as_joins_a_merged_duplicate_and_a_folded_seed(conn: Connection) -> None:
    """R63: the folded seeds' names (coverage ``folded``) join the merged duplicates',
    de-duplicated on the case-folded name, in the card and the list."""
    walk, option_id = _profiled(conn, profile=None)
    walk.option("Jobs guarantee", merged_into_option_id=option_id)
    latest = repository._latest_longlist_row(conn, walk.task_id)
    assert latest is not None
    stored = walk.result(latest.run_id)
    coverage = {oid: dict(cov) for oid, cov in stored.coverage.items()}
    coverage[str(option_id)]["folded"] = ["jobs guarantee", "Apprenticeship grants"]
    conn.execute(
        update(longlist_result)
        .where(longlist_result.c.run_id == latest.run_id)
        .values(coverage=coverage)
    )
    summary, card = _summary_and_card(conn, walk, option_id)
    assert summary.also_found_as == ["Jobs guarantee", "Apprenticeship grants"]
    assert card.also_found_as == ["Jobs guarantee", "Apprenticeship grants"]


# --- the buttons -------------------------------------------------------------------


def _decisions(client: TestClient, built: _Built, headers: dict[str, str]) -> list[dict[str, Any]]:
    response = client.get(f"/api/v1/tasks/{built.task_id}/decisions?page_size=200", headers=headers)
    assert response.status_code == 200, response.text
    return [d for d in response.json()["data"] if d["kind"].startswith("option.")]


def test_exclude_records_the_reason_and_include_reverses_it(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        oid = built.options["Youth guarantee"]
        excluded = client.post(
            f"/api/v1/tasks/{built.task_id}/options/{oid}/exclude",
            headers=owner.headers,
            json={"reason": "  Too costly   for us. "},
        )
        assert excluded.status_code == 200, excluded.text
        card = excluded.json()
        assert card["state"] == "excluded"
        assert card["exclusion"] == {
            "constraint": "your decision",
            "reason": "Too costly for us.",
            "by": "user",
        }
        listed = _longlist(client, built.task_id, owner.headers).json()
        assert listed["counts"]["excluded"] == 1

        history = _decisions(client, built, owner.headers)
        assert len(history) == 1
        assert history[0]["kind"] == "option.excluded"
        assert history[0]["decided_by"] == "user"
        assert "Youth guarantee" in history[0]["summary"]
        assert "Too costly for us." in history[0]["summary"]

        included = client.post(
            f"/api/v1/tasks/{built.task_id}/options/{oid}/include", headers=owner.headers
        )
        assert included.status_code == 200, included.text
        assert included.json()["state"] == "included"
        assert included.json()["exclusion"] is None
        history = _decisions(client, built, owner.headers)
        assert [h["kind"] for h in history] == ["option.included", "option.excluded"]
        assert history[0]["decided_by"] == "user"

        blank = client.post(
            f"/api/v1/tasks/{built.task_id}/options/{oid}/exclude",
            headers=owner.headers,
            json={"reason": "   "},
        )
        # A reason is optional (owner, 2026-09-24): a blank one is recorded empty.
        assert blank.status_code == 200
        assert blank.json()["exclusion"]["reason"] == ""
        unknown = client.post(
            f"/api/v1/tasks/{built.task_id}/options/{uuid.uuid4()}/exclude",
            headers=owner.headers,
            json={"reason": "Why not."},
        )
        assert unknown.status_code == 404
        assert len(_decisions(client, built, owner.headers)) == 3


def test_a_reason_after_a_one_click_exclusion_fills_it_in_and_says_so_once(
    engine: Engine, tmp_path: Path
) -> None:
    """Task 058, round 13: excluding again with a reason, after the user's own
    exclusion, keeps the exclusion and writes one reason line, not a second
    exclusion."""
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        oid = built.options["Youth guarantee"]
        url = f"/api/v1/tasks/{built.task_id}/options/{oid}/exclude"
        assert client.post(url, headers=owner.headers).status_code == 200
        reasoned = client.post(url, headers=owner.headers, json={"reason": " Too costly. "})
        assert reasoned.status_code == 200, reasoned.text
        assert reasoned.json()["state"] == "excluded"
        assert reasoned.json()["exclusion"] == {
            "constraint": "your decision",
            "reason": "Too costly.",
            "by": "user",
        }
        history = _decisions(client, built, owner.headers)
        assert [h["kind"] for h in history] == [
            "option.exclusion_reason_added",
            "option.excluded",
        ]
        assert history[0]["summary"] == (
            "You gave a reason for setting aside “Youth guarantee”: Too costly."
        )
        assert history[0]["decided_by"] == "user"
        # Excluding again with no reason changes nothing: the reason stays.
        again = client.post(url, headers=owner.headers, json={"reason": "  "})
        assert again.json()["exclusion"]["reason"] == "Too costly."
        assert len(_decisions(client, built, owner.headers)) == 2


def test_user_state_survives_a_rebuilds_constrain(engine: Engine, tmp_path: Path) -> None:
    """5.3's rule: a user exclusion stands, and a user inclusion is never re-excluded."""
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        guarantee = built.options["Youth guarantee"]
        mentoring = built.options["Mentoring"]
        client.post(
            f"/api/v1/tasks/{built.task_id}/options/{guarantee}/exclude",
            headers=owner.headers,
            json={"reason": "We ran one already."},
        )
        client.post(
            f"/api/v1/tasks/{built.task_id}/options/{mentoring}/include", headers=owner.headers
        )
        # Everything passes: the user's exclusion stands.
        _constrain(engine, built, StubLonglistBackend())
        # Everything breaks the requirement: the user's inclusion stands.
        _constrain(engine, built, _Breaks({guarantee, mentoring}))
        by_name = {
            o["name"]: o for o in _longlist(client, built.task_id, owner.headers).json()["options"]
        }
        assert by_name["Youth guarantee"]["state"] == "excluded"
        assert by_name["Youth guarantee"]["exclusion"]["reason"] == "We ran one already."
        assert by_name["Youth guarantee"]["exclusion"]["by"] == "user"
        assert by_name["Mentoring"]["state"] == "included"
        assert by_name["Mentoring"]["exclusion"] is None


def test_constrains_exclusion_reads_by_constrain(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        _constrain(engine, built, _Breaks({built.options["Guarantee package"]}))
        card = _card(client, built, "Guarantee package", owner.headers).json()
        assert card["state"] == "excluded"
        assert card["exclusion"] == {
            "constraint": REQUIREMENT,
            "reason": "It is not run through Jobcentres.",
            "by": "constrain",
        }
        assert card["judgements"][0]["verdict"] == "breaks"


def _design_backend() -> StubAgentBackend:
    return StubAgentBackend(
        option_design_responses=OptionDesignWire.model_validate(
            {
                "name": "Wage subsidy",
                "description": "Employers are paid part of a young recruit's wage.",
                "design_features": ["a wage subsidy for six months", "for 16 to 24 year olds"],
                "outcomes_served": ["the NEET rate"],
                "assumed": ["a wage subsidy for six months"],
            }
        )
    )


def _add(
    client: TestClient, engine: Engine, task_id: uuid.UUID, headers: dict[str, str], text: str
) -> str:
    """Post an add, wait for its job to end well, and return the new option's id."""
    response = client.post(f"/api/v1/tasks/{task_id}/options", headers=headers, json={"text": text})
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["job_id"])
    deadline = time.monotonic() + 30
    while True:
        with engine.connect() as conn:
            job = conn.execute(
                select(model_job.c.status, model_job.c.result, model_job.c.error_code).where(
                    model_job.c.job_id == job_id
                )
            ).one()
        if job.status != "pending":
            break
        assert time.monotonic() < deadline, "the add did not end"
        time.sleep(0.05)
    assert job.status == "completed", job.error_code
    return str(job.result["option_id"])


def test_add_proposes_a_design_mints_it_and_opens_a_parentless_walk(
    engine: Engine, tmp_path: Path
) -> None:
    agent = _design_backend()
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_agent_backend: lambda: agent,
        get_runner_backends: _runner_backends,
    }
    with tenancy_client(tmp_path, overrides=overrides) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        added_id = _add(
            client, engine, built.task_id, owner.headers, "pay employers  to hire young people"
        )
        assert agent.option_design_words == ["pay employers to hire young people"]
        url = f"/api/v1/tasks/{built.task_id}/options/{added_id}"
        card = client.get(url, headers=owner.headers)
        added = card.json()
        assert added["origin"] == "added_by_you"
        assert added["name"] == "Wage subsidy"
        assert added["design"]["assumed"] == ["a wage subsidy for six months"]
        assert added["document_count"] == 0
        with engine.connect() as conn:
            opened = conn.execute(
                select(capability_run.c.capability_run_id)
                .select_from(
                    capability_run.join(
                        evidence_scope,
                        evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id,
                    )
                )
                .where(capability_run.c.task_id == built.task_id)
                .where(evidence_scope.c.context["option_id"].astext == added_id)
            ).scalar_one()
            row = conn.execute(
                select(option).where(option.c.option_id == uuid.UUID(added["option_id"]))
            ).one()
            walk = conn.execute(
                select(capability_run, evidence_scope.c.purpose, evidence_scope.c.context)
                .select_from(
                    capability_run.join(
                        evidence_scope,
                        evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id,
                    )
                )
                .where(capability_run.c.capability_run_id == opened)
            ).one()
        assert row.created_by_run_id is None
        assert walk.parent_capability_run_id is None
        assert walk.purpose == "targeted"
        assert walk.context["option_id"] == added["option_id"]
        history = _decisions(client, built, owner.headers)
        assert len(history) == 1 and history[0]["kind"] == "option.added"
        assert history[0]["decided_by"] == "user" and "Wage subsidy" in history[0]["summary"]
        listed = _longlist(client, built.task_id, owner.headers).json()
        assert added["option_id"] in listed["unthemed_option_ids"]

        # The add's own option search is a parentless walk, stored ``queued``:
        # it fences the next add.
        assert walk.status == "queued"
        again = client.post(
            f"/api/v1/tasks/{built.task_id}/options",
            headers=owner.headers,
            json={"text": "another"},
        )
        assert again.status_code == 409


def test_an_added_option_holds_a_place_at_once_and_removes_no_pick(
    engine: Engine, tmp_path: Path
) -> None:
    agent = _design_backend()
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_agent_backend: lambda: agent,
        get_runner_backends: _runner_backends,
    }
    with tenancy_client(tmp_path, overrides=overrides) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        with engine.begin() as conn:
            picks = list(
                conn.execute(
                    select(option.c.option_id)
                    .where(option.c.task_id == built.task_id, option.c.state == "included")
                    .order_by(option.c.option_id)
                    .limit(5)
                ).scalars()
            )
            conn.execute(
                update(option)
                .where(option.c.option_id.in_(picks))
                .values(shortlist_state="proposed", shortlist_reason="Tried at scale.")
            )
        added = _add(
            client, engine, built.task_id, owner.headers, "pay employers to hire young people"
        )

        listed = _longlist(client, built.task_id, owner.headers).json()
        places = {o["option_id"]: o["shortlist"] for o in listed["options"]}
        assert places[added] is not None and places[added]["state"] == "added_by_you"
        assert picks
        assert all(places[str(pick)]["state"] == "proposed" for pick in picks)


def test_the_buttons_are_run_active_while_a_parentless_walk_runs(
    engine: Engine, tmp_path: Path
) -> None:
    agent = _design_backend()
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_agent_backend: lambda: agent,
        get_runner_backends: _runner_backends,
    }
    with tenancy_client(tmp_path, overrides=overrides) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        oid = built.options["Mentoring"]
        with engine.begin() as conn:
            conn.execute(
                capability_run.update()
                .where(capability_run.c.capability_run_id == built.walk_id)
                .values(status="running", ended_at=None)
            )
        responses = [
            client.post(
                f"/api/v1/tasks/{built.task_id}/options",
                headers=owner.headers,
                json={"text": "a wage subsidy"},
            ),
            client.post(
                f"/api/v1/tasks/{built.task_id}/options/{oid}/exclude",
                headers=owner.headers,
                json={"reason": "No."},
            ),
            client.post(
                f"/api/v1/tasks/{built.task_id}/options/{oid}/include", headers=owner.headers
            ),
        ]
        for response in responses:
            assert response.status_code == 409, response.text
            assert response.json()["error"]["code"] == "run_active"
        assert agent.option_design_calls == 0  # refused before the model call
        assert _decisions(client, built, owner.headers) == []

        # A child walk never fences.
        with engine.begin() as conn:
            conn.execute(
                capability_run.update()
                .where(capability_run.c.capability_run_id == built.walk_id)
                .values(status="succeeded", ended_at=now())
            )
            child_scope = uuid.uuid4()
            conn.execute(
                evidence_scope.insert().values(
                    evidence_scope_id=child_scope,
                    task_id=built.task_id,
                    intent="child",
                    context={},
                    created_at=now(),
                    purpose="targeted",
                )
            )
            conn.execute(
                capability_run.insert().values(
                    capability_run_id=uuid.uuid4(),
                    task_id=built.task_id,
                    evidence_scope_id=child_scope,
                    capability="options_scoping",
                    plan_id=uuid.uuid4(),
                    plan_version=2,
                    status="running",
                    started_at=now(),
                    parent_capability_run_id=built.walk_id,
                )
            )
        allowed = client.post(
            f"/api/v1/tasks/{built.task_id}/options/{oid}/exclude",
            headers=owner.headers,
            json={"reason": "Not now."},
        )
        assert allowed.status_code == 200, allowed.text
        end_walks(engine, built.task_id)


def test_the_buttons_are_422_on_an_evidence_search_task(engine: Engine, tmp_path: Path) -> None:
    agent = _design_backend()
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_agent_backend: lambda: agent,
        get_runner_backends: _runner_backends,
    }
    with api_client(tmp_path, overrides) as (client, owner, _other):
        task_id = create_task(client, owner)
        oid = uuid.uuid4()
        for response in (
            client.post(f"/api/v1/tasks/{task_id}/options", headers=owner, json={"text": "x"}),
            client.post(
                f"/api/v1/tasks/{task_id}/options/{oid}/exclude",
                headers=owner,
                json={"reason": "x"},
            ),
            client.post(f"/api/v1/tasks/{task_id}/options/{oid}/include", headers=owner),
        ):
            assert response.status_code == 422, response.text
        assert agent.option_design_calls == 0


def test_an_added_option_reads_its_own_search_until_the_next_build(conn: Connection) -> None:
    """Live-check finding: an option added since the build reads its option search's records.

    While the add's walk runs, ``search_pending`` is set and the counts are
    zero; once it has ended, its scope's profile records (comparators left
    out) are the option's documents, DOI-collapsed for the counts.
    """
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    added = walk.option("Wage subsidy", origin="added_by_you")
    scope_id = uuid.uuid4()
    conn.execute(
        evidence_scope.insert().values(
            evidence_scope_id=scope_id,
            task_id=walk.task_id,
            intent="Wage subsidy.",
            context={"capability": "options_scoping", "option_id": str(added)},
            created_at=now(),
            purpose="targeted",
            plan_id=walk.plan_id,
        )
    )
    # The verb *add* runs only once the longlist walk has ended (one active walk a task).
    conn.execute(
        capability_run.update()
        .where(capability_run.c.capability_run_id == walk.walk_id)
        .values(status="succeeded", ended_at=now())
    )
    search_walk = uuid.uuid4()
    conn.execute(
        capability_run.insert().values(
            capability_run_id=search_walk,
            task_id=walk.task_id,
            evidence_scope_id=scope_id,
            capability="options_scoping",
            plan_id=walk.plan_id,
            plan_version=2,
            status="running",
            started_at=now(),
            parent_capability_run_id=None,
        )
    )

    card = repository.option_out(conn, walk.task_id, added)
    assert card is not None
    assert card.search_pending is True
    assert card.document_count == 0 and card.documents == []
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    summary = next(o for o in listed.options if o.option_id == added)
    assert summary.search_pending is True and summary.document_count == 0

    # The search screened in and profiled three documents; two share a DOI.
    first = walk.doc({"title": "Wage subsidy trial", "doi": "10.9/ws"})
    twin = walk.doc({"title": "Wage subsidy trial (preprint)", "doi": "https://doi.org/10.9/WS"})
    other = walk.doc({"title": "A Danish wage subsidy"})
    walk.classify(first, RCT, 4)
    walk.classify(twin, RCT, 4)
    walk.record(
        first,
        "wage subsidy",
        study_geography="England",
        study_country="United Kingdom",
        setting="Employers",
    )
    walk.record(
        twin, "wage subsidy", study_geography="United Kingdom", study_country="united kingdom"
    )
    walk.record(
        other,
        "wage subsidy",
        role="described",
        study_geography="Denmark",
        study_country="Denmark",
    )
    walk.record(other, "unemployment benefit", role="comparator")
    walk.rollup(scope_id, [first, twin, other])
    conn.execute(
        capability_run.update()
        .where(capability_run.c.capability_run_id == search_walk)
        .values(status="succeeded", ended_at=now())
    )

    card = repository.option_out(conn, walk.task_id, added)
    assert card is not None
    assert card.search_pending is False
    assert card.document_count == 2  # the DOI twins count once
    assert card.evaluated_count == 1
    # The twins' countries differ in case only: one country (R59); a geography
    # that is the record's own country is no place below (amendment 4, S32).
    # The evidence signal on the added option's path too (amendment 4, S29;
    # PA4-10): the describing Danish document gives no country.
    assert [c.model_dump() for c in card.evaluated_countries] == [
        {"country": "United Kingdom", "documents": 1}
    ]
    assert card.outcomes_evaluated == 0 and card.outcomes_total == 1
    # An added option has no profile yet (R41).
    assert card.profile is None
    assert "settings" not in card.evidence.model_dump()
    # One per document, the DOI twins collapsed; the comparator is not a document.
    assert sorted(d.title for d in card.documents) == [
        "A Danish wage subsidy",
        "Wage subsidy trial",
    ]
    trial = next(d for d in card.documents if d.title == "Wage subsidy trial")
    assert trial.tier == "Strong" and trial.place == "United Kingdom"
    danish = next(d for d in card.documents if d.title == "A Danish wage subsidy")
    assert danish.place == "Denmark"
    # The document lines' record fields (amendment 4, S30): the twins' two
    # records together; the comparator is no record of the document.
    assert trial.records_count == 2 and danish.records_count == 1
    assert trial.place_detail is None and danish.place_detail is None
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    summary = next(o for o in listed.options if o.option_id == added)
    assert summary.document_count == 2 and summary.search_pending is False
    # A build-assigned option is untouched by the rule.
    seeded = next(o for o in listed.options if o.name == "Youth guarantee")
    assert seeded.search_pending is False


def _added_option_search(conn: Connection) -> tuple[_Walk, uuid.UUID, uuid.UUID]:
    """An added option with a succeeded option search; returns the walk, option and scope."""
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    added = walk.option("Wage subsidy", origin="added_by_you")
    scope_id = uuid.uuid4()
    conn.execute(
        evidence_scope.insert().values(
            evidence_scope_id=scope_id,
            task_id=walk.task_id,
            intent="Wage subsidy.",
            context={"capability": "options_scoping", "option_id": str(added)},
            created_at=now(),
            purpose="targeted",
            plan_id=walk.plan_id,
        )
    )
    conn.execute(
        capability_run.insert().values(
            capability_run_id=uuid.uuid4(),
            task_id=walk.task_id,
            evidence_scope_id=scope_id,
            capability="options_scoping",
            plan_id=walk.plan_id,
            plan_version=2,
            status="succeeded",
            started_at=now(),
            ended_at=now(),
            parent_capability_run_id=None,
        )
    )
    return walk, added, scope_id


def test_the_documents_are_one_per_document_best_first_with_a_year(conn: Connection) -> None:
    """Task 046, amendment 3 (R67): DOI twins collapse to one entry with the highest
    role; evaluated first, then quality descending; year from the metadata; entities
    decoded in the title."""
    walk, added, scope_id = _added_option_search(conn)
    first = walk.doc({"title": "Wage subsidy trial", "doi": "10.9/ws", "publication_year": 2021})
    twin = walk.doc({"title": "Wage subsidy trial (preprint)", "doi": "https://doi.org/10.9/WS"})
    strong = walk.doc(
        {
            "title": "Strong description",
            "publication_date": "2018-05-01",
            # Round 12: the reference line's authors and venue.
            "venue": "Journal of Youth Work",
            "provider_fields": {
                "authorships": [{"author_name": "A. Sample"}, {"author_name": "B. Mock"}]
            },
        }
    )
    weak = walk.doc({"title": "Weak description", "publication_year": 2010})
    entity = walk.doc({"title": "R&amp;D credits", "publication_year": 2019})
    for doc, score in ((first, 3), (twin, 3), (strong, 5), (weak, 2), (entity, 5)):
        walk.classify(doc, RCT, score)
    walk.record(first, "wage subsidy", role="mentioned")
    walk.record(twin, "wage subsidy", role="evaluated")
    walk.record(strong, "wage subsidy", role="described")
    walk.record(weak, "wage subsidy", role="described")
    walk.record(entity, "wage subsidy", role="described")
    walk.rollup(scope_id, [first, twin, strong, weak, entity])

    card = repository.option_out(conn, walk.task_id, added)
    assert card is not None
    assert [(d.title, d.role, d.year) for d in card.documents] == [
        ("Wage subsidy trial", "evaluated", 2021),
        ("R&D credits", "described", 2019),
        ("Strong description", "described", 2018),
        ("Weak description", "described", 2010),
    ]
    assert card.documents[0].task_source_snapshot_id in {first, twin}
    described = next(d for d in card.documents if d.title == "Strong description")
    assert described.authors == ["A. Sample", "B. Mock"]
    assert described.venue == "Journal of Youth Work"
    assert (card.documents[1].authors, card.documents[1].venue) == ([], None)
    # An added option reads template sentences from its own search's lines
    # until the profile step runs (task 046, amendment 4, S31; PA4-15): its one
    # evaluating document states no country.
    assert [(s.place, s.sentence, s.generated, s.where) for s in card.place_sentences] == [
        ("Place not stated", "1 moderate trial.", False, False)
    ]


def test_a_document_with_no_row_here_takes_its_twin_s_own_row() -> None:
    from policy_atlas.api.read_models.repository import _collapse_document_lines

    def _collapse_documents(entries: list[Any]) -> list[OptionDocumentOut]:
        return [line.document for line in _collapse_document_lines(entries)]

    own = uuid.uuid4()

    def entry(
        tss_id: uuid.UUID | None,
        role: str,
        key: str,
        place: tuple[str | None, str | None] = (None, None),
    ) -> Any:
        doc = OptionDocumentOut(
            task_source_snapshot_id=tss_id, title="Same paper", role=cast(Any, role)
        )
        return (key, doc, None, place, None)

    out = _collapse_documents(
        [entry(None, "evaluated", "doi:10.1/x"), entry(own, "mentioned", "doi:10.1/x")]
    )
    assert len(out) == 1
    assert out[0].task_source_snapshot_id == own and out[0].role == "evaluated"
    assert out[0].place == "not stated"
    only = _collapse_documents([entry(None, "described", "doi:10.1/y", (None, "a town"))])
    assert only[0].task_source_snapshot_id is None and only[0].place == "other"
    # A document's place reads all its records (R72): two countries between them.
    twins = _collapse_documents(
        [
            entry(None, "evaluated", "doi:10.1/z", ("Germany", "Hamburg")),
            entry(own, "described", "doi:10.1/z", ("France", None)),
        ]
    )
    assert twins[0].place == "multiple countries"


# --- fixes: the queued search, shared documents ---------------------------------------


def test_add_answers_with_the_option_when_its_search_is_still_queued(
    engine: Engine, tmp_path: Path
) -> None:
    """The option and its search are stored together and the add ends at once,
    before any worker takes the search. The stored ``queued`` search fences the
    task until it runs: nothing is held in memory."""
    agent = _design_backend()
    overrides: dict[Callable[..., object], Callable[..., object]] = {
        get_agent_backend: lambda: agent,
        get_runner_backends: _runner_backends,
    }
    with tenancy_client(tmp_path, overrides=overrides) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague, linked=False)
        added = _add(
            client, engine, built.task_id, owner.headers, "pay employers to hire young people"
        )
        url = f"/api/v1/tasks/{built.task_id}/options/{added}"
        card = client.get(url, headers=owner.headers)
        assert card.json()["name"] == "Wage subsidy"
        stored = queued_runs(engine, built.task_id)
        assert [(row.start_surface, row.started_by) for row in stored] == [
            ("add_option", owner.user_id)
        ]
        again = client.post(
            f"/api/v1/tasks/{built.task_id}/options",
            headers=owner.headers,
            json={"text": "another"},
        )
        assert again.status_code == 409, again.text
        assert again.json()["error"]["code"] == "run_active"
        assert len(queued_runs(engine, built.task_id)) == 1


def test_a_document_two_added_searches_share_counts_for_both(conn: Connection) -> None:
    """A5: one extraction record listed by two searches' roll-ups is each option's."""
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    shared = walk.doc({"title": "A wage subsidy and mentoring trial"})
    walk.classify(shared, RCT, 4)
    walk.record(shared, "wage subsidy", study_geography="England")
    added: list[uuid.UUID] = []
    for name in ("Wage subsidy", "Mentoring"):
        option_id = walk.option(name, origin="added_by_you")
        added.append(option_id)
        scope_id = uuid.uuid4()
        conn.execute(
            evidence_scope.insert().values(
                evidence_scope_id=scope_id,
                task_id=walk.task_id,
                intent=f"{name}.",
                context={"capability": "options_scoping", "option_id": str(option_id)},
                created_at=now(),
                purpose="targeted",
                plan_id=walk.plan_id,
            )
        )
        conn.execute(
            capability_run.insert().values(
                capability_run_id=uuid.uuid4(),
                task_id=walk.task_id,
                evidence_scope_id=scope_id,
                capability="options_scoping",
                plan_id=walk.plan_id,
                plan_version=2,
                status="succeeded",
                started_at=now(),
                ended_at=now(),
                parent_capability_run_id=None,
            )
        )
        walk.rollup(scope_id, [shared])
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    counts = {o.option_id: o.document_count for o in listed.options}
    assert [counts[oid] for oid in added] == [1, 1]


def test_a_linked_finding_needs_a_link_to_this_task(conn: Connection) -> None:
    """S2: a membership row naming another task's finding is read only while that
    task is linked to this one."""
    walk = _Walk(conn, _plan())
    guarantee = walk.option("Youth guarantee", origin="added_by_you")
    _linked_deep_task(conn, walk, "youth guarantee")
    walk.build(_Scripted(routes={"youth guarantee": ("Youth guarantee", False)}))
    card = repository.option_out(conn, walk.task_id, guarantee)
    assert card is not None
    assert "A deep read" in {d.title for d in card.documents}
    conn.execute(task_link.delete().where(task_link.c.target_task_id == walk.task_id))
    card = repository.option_out(conn, walk.task_id, guarantee)
    assert card is not None
    assert "A deep read" not in {d.title for d in card.documents}


def test_an_option_from_the_evidence_search_names_its_report_section(
    conn: Connection,
) -> None:
    """F3: the section suggest recorded for the option reaches the list and the card."""
    from policy_atlas.core import events

    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    suggest_run = walk.run()
    drawn = walk.option(
        "Employer incentives", origin="from_evidence_search", created_by_run_id=suggest_run
    )
    events.append(
        conn,
        task_id=walk.task_id,
        run_id=suggest_run,
        event_type="component.completed",
        payload={
            "component": "suggest",
            "report_sections": {str(drawn): "What works for employers"},
        },
    )
    events.flush(conn)
    walk.build(_Scripted())
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    sections = {o.option_id: o.from_section for o in listed.options}
    assert sections[drawn] == "What works for employers"
    assert {v for k, v in sections.items() if k != drawn} == {None}
    card = repository.option_out(conn, walk.task_id, drawn)
    assert card is not None
    assert card.from_section == "What works for employers"


# --- task 055: the shortlist place, the proposal and the plan inputs -----------


def _approve_version(conn: Connection, walk: _Walk, version: int, plan: ScopingPlan) -> None:
    """Supersede the current plan version and approve ``plan`` as ``version``."""
    conn.execute(
        update(task_plan)
        .where(task_plan.c.task_id == walk.task_id)
        .where(task_plan.c.status == "approved")
        .values(status="superseded")
    )
    conn.execute(
        task_plan.insert().values(
            plan_id=uuid.uuid4(),
            task_id=walk.task_id,
            version=version,
            status="approved",
            payload=plan.model_dump(mode="json"),
            created_at=now(),
            created_by="user",
        )
    )


def test_null_shortlist_columns_read_as_no_place(conn: Connection) -> None:
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    picked = walk.option("Wage subsidy", origin="added_by_you")
    walk.build(_Scripted())
    unplaced = walk.options()["Youth guarantee"].option_id
    conn.execute(
        update(option)
        .where(option.c.option_id == picked)
        .values(shortlist_state="proposed", shortlist_reason="Tried at scale in Wales.")
    )
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    by_id = {o.option_id: o for o in listed.options}
    assert by_id[unplaced].shortlist is None
    placed = by_id[picked].shortlist
    assert placed is not None
    assert (placed.state, placed.reason) == ("proposed", "Tried at scale in Wales.")
    card = repository.option_out(conn, walk.task_id, unplaced)
    assert card is not None and card.shortlist is None
    picked_card = repository.option_out(conn, walk.task_id, picked)
    assert picked_card is not None and picked_card.shortlist == placed


def test_a_longlist_with_no_proposal_serves_an_empty_stale_shortlist(conn: Connection) -> None:
    """A row written before the shortlist existed holds ``{}`` (PG1: stale)."""
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert listed.shortlist.note is None
    assert listed.shortlist.provenance == {}
    assert listed.shortlist.places_target == 5
    assert listed.shortlist.stale is True
    assert listed.plan_inputs_changed is False


def test_the_proposal_is_stale_when_the_plan_s_appetite_moves(conn: Connection) -> None:
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    run_id, _ = walk.build(_Scripted())
    conn.execute(
        update(longlist_result)
        .where(longlist_result.c.run_id == run_id)
        .values(
            shortlist={
                "note": "Leaves out the untested ideas.",
                "provenance": {"appetite": "mostly_tried", "plan_version": 2},
            }
        )
    )
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert listed.shortlist.note == "Leaves out the untested ideas."
    assert listed.shortlist.provenance["appetite"] == "mostly_tried"
    assert listed.shortlist.stale is False

    cautious = scoping_plan().model_copy(update={"risk_appetite": "tried_only"})
    _approve_version(conn, walk, 3, cautious)
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert listed.shortlist.stale is True
    # A6: the appetite is not a longlist input.
    assert listed.plan_inputs_changed is False


def test_the_longlist_carries_the_current_plan_s_heading_words(conn: Connection) -> None:
    """A public link cannot read the plan, so the longlist repeats these three."""
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    cautious = scoping_plan().model_copy(update={"risk_appetite": "tried_only"})
    _approve_version(conn, walk, 3, cautious)
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert listed.question == cautious.question
    assert listed.where == cautious.where.text
    assert listed.risk_appetite == "tried_only"


def test_an_outcome_change_makes_the_plan_inputs_changed(conn: Connection) -> None:
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    base = scoping_plan()
    earnings = base.outcomes[0].model_copy(update={"text": "earnings"})
    moved = base.model_copy(update={"outcomes": [*base.outcomes, earnings]})
    _approve_version(conn, walk, 3, moved)
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert listed.plan_inputs_changed is True


def test_plan_inputs_changed_is_true_when_the_pinned_version_cannot_be_read(
    conn: Connection,
) -> None:
    """It agrees with the shortlist opener, which refuses that case as ``plan_stale``."""
    walk = _Walk(conn)
    walk.option("Youth guarantee", origin="added_by_you")
    walk.build(_Scripted())
    conn.execute(
        update(task_plan)
        .where(task_plan.c.task_id == walk.task_id)
        .where(task_plan.c.version == 2)
        .values(payload={"not": "a scoping plan"}, status="superseded")
    )
    base = scoping_plan()
    _approve_version(
        conn,
        walk,
        3,
        base.model_copy(update={"where": base.where.model_copy(update={"text": "Wales"})}),
    )
    listed = repository.longlist_out(conn, walk.task_id)
    assert listed is not None
    assert listed.plan_inputs_changed is True


def test_a_longlist_theme_lists_the_documents_of_its_options(
    engine: Engine, tmp_path: Path
) -> None:
    """Task 058, round 14: on a scoping task ``evidence?theme=<longlist theme>``
    lists the union of its options' documents; an unknown theme lists none."""
    with tenancy_client(tmp_path) as (client, (owner, colleague, _)):
        built = _org_build(engine, owner, colleague)
        guarantee = built.options["Youth guarantee"]
        mentoring = built.options["Mentoring"]
        theme_id = uuid.uuid4()
        with engine.begin() as conn:
            conn.execute(
                update(longlist_result)
                .where(longlist_result.c.task_id == built.task_id)
                .values(
                    themes=[
                        {
                            "theme_id": str(theme_id),
                            "name": "Guarantees",
                            "description": "Offers made to every young person.",
                            "option_ids": [str(guarantee), str(mentoring)],
                        }
                    ]
                )
            )
        body = _longlist(client, built.task_id, owner.headers).json()
        themes = [theme for theme in body["themes"] if theme["option_ids"]]
        assert [theme["theme_id"] for theme in themes] == [str(theme_id)]
        listed_count = None
        with engine.connect() as conn:
            for theme in themes:
                expected = {
                    str(tss)
                    for tss in conn.execute(
                        select(option_membership.c.task_source_snapshot_id).where(
                            option_membership.c.task_id == built.task_id,
                            option_membership.c.option_id.in_(
                                [uuid.UUID(oid) for oid in theme["option_ids"]]
                            ),
                            option_membership.c.task_source_snapshot_id.is_not(None),
                        )
                    ).scalars()
                }
                listed = client.get(
                    f"/api/v1/tasks/{built.task_id}/evidence",
                    params={"theme": theme["theme_id"], "page_size": 200},
                    headers=owner.headers,
                )
                assert listed.status_code == 200, listed.text
                assert {row["source_id"] for row in listed.json()["data"]} == expected
                assert expected
                # Round 14: the theme's count is these documents, each once.
                listed_count = theme["document_count"]
                assert listed_count == len(expected)
        assert listed_count is not None
        unknown = client.get(
            f"/api/v1/tasks/{built.task_id}/evidence",
            params={"theme": str(uuid.uuid4())},
            headers=owner.headers,
        ).json()
        assert unknown["data"] == []
