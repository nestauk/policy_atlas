"""Private contract-projection helpers shared by API routers.

The owner-only row helpers this module used to carry (``owned_task``,
``owned_project``, ``_owned_conversation``) are gone: every task-,
project- and conversation-scoped route now resolves through the graded
helpers in ``access`` (task 033). What is left is projection and display.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, cast

from sqlalchemy import ColumnElement, Text, case, exists, func, literal, null, select, union_all
from sqlalchemy import cast as cast_sql
from sqlalchemy.engine import Connection, RowMapping

from policy_atlas.api.contract import LatestRun, RunOut, StageKey, TaskLinkOut, TaskOut
from policy_atlas.api.contract.runs import TocWalkKind, WaitingReason
from policy_atlas.api.contract.tasks import LABS_KINDS
from policy_atlas.api.identity import owner_display_for
from policy_atlas.api.routers.access import readable_task_leg
from policy_atlas.api.run_queue import run_end_facts, token_guard_holds, waiting_reason
from policy_atlas.api.settings import Settings
from policy_atlas.api.stage_vocabulary import presentation, stage_for_payload
from policy_atlas.core import run_status
from policy_atlas.core.run_status import parentless_walk
from policy_atlas.core.schema import (
    FEATURE_KEYS,
    app_user,
    artefact,
    capability_run,
    cohort,
    cohort_member,
    event_log,
    evidence_scope,
    feature_default,
    labs_object,
    longlist_result,
    option,
    option_assessment,
    organisation,
    project_membership,
    runs,
    task,
    task_link,
    task_plan,
)
from policy_atlas.core.schema import feature_access as feature_setting
from policy_atlas.evidence_search.assess.screen import effective_screen_rows
from policy_atlas.options_scoping.shortlist.shortlist_note import PLACE_STATES
from policy_atlas.runtime.capability_registry import OPTIONS_SCOPING, THEORY_OF_CHANGE
from policy_atlas.runtime.toc_plan import (
    TOC_CHECK_MODE_KEY,
    TOC_DRAFT_WALK_KEY,
    TOC_PURPOSE,
    TOC_REVIEW_FIRST_KEY,
    TOC_WALK_CHECK,
    TOC_WALK_DRAFT,
    TOC_WALK_KEY,
)

#: Sentinel for "resolve the owner's display name yourself". Distinct from
#: ``None``, which is a legitimate resolved value (an ownerless row).
_RESOLVE = object()




LimitKind = Literal["person", "cohort", "organisation", "default", "administrator"]


@dataclass(frozen=True)
class LimitSource:
    """Where one limit came from: a fixed kind, plus the cohort's or organisation's name."""

    kind: LimitKind
    name: str | None = None


@dataclass(frozen=True)
class Limits:
    """Effective task and simultaneous-run limits for one person."""

    task_quota: int | None
    runs: int | None
    # Where each limit came from, for the ops pages. Not part of equality:
    # callers compare the numbers.
    task_quota_from: LimitSource = field(
        default_factory=lambda: LimitSource("default"), compare=False
    )
    runs_from: LimitSource = field(default_factory=lambda: LimitSource("default"), compare=False)


def active_parentless_walk(conn: Connection, task_id: uuid.UUID) -> RowMapping | None:
    """Return the task's running or paused parentless walk, or ``None``.

    The admission fences' one question: any such walk refuses a new walk,
    a plan edit and a longlist action.

    Args:
        conn: Open database connection.
        task_id: The task.

    Returns:
        The walk's ``capability_run_id``, ``status`` and ``plan_version``.
    """
    return conn.execute(
        select(
            capability_run.c.capability_run_id,
            capability_run.c.status,
            capability_run.c.plan_version,
        )
        .where(capability_run.c.task_id == task_id)
        .where(capability_run.c.status.in_(run_status.ACTIVE))
        .where(parentless_walk())
        .limit(1)
    ).mappings().one_or_none()


def tasks_created_since(conn: Connection, user_id: str, *, days: int) -> int:
    """Count the tasks one person created in the last ``days`` days (task 064a, Q8).

    By the database clock, never the API's. Archived tasks count: archiving
    does not give a task back to the quota.

    Args:
        conn: Open database connection.
        user_id: The person, matched on ``task.owner_user_id``.
        days: The window's length.

    Returns:
        How many of the person's task rows were created inside the window.
    """
    return int(
        conn.execute(
            select(func.count())
            .select_from(task)
            .where(task.c.owner_user_id == user_id)
            .where(created_in_last_days(days))
        ).scalar_one()
    )


def created_in_last_days(days: int) -> ColumnElement[bool]:
    """The predicate "this task was created in the last ``days`` days", by the database clock.

    Shared by the quota check and the ops people list (task 065), so the two
    counts never drift. ``make_interval(years, months, weeks, days)``: the
    length is a bound parameter, not text spliced into the statement.
    """
    return task.c.created_at >= func.now() - func.make_interval(0, 0, 0, days)


def effective_limits(conn: Connection, user_id: str, *, settings: Settings) -> Limits:
    """Resolve one person's limits: their own override, a cohort's, their organisation's, settings.

    A stored ``0`` means no limit and comes back as ``None``. An
    administrator's limits are both ``None`` (ADR 0045). The task-create
    check, the run-cap sites and ``/me`` call this, and nothing else reads
    the override columns. A cohort's number sits between the person's and
    the organisation's. When several of the person's cohorts set a limit,
    the most generous wins, for each limit on its own (ADR 0052): "no limit"
    first, then the highest number. The source is that cohort, the first by
    name when two give the same value.

    Args:
        conn: Open database connection.
        user_id: The person's Cognito subject.
        settings: Application settings providing the default limits.

    Returns:
        Effective task and run limits, with ``None`` meaning unlimited.
    """
    def from_cohort(column: ColumnElement[Any]) -> Any:
        """The most generous cohort that sets this limit: its value and name, as a row."""
        return (
            select(column, cohort.c.name)
            .select_from(
                cohort_member.join(cohort, cohort.c.cohort_id == cohort_member.c.cohort_id)
            )
            .where(cohort_member.c.user_id == user_id, column.is_not(None))
            # 0 (no limit) first, then the highest number, then the name.
            .order_by((column == 0).desc(), column.desc(), cohort.c.name)
            .limit(1)
        )

    row = conn.execute(
        select(
            app_user.c.is_admin,
            app_user.c.task_quota_per_year.label("user_task_quota"),
            app_user.c.runs_per_user.label("user_runs"),
            organisation.c.name.label("org_name"),
            organisation.c.task_quota_per_year.label("org_task_quota"),
            organisation.c.runs_per_user.label("org_runs"),
        )
        .select_from(app_user.outerjoin(organisation, organisation.c.org_id == app_user.c.org_id))
        .where(app_user.c.user_id == user_id)
    ).mappings().one_or_none()
    if row is None:
        default = LimitSource("default")
        return _limits((settings.task_quota_per_year, default), (settings.runs_per_user, default))
    if row["is_admin"]:
        # Administrators are exempt from both limits; an override on their row
        # does not pull them back under.
        admin = LimitSource("administrator")
        return _limits((0, admin), (0, admin))

    def resolve(own: int | None, cohort_column: ColumnElement[Any], org_value: int | None,
                default: int) -> tuple[int, LimitSource]:
        if own is not None:
            return own, LimitSource("person")
        found = conn.execute(from_cohort(cohort_column)).one_or_none()
        if found is not None:
            return int(found[0]), LimitSource("cohort", str(found[1]))
        if org_value is not None:
            return org_value, LimitSource("organisation", str(row["org_name"]))
        return default, LimitSource("default")

    return _limits(
        resolve(row["user_task_quota"], cohort.c.task_quota_per_year, row["org_task_quota"],
                settings.task_quota_per_year),
        resolve(row["user_runs"], cohort.c.runs_per_user, row["org_runs"],
                settings.runs_per_user),
    )


def _limits(task_quota: tuple[int, LimitSource], runs: tuple[int, LimitSource]) -> Limits:
    """Build limits from (value, source) pairs; a stored 0 means no limit."""
    return Limits(
        task_quota=None if task_quota[0] == 0 else task_quota[0],
        runs=None if runs[0] == 0 else runs[0],
        task_quota_from=task_quota[1],
        runs_from=runs[1],
    )


@dataclass(frozen=True)
class FeatureAccess:
    """Whether one feature is on for one person, and where that answer came from."""

    enabled: bool
    source: LimitSource


def feature_access_for(
    conn: Connection, user_ids: Sequence[str] | None, *, settings: Settings
) -> dict[str, dict[str, FeatureAccess]]:
    """Work out which features each person has, with the source of each answer.

    For one person and one feature the first of these that exists wins: the
    person's own setting, a cohort's, the organisation's, the default (ADR
    0052). Among several cohorts with a setting, on wins; the source is the
    first of those cohorts by name. The default is the one an operator
    stored, else the starting default in ``settings.features_on``. Task
    creation, ``/me`` and the ops pages all ask here, so they always agree.

    Two queries whatever the number of people: one reads every setting that
    applies to them, one reads the stored defaults.

    Args:
        conn: Open database connection.
        user_ids: The people to resolve. A person named here is resolved even
            when deactivated, and a person with no account row gets the
            defaults. ``None`` means every person who is not deactivated.
        settings: Application settings giving the starting defaults.

    Returns:
        For each person, each feature key mapped to its access, in the order
        of ``FEATURE_KEYS``.
    """
    own = select(
        feature_setting.c.user_id, feature_setting.c.feature, feature_setting.c.enabled,
        literal("person").label("kind"), null().label("name"),
    ).where(feature_setting.c.user_id.is_not(None))
    by_cohort = select(
        cohort_member.c.user_id, feature_setting.c.feature, feature_setting.c.enabled,
        literal("cohort").label("kind"), cohort.c.name,
    ).select_from(
        feature_setting.join(cohort, cohort.c.cohort_id == feature_setting.c.cohort_id).join(
            cohort_member, cohort_member.c.cohort_id == cohort.c.cohort_id
        )
    )
    by_org = select(
        app_user.c.user_id, feature_setting.c.feature, feature_setting.c.enabled,
        literal("organisation").label("kind"), organisation.c.name,
    ).select_from(
        feature_setting.join(organisation, organisation.c.org_id == feature_setting.c.org_id).join(
            app_user, app_user.c.org_id == organisation.c.org_id
        )
    )
    applies = union_all(own, by_cohort, by_org).subquery()
    query = select(
        app_user.c.user_id, applies.c.feature, applies.c.enabled, applies.c.kind,
        applies.c.name,
    ).select_from(
        app_user.outerjoin(applies, applies.c.user_id == app_user.c.user_id)
    ).order_by(applies.c.name)  # The database's collation, as effective_limits uses.
    if user_ids is None:
        query = query.where(app_user.c.deactivated_at.is_(None))
    else:
        query = query.where(app_user.c.user_id.in_(list(user_ids)))
    found: dict[str, list[RowMapping]] = {user_id: [] for user_id in user_ids or ()}
    for setting in conn.execute(query).mappings():
        rows = found.setdefault(setting["user_id"], [])
        if setting["feature"] is not None:
            rows.append(setting)

    defaults = feature_defaults(conn, settings=settings)
    return {
        user_id: {key: _resolve_feature(rows, key, defaults[key]) for key in FEATURE_KEYS}
        for user_id, rows in found.items()
    }


def feature_defaults(conn: Connection, *, settings: Settings) -> dict[str, FeatureAccess]:
    """Return each feature's default: the one an operator stored, else the starting default.

    Args:
        conn: Open database connection.
        settings: Application settings giving the starting defaults.

    Returns:
        Each feature key mapped to its default, in the order of ``FEATURE_KEYS``.
    """
    stored = dict(conn.execute(
        select(feature_default.c.feature, feature_default.c.enabled)
        .where(feature_default.c.enabled.is_not(None))
    ).tuples().all())
    return {
        key: FeatureAccess(stored.get(key, key in settings.features_on), LimitSource("default"))
        for key in FEATURE_KEYS
    }


def _resolve_feature(
    rows: list[RowMapping], key: str, default: FeatureAccess
) -> FeatureAccess:
    """Pick one feature's access from one person's settings; the first rung that exists wins."""
    mine = [row for row in rows if row["feature"] == key]
    for kind in ("person", "cohort", "organisation"):
        level = [row for row in mine if row["kind"] == kind]
        if level:
            # Among cohorts, on wins; the first by name (rows arrive sorted) gives the source.
            enabled = any(row["enabled"] for row in level)
            chosen = next(row for row in level if row["enabled"] == enabled)
            return FeatureAccess(enabled, LimitSource(kind, chosen["name"]))
    return default


def feature_access(
    conn: Connection, user_id: str, *, settings: Settings
) -> dict[str, FeatureAccess]:
    """Work out which features one person has; :func:`feature_access_for` for one person.

    Args:
        conn: Open database connection.
        user_id: The person's sign-in subject.
        settings: Application settings giving the starting defaults.

    Returns:
        Each feature key mapped to its access, in the order of ``FEATURE_KEYS``.
    """
    return feature_access_for(conn, [user_id], settings=settings)[user_id]


def feature_order(conn: Connection) -> list[str]:
    """Return the feature keys in their order on the New page, the same for everyone.

    Features with a stored position come first, by that position; the others
    follow in the order of ``FEATURE_KEYS``.

    Args:
        conn: Open database connection.

    Returns:
        Every feature key, once.
    """
    positions = dict(conn.execute(
        select(feature_default.c.feature, feature_default.c.position)
        .where(feature_default.c.position.is_not(None))
    ).tuples().all())
    return sorted(
        FEATURE_KEYS,
        key=lambda key: (key not in positions, positions.get(key, 0), FEATURE_KEYS.index(key)),
    )


def executor_walk() -> ColumnElement[bool]:
    """Return the predicate "this walk runs on the walk executor".

    An option search (a walk under a ``targeted`` intent record) runs on the
    option-search pool, never on an executor worker — including the one the
    chat verb *add* starts with no parent — so the capacity counts leave it
    out. The per-task active fence still counts a parentless one.

    Returns:
        A clause over ``capability_run`` for a ``.where()``.
    """
    return ~exists().where(
        evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id,
        evidence_scope.c.task_id == capability_run.c.task_id,
        evidence_scope.c.purpose == "targeted",
    )


#: The kinds whose latest walk leaves out child walks and option searches.
_SCOPED_LATEST = (OPTIONS_SCOPING, THEORY_OF_CHANGE)


def _latest_runs(
    conn: Connection, rows: Sequence[RowMapping | dict[str, Any]]
) -> dict[uuid.UUID, RowMapping]:
    """Return the walk ``TaskOut.latest_run`` reports, for each task of a page, in one statement.

    Unchanged for an Evidence search: the most recent walk. For an
    options-scoping task, the most recent walk that is neither a child walk
    nor an option search (a ``targeted`` intent record) — ADR 0039 decision
    5 — so an option search never becomes "the task's run" to a reader that
    has not yet moved to ``active_run`` and the existence flags. A theory of
    change filters the same way: its item searches are child walks (task 054).

    Args:
        conn: Open database connection.
        rows: The task rows (``task_id`` and ``capability``).

    Returns:
        Task id → its latest walk; a task with none is left out.
    """
    scoped = [row["task_id"] for row in rows if row["capability"] in _SCOPED_LATEST]
    plain = [row["task_id"] for row in rows if row["capability"] not in _SCOPED_LATEST]
    if not rows:
        return {}
    found = conn.execute(
        select(capability_run)
        .select_from(
            capability_run.outerjoin(
                evidence_scope,
                (evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
                & (evidence_scope.c.task_id == capability_run.c.task_id),
            )
        )
        .where(
            capability_run.c.task_id.in_(plain)
            | (
                capability_run.c.task_id.in_(scoped)
                & evidence_scope.c.evidence_scope_id.is_not(None)
                & parentless_walk()
                & evidence_scope.c.purpose.is_distinct_from("targeted")
            )
        )
        .distinct(capability_run.c.task_id)
        .order_by(
            capability_run.c.task_id,
            capability_run.c.started_at.desc(),
            capability_run.c.capability_run_id.desc(),
        )
    ).mappings()
    return {walk["task_id"]: walk for walk in found}


def _active_walks(conn: Connection, task_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, RowMapping]:
    """Each task's latest queued, running or paused walk, children included, in one statement."""
    if not task_ids:
        return {}
    found = conn.execute(
        select(capability_run)
        .where(capability_run.c.task_id.in_(task_ids))
        .where(capability_run.c.status.in_(run_status.ACTIVE))
        .distinct(capability_run.c.task_id)
        .order_by(
            capability_run.c.task_id,
            capability_run.c.started_at.desc(),
            capability_run.c.capability_run_id.desc(),
        )
    ).mappings()
    return {walk["task_id"]: walk for walk in found}


