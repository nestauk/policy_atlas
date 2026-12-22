"""Task resource contract: creation, partial update and the read shape.

Run state is never cached on the task row (spec § Tasks); the
landing card derives running/paused/complete/interrupted from the derived
`latest_run` read model carried on every listed task.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .common import StageKey, reject_explicit_nulls
from .runs import RunEndReason, RunStatus, WaitingReason
from .tenancy import Visibility

#: Task lifecycle status. Contract (spec § Tasks; soft-delete only).
TaskStatus = Literal["active", "archived"]

#: Task display-name length bound (spec § Tasks: `POST .../tasks`).
TASK_NAME_MAX = 200


#: The kinds of work a task can do (ADR 0037 decision 1). Written at
#: creation and never changed — turning one task into another is what a Link
#: is for. ``theory_of_change`` is refused on create unless the
#: server setting is on.
Capability = Literal[
    "evidence_search",
    "options_scoping",
    "theory_of_change",
    "critical_review",
    "stakeholder_mapping",
    "value_for_money",
]

#: The kinds made in Labs (prototypes, offered only when ``POLICY_ATLAS_LABS=1``). Each
#: may take any of the person's finished tasks as context, or none.
LABS_KINDS: frozenset[str] = frozenset(
    {"critical_review", "stakeholder_mapping", "value_for_money"}
)


class TaskCreate(BaseModel):
    """Inbound body for `POST /api/v1/tasks`.

    Everything a task needs to exist arrives in **one** request. Before
    task 044 the frontend created the task and then patched its projects,
    which cannot be atomic: a failed patch left a real, unassigned task, and
    "Starts from" would have had the same shape with a worse failure — a
    scoping task linked to nothing.

    Args:
        name: Task display name, 1-200 characters. Outer whitespace is
            stripped before the length constraint is applied
            (`str_strip_whitespace`).
        question: Optional initial evidence question.
        capability: The kind of work. Defaults to `evidence_search`, so every
            pre-044 caller is unchanged.
        project_ids: Projects to assign the new task to, under exactly the
            rules `PATCH` applies (dedupe, colleague-mutation grade, the
            multi-organisation 409, the visibility derivation). Empty means
            unassigned, which is a normal state.
        from_task_ids: Tasks this one starts from — one `task_link` row each,
            written in the same transaction. At most ten — a guard against an
            accidental flood, not a design limit (owner, 2026-09-18): every
            linked source is inherited into the Task Agent's context on every
            turn, and the models' context windows carry that comfortably at
            today's sizes. Refused 422 on an `evidence_search` create: in this slice a
            Link is how a scoping task inherits an Evidence search, and the
            reverse direction lands with task 5. A theory of change and the
            Labs kinds take any finished tasks as context.
        from_option_id: The option this task is about, when it starts from an
            options-scoping task for one of its options. The option must belong
            to one of ``from_task_ids``; it is recorded on that Link.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=TASK_NAME_MAX)
    question: str | None = None
    capability: Capability = "evidence_search"
    project_ids: list[uuid.UUID] = Field(default_factory=list)
    # ponytail: 10, an accident guard only. Each
    # linked source puts its plan, its report body and its coverage statement
    # into the Task Agent's context on every turn (up to ~60,000 characters
    # apiece); the prefix is prompt-cached after the first turns and the
    # window is not the constraint at these sizes. Retrieval-shaped inherit is
    # the path if links ever grow past this (docs/deferred.md § task 044 seams).
    from_task_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    # The one option, of an options-scoping task in ``from_task_ids``, that this task is
    # about (a theory of change or a value-for-money model for that option).
    from_option_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def reject_links_on_an_evidence_search(self) -> TaskCreate:
        """Refuse `from_task_ids` on an Evidence search create.

        Returns:
            The validated model.

        Raises:
            ValueError: When an Evidence search create names a source task.
                FastAPI renders this as the contract's 422
                `validation_error`.
        """
        if self.capability == "evidence_search" and self.from_task_ids:
            raise ValueError(
                "from_task_ids is not for an Evidence search: it does not start "
                "from another task in this release"
            )
        if self.from_option_id is not None and not self.from_task_ids:
            raise ValueError("from_option_id needs the options-scoping task in from_task_ids")
        return self


