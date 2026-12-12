"""Let runs wait in a queue and be taken by workers; add live ticks, jobs and access notices.

``capability_run`` gains the status ``queued`` and the columns a worker needs to
take a run, hold it and carry it on: who started it and from where, a queue
payload, the first claim time, the holder and its fencing number, the
crash-resume count, a stop reason and the stored state. A partial unique index
allows one active parentless walk (``queued``, ``running`` or ``paused``) for each
task; before it is built, a task that holds more than one keeps its newest and
the rest end as ``interrupted`` (no event is written here). A second partial
index serves the claim scan.

``runs`` gains the step and its slot, and an index by walk. New tables:
``worker`` (one row for each live process, with its heartbeat), ``live_tick``
(a walk's latest live progress), ``model_job`` (model calls a route answered with
202), ``token_day`` (the account's tokens for a day) and ``deploy_state`` (one
row: may workers take runs; the first deploy's take-over writes it, so a table
with no row says the take-over has not run). ``task_agent_transcript`` gains the caller and the
owning process. Two triggers send a notice on channel ``policy_atlas_access``
when a column that decides who may read a task changes. Eleven more indexes
serve reads filtered by task, as measured query plans justified.

The release before this one cannot run on this schema (it rejects ``queued``),
so ``compatible_with_previous`` is False.

Revision ID: 216c9b734c10
Revises: 9c5cdd050525
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "216c9b734c10"
down_revision: str | Sequence[str] | None = "9c5cdd050525"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: Can the release before this one run on this schema? The deploy script takes
#: the rolling path only when every new revision says True.
compatible_with_previous = False

_OLD_STATUSES = (
    "status IN ('running', 'paused', 'succeeded', 'degraded', 'failed', 'aborted', 'interrupted')"
)
_NEW_STATUSES = (
    "status IN ('queued', 'running', 'paused', 'succeeded', 'degraded', 'failed', "
    "'aborted', 'interrupted')"
)

# Every task that holds more than one active parentless walk keeps its newest.
_END_EXTRA_ACTIVE_WALKS = """
UPDATE capability_run AS walk
SET status = 'interrupted', ended_at = now()
FROM (
    SELECT capability_run_id,
           row_number() OVER (
               PARTITION BY task_id ORDER BY started_at DESC, capability_run_id DESC
           ) AS newest_first
    FROM capability_run
    WHERE parent_capability_run_id IS NULL AND status IN ('running', 'paused')
) AS ranked
WHERE walk.capability_run_id = ranked.capability_run_id AND ranked.newest_first > 1
"""

_ACCESS_FUNCTIONS = """
CREATE FUNCTION notify_task_access() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('policy_atlas_access', json_build_object('task_id', NEW.task_id)::text);
    RETURN NULL;
END
$$;
CREATE FUNCTION notify_app_user_access() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('policy_atlas_access', json_build_object('user_id', NEW.user_id)::text);
    RETURN NULL;
