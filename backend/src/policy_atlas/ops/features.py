"""The writes behind the ops pages' features: settings, defaults and order (ADR 0052).

A *setting* is an operator's on or off for one feature on one person, cohort or
organisation; no setting means the subject inherits. The *default* is what a
person gets when no setting applies, and the *order* is where each feature sits
on the product's New page. The rule that turns these into a person's access is
``feature_access_for`` in :mod:`policy_atlas.api.routers.common`.

Each function takes an open connection inside the caller's transaction and
returns what changed, before and after. The route writes the one ``ops_action``
row with :func:`policy_atlas.ops.commands.record_action` in the same transaction,
as the quota routes do.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from policy_atlas.api.routers.common import feature_defaults, feature_order
from policy_atlas.api.settings import Settings
from policy_atlas.core import advisory_locks
from policy_atlas.core.schema import (
    FEATURE_KEYS,
    app_user,
    cohort,
    feature_access,
    feature_default,
    organisation,
)
from policy_atlas.ops.errors import NotFound, OpsError

#: A subject's table, by the column that names it in ``feature_access``.
_SUBJECTS = {"user_id": app_user, "cohort_id": cohort, "org_id": organisation}


def _show(value: bool | None) -> str:
    """An audit word for one value: on, off, or inherit."""
    return "inherit" if value is None else "on" if value else "off"


@dataclass(frozen=True)
class FeaturesChange:
    """One subject's settings before and after, every feature in ``FEATURE_KEYS`` order."""

    who: str
    before: Mapping[str, bool | None]
    after: Mapping[str, bool | None]

    def summary(self) -> str:
        """Render the change for a bulk result."""
        return f"features for {self.audit_target()}"

    def audit_target(self) -> str:
        """The audit row's target: who, then each feature before and after."""
        changes = ", ".join(
            f"{key} {_show(self.before[key])} → {_show(self.after[key])}" for key in FEATURE_KEYS
        )
        return f"{self.who}: {changes}"


@dataclass(frozen=True)
class DefaultChange:
    """One feature's default before and after."""

    feature: str
    before: bool
    after: bool

    def audit_target(self) -> str:
        """The audit row's target: the feature, then the default before and after."""
        return f"{self.feature}: default {_show(self.before)} → {_show(self.after)}"


@dataclass(frozen=True)
class OrderChange:
    """The order of the features on the New page, before and after."""

    before: Sequence[str]
    after: Sequence[str]

    def audit_target(self) -> str:
        """The audit row's target: the whole order before and after."""
        return f"order {', '.join(self.before)} → {', '.join(self.after)}"


def set_features(
    conn: Connection,
    *,
    user_id: str | None = None,
    cohort_id: uuid.UUID | None = None,
    org_id: uuid.UUID | None = None,
    values: Mapping[str, bool | None],
) -> FeaturesChange:
    """Set every feature on exactly one person, cohort or organisation.

    ``None`` deletes the setting, so the subject inherits. A feature whose value
    is unchanged is not touched.

    Args:
        conn: Open connection inside the command transaction.
        user_id: The person; exactly one of the three subjects is given.
        cohort_id: The cohort.
        org_id: The organisation.
        values: Every feature key mapped to on, off or ``None`` (inherit).

    Returns:
        Each feature's setting before and after.

    Raises:
        OpsError: Not exactly one subject, or not exactly the known features.
        NotFound: The subject does not exist.
    """
    given = [
        (column, value)
        for column, value in (("user_id", user_id), ("cohort_id", cohort_id), ("org_id", org_id))
        if value is not None
    ]
    if len(given) != 1:
        raise OpsError("give exactly one of user_id, cohort_id or org_id")
    if set(values) != set(FEATURE_KEYS):
        raise OpsError(f"give a value for each feature: {', '.join(FEATURE_KEYS)}")
    column, identifier = given[0]
    table = _SUBJECTS[column]
    # Lock the subject, so two saves for it run one after the other.
    found = conn.execute(
        select(table.c[column]).where(table.c[column] == identifier).with_for_update()
    ).one_or_none()
    if found is None:
        raise NotFound(f"no {column.removesuffix('_id')} {identifier}")
    subject = feature_access.c[column] == identifier
    stored = dict(conn.execute(
        select(feature_access.c.feature, feature_access.c.enabled).where(subject)
    ).tuples().all())
    now = datetime.now(UTC)
    for key in FEATURE_KEYS:
        if values[key] == stored.get(key):
            continue
        conn.execute(delete(feature_access).where(subject, feature_access.c.feature == key))
        if values[key] is not None:
            conn.execute(insert(feature_access).values(
                feature=key, enabled=values[key], updated_at=now, **{column: identifier}
            ))
    return FeaturesChange(
        who=str(identifier),
        before={key: stored.get(key) for key in FEATURE_KEYS},
        after={key: values[key] for key in FEATURE_KEYS},
    )


def _lock_defaults(conn: Connection) -> None:
    """Wait for any other write to the defaults or order to commit first."""
    # So the value read as "before" for the audit row is the one this write replaces.
    advisory_locks.take(conn, advisory_locks.feature_defaults())


def set_default(
    conn: Connection, *, feature: str, enabled: bool, settings: Settings
) -> DefaultChange:
    """Store one feature's default for this environment.

    A stored default wins over the starting default from the configuration.

    Args:
        conn: Open connection inside the command transaction.
        feature: The feature key.
        enabled: The new default, on or off.
        settings: Application settings giving the starting defaults, for the
            value before.

    Returns:
        The default before and after.

    Raises:
        NotFound: The key is not a feature.
    """
    if feature not in FEATURE_KEYS:
        raise NotFound(f"no feature {feature}")
    _lock_defaults(conn)
    before = feature_defaults(conn, settings=settings)[feature].enabled
    now = datetime.now(UTC)
    conn.execute(
        pg_insert(feature_default)
        .values(feature=feature, enabled=enabled, updated_at=now)
        .on_conflict_do_update(
            index_elements=[feature_default.c.feature],
            set_={"enabled": enabled, "updated_at": now},
        )
    )
    return DefaultChange(feature=feature, before=before, after=enabled)


def set_order(conn: Connection, *, order: Sequence[str]) -> OrderChange:
    """Store the order of the features on the New page, the same for everyone.

    Args:
        conn: Open connection inside the command transaction.
        order: Every feature key once, in the new order.

    Returns:
        The order before and after.

    Raises:
        OpsError: The list is not every feature key exactly once.
    """
    if sorted(order) != sorted(FEATURE_KEYS):
        raise OpsError(f"give each feature once: {', '.join(FEATURE_KEYS)}")
    _lock_defaults(conn)
    before = feature_order(conn)
    now = datetime.now(UTC)
    statement = pg_insert(feature_default).values(
        [{"feature": key, "position": position, "updated_at": now}
         for position, key in enumerate(order)]
    )
    conn.execute(statement.on_conflict_do_update(
        index_elements=[feature_default.c.feature],
        set_={"position": statement.excluded.position, "updated_at": now},
    ))
    return OrderChange(before=before, after=list(order))