#: The events that start or end a pause. They are the ones the live stream
#: turns into a run status, so a read and the stream give the same times.
_PAUSE_EVENT_TYPES = ("run.parked", "continuation.claimed", "run.interrupted", "run.finished")


def walk_pauses(
    conn: Connection, *, task_id: uuid.UUID, walk_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, float]:
    """Each walk's seconds paused at check-ins, read from the event log.

    A run that waits hours for an answer did not work for hours, so its timer
    leaves the wait out. The event log is the one record of when a walk
    paused and when it carried on; nothing extra is stored. A pause the walk
    is still in is not counted: it has no end yet.

    Args:
        conn: Open database connection.
        task_id: The task.
        walk_ids: The walks to read.

    Returns:
        Walk id → the total seconds of its finished pauses (absent when none).
    """
    return _pauses_of_walks(conn, {walk_id: task_id for walk_id in walk_ids})


def _pauses_of_walks(
    conn: Connection, walks: Mapping[uuid.UUID, uuid.UUID]
) -> dict[uuid.UUID, float]:
    """:func:`walk_pauses` for walks of several tasks at once, in one statement.

    Args:
        conn: Open database connection.
        walks: Walk id → the task it belongs to; only that task's events count.

    Returns:
        Walk id → the total seconds of its finished pauses (absent when none).
    """
    wanted = {str(walk_id): task_id for walk_id, task_id in walks.items()}
    if not wanted:
        return {}
    walk = event_log.c.payload["capability_run_id"].astext
    rows = conn.execute(
        select(event_log.c.task_id, event_log.c.event_type, event_log.c.occurred_at, walk)
        .where(event_log.c.task_id.in_(set(wanted.values())))
        .where(event_log.c.event_type.in_(_PAUSE_EVENT_TYPES))
        .where(walk.in_(wanted))
        .order_by(event_log.c.sequence)
    )
    paused_at: dict[str, datetime] = {}
    seconds: dict[uuid.UUID, float] = {}
    for task_id, event_type, occurred_at, walk_id in rows:
        if wanted[walk_id] != task_id:
            continue
        if event_type == "run.parked":
            paused_at.setdefault(walk_id, occurred_at)
        elif walk_id in paused_at:
            waited = (occurred_at - paused_at.pop(walk_id)).total_seconds()
            seconds[uuid.UUID(walk_id)] = seconds.get(uuid.UUID(walk_id), 0.0) + max(0.0, waited)
    return seconds