END
$$;
"""

# The task's read grade: owner, organisation and visibility; the public flag and
# the archive status decide the public read and opening a task.
_TASK_TRIGGER = """
CREATE TRIGGER trg_task_access_notify AFTER UPDATE ON task FOR EACH ROW
WHEN (
    OLD.owner_user_id IS DISTINCT FROM NEW.owner_user_id
    OR OLD.org_id IS DISTINCT FROM NEW.org_id
    OR OLD.visibility IS DISTINCT FROM NEW.visibility
    OR OLD.is_public IS DISTINCT FROM NEW.is_public
    OR OLD.status IS DISTINCT FROM NEW.status
)
EXECUTE FUNCTION notify_task_access()
"""

# A person's organisation and admin flag decide what they may read; deactivation
# ends their access.
_APP_USER_TRIGGER = """
CREATE TRIGGER trg_app_user_access_notify AFTER UPDATE ON app_user FOR EACH ROW
WHEN (
    OLD.org_id IS DISTINCT FROM NEW.org_id
    OR OLD.is_admin IS DISTINCT FROM NEW.is_admin
    OR OLD.deactivated_at IS DISTINCT FROM NEW.deactivated_at
)
EXECUTE FUNCTION notify_app_user_access()
"""

#: The indexes the query plans justified: (name, table, columns).
_TASK_INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_artefact_task_created", "artefact", ("task_id", "created_at")),
    ("ix_capr_task_status", "capability_run", ("task_id", "status")),
    ("ix_char_task_run", "characterisation_result", ("task_id", "run_id")),
    ("ix_exr_task_run", "extraction_result", ("task_id", "run_id")),
    ("ix_iof_task_record", "intervention_outcome_finding", ("task_id", "extraction_record_id")),
    ("ix_icf_task_record", "implementation_context_finding", ("task_id", "extraction_record_id")),
    ("ix_ipr_task_record", "intervention_profile_record", ("task_id", "extraction_record_id")),
    ("ix_runs_capability_run", "runs", ("capability_run_id",)),
    ("ix_scov_task_scope", "search_coverage_record", ("task_id", "evidence_scope_id")),
    ("ix_sar_task_source", "source_appraisal_result", ("task_id", "task_source_snapshot_id")),
    ("ix_stag_task_theme", "source_tag", ("task_id", "theme_id")),
    ("ix_toc_evidence_task_link_hash", "toc_item_evidence", ("task_id", "link_id", "item_hash")),
)

def _run_columns() -> list[sa.Column]:
    """The new ``capability_run`` columns, built fresh for each call (a column binds once)."""
    return [
        sa.Column("started_by", sa.Text(), nullable=True),
        sa.Column("start_surface", sa.Text(), nullable=True),
        sa.Column("queue_payload", postgresql.JSONB(), nullable=True),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("fence", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("crash_resumes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("stop_reason", sa.Text(), nullable=True),
        sa.Column("run_state", postgresql.JSONB(), nullable=True),
    ]


def upgrade() -> None:
    """Add the queue columns, the new tables, the indexes and the access triggers."""
    op.drop_constraint("ck_capr_status", "capability_run", type_="check")
    op.create_check_constraint("ck_capr_status", "capability_run", _NEW_STATUSES)
    for column in _run_columns():
        op.add_column("capability_run", column)
    op.create_check_constraint(
        "ck_capr_stop_reason",
        "capability_run",
        "stop_reason IS NULL OR stop_reason IN ('cancel', 'deploy')",
    )
    op.execute(_END_EXTRA_ACTIVE_WALKS)
    op.create_index(
        "uq_capr_one_active", "capability_run", ["task_id"], unique=True,
        postgresql_where=sa.text(
            "parent_capability_run_id IS NULL AND status IN ('queued', 'running', 'paused')"
        ),
    )
    op.create_index(
        "ix_capr_claim_scan", "capability_run", ["started_at"],
        postgresql_where=sa.text(
            "parent_capability_run_id IS NULL AND status IN ('queued', 'running')"
        ),
    )

    op.add_column("runs", sa.Column("component", sa.Text(), nullable=True))
    op.add_column("runs", sa.Column("slot", sa.Integer(), nullable=True))
    op.add_column("task_agent_transcript", sa.Column("caller", sa.Text(), nullable=True))
    op.add_column(
        "task_agent_transcript",
        sa.Column("owner_process", postgresql.UUID(as_uuid=True), nullable=True),
    )
    for name, table, columns in _TASK_INDEXES:
        op.create_index(name, table, list(columns))

    op.create_table(
        "worker",
        sa.Column("worker_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("runs_walks", sa.Boolean(), nullable=False),
        sa.Column("release", sa.BigInteger(), nullable=False),
        sa.Column(
            "heartbeat_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("draining", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("kind IN ('api', 'worker')", name="ck_worker_kind"),
    )
    op.create_table(
        "live_tick",
        sa.Column("capability_run_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.Text(), primary_key=True),
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("task_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["capability_run_id", "task_id"],
            ["capability_run.capability_run_id", "capability_run.task_id"],
            name="fk_live_tick_capr_task",
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_live_tick_task", "live_tick", ["task_id"])
    op.create_table(
        "model_job",
        sa.Column("job_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "task_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("task.task_id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("caller", sa.Text(), nullable=False),
        sa.Column("owner_process", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("subject_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "kind IN ('compile', 'plan_patch', 'review')", name="ck_model_job_kind"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'failed')", name="ck_model_job_status"
        ),
    )
    op.create_index(
        "ix_model_job_task_kind_status", "model_job", ["task_id", "kind", "status"]
    )
    op.create_table(
        "token_day",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("weighted_tokens", sa.BigInteger(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "deploy_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("no_claims", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("id = 1", name="ck_deploy_state_one_row"),
    )

    op.execute(_ACCESS_FUNCTIONS)
    op.execute(_TASK_TRIGGER)
    op.execute(_APP_USER_TRIGGER)


def downgrade() -> None:
    """Drop everything the upgrade added; queued walks end as interrupted first."""
    op.execute("DROP TRIGGER trg_app_user_access_notify ON app_user")
    op.execute("DROP TRIGGER trg_task_access_notify ON task")
    op.execute("DROP FUNCTION notify_app_user_access()")
    op.execute("DROP FUNCTION notify_task_access()")

    op.drop_table("deploy_state")
    op.drop_table("token_day")
    op.drop_index("ix_model_job_task_kind_status", table_name="model_job")
    op.drop_table("model_job")
    op.drop_index("ix_live_tick_task", table_name="live_tick")
    op.drop_table("live_tick")
    op.drop_table("worker")

    for name, table, _ in reversed(_TASK_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_column("task_agent_transcript", "owner_process")
    op.drop_column("task_agent_transcript", "caller")
    op.drop_column("runs", "slot")
    op.drop_column("runs", "component")

    op.drop_index("ix_capr_claim_scan", table_name="capability_run")
    op.drop_index("uq_capr_one_active", table_name="capability_run")
    op.drop_constraint("ck_capr_stop_reason", "capability_run", type_="check")
    for column in reversed(_run_columns()):
        op.drop_column("capability_run", column.name)
    op.execute(
        "UPDATE capability_run SET status = 'interrupted', ended_at = coalesce(ended_at, now()) "
        "WHERE status = 'queued'"
    )
    op.drop_constraint("ck_capr_status", "capability_run", type_="check")
    op.create_check_constraint("ck_capr_status", "capability_run", _OLD_STATUSES)
