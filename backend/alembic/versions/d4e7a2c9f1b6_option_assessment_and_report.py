"""Options scoping: an assessment of each shortlisted option, and the report over them.

Upgrade
    ``option_assessment``   one row for each assessment of an option at one
                            design version; a rerun makes the next
                            ``generation``. It holds the state, the reason for
                            a failure, the option's own walk and intent
                            record, what the steps stored (search plan, scheme
                            ledger, map, chain, preference checks, basis,
                            headline, ratings) and the page (artefact and
                            sections).
    ``scoping_report``      one row for each report, one generation each per
                            task; ``covers`` names the options, design
                            versions and assessments it compares.
    ``ck_scope_purpose``    gains ``assessment``.
    ``scoping_paper.option_assessment_id`` gains its foreign key.

Downgrade
    Refuses while any assessment, report or ``assessment`` intent record is
    stored, because dropping them would lose that data. Remove the
    options-scoping tasks first, then run the downgrade again.

Revision ID: d4e7a2c9f1b6
Revises: b8d2f4a6c1e3
Create Date: 2026-12-01 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d4e7a2c9f1b6"
down_revision: str | Sequence[str] | None = "b8d2f4a6c1e3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)
_JSONB = postgresql.JSONB()

_STATES = "('queued', 'searching', 'reading', 'analysing', 'writing', 'assessed', 'failed')"
_PURPOSES_BEFORE = "('baseline', 'longlist', 'variant', 'targeted', 'shortlist', 'toc')"
_PURPOSES_AFTER = (
    "('baseline', 'longlist', 'variant', 'targeted', 'shortlist', 'toc', 'assessment')"
)


def _run_fk(name: str) -> sa.ForeignKeyConstraint:
    # MATCH SIMPLE: a NULL walk skips the guard.
    return sa.ForeignKeyConstraint(
        ["capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name=name,
        match="SIMPLE",
    )


def _artefact_fk(name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["artefact_id", "task_id"],
        ["artefact.artefact_id", "artefact.task_id"],
        name=name,
        match="SIMPLE",
    )


def upgrade() -> None:
    """Add the assessment and report tables, the purpose and the paper's key."""
    op.create_table(
        "option_assessment",
        sa.Column("option_assessment_id", _UUID, nullable=False),
        sa.Column("task_id", _UUID, nullable=False),
        sa.Column("option_id", _UUID, nullable=False),
        sa.Column("design_version", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("capability_run_id", _UUID, nullable=True),
        sa.Column("evidence_scope_id", _UUID, nullable=True),
        sa.Column("search_plan", _JSONB, nullable=True),
        sa.Column("scheme_ledger", _JSONB, nullable=True),
        sa.Column("map", _JSONB, nullable=True),
        sa.Column("chain", _JSONB, nullable=True),
        sa.Column("preference_checks", _JSONB, nullable=True),
        sa.Column("basis", _JSONB, nullable=True),
        sa.Column("headline", sa.Text(), nullable=True),
        sa.Column("ratings", _JSONB, nullable=True),
        sa.Column("artefact_id", _UUID, nullable=True),
        sa.Column("sections", _JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("option_assessment_id", name="option_assessment_pkey"),
        sa.ForeignKeyConstraint(
            ["task_id"], ["task.task_id"], name="option_assessment_task_id_fkey"
        ),
        sa.ForeignKeyConstraint(
            ["option_id", "task_id"],
            ["option.option_id", "option.task_id"],
            name="fk_oassess_option_task",
        ),
        _run_fk("fk_oassess_run_task"),
        sa.ForeignKeyConstraint(
            ["evidence_scope_id", "task_id"],
            ["evidence_scope.evidence_scope_id", "evidence_scope.task_id"],
            name="fk_oassess_scope_task",
            match="SIMPLE",
        ),
        _artefact_fk("fk_oassess_artefact_task"),
        sa.UniqueConstraint("option_assessment_id", "task_id", name="uq_oassess_id_task"),
        sa.UniqueConstraint(
            "option_id", "design_version", "generation", name="uq_oassess_option_version_gen"
        ),
        sa.CheckConstraint(f"state IN {_STATES}", name="ck_oassess_state"),
        sa.CheckConstraint("generation >= 1", name="ck_oassess_generation"),
    )
    op.create_index("ix_oassess_task", "option_assessment", ["task_id"])

    op.create_table(
        "scoping_report",
        sa.Column("scoping_report_id", _UUID, nullable=False),
        sa.Column("task_id", _UUID, nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("covers", _JSONB, nullable=False),
        sa.Column("scope_line", sa.Text(), nullable=True),
        sa.Column("comparison", _JSONB, nullable=True),
        sa.Column("artefact_id", _UUID, nullable=True),
        sa.Column("sections", _JSONB, nullable=True),
        sa.Column("capability_run_id", _UUID, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("scoping_report_id", name="scoping_report_pkey"),
        sa.ForeignKeyConstraint(["task_id"], ["task.task_id"], name="scoping_report_task_id_fkey"),
        _run_fk("fk_sreport_run_task"),
        _artefact_fk("fk_sreport_artefact_task"),
        sa.CheckConstraint("jsonb_typeof(covers) = 'array'", name="ck_sreport_covers_array"),
        sa.CheckConstraint("generation >= 1", name="ck_sreport_generation"),
        sa.UniqueConstraint("task_id", "generation", name="uq_sreport_task_generation"),
    )
    op.create_index("ix_sreport_task", "scoping_report", ["task_id"])

    op.drop_constraint("ck_scope_purpose", "evidence_scope", type_="check")
    op.create_check_constraint("ck_scope_purpose", "evidence_scope", f"purpose IN {_PURPOSES_AFTER}")

    op.create_foreign_key(
        "fk_spaper_assessment_task",
        "scoping_paper",
        "option_assessment",
        ["option_assessment_id", "task_id"],
        ["option_assessment_id", "task_id"],
        match="SIMPLE",
    )


def downgrade() -> None:
    """Drop what the upgrade added, refusing first while any of it holds data."""
    conn = op.get_bind()
    counts = {
        table: conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
        for table in ("option_assessment", "scoping_report")
    }
    counts["evidence_scope.assessment"] = conn.execute(
        sa.text("SELECT count(*) FROM evidence_scope WHERE purpose = 'assessment'")
    ).scalar_one()
    held = {name: n for name, n in counts.items() if n}
    if held:
        raise RuntimeError(
            f"refusing to downgrade d4e7a2c9f1b6: data would be lost ({held}). Remove the "
            "options-scoping tasks first with 'python scripts/ops_remove_scoping_tasks.py "
            "--task-id <id> --apply', then run the downgrade again."
        )

    op.drop_constraint("fk_spaper_assessment_task", "scoping_paper", type_="foreignkey")
    op.drop_constraint("ck_scope_purpose", "evidence_scope", type_="check")
    op.create_check_constraint(
        "ck_scope_purpose", "evidence_scope", f"purpose IN {_PURPOSES_BEFORE}"
    )
    op.drop_table("scoping_report")  # its index goes with it
    op.drop_table("option_assessment")