class TaskUpdate(BaseModel):
    """Inbound body for `PATCH /api/v1/tasks/{id}` (partial update).

    Args:
        name: New display name, when renaming. Omit to leave unchanged.
        question: New evidence question, when changing it. Omit to leave
            unchanged.
        project_ids: Projects to assign this task to. Omit to leave
            membership unchanged; `[]` unassigns every project; a list
            replaces the set.
        visibility: How widely to share this task. Owner-only. Omit to
            leave unchanged; an explicit `null` is refused 422. Cannot be
            combined with `project_ids` in one body — see
            :meth:`reject_visibility_with_project`.
        is_public: Owner-only public-sharing flag (task 037). Omit to leave
            unchanged; an explicit `null` is refused 422 — see
            :meth:`reject_nulls_without_meaning`.

    Note:
        `name`, `visibility` and `is_public` back NOT NULL columns, so an
        explicit `null` on any of them is refused rather than treated as
        "unchanged" — see :meth:`reject_nulls_without_meaning`. `question`
        and `project_ids` are not: null clears the question, and null on
        `project_ids` is read as `[]` (unassign every project).
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=TASK_NAME_MAX)
    question: str | None = None
    project_ids: list[uuid.UUID] | None = None
    visibility: Visibility | None = None
    is_public: bool | None = None

    @model_validator(mode="after")
    def reject_nulls_without_meaning(self) -> TaskUpdate:
        """Refuse an explicit null on `name`, `visibility` or `is_public` rather than 500.

        All three back NOT NULL columns, and the route dumps with
        `exclude_unset`, so an explicit null was *included* in the changes
        and written: `name` reached `rename_task`, `visibility` and
        `is_public` reached the UPDATE, and each produced a constraint
        violation rendered as **500 internal**. A malformed body is a 422,
        and `ProjectUpdate` already said so about its own `visibility`.

        Returns:
            The validated model.

        Raises:
            ValueError: When any of the three fields was supplied as null.
        """
        reject_explicit_nulls(self, "name", "visibility", "is_public")
        return self

    @model_validator(mode="after")
    def reject_visibility_with_project(self) -> TaskUpdate:
        """Refuse a body carrying both `visibility` and `project_ids`.

        Contract 033 § 6: the two orderings give different results — assign
        then set flips the row into a conflict, set then assign inherits the
        project's visibility and discards what the caller asked for — so
        "the UI and a direct API caller get identical results" would be
        untestable. Rejecting the combination is the only reading that keeps
        the invariant deterministic.

        Tested against `model_fields_set`, not against `None`: an explicit
        `{"project_ids": null, "visibility": "private"}` (unassign *and*
        set) is exactly the ambiguous case, and a `None` check would wave it
        through.

        Returns:
            The validated model.

        Raises:
            ValueError: When both fields were supplied. FastAPI renders this
                as the contract's **422 `validation_error`**.
        """
        supplied = self.model_fields_set
        if "visibility" in supplied and "project_ids" in supplied:
            raise ValueError(
                "visibility and project_ids cannot be changed in the same request"
            )
        return self


class LatestRun(BaseModel):
    """The derived latest-run read model carried on a task.

    Args:
        capability_run_id: Identity of the task's most recent run.
        status: That run's current status. `queued` while it waits for a
            worker.
        started_at: When that run's start was accepted.
        first_claimed_at: When a worker first took that run, or `None` while
            it is `queued`.
        waiting_reason: Why a `queued` run still waits, or `None`.
        stop_requested: Whether a person asked that run to stop while it
            runs and it has not ended yet.
        end_reason: For an ended run, why, when it is one the page names
            (`cancelled`, `resumes_exhausted`); `None` otherwise.
        ended_at: When that run reached a terminal status, or `None` while
            still running or paused.
        paused_seconds: On `TaskOut.active_run` only: seconds that run spent
            in finished pauses at check-ins; its timer leaves them out.
        stage: On `TaskOut.active_run` only: the public stage the task's
            parentless active walk last started, so a scoping task shows the
            parent's stage rather than a child's. `None` before
            the walk starts a stage, and on every other use of this shape.
        stage_label: The server's label for `stage` (the stage vocabulary),
            or `None` with it.
    """

    capability_run_id: uuid.UUID
    status: RunStatus
    started_at: datetime
    first_claimed_at: datetime | None = None
    waiting_reason: WaitingReason | None = None
    stop_requested: bool = Field(default_factory=bool)
    end_reason: RunEndReason | None = None
    ended_at: datetime | None = None
    # A factory, as for a list field: the generated front-end type then has
    # the field as optional, so a client object without it is still valid.
    paused_seconds: float = Field(default_factory=float)
    stage: StageKey | None = None
    stage_label: str | None = None


class TaskLinkOut(BaseModel):
    """One Link, read from the target's side ("Starts from").

    Args:
        link_id: The link row's identity.
        source_task_id: The task this one starts from.
        source_task_name: That task's display name, so the plan document can
            render the link without a second request per source — `None` when
            the reader holds no read grade on the source. A Link grants no
            read (ADR 0037 decision 2), so a colleague reading a task whose
            source has since become private sees the link, flagged, without
            its name.
        source_capability_run_id: The **pinned** walk of the source.
            What the target inherited cannot change under it when the source
            runs again.
        flagged: Whether the two tasks currently share no project.
            Derived at read time, not stored: the link is never broken by a
            membership change, only marked, because the inheritance already
            happened and deleting it would silently rewrite the target's
            provenance.
    """

    link_id: uuid.UUID
    source_task_id: uuid.UUID
    source_task_name: str | None
    source_capability_run_id: uuid.UUID
    flagged: bool


class TaskOut(BaseModel):
    """A task resource.

    Args:
        capability: The kind of work this task does. Every pre-044 row reads
            `evidence_search`.
        links: The tasks this one starts from, oldest link first, with each
            source's name and whether it is currently flagged.
        task_id: The task's identity.
        name: Current display name.
        question: Current evidence question, or `None` if not yet set.
        status: Lifecycle status (`active` unless archived; no hard delete).
        created_at: When the task was created.
        updated_at: When the task row was last written.
        archived_at: When the task was archived, or `None` if active.
        labs_status: For a task of a Labs kind (critical review, stakeholder
            mapping, value for money), which has no runs of the usual kind:
            where its newest Labs work stands. `None` before any has started,
            and for every other kind.
        latest_run: The derived latest-run read model, or `None` before any
            run has been created. For an options-scoping task it is the
            latest walk that is neither an option search (a `targeted` walk)
            nor a child walk; scoping readers should key on `active_run` and
            the existence flags instead (task 045).
        active_run: Any running or paused walk of the task, option searches
            and child walks included, or `None` when nothing is running —
            "is anything active", not "what ran last" (task 045).
        has_longlist: Whether a longlist exists for this task: a longlist
            walk has written its result (task 045). Always `false` for an
            Evidence search task.
        awaiting_shortlist_review: Whether the shortlist waits for the
            owner's review: an Options scoping task whose longlist walk
            ended, with at least one option on the shortlist, no assessment
            started and a plan that is not unattended. Always `false` for
            an Evidence search task.
        project_ids: Projects this task belongs to. Empty means
            unassigned, which is a normal state, not an error.
        source_count: How many Included sources this task has (funnel
            `relevant`), or `None` when no run has started. `None` and `0`
            differ: `None` means the question has not been asked yet, `0`
            means a run asked and none are Included.
        visibility: How widely the row is shared (task 033). `org` where the
            organisation may read it, `private` where only its owner may.
        is_owner: Whether the *calling* user owns this row. Per-caller, not a
            property of the row: the same task is `true` for its owner and
            `false` for a colleague reading it. Every read-only affordance on
            screen keys off this.
        owner_display: How to name the row's owner — the owner's display
            name, or a rendering derived from their subject when they have no
            identity row yet. **Never an email** (contract § 3b). `None` when
            the row has no owner at all (the CLI-created rows), leaving the
            placeholder glyph to the frontend.
        is_public: Whether the owner has turned public sharing on for this
            row (task 037). A property of the row, not the caller.
        access: **Caller-relative**, not a property of the row: `"public"`
            means this read was served by the public leg and the shape is
            redacted (`owner_display = None`, `project_ids = []`,
            `is_owner = False`); a graded read (owner, colleague or admin)
            always says `"full"`.
    """

    task_id: uuid.UUID
    name: str
    question: str | None = None
    status: TaskStatus
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None
    latest_run: LatestRun | None = None
    active_run: LatestRun | None = None
    labs_status: Literal["running", "succeeded", "failed"] | None = None
    has_longlist: bool = False
    awaiting_shortlist_review: bool = False
    project_ids: list[uuid.UUID] = Field(default_factory=list)
    source_count: int | None = None
    visibility: Visibility
    is_owner: bool
    owner_display: str | None
    is_public: bool
    access: Literal["full", "public"]
    capability: Capability = "evidence_search"
    links: list[TaskLinkOut] = Field(default_factory=list)
