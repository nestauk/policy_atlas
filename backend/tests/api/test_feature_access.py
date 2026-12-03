"""One rule for which features a person has (ADR 0052).

``feature_access_for`` picks the first rung that exists: the person's own
setting, a cohort's, the organisation's, the default. The unit cases drive the
rule on the rolled-back ``conn``; the route cases prove that ``/me`` reports it
and that switching a feature off leaves existing tasks readable, through
``tenancy_client`` against committed rows that each test removes again.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, insert, update
from sqlalchemy.engine import Connection, Engine

from policy_atlas.api.routers.common import (
    FeatureAccess,
    LimitSource,
    effective_limits,
    feature_access,
    feature_access_for,
    feature_order,
)
from policy_atlas.api.settings import Settings
from policy_atlas.core.schema import (
    FEATURE_KEYS,
    app_user,
    cohort,
    cohort_member,
    feature_default,
)
from policy_atlas.core.schema import feature_access as feature_setting
from tests.api.org_support import (
    make_cohort,
    make_org,
    make_user,
    ops_enrol,
    seeded,
    set_feature,
    tenancy_client,
    unregistered_user,
)
from tests.api.resource_support import remove_committed_tasks  # noqa: F401 — autouse

#: The server's own starting default: Evidence search only.
SETTINGS = Settings("i", "c", None, None, "o", "db")

TOC = "theory_of_change"


def _access(conn: Connection, user_id: str, feature: str = TOC) -> FeatureAccess:
    return feature_access(conn, user_id, settings=SETTINGS)[feature]


def _cohort(conn: Connection, user_id: str, name: str, **overrides: object) -> uuid.UUID:
    """One cohort with a suite-unique name that starts with ``name``, joined by the person."""
    return make_cohort(conn, name=name, members=[user_id], **overrides)


def _name(conn: Connection, cohort_id: uuid.UUID) -> str:
    return str(conn.execute(cohort.select().where(cohort.c.cohort_id == cohort_id))
               .mappings().one()["name"])


def _store_default(conn: Connection, feature: str, **values: object) -> None:
    conn.execute(insert(feature_default).values(feature=feature, updated_at=datetime.now(UTC),
                                                **values))


# --- the rule ------------------------------------------------------------------


def test_with_no_configuration_only_evidence_search_is_on(conn: Connection) -> None:
    access = feature_access(conn, make_user(conn), settings=SETTINGS)
    assert list(access) == list(FEATURE_KEYS)
    assert {key: value.enabled for key, value in access.items()} == {
        "evidence_search": True, "options_scoping": False, "theory_of_change": False,
    }
    assert {value.source for value in access.values()} == {LimitSource("default")}


def test_a_stored_default_wins_over_the_starting_default(conn: Connection) -> None:
    user_id = make_user(conn)
    _store_default(conn, TOC, enabled=True)
    _store_default(conn, "evidence_search", enabled=False)
    _store_default(conn, "options_scoping", enabled=None, position=1)
    access = feature_access(conn, user_id, settings=SETTINGS)
    assert access[TOC] == FeatureAccess(True, LimitSource("default"))
    assert access["evidence_search"] == FeatureAccess(False, LimitSource("default"))
    # A row that stores only a position keeps the starting default.
    assert access["options_scoping"] == FeatureAccess(False, LimitSource("default"))


def test_the_organisation_wins_over_the_default(conn: Connection) -> None:
    org_id = make_org(conn)
    user_id = make_user(conn, org_id=org_id)
    set_feature(conn, TOC, True, org_id=org_id)
    access = _access(conn, user_id)
    assert access.enabled is True
    assert access.source.kind == "organisation"
    # A person in no organisation gets nothing from it.
    assert _access(conn, make_user(conn)).enabled is False


def test_a_cohort_wins_over_the_organisation(conn: Connection) -> None:
    org_id = make_org(conn)
    user_id = make_user(conn, org_id=org_id)
    set_feature(conn, TOC, True, org_id=org_id)
    cohort_id = _cohort(conn, user_id, "pilot")
    set_feature(conn, TOC, False, cohort_id=cohort_id)
    assert _access(conn, user_id) == FeatureAccess(
        False, LimitSource("cohort", _name(conn, cohort_id))
    )


def test_the_person_wins_over_every_cohort(conn: Connection) -> None:
    user_id = make_user(conn)
    set_feature(conn, TOC, True, cohort_id=_cohort(conn, user_id, "pilot"))
    set_feature(conn, TOC, False, user_id=user_id)
    assert _access(conn, user_id) == FeatureAccess(False, LimitSource("person"))
    set_feature(conn, TOC, True, user_id=user_id)
    assert _access(conn, user_id) == FeatureAccess(True, LimitSource("person"))


def test_on_from_one_of_two_cohorts_wins_and_names_that_cohort(conn: Connection) -> None:
    user_id = make_user(conn)
    # Name order and join order both favour the "off" cohort, so only "on wins" picks "on".
    on = _cohort(conn, user_id, "zz on")
    conn.execute(update(cohort_member).where(cohort_member.c.cohort_id == on)
                 .values(added_at=datetime.now(UTC) - timedelta(days=10)))
    set_feature(conn, TOC, True, cohort_id=on)
    set_feature(conn, TOC, False, cohort_id=_cohort(conn, user_id, "aa off"))
    assert _access(conn, user_id) == FeatureAccess(True, LimitSource("cohort", _name(conn, on)))


def test_two_cohorts_that_say_on_name_the_first_by_name(conn: Connection) -> None:
    user_id = make_user(conn)
    first = _cohort(conn, user_id, "aa")
    for cohort_id in (_cohort(conn, user_id, "zz"), first):
        set_feature(conn, TOC, True, cohort_id=cohort_id)
    assert _access(conn, user_id).source == LimitSource("cohort", _name(conn, first))


def test_the_feature_and_the_quota_name_the_same_first_cohort(conn: Connection) -> None:
    """Names that differ in case sort the same way for features as for quotas."""
    user_id = make_user(conn)
    for name in ("alpha", "Beta"):
        set_feature(conn, TOC, True,
                    cohort_id=_cohort(conn, user_id, name, task_quota_per_year=5))
    quota_from = effective_limits(conn, user_id, settings=SETTINGS).task_quota_from
    assert _access(conn, user_id).source == quota_from


def test_an_administrator_gets_no_feature_the_rule_does_not_give(conn: Connection) -> None:
    user_id = make_user(conn)
    conn.execute(update(app_user).where(app_user.c.user_id == user_id).values(is_admin=True))
    assert _access(conn, user_id) == FeatureAccess(False, LimitSource("default"))


def test_a_person_with_no_account_row_gets_the_defaults(conn: Connection) -> None:
    _store_default(conn, TOC, enabled=True)
    user_id = unregistered_user()
    access = feature_access(conn, user_id, settings=SETTINGS)
    assert {key: value.enabled for key, value in access.items()} == {
        "evidence_search": True, "options_scoping": False, "theory_of_change": True,
    }


def test_a_deactivated_person_is_resolved_by_name_and_left_out_of_everyone(
    conn: Connection,
) -> None:
    user_id = make_user(conn)
    set_feature(conn, TOC, True, user_id=user_id)
    conn.execute(update(app_user).where(app_user.c.user_id == user_id)
                 .values(deactivated_at=datetime.now(UTC)))
    assert feature_access_for(conn, [user_id], settings=SETTINGS)[user_id][TOC].enabled is True
    assert user_id not in feature_access_for(conn, None, settings=SETTINGS)


def test_one_person_many_people_and_everyone_give_the_same_answer(conn: Connection) -> None:
    org_id = make_org(conn)
    user_id = make_user(conn, org_id=org_id)
    other = make_user(conn)
    set_feature(conn, TOC, True, org_id=org_id)
    set_feature(conn, "options_scoping", True, cohort_id=_cohort(conn, user_id, "pilot"))
    set_feature(conn, "evidence_search", False, user_id=user_id)
    one = feature_access(conn, user_id, settings=SETTINGS)
    assert one == feature_access_for(conn, [user_id, other], settings=SETTINGS)[user_id]
    assert one == feature_access_for(conn, None, settings=SETTINGS)[user_id]
    assert [value.enabled for value in one.values()] == [False, True, True]


def test_the_order_is_the_code_list_until_positions_are_stored(conn: Connection) -> None:
    assert feature_order(conn) == list(FEATURE_KEYS)
    # A feature without a position follows the ones with one.
    _store_default(conn, TOC, position=0)
    assert feature_order(conn) == [TOC, "evidence_search", "options_scoping"]
    _store_default(conn, "options_scoping", position=1)
    _store_default(conn, "evidence_search", position=2)
    assert feature_order(conn) == [TOC, "options_scoping", "evidence_search"]


# --- the routes that read it -----------------------------------------------------


def _clear_features(engine: Engine, user_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(delete(feature_setting).where(feature_setting.c.user_id == user_id))


def test_me_reports_the_rules_answer_in_the_saved_order(engine: Engine, tmp_path: Path) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (caller,)):
        try:
            with seeded(engine) as conn:
                ops_enrol(conn, user_id=caller.user_id)
                set_feature(conn, "evidence_search", False, user_id=caller.user_id)
            features = client.get("/api/v1/me", headers=caller.headers).json()["features"]
            settings = client.app.state.settings  # type: ignore[attr-defined]
            with engine.connect() as conn:
                access = feature_access(conn, caller.user_id, settings=settings)
                order = feature_order(conn)
            assert features == [{"key": key, "enabled": access[key].enabled} for key in order]
            assert {"key": "evidence_search", "enabled": False} in features
        finally:
            _clear_features(engine, caller.user_id)


def test_a_task_still_reads_after_its_capability_is_switched_off(
    engine: Engine, tmp_path: Path
) -> None:
    with tenancy_client(tmp_path, count=1) as (client, (owner,)):
        try:
            with seeded(engine) as conn:
                ops_enrol(conn, user_id=owner.user_id)
            created = client.post(
                "/api/v1/tasks",
                headers=owner.headers,
                json={"name": "Theory", "question": "Q?", "capability": TOC},
            )
            assert created.status_code == 201, created.text
            with seeded(engine) as conn:
                set_feature(conn, TOC, False, user_id=owner.user_id)
            read = client.get(f"/api/v1/tasks/{created.json()['task_id']}",
                              headers=owner.headers)
            assert read.status_code == 200, read.text
            assert read.json()["capability"] == TOC
        finally:
            _clear_features(engine, owner.user_id)