def _latest_run_out(
    walk: RowMapping,
    stage: StageKey | None = None,
    paused_seconds: float = 0,
    waiting: WaitingReason | None = None,
) -> LatestRun:
    return LatestRun(
        capability_run_id=walk["capability_run_id"],
        status=walk["status"],
        started_at=walk["started_at"],
        first_claimed_at=walk.get("first_claimed_at"),
        ended_at=walk["ended_at"],
        paused_seconds=paused_seconds,
        waiting_reason=waiting,
        **run_end_facts(walk),
        stage=stage,
        stage_label=presentation(stage)[0] if stage is not None else None,
    )


def _active_stages(
    conn: Connection, actives: Mapping[uuid.UUID, RowMapping]
) -> dict[uuid.UUID, StageKey | None]:
    """Return the public stage each task's active walk last started.

    The walk read is the parentless active walk when there is one, else the
    active row itself: a scoping task whose option searches are running shows
    the longlist walk's stage ("Searching for each option"), not a child's.
    The stage is the walk's latest ``run.started`` event, the row the event
    stream turns into ``stage.started``: either a component run of the walk,
    or, for the option-search fan-out, a row with no component run that
    names the walk in its payload. The full-text screen starts no stage of
    its own, so its rows are skipped. Two statements for any number of tasks.

    Args:
        conn: Open database connection.
        actives: Task id → its latest running or paused walk, children included.

    Returns:
        Task id → the stage key, or ``None`` when the walk has not started a stage.
    """
    if not actives:
        return {}
    parentless: dict[uuid.UUID, uuid.UUID] = dict(
        conn.execute(  # type: ignore[arg-type]
            select(capability_run.c.task_id, capability_run.c.capability_run_id)
            .where(capability_run.c.task_id.in_(list(actives)))
            .where(capability_run.c.status.in_(run_status.ACTIVE))
            .where(parentless_walk())
            .distinct(capability_run.c.task_id)
            .order_by(
                capability_run.c.task_id,
                capability_run.c.started_at.desc(),
                capability_run.c.capability_run_id.desc(),
            )
        ).all()
    )
    walk_of = {
        task_id: str(parentless.get(task_id, active["capability_run_id"]))
        for task_id, active in actives.items()
    }
    payload = event_log.c.payload
    # A row of a component run names its walk through the run; a row with no
    # run names it in its payload.
    walk = case(
        (event_log.c.run_id.is_(None), payload["capability_run_id"].astext),
        else_=cast_sql(runs.c.capability_run_id, Text),
    )
    found = {
        (task_id, walk_id): row_payload
        for task_id, walk_id, row_payload in conn.execute(
            select(event_log.c.task_id, walk, payload)
            .select_from(
                event_log.outerjoin(
                    runs,
                    (runs.c.run_id == event_log.c.run_id)
                    & (runs.c.task_id == event_log.c.task_id),
                )
            )
            .where(event_log.c.task_id.in_(list(actives)))
            .where(event_log.c.event_type == "run.started")
            .where(walk.in_(set(walk_of.values())))
            .where(func.coalesce(payload["component"].astext, "") != "screen_full")
            .where(func.coalesce(payload["registry_component"].astext, "") != "screen_full")
            .distinct(event_log.c.task_id, walk)
            .order_by(event_log.c.task_id, walk, event_log.c.sequence.desc())
        ).tuples()
    }
    stages: dict[uuid.UUID, StageKey | None] = {}
    for task_id, walk_id in walk_of.items():
        row_payload = found.get((task_id, walk_id))
        stages[task_id] = stage_for_payload(row_payload) if isinstance(row_payload, dict) else None
    return stages


