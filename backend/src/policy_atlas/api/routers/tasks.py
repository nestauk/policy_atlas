"""Owner-scoped task lifecycle resource routes."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.engine import Connection

from policy_atlas.api.analytics import capture_event
from policy_atlas.api.app import ApiConflict, ApiUnprocessable
from policy_atlas.api.auth import AuthenticatedUser
from policy_atlas.api.contract import (
    LIST_PAGE_SIZE_DEFAULT,
    PAGE_SIZE_MAX,
    Page,
    PageMeta,
    TaskCreate,
    TaskOut,
    TaskUpdate,
)
from policy_atlas.api.contract.tasks import LABS_KINDS
from policy_atlas.api.deps import get_conn, get_current_user, get_optional_user, get_settings
from policy_atlas.api.identity import owner_display_for
from policy_atlas.api.lifecycle import archive_task, rename_task
from policy_atlas.api.routers.access import (
    OWNER_EMAIL_MAX,
    accessible_task,
    assignable_project,
    creator_org_id,
    listing_scope,
    owner_email_filter,
    readable_or_public_task,
    trace_admin_listing,
)
from policy_atlas.api.routers.common import (
    effective_limits,
    feature_access,
    links_for_tasks,
    memberships_for_tasks,
    task_out,
    task_outs,
    tasks_created_since,
)
from policy_atlas.api.settings import Settings
from policy_atlas.core import events, run_status
from policy_atlas.core.schema import (
    app_user,
    capability_run,
    option,
    project,
    project_membership,
    task,
    task_link,
)
from policy_atlas.runtime.capability_registry import EVIDENCE_SEARCH

log = structlog.get_logger()

router = APIRouter(
    prefix="/api/v1/tasks",
    tags=["tasks"],
    dependencies=[Depends(get_current_user)],
)

public_read_router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])

#: The 403 message when someone other than the owner adds the task to a
#: project or takes it out of one. Plain words: the
#: Share page shows it as it is.
PROJECTS_OWNER_ONLY = "Only the task's owner can change its projects."


@router.get("", response_model=Page[TaskOut])
def list_tasks(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
    status_filter: Annotated[
        Literal["active", "archived", "all"], Query(alias="status")
    ] = "active",
    scope: Annotated[Literal["all", "mine"], Query()] = "all",
    project_id: Annotated[uuid.UUID | None, Query()] = None,
    owner_email: Annotated[str | None, Query(max_length=OWNER_EMAIL_MAX)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=PAGE_SIZE_MAX)] = LIST_PAGE_SIZE_DEFAULT,
) -> Page[TaskOut]:
    """List the tasks the caller may see, with derived latest-run state.

    Args:
        user: The authenticated caller.
        conn: Open database connection.
        status_filter: `active` (default), `archived` or `all`.
        scope: `all` (default) — the caller's own rows plus their
            organisation's org-visible rows, and for an administrator every
            row in every organisation — or `mine` for owner-only, the
            pre-033 behaviour. **The default is `all`**: a `mine` default
            would hide the whole feature behind a switcher.
        project_id: Narrow to one project's members. Server-side because
            `ProjectDetailView` filtered the default 50-row global page
            client-side and would silently under-report once the visible
            estate spans an organisation.
        owner_email: Narrow to one owner's rows. **Administrators only**; any
            other caller gets 422 `validation_error`, as does a value longer
            than `OWNER_EMAIL_MAX` or one carrying no `@` — the value is
            logged verbatim on the admin trace, so it is bounded and shaped at
            the boundary rather than in the log.
        page: 1-indexed page number.
        page_size: Rows per page, server-capped.

    Returns:
        One page of tasks.

    Raises:
        HTTPException: 422 when a non-administrator passes `owner_email`.
    """
    scoped = listing_scope(conn, task, user_id=user.user_id, scope=scope)
    where = [
        scoped.predicate,
        owner_email_filter(conn, task, user_id=user.user_id, owner_email=owner_email),
    ]
    if status_filter != "all":
        where.append(task.c.status == status_filter)
    if project_id is not None:
        where.append(
            task.c.task_id.in_(
                select(project_membership.c.task_id).where(
                    project_membership.c.project_id == project_id
                )
            )
        )
    total = conn.execute(select(func.count()).select_from(task).where(*where)).scalar_one()
    # One join, not one lookup per row: `owner_display` on a 200-row page
    # would otherwise be 200 extra round trips.
    rows = conn.execute(
        select(*task.c, app_user.c.display_name.label("owner_display_name"))
        .select_from(
            task.outerjoin(app_user, app_user.c.user_id == task.c.owner_user_id)
        )
        .where(*where)
        .order_by(task.c.updated_at.desc(), task.c.task_id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).mappings().all()
    # One line per cross-organisation request, emitted after
    # the page is known so it can carry the row count — including the zero
    # that an `owner_email` search matching nobody produces.
    trace_admin_listing(
        scoped,
        kind="task",
        user_id=user.user_id,
        scope=scope,
        owner_email=owner_email,
        page=page,
        page_size=page_size,
        row_count=len(rows),
        total_items=int(total),
    )
    page_task_ids = [row["task_id"] for row in rows]
    return Page(
        data=task_outs(
            conn,
            rows,
            user_id=user.user_id,
            owner_displays={
                row["task_id"]: owner_display_for(row["owner_user_id"], row["owner_display_name"])
                for row in rows
            },
            project_ids=memberships_for_tasks(conn, page_task_ids),
            links=links_for_tasks(conn, page_task_ids, user_id=user.user_id),
        ),
        pagination=PageMeta(page=page, page_size=page_size, total_items=int(total)),
    )


def assign_projects(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    project_ids: list[uuid.UUID] | None,
    user_id: str,
) -> list[uuid.UUID]:
    """Replace one task's project membership and derive what follows from it.

    Lifted verbatim out of :func:`update_task` (task 044, S7) so
    :func:`create_task` can run the identical rules inside the create
    transaction — a second implementation of contract 033 § 6 is the last
    thing this route needs. Every comment below is the original's.

    Args:
        conn: Open transaction. The caller has already resolved and locked the
            task under the write grade.
        task_id: The task whose membership is being replaced.
        project_ids: The replacement set (``None`` reads as ``[]``).
        user_id: The calling subject, for the colleague-mutation grade.

    Returns:
        The assigned project ids, deduped, in the order given.

    Raises:
        ApiConflict: 409 ``visibility_conflict`` when the set spans two
            organisations.
        HTTPException: 404 when a named project is outside the caller's
            colleague-mutation estate.
    """
    assigned_ids = list(dict.fromkeys(project_ids or []))
    # NEW targets resolve under the colleague-mutation grade (owner ∪
    # same-org org-visible, never the admin leg): a colleague may add
    # their own task to an org-visible project they did not create. A project outside that estate
    # must be as invisible here as it is on its own route, or PATCH
    # becomes an existence oracle for someone else's rows. A project
    # the task is ALREADY in is kept without re-resolving the grade:
    # the body is replace-all, so re-checking would lock the owner out
    # of editing their own membership set the moment a colleague's
    # project they had joined went private. Its row is still loaded
    # and locked, because the visibility derivation below reads it.
    #
    # Locked either way, so a cascade running on the same project
    # cannot commit between this read and the write below and leave the
    # assigned row carrying the old visibility — which is precisely an
    # org-visible row inside a private Project. Both paths lock the
    # project row before writing, and the cascade's member UPDATE
    # takes row locks on the members it carries. The one interleaving
    # that can deadlock is a re-assign of a task *into the project
    # it is already in* racing that project's cascade; Postgres
    # aborts one side, and the request is a no-op the caller can
    # repeat.
    current_ids = {
        membership_row[0]
        for membership_row in conn.execute(
            select(project_membership.c.project_id).where(
                project_membership.c.task_id == task_id
            )
        ).all()
    }
    group_rows = [
        conn.execute(
            select(project)
            .where(project.c.project_id == target)
            .with_for_update()
        ).mappings().one()
        if target in current_ids
        else assignable_project(
            conn, project_id=target, user_id=user_id
        ).row
        for target in assigned_ids
    ]
    now = datetime.now(UTC)
    assignment: dict[str, object] = {"updated_at": now}
    if group_rows:
        # Promotion and demotion are one rule, not two
        # branches: the member is org-visible if **any** of its projects
        # is org-visible, private otherwise (ADR 0032). Organisation is different — a row carries
        # exactly one `org_id`, so a set spanning two organisations has
        # no honest answer and is refused rather than picking a winner.
        org_ids = {group_row["org_id"] for group_row in group_rows}
        if len(org_ids) > 1:
            raise ApiConflict(
                "visibility_conflict",
                "these projects belong to different organisations — a task "
                "can only join projects in one organisation",
            )
        assignment["visibility"] = (
            "org"
            if any(group_row["visibility"] == "org" for group_row in group_rows)
            else "private"
        )
        assignment["org_id"] = org_ids.pop()
    # i.6, the empty-list case: clearing every membership writes neither
    # field. The row keeps the visibility and organisation it had inside
    # its projects — leaving is not a way to change either, and a row
    # that was org-visible does not become private by being taken out.
    conn.execute(
        delete(project_membership).where(
            project_membership.c.task_id == task_id
        )
    )
    if assigned_ids:
        conn.execute(
            project_membership.insert(),
            [
                {
                    "project_id": target,
                    "task_id": task_id,
                    "created_at": now,
                }
                for target in assigned_ids
            ],
        )
    conn.execute(
        update(task).where(task.c.task_id == task_id).values(**assignment)
    )
    return assigned_ids


def _write_task_links(
    conn: Connection,
    *,
    target_task_id: uuid.UUID,
    source_task_ids: list[uuid.UUID],
    assigned_project_ids: list[uuid.UUID],
    user_id: str,
    now: datetime,
    capability: str = "options_scoping",
    source_option_id: uuid.UUID | None = None,
) -> None:
    """Write the new task's Links, or refuse the whole create (C10, C11, C12).

    Four rules, checked in this order because that is the order that tells
    the caller the truth without leaking anything:

    1.  **Readable.** Each source resolves under the ordinary read grade, so
        an unreadable task is the same 404 the tasks route gives. A Link never
        widens what a caller can see (ADR 0037 decision 2), and refusing here
        with anything more specific would make create an existence oracle.
    2.  **An Evidence search.** A Link is how a scoping task inherits an
        Evidence search, and inheritance reads an Evidence search report and
        coverage statement. A scoping source has neither, so linking one
        would build the Task Agent's context out of a document that does not
        exist — refused rather than silently inherited empty (S6, X4).
    3.  **Same project.** The source must share at least one project with the
        new task *as just assigned*. This is the create-time invariant; a pair
        that later stops sharing one is flagged on read, never broken
        (:func:`common.links_for_tasks`).
    4.  **Finished walk.** The source's latest walk must be ``succeeded`` or
        ``degraded``, and its id is pinned onto the row. A running, paused or
        failed source has nothing stable to inherit.

    Args:
        conn: The create transaction. Any raise here rolls the task row back
            with everything else — a scoping task linked to nothing is worse
            than no task at all.
        target_task_id: The task being created.
        source_task_ids: The requested sources, deduped in order.
        assigned_project_ids: The projects the new task just joined.
        user_id: The calling subject.
        now: The create timestamp, shared with the task row.
        capability: The new task's kind. Only Options scoping needs an Evidence
            search in a shared project; a theory of change and the Labs kinds take
            any finished tasks as context.
        source_option_id: The option, of one of the sources, that the new task is
            about; recorded on the Link to that source.

    Raises:
        HTTPException: 404 when a source is not readable by the caller.
        ApiConflict: 409 ``link_source_capability`` when a source is not an
            Evidence search task; 409 ``link_project_mismatch`` when a source
            shares no project with the new task; 409
            ``link_source_unfinished`` when its latest walk has not finished.
    """
    shared = set(assigned_project_ids)
    # The chosen option's own task, among the sources; the Link to it records the option.
    option_task = None
    if source_option_id is not None:
        option_task = conn.execute(
            select(option.c.task_id).where(
                option.c.option_id == source_option_id, option.c.task_id.in_(source_task_ids)
            )
        ).scalar()
        if option_task is None:
            raise ApiUnprocessable(
                "link_option_unknown", "that option is not on any task this one starts from"
            )
    for source_id in dict.fromkeys(source_task_ids):
        source = accessible_task(conn, task_id=source_id, user_id=user_id)
        # A Labs task takes any finished task as context; Options scoping starts
        # from an Evidence search.
        if capability == "options_scoping" and source.row["capability"] != EVIDENCE_SEARCH:
            raise ApiConflict(
                "link_source_capability",
                "this kind of task cannot start from that task",
            )
        source_projects = {
            membership_row[0]
            for membership_row in conn.execute(
                select(project_membership.c.project_id).where(
                    project_membership.c.task_id == source_id
                )
            ).all()
        }
        # A Labs prototype may start from any of the person's tasks, project or not.
        if capability == "options_scoping" and not (shared & source_projects):
            raise ApiConflict(
                "link_project_mismatch",
                "a task can only start from a task it shares a project with — "
                "put both in the same project first",
            )
        latest = conn.execute(
            select(capability_run.c.capability_run_id, capability_run.c.status)
            .where(capability_run.c.task_id == source_id)
            .order_by(
                capability_run.c.started_at.desc(),
                capability_run.c.capability_run_id.desc(),
            )
            .limit(1)
        ).mappings().one_or_none()
        if latest is None or latest["status"] not in run_status.WITH_RESULT:
            raise ApiConflict(
                "link_source_unfinished",
                "a task can only start from a task whose latest run has "
                "finished — wait for it, then try again",
            )
        conn.execute(
            task_link.insert().values(
                link_id=uuid.uuid4(),
                source_task_id=source_id,
                target_task_id=target_task_id,
                source_capability_run_id=latest["capability_run_id"],
                source_option_id=source_option_id if source_id == option_task else None,
                created_by=user_id,
                created_at=now,
            )
        )


def new_task(
    conn: Connection, *, payload: TaskCreate, user_id: str, settings: Settings
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    """Write one new task with its projects and Links (the body of ``POST /tasks``).

    The route and the Labs MCP (Model Context Protocol) server both create tasks
    through here, so both apply the same feature, quota, project and Link rules.

    Args:
        conn: The create transaction; any raise rolls everything back.
        payload: The validated create body.
        user_id: The creator's token subject.
        settings: Application settings.

    Returns:
        The new task's id and the projects it joined.

    Raises:
        HTTPException: 404 when a named source task is not readable by the caller.
        ApiUnprocessable: 422 ``capability_not_enabled`` or ``link_option_unknown``.
        ApiConflict: 409 ``task_quota``, ``visibility_conflict``,
            ``link_source_capability``, ``link_project_mismatch`` or
            ``link_source_unfinished``.
    """
    # A capability with no feature entry is off: a missing value never grants access.
    # A Labs kind has no feature entry: the server's Labs switch decides.
    if payload.capability in LABS_KINDS:
        enabled = settings.labs_enabled
    else:
        access = feature_access(conn, user_id, settings=settings).get(payload.capability)
        enabled = access is not None and access.enabled
    if not enabled:
        raise ApiUnprocessable(
            "capability_not_enabled", f"{payload.capability} is not enabled for you"
        )
    limits = effective_limits(conn, user_id, settings=settings)
    if limits.task_quota is not None and tasks_created_since(
        conn, user_id, days=365
    ) >= limits.task_quota:
        raise ApiConflict(
            "task_quota",
            f"you have reached the limit of {limits.task_quota} tasks per year",
        )
    now = datetime.now(UTC)
    task_id = uuid.uuid4()
    conn.execute(
        task.insert().values(
            task_id=task_id,
            name=payload.name,
            question=payload.question,
            status="active",
            capability=payload.capability,
            owner_user_id=user_id,
            created_at=now,
            updated_at=now,
            archived_at=None,
            org_id=creator_org_id(conn, user_id),
        )
    )
    # Projects first: the same-project rule below reads the membership this
    # write creates, so a create that assigns and links in one body is judged
    # against the state it is asking for, not the state before it.
    assigned_ids = assign_projects(
        conn, task_id=task_id, project_ids=payload.project_ids, user_id=user_id
    )
    _write_task_links(
        conn,
        target_task_id=task_id,
        source_task_ids=payload.from_task_ids,
        assigned_project_ids=assigned_ids,
        user_id=user_id,
        now=now,
        capability=payload.capability,
        source_option_id=payload.from_option_id,
    )
    return task_id, assigned_ids


@router.post("", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_task(
    payload: TaskCreate,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> TaskOut:
    """Create one active task owned by the authenticated subject.

    Stamps the creator's organisation onto the row (contract § 7) — NULL when
    the creator is unenrolled, which leaves the row reachable by its owner
    alone. `visibility` takes the column default `private` (owner amendment
    2026-08-26 — new work is unshared until its owner deliberately shares it).

    Task 044 (C10): projects and Links arrive in the **same** request and are
    written in the **same** transaction. The old create-then-patch flow could
    leave a real, unassigned task behind, and "Starts from" cannot be built on
    a flow with that failure mode — a scoping task linked to nothing has lost
    the thing it was created for. So any refusal below rolls the task row back
    with it.

    A capability whose feature is off for the caller is refused before
    anything is written, by the same rule that ``/me`` reports (ADR 0052).
    The capability key is the feature key. So is a create past the caller's
    yearly quota (ADR 0045): administrators are exempt, which
    makes this route the fifth named reader of the administrator flag.

    Raises:
        HTTPException: 404 when a named source task is not readable by the
            caller.
        ApiUnprocessable: 422 ``capability_not_enabled`` when the feature for
            the capability is off for the caller.
        ApiConflict: 409 ``task_quota``, ``visibility_conflict``,
            ``link_source_capability``, ``link_project_mismatch`` or
            ``link_source_unfinished``.
    """
    task_id, assigned_ids = new_task(
        conn, payload=payload, user_id=user.user_id, settings=settings
    )
    row = conn.execute(select(task).where(task.c.task_id == task_id)).mappings().one()
    capture_event(
        request,
        "task_created",
        properties={
            "capability": payload.capability,
            "has_source_tasks": bool(payload.from_task_ids),
            "project_count": len(assigned_ids),
        },
    )
    return task_out(conn, row, user_id=user.user_id, project_ids=assigned_ids)


@public_read_router.get("/{task_id}", response_model=TaskOut)
def get_task(
    task_id: uuid.UUID,
    user: Annotated[AuthenticatedUser | None, Depends(get_optional_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TaskOut:
    """Return one active task through its graded or redacted public leg."""
    access = readable_or_public_task(
        conn, task_id=task_id, user_id=None if user is None else user.user_id
    )
    if access.via_public:
        return task_out(
            conn, access.row, user_id=user.user_id if user else "", access="public"
        )
    return task_out(conn, access.row, user_id=user.user_id if user else "")


@router.patch("/{task_id}", response_model=TaskOut)
def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdate,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TaskOut:
    """Apply the supplied task fields without changing omitted fields.

    Resolves under the **write** grade (contract § 3: write is owner-only), so
    a same-org colleague who can now *see* this row in their listing gets 403
    `forbidden` here rather than the 404 that would claim the row does not
    exist — they are already looking at it.

    Three of the invariant's six paths run here (contract § 6). Setting
    `visibility` on a task that belongs to a project is **i.5**, refused
    409. Setting `project_ids` to a non-empty set is **i.2/i.3** — the
    member becomes org-visible if **any** named project is org-visible and
    private otherwise (owner ruling 2026-08-27), promotion and demotion being
    the same rule read in two directions; a set spanning two organisations is
    refused 409, since a row carries one `org_id`. Targets resolve under the
    **colleague-mutation** grade (owner ∪ same-org org-visible, never the
    admin leg — owner ruling 2026-08-27): a colleague may add their own task
    to an org-visible project they did not create. Setting it to `[]` (or
    `null`) is **i.6** — the row leaves with the visibility and organisation
    it had.

    Args:
        task_id: The task to update.
        payload: The partial update. A body carrying both `visibility` and
            `project_ids` was already rejected 422 by the model.
        user: The authenticated caller.
        conn: Open database connection.

    Returns:
        The updated task.

    Raises:
        HTTPException: 404 when the row is unreadable, 403 when it is
            readable but not owned.
        ApiConflict: 409 `visibility_conflict` when setting `visibility` on a
            task that belongs to a project.
    """
    try:
        access = accessible_task(
            conn, task_id=task_id, user_id=user.user_id, write=True, for_update=True
        )
    except HTTPException as exc:
        # A colleague who can see the row and tries to move it between
        # projects is told why in words the Share page can show;
        # the code stays `forbidden`.
        if exc.status_code == 403 and "project_ids" in payload.model_fields_set:
            raise HTTPException(status_code=403, detail=PROJECTS_OWNER_ONLY) from None
        raise
    changes = payload.model_dump(exclude_unset=True)
    if "visibility" in changes:
        # i.5, enforced against the row already loaded. A task in a
        # project carries that project's visibility, so the only honest
        # answers are "change the Project's visibility" and "leave the Task
        # out of the Project" — never a silent write that the cascade would
        # contradict. The cascade itself, and the property over i.1-i.6,
        # land with the invariant.
        in_project = conn.execute(
            select(func.count())
            .select_from(project_membership)
            .where(project_membership.c.task_id == task_id)
        ).scalar_one()
        if int(in_project) > 0:
            raise ApiConflict(
                "visibility_conflict",
                "this task follows its project's visibility — change the project's "
                "visibility, or leave the task out of the project",
            )
        conn.execute(
            update(task)
            .where(task.c.task_id == task_id)
            .values(visibility=changes["visibility"], updated_at=datetime.now(UTC))
        )
    # Orthogonal to visibility/project membership
    # — no interaction with the 409/422 rules above. Only a real
    # flip writes anything: a no-op PATCH (same value) writes neither the
    # column nor the audit event.
    if "is_public" in changes and bool(access.row["is_public"]) != changes["is_public"]:
        conn.execute(
            update(task)
            .where(task.c.task_id == task_id)
            .values(is_public=changes["is_public"], updated_at=datetime.now(UTC))
        )
        event_type = "task.shared_publicly" if changes["is_public"] else "task.unshared"
        events.append(
            conn,
            task_id=task_id,
            run_id=None,
            event_type=event_type,
            payload={"actor": user.user_id},
        )
        log.info(event_type, task_id=str(task_id), actor=user.user_id)
    if "name" in changes:
        rename_task(conn, task_id, changes.pop("name"), user.user_id)
    if "question" in changes:
        conn.execute(
            update(task)
            .where(task.c.task_id == task_id)
            .values(question=changes["question"], updated_at=datetime.now(UTC))
        )
    assigned_ids: list[uuid.UUID] | None = None
    if "project_ids" in changes:
        assigned_ids = assign_projects(
            conn,
            task_id=task_id,
            project_ids=changes["project_ids"],
            user_id=user.user_id,
        )
    row = conn.execute(select(task).where(task.c.task_id == task_id)).mappings().one()
    # Product analytics for the Share page's two controls. Captured last, so a
    # refusal above sends nothing, and only for a real change of value.
    if "visibility" in changes and row["visibility"] != access.row["visibility"]:
        capture_event(
            request,
            "task_shared" if row["visibility"] == "org" else "task_unshared",
            properties={"audience": "organisation"},
        )
    if row["is_public"] != access.row["is_public"]:
        capture_event(
            request,
            "task_shared" if row["is_public"] else "task_unshared",
            properties={"audience": "public"},
        )
    return task_out(conn, row, user_id=user.user_id, project_ids=assigned_ids)


@router.post("/{task_id}/archive", response_model=TaskOut)
def archive_task_route(
    task_id: uuid.UUID,
    request: Request,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    conn: Annotated[Connection, Depends(get_conn)],
) -> TaskOut:
    """Soft-delete a task unless its latest walk is active or parked."""
    accessible_task(
        conn,
        task_id=task_id,
        user_id=user.user_id,
        write=True,
        include_archived=True,
        for_update=True,
    )
    latest = conn.execute(
        select(capability_run.c.status)
        .where(capability_run.c.task_id == task_id)
        .order_by(capability_run.c.started_at.desc(), capability_run.c.capability_run_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest in run_status.ACTIVE:
        raise ApiConflict("run_active", "the latest run is still active")
    archived = archive_task(conn, task_id, user.user_id)
    refreshed = conn.execute(
        select(task).where(task.c.task_id == task_id)
    ).mappings().one()
    if archived:
        capture_event(request, "task_archived", properties={"capability": refreshed["capability"]})
    return task_out(conn, refreshed, user_id=user.user_id)
