"""The feature settings and defaults tables, at the stored-row boundary.

The database itself refuses a malformed setting, deletes a subject's settings
with the subject, and lets the ops server's login (``pa_ops``) do its writes.
Every test runs on the rolled-back ``conn`` fixture, so nothing is committed.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from policy_atlas.core.schema import (
    app_user,
    cohort,
    feature_access,
    feature_default,
    organisation,
)
from tests.api.org_support import make_org, make_user


def _now() -> datetime:
    return datetime.now(UTC)


def _cohort(conn: Connection) -> uuid.UUID:
    cohort_id = uuid.uuid4()
    conn.execute(
        cohort.insert().values(cohort_id=cohort_id, name=f"Pilot {cohort_id}", created_at=_now())
    )
    return cohort_id


def _set(conn: Connection, feature: str = "theory_of_change", **subject: Any) -> None:
    conn.execute(
        feature_access.insert().values(feature=feature, enabled=True, updated_at=_now(), **subject)
    )


def _settings(conn: Connection) -> int:
    return len(conn.execute(select(feature_access)).all())


def test_a_setting_with_two_subjects_is_refused(conn: Connection) -> None:
    user_id = make_user(conn)
    with pytest.raises(IntegrityError, match="ck_feature_access_one_subject"):
        _set(conn, user_id=user_id, org_id=make_org(conn))


@pytest.mark.parametrize(("column", "make", "index"), [
    ("user_id", make_user, "uq_feature_access_user"),
    ("cohort_id", _cohort, "uq_feature_access_cohort"),
    ("org_id", make_org, "uq_feature_access_org"),
])
def test_a_second_setting_for_the_same_feature_and_subject_is_refused(
    conn: Connection, column: str, make: Callable[[Connection], Any], index: str
) -> None:
    subject = make(conn)
    _set(conn, **{column: subject})
    with pytest.raises(IntegrityError, match=index):
        _set(conn, **{column: subject})


def test_an_unknown_feature_key_is_refused_for_a_default(conn: Connection) -> None:
    with pytest.raises(IntegrityError, match="ck_feature_default_feature"):
        conn.execute(
            feature_default.insert().values(feature="map_stakeholders", updated_at=_now())
        )


def test_an_unknown_feature_key_is_refused_for_a_setting(conn: Connection) -> None:
    with pytest.raises(IntegrityError, match="ck_feature_access_feature"):
        _set(conn, feature="map_stakeholders", user_id=make_user(conn))


def test_deleting_a_person_removes_their_settings(conn: Connection) -> None:
    user_id = make_user(conn)
    _set(conn, user_id=user_id)
    conn.execute(delete(app_user).where(app_user.c.user_id == user_id))
    assert _settings(conn) == 0


def test_deleting_a_cohort_removes_its_settings(conn: Connection) -> None:
    cohort_id = _cohort(conn)
    _set(conn, cohort_id=cohort_id)
    conn.execute(delete(cohort).where(cohort.c.cohort_id == cohort_id))
    assert _settings(conn) == 0


def test_deleting_an_organisation_removes_its_settings(conn: Connection) -> None:
    org_id = make_org(conn)
    _set(conn, org_id=org_id)
    conn.execute(delete(organisation).where(organisation.c.org_id == org_id))
    assert _settings(conn) == 0


def test_pa_ops_reads_inserts_updates_and_deletes_settings(conn: Connection) -> None:
    user_id = make_user(conn)
    conn.execute(text("SET LOCAL ROLE pa_ops"))
    _set(conn, user_id=user_id)
    conn.execute(
        update(feature_access).where(feature_access.c.user_id == user_id).values(enabled=False)
    )
    assert conn.execute(select(feature_access.c.enabled)).scalar_one() is False
    conn.execute(delete(feature_access).where(feature_access.c.user_id == user_id))
    assert _settings(conn) == 0


def test_pa_ops_reads_inserts_and_updates_defaults(conn: Connection) -> None:
    conn.execute(text("SET LOCAL ROLE pa_ops"))
    conn.execute(
        feature_default.insert().values(feature="options_scoping", enabled=True, updated_at=_now())
    )
    conn.execute(
        update(feature_default)
        .where(feature_default.c.feature == "options_scoping")
        .values(enabled=None, position=2)
    )
    stored = conn.execute(select(feature_default.c.enabled, feature_default.c.position)).one()
    assert tuple(stored) == (None, 2)