def resolve_owner_display(conn: Connection, owner_user_id: str | None) -> str | None:
    """Look up one row owner's display name.

    The single-row path. Listings must **not** call this per row — they join
    ``app_user`` once and hand the joined value to :func:`task_out` — but
    for a route that has already loaded exactly one row, one more indexed
    primary-key lookup is cheaper than reshaping the query.

    Args:
        conn: Open database connection.
        owner_user_id: The row's owner, or ``None`` for an ownerless row.

    Returns:
        The owner's display name, the sub rendering when they have no
        ``app_user`` row, or ``None`` when the row has no owner. Never an
        email (contract § 3b).
    """
    if owner_user_id is None:
        return None
    display_name = conn.execute(
        select(app_user.c.display_name).where(app_user.c.user_id == owner_user_id)
    ).scalar_one_or_none()
    return owner_display_for(owner_user_id, display_name)


def run_artefact_id_column() -> Any:
    """The artefact a capability-run row wrote, as a labelled scalar subquery.

    Selected beside ``capability_run`` so :func:`run_out` can say whether the
    walk produced anything — the fact the scoping start states and the
    baseline band read, instead of guessing from the walk's status.
    """
    return (
        select(artefact.c.artefact_id)
        .where(artefact.c.capability_run_id == capability_run.c.capability_run_id)
        .order_by(artefact.c.created_at.desc())
        .limit(1)
        .scalar_subquery()
        .label("artefact_id")
    )


def run_purpose_column() -> Any:
    """The walk's intent-record purpose, as a labelled scalar subquery.

    Selected beside ``capability_run`` so :func:`run_out` can say what kind of
    walk it is (task 045): the thread keeps option searches out of its run
    blocks. ``None`` for a walk whose scope carries no purpose (an Evidence
    search).
    """
    return (
        select(evidence_scope.c.purpose)
        .where(evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
        .where(evidence_scope.c.task_id == capability_run.c.task_id)
        .limit(1)
        .scalar_subquery()
        .label("purpose")
    )


def run_scope_context_column() -> Any:
    """The walk's intent-record context, as a labelled scalar subquery.

    Selected beside ``capability_run`` so :func:`run_out` can name a theory of
    change walk's kind and the draft a check follows.
    """
    return (
        select(evidence_scope.c.context)
        .where(evidence_scope.c.evidence_scope_id == capability_run.c.evidence_scope_id)
        .where(evidence_scope.c.task_id == capability_run.c.task_id)
        .limit(1)
        .scalar_subquery()
        .label("scope_context")
    )


def _toc_walk(row: RowMapping | dict[str, Any]) -> tuple[TocWalkKind | None, uuid.UUID | None]:
    """A theory-of-change walk's kind and the draft walk a check follows.

    Args:
        row: A capability-run row selected with :func:`run_purpose_column` and
            :func:`run_scope_context_column`.

    Returns:
        ``(kind, follows)``: ``draft``, ``read`` (an uploaded theory's draft
        walk), ``check`` or ``report_update``, and the draft walk's id for a
        check the server started after it; ``(None, None)`` for any other walk.
    """
    context = row.get("scope_context")
    if row.get("purpose") != TOC_PURPOSE or not isinstance(context, dict):
        return None, None
    walk = context.get(TOC_WALK_KEY)
    kind: TocWalkKind | None = None
    if walk == TOC_WALK_DRAFT:
        kind = "read" if context.get(TOC_REVIEW_FIRST_KEY) else "draft"
    elif walk == TOC_WALK_CHECK:
        kind = "report_update" if context.get(TOC_CHECK_MODE_KEY) == "report" else "check"
    draft = context.get(TOC_DRAFT_WALK_KEY)
    return kind, uuid.UUID(draft) if isinstance(draft, str) else None


def run_out(row: RowMapping | dict[str, Any]) -> RunOut:
    """Project one capability-run row into its public contract shape.

    ``artefact_id``, ``purpose`` and the theory-of-change walk fields are read
    when the row was selected with :func:`run_artefact_id_column`,
    :func:`run_purpose_column` and :func:`run_scope_context_column`; a bare
    ``capability_run`` row reports none.
    """
    toc_walk, follows = _toc_walk(row)
    return RunOut(
        capability_run_id=row["capability_run_id"],
        task_id=row["task_id"],
        plan_id=row["plan_id"],
        plan_version=row["plan_version"],
        status=row["status"],
        started_at=row["started_at"],
        first_claimed_at=row.get("first_claimed_at"),
        ended_at=row["ended_at"],
        artefact_id=row.get("artefact_id"),
        parent_capability_run_id=row.get("parent_capability_run_id"),
        purpose=row.get("purpose"),
        toc_walk=toc_walk,
        follows_capability_run_id=follows,
        **run_end_facts(row),
    )


def memberships_for_tasks(
    conn: Connection, task_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Return each task's project ids, ordered by membership age then id."""
    grouped: dict[uuid.UUID, list[uuid.UUID]] = {task_id: [] for task_id in task_ids}
    if not task_ids:
        return grouped
    rows = conn.execute(
        select(project_membership.c.task_id, project_membership.c.project_id)
        .where(project_membership.c.task_id.in_(task_ids))
        .order_by(project_membership.c.created_at, project_membership.c.project_id)
    ).all()
    for task_id, project_id in rows:
        grouped[task_id].append(project_id)
    return grouped


def links_for_tasks(
    conn: Connection, target_task_ids: list[uuid.UUID], *, user_id: str
) -> dict[uuid.UUID, list[TaskLinkOut]]:
    """Read several tasks' "Starts from" Links at once, oldest link first.

    Three queries for the whole page, not three per row: the tasks list is the
    app's main screen and ``task_out`` runs once per row on it.

    **A Link grants no read** (ADR 0037 decision 2), so the source's *name* is
    graded: it is shown only to a caller who holds a read leg on that source
    anyway, and a reader who does not sees ``source_task_name=None``. The
    link's own facts — that this task starts from *that* id, on that pinned
    walk, currently flagged or not — are the target's provenance and stay
    visible, because they are properties of the row the caller is reading.
    The grade is decided inside the join that already fetches the source
    (:func:`access.readable_task_leg`), so this costs no extra query.

    ``flagged`` is derived here rather than stored: a Link whose two
    tasks stop sharing a project is **marked, not broken**. The inheritance
    already happened — the target's plan and its Task Agent context were built
    from that source — so deleting the row would rewrite the target's
    provenance to make a membership change look tidy. Marking it says what is
    true: this came from over there, and over there is no longer alongside.

    Args:
        conn: Open database connection.
        target_task_ids: The tasks whose sources are wanted.
        user_id: The calling subject, whose read grade decides whether each
            source's name is disclosed.

    Returns:
        One list per requested task id, empty where the task starts from
        nothing.
    """
    grouped: dict[uuid.UUID, list[TaskLinkOut]] = {
        target_id: [] for target_id in target_task_ids
    }
    if not target_task_ids:
        return grouped
    rows = conn.execute(
        select(
            task_link.c.link_id,
            task_link.c.source_task_id,
            task_link.c.target_task_id,
            task_link.c.source_capability_run_id,
            case((readable_task_leg(user_id), task.c.name), else_=None).label(
                "source_task_name"
            ),
        )
        .select_from(task_link.join(task, task.c.task_id == task_link.c.source_task_id))
        .where(task_link.c.target_task_id.in_(target_task_ids))
        .order_by(task_link.c.created_at, task_link.c.link_id)
    ).mappings().all()
    if not rows:
        return grouped
    # Both sides' memberships in one query, keyed by task.
    wanted = set(target_task_ids) | {row["source_task_id"] for row in rows}
    memberships: dict[uuid.UUID, set[uuid.UUID]] = {task_id: set() for task_id in wanted}
    for member_task_id, project_id in conn.execute(
        select(project_membership.c.task_id, project_membership.c.project_id).where(
            project_membership.c.task_id.in_(list(wanted))
        )
    ).all():
        memberships[member_task_id].add(project_id)
    for row in rows:
        target_id = row["target_task_id"]
        grouped[target_id].append(
            TaskLinkOut(
                link_id=row["link_id"],
                source_task_id=row["source_task_id"],
                source_task_name=row["source_task_name"],
                source_capability_run_id=row["source_capability_run_id"],
                flagged=not (
                    memberships[target_id] & memberships[row["source_task_id"]]
                ),
            )
        )
    return grouped


def included_source_counts(
    conn: Connection, task_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Count each task's effective screens with status ``relevant``, in one statement.

    Same population the funnel's Included / ``relevant`` count uses.

    Args:
        conn: Open database connection.
        task_ids: The tasks to count.

    Returns:
        Task id → its count; every asked task is present, at zero when it has none.
    """
    counts = dict.fromkeys(task_ids, 0)
    if not task_ids:
        return counts
    effective = effective_screen_rows()
    for task_id, count in conn.execute(
        select(effective.c.task_id, func.count())
        .where(effective.c.task_id.in_(task_ids))
        .where(effective.c.status == "relevant")
        .group_by(effective.c.task_id)
    ).tuples():
        counts[task_id] = int(count)
    return counts


def _shortlists_awaiting_review(
    conn: Connection, task_ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    """The tasks whose shortlist waits for its owner, in one statement.

    True for a task when an option holds a place on the shortlist, no
    assessment row exists, and the current plan is not unattended (an
    unattended plan moves on to its assessment by itself). The caller has
    already checked the task's kind, its longlist, its active walk and how
    its latest walk ended.

    Args:
        conn: Open database connection.
        task_ids: The tasks to ask about.

    Returns:
        The ids of the tasks whose shortlist waits.
    """
    if not task_ids:
        return set()
    holds_place = exists().where(
        option.c.task_id == task.c.task_id,
        option.c.merged_into_option_id.is_(None),
        option.c.shortlist_state.in_(PLACE_STATES),
    )
    assessed = exists().where(option_assessment.c.task_id == task.c.task_id)
    steering_mode = (
        select(task_plan.c.payload["steering_mode"].astext)
        .where(task_plan.c.task_id == task.c.task_id)
        .where(task_plan.c.status == "approved")
        .order_by(task_plan.c.version.desc())
        .limit(1)
        .scalar_subquery()
    )
    return set(
        conn.execute(
            select(task.c.task_id)
            .where(task.c.task_id.in_(task_ids))
            .where(holds_place & ~assessed & steering_mode.is_distinct_from("unattended"))
        ).scalars()
    )


def task_out(
    conn: Connection,
    row: RowMapping | dict[str, Any],
    *,
    user_id: str,
    owner_display: str | None | object = _RESOLVE,
    project_ids: list[uuid.UUID] | None = None,
    links: list[TaskLinkOut] | None = None,
    access: Literal["full", "public"] = "full",
) -> TaskOut:
    """Project a task row with its derived read models, for one caller.

    Two of the three task-033 fields are **caller-relative**, not properties
    of the row: ``is_owner`` answers "does *this* caller own it", and
    ``owner_display`` is what *this* caller is shown about the owner. That is
    why the caller's subject is a required argument rather than something the
    row carries.

    Args:
        conn: Open database connection.
        row: The task row.
        user_id: The calling subject, for ``is_owner``.
        owner_display: The owner's display name when the caller already
            joined ``app_user`` (listings do, to avoid one query per row).
            Left unset, this resolves it with one lookup — correct for
            single-row routes, an N+1 in a listing.
        project_ids: The task's project memberships when the caller
            already batch-loaded them (listings do). Left unset, this
            resolves them with one lookup — correct for single-row routes,
            an N+1 in a listing.
        links: The task's "Starts from" Links when the caller already
            batch-loaded them with :func:`links_for_tasks` (listings do).
            Left unset, this resolves them — again, correct for a single row,
            an N+1 in a listing.
        access: ``"public"`` when this read was served by the public leg
            (task 037) — the returned shape is then redacted
            (``is_owner=False``, ``owner_display=None``,
            ``project_ids=[]``), skipping the membership lookup entirely.
            ``"full"`` (default) leaves behaviour unchanged.

    Returns:
        The public task shape.
    """
    task_id = row["task_id"]
    if access == "public":
        # Redacted shape: no owner display, no project membership, no Links —
        # skip the lookups entirely rather than compute and discard.
        return task_outs(
            conn,
            [row],
            user_id=user_id,
            owner_displays={task_id: None},
            project_ids={task_id: []},
            links={task_id: []},
            access="public",
        )[0]
    if links is None:
        links = links_for_tasks(conn, [task_id], user_id=user_id)[task_id]
    if project_ids is None:
        project_ids = memberships_for_tasks(conn, [task_id])[task_id]
    display = (
        resolve_owner_display(conn, row["owner_user_id"])
        if owner_display is _RESOLVE
        else cast(str | None, owner_display)
    )
    return task_outs(
        conn,
        [row],
        user_id=user_id,
        owner_displays={task_id: display},
        project_ids={task_id: project_ids},
        links={task_id: links},
    )[0]


def _labs_states(conn: Connection, task_ids: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
    """Where each Labs task's newest work stands: running, succeeded or failed.

    A Labs task has no ``capability_run`` rows; its work is a ``labs_object`` of
    kind ``run``. Chat turns are runs too (their parent is a chat) and are left out.
    """
    if not task_ids:
        return {}
    chats = select(labs_object.c.id).where(labs_object.c.kind == "chat")
    rows = conn.execute(
        select(labs_object.c.task_id, labs_object.c.status)
        .where(
            labs_object.c.task_id.in_(task_ids),
            labs_object.c.kind == "run",
            labs_object.c.parent_id.is_(None) | labs_object.c.parent_id.not_in(chats),
        )
        .distinct(labs_object.c.task_id)
        .order_by(labs_object.c.task_id, labs_object.c.created_at.desc())
    ).all()
    return {
        row.task_id: row.status
        for row in rows
        if row.status in ("running", "succeeded", "failed")
    }


def task_outs(
    conn: Connection,
    rows: Sequence[RowMapping | dict[str, Any]],
    *,
    user_id: str,
    owner_displays: Mapping[uuid.UUID, str | None],
    project_ids: Mapping[uuid.UUID, list[uuid.UUID]],
    links: Mapping[uuid.UUID, list[TaskLinkOut]],
    access: Literal["full", "public"] = "full",
) -> list[TaskOut]:
    """Project several task rows with their derived read models, in a fixed number of statements.

    The task list calls this once for its page: each derived field is read
    for every task of the page in one statement, so a page of 200 tasks costs
    the database as many statements as a page of 5. :func:`task_out` is the
    same projection for one row.

    Args:
        conn: Open database connection.
        rows: The task rows, in the order the result keeps.
        user_id: The calling subject, for ``is_owner``.
        owner_displays: Task id → the owner's display name shown to this caller.
        project_ids: Task id → its project memberships.
        links: Task id → its "Starts from" Links, graded for this caller.
        access: ``"public"`` for the redacted public shape (``is_owner=False``).

    Returns:
        One public task shape for each row, in order.
    """
    task_ids = [row["task_id"] for row in rows]
    latest_runs = _latest_runs(conn, rows)
    # What is active: the latest queued, running or paused walk, children
    # included. An active walk's stage and the time it has paused (which its
    # timer leaves out) are read for the whole page at once.
    actives = _active_walks(conn, task_ids)
    stages = _active_stages(conn, actives)
    pauses = _pauses_of_walks(
        conn, {active["capability_run_id"]: task_id for task_id, active in actives.items()}
    )
    labs_states = _labs_states(
        conn, [row["task_id"] for row in rows if row["capability"] in LABS_KINDS]
    )
    scoping_ids = [row["task_id"] for row in rows if row["capability"] == OPTIONS_SCOPING]
    with_longlist = (
        set(
            conn.execute(
                select(longlist_result.c.task_id)
                .where(longlist_result.c.task_id.in_(scoping_ids))
                .distinct()
            ).scalars()
        )
        if scoping_ids
        else set()
    )
    # Same population the funnel's ``relevant`` (Included) counts. Derived
    # per read and only once a run exists: before that, ``None`` says the
    # question has not been asked, which is not the same as a run that
    # found nothing Included.
    source_counts = included_source_counts(conn, list(latest_runs))
    # Asked only for a scoping task whose longlist walk has ended.
    awaiting = _shortlists_awaiting_review(
        conn,
        [
            task_id
            for task_id in task_ids
            if task_id in with_longlist
            and task_id not in actives
            and task_id in latest_runs
            and latest_runs[task_id]["status"] in run_status.WITH_RESULT
        ],
    )
    # Why a queued run waits depends on the task only through whether the token
    # guard holds it back: read it at most once a page for each answer.
    queue_reasons: dict[bool, WaitingReason | None] = {}

    def waiting(walk: RowMapping) -> WaitingReason | None:
        if walk["status"] != "queued" or walk.get("stop_reason") == "deploy":
            return waiting_reason(conn, status=walk["status"], stop_reason=walk.get("stop_reason"))
        held = token_guard_holds(walk)
        if held not in queue_reasons:
            queue_reasons[held] = waiting_reason(
                conn, status="queued", stop_reason=None, token_held=held
            )
        return queue_reasons[held]

    projected: list[TaskOut] = []
    for row in rows:
        task_id = row["task_id"]
        latest = latest_runs.get(task_id)
        active = actives.get(task_id)
        projected.append(
            TaskOut(
                task_id=task_id,
                name=row["name"],
                question=row["question"],
                status=row["status"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                archived_at=row["archived_at"],
                latest_run=_latest_run_out(latest, waiting=waiting(latest))
                if latest is not None
                else None,
                active_run=(
                    _latest_run_out(
                        active,
                        stages[task_id],
                        pauses.get(active["capability_run_id"], 0),
                        waiting(active),
                    )
                    if active is not None
                    else None
                ),
                labs_status=labs_states.get(task_id),
                has_longlist=task_id in with_longlist,
                awaiting_shortlist_review=task_id in awaiting,
                project_ids=project_ids[task_id],
                source_count=source_counts[task_id] if latest is not None else None,
                visibility=row["visibility"],
                # Safe in Python: SQL has already decided visibility, and a NULL
                # ``owner_user_id`` never equals a subject string.
                is_owner=access == "full" and row["owner_user_id"] == user_id,
                owner_display=owner_displays[task_id],
                is_public=row["is_public"],
                access=access,
                capability=row["capability"],
                links=links[task_id],
            )
        )
    return projected
