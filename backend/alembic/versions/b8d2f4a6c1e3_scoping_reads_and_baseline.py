"""Options scoping: stored document reads, a stored baseline, and a status on each option.

Upgrade
    ``document_read``               one row for each read of a document in a
                                    task: a first read, an analyst's read of a
                                    line range, or a chat read. Insert only.
    ``task_source_snapshot.card``   the short card the first read writes.
    ``scoping_paper``               a working paper (the baseline's analysts,
                                    and later an option's assessment).
                                    ``option_assessment_id`` has no foreign key
                                    yet: that table arrives in a later revision.
    ``baseline_measure``            one row for each measure in the ledger,
                                    with the user's corrections.
    ``baseline_driver``             one row for each driver.
    ``baseline_power``              one row for each power, by level.
    ``option.status``, ``option.status_also_in``, ``option.would_be_new``,
    ``option.status_basis``         the longlist status (NULL: not yet marked);
                                    the basis is a JSON object: where, date,
                                    phrase, home government, matched measures.

Downgrade
    Refuses while any row of the new tables exists, or any card or option
    status is stored, because dropping them would lose that data. Remove the
    options-scoping tasks first, then run the downgrade again.

Revision ID: b8d2f4a6c1e3
Revises: 6727acd9234c
Create Date: 2026-11-30 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b8d2f4a6c1e3"
down_revision: str | Sequence[str] | None = "6727acd9234c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = postgresql.UUID(as_uuid=True)
_JSONB = postgresql.JSONB()

_PURPOSES = "('first_read', 'analyst', 'chat')"
_ORIGINS = "('model', 'user')"
_STATUSES = "('in_place', 'in_place_in_part', 'announced', 'ended', 'none_found')"

_NEW_TABLES = (
    "baseline_power",
    "baseline_driver",
    "baseline_measure",
    "scoping_paper",
    "document_read",
)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)


def _task_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["task_id"], ["task.task_id"], name=f"{table}_task_id_fkey")


def _run_fk(name: str) -> sa.ForeignKeyConstraint:
    # MATCH SIMPLE: a NULL run skips the guard (only document_read allows one).
    return sa.ForeignKeyConstraint(
        ["capability_run_id", "task_id"],
        ["capability_run.capability_run_id", "capability_run.task_id"],
        name=name,
        match="SIMPLE",
    )


def upgrade() -> None:
    """Add the reads, the papers, the baseline rows, the card and the option status."""
    op.create_table(
        "document_read",
        sa.Column("document_read_id", _UUID, nullable=False),
        sa.Column("task_id", _UUID, nullable=False),
        sa.Column("task_source_snapshot_id", _UUID, nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("step", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("line_policy", sa.Text(), nullable=False),
        sa.Column("line_from", sa.Integer(), nullable=True),
        sa.Column("line_to", sa.Integer(), nullable=True),
        sa.Column("content", _JSONB, nullable=True),
        sa.Column("capability_run_id", _UUID, nullable=True),
        _created_at(),
        sa.PrimaryKeyConstraint("document_read_id", name="document_read_pkey"),
        _task_fk("document_read"),
        sa.ForeignKeyConstraint(
            ["task_source_snapshot_id", "task_id"],
            ["task_source_snapshot.task_source_snapshot_id", "task_source_snapshot.task_id"],
            name="fk_dread_tss_task",
        ),
        _run_fk("fk_dread_run_task"),
        sa.CheckConstraint(f"purpose IN {_PURPOSES}", name="ck_dread_purpose"),
        sa.CheckConstraint("line_from <= line_to", name="ck_dread_line_range"),
        comment="Insert only: a stored read is never changed.",
    )
    op.create_index(
        "ix_dread_task_doc_purpose",
        "document_read",
        ["task_id", "task_source_snapshot_id", "purpose"],
    )

    op.add_column("task_source_snapshot", sa.Column("card", sa.Text(), nullable=True))

    op.create_table(
        "scoping_paper",
        sa.Column("scoping_paper_id", _UUID, nullable=False),
        sa.Column("task_id", _UUID, nullable=False),
        sa.Column("capability_run_id", _UUID, nullable=False),
        # No foreign key yet: option_assessment arrives in a later revision.
        sa.Column("option_assessment_id", _UUID, nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("meta", _JSONB, nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("scoping_paper_id", name="scoping_paper_pkey"),
        _task_fk("scoping_paper"),
        _run_fk("fk_spaper_run_task"),
    )
    op.create_index("ix_spaper_task_run", "scoping_paper", ["task_id", "capability_run_id"])

    op.create_table(
        "baseline_measure",
        sa.Column("baseline_measure_id", _UUID, nullable=False),
        sa.Column("task_id", _UUID, nullable=False),
        sa.Column("capability_run_id", _UUID, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("what_it_does", sa.Text(), nullable=True),
        sa.Column("responsible_body", sa.Text(), nullable=True),
        sa.Column("applies_in", sa.Text(), nullable=True),
        sa.Column("tier", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=True),
        sa.Column("events", _JSONB, nullable=False),
        sa.Column("newest_support", sa.Date(), nullable=True),
        sa.Column("sources", _JSONB, nullable=False),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("removed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("changed_from", _JSONB, nullable=True),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("baseline_measure_id", name="baseline_measure_pkey"),
        _task_fk("baseline_measure"),
        _run_fk("fk_bmeasure_run_task"),
        sa.CheckConstraint(f"origin IN {_ORIGINS}", name="ck_bmeasure_origin"),
        sa.CheckConstraint("jsonb_typeof(events) = 'array'", name="ck_bmeasure_events_array"),
        sa.CheckConstraint("jsonb_typeof(sources) = 'array'", name="ck_bmeasure_sources_array"),
    )
    op.create_index(
        "ix_bmeasure_task_run", "baseline_measure", ["task_id", "capability_run_id"]
    )

    op.create_table(
        "baseline_driver",
        sa.Column("baseline_driver_id", _UUID, nullable=False),
        sa.Column("task_id", _UUID, nullable=False),
        sa.Column("capability_run_id", _UUID, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("size", sa.Text(), nullable=True),
        sa.Column("measures", _JSONB, nullable=False),
        sa.Column("sources", _JSONB, nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("baseline_driver_id", name="baseline_driver_pkey"),
        _task_fk("baseline_driver"),
        _run_fk("fk_bdriver_run_task"),
        sa.CheckConstraint(
            "jsonb_typeof(measures) = 'array'", name="ck_bdriver_measures_array"
        ),
        sa.CheckConstraint("jsonb_typeof(sources) = 'array'", name="ck_bdriver_sources_array"),
    )
    op.create_index("ix_bdriver_task_run", "baseline_driver", ["task_id", "capability_run_id"])

    op.create_table(
        "baseline_power",
        sa.Column("baseline_power_id", _UUID, nullable=False),
        sa.Column("task_id", _UUID, nullable=False),
        sa.Column("capability_run_id", _UUID, nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("powers", sa.Text(), nullable=False),
        sa.Column("sources", _JSONB, nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("baseline_power_id", name="baseline_power_pkey"),
        _task_fk("baseline_power"),
        _run_fk("fk_bpower_run_task"),
        sa.CheckConstraint("jsonb_typeof(sources) = 'array'", name="ck_bpower_sources_array"),
    )
    op.create_index("ix_bpower_task_run", "baseline_power", ["task_id", "capability_run_id"])

    op.add_column("option", sa.Column("status", sa.Text(), nullable=True))
    op.add_column("option", sa.Column("status_also_in", _JSONB, nullable=True))
    op.add_column("option", sa.Column("would_be_new", sa.Text(), nullable=True))
    op.add_column("option", sa.Column("status_basis", _JSONB, nullable=True))
    op.create_check_constraint("ck_option_status", "option", f"status IN {_STATUSES}")
    op.create_check_constraint(
        "ck_option_status_also_in_array", "option", "jsonb_typeof(status_also_in) = 'array'"
    )
    op.create_check_constraint(
        "ck_option_status_basis_object", "option", "jsonb_typeof(status_basis) = 'object'"
    )


def downgrade() -> None:
    """Drop what the upgrade added, refusing first while any of it holds data."""
    conn = op.get_bind()
    counts = {
        table: conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
        for table in _NEW_TABLES
    }
    counts["task_source_snapshot.card"] = conn.execute(
        sa.text("SELECT count(*) FROM task_source_snapshot WHERE card IS NOT NULL")
    ).scalar_one()
    counts["option.status"] = conn.execute(
        sa.text(
            "SELECT count(*) FROM option WHERE status IS NOT NULL "
            "OR status_also_in IS NOT NULL OR would_be_new IS NOT NULL "
            "OR status_basis IS NOT NULL"
        )
    ).scalar_one()
    held = {name: n for name, n in counts.items() if n}
    if held:
        raise RuntimeError(
            f"refusing to downgrade b8d2f4a6c1e3: data would be lost ({held}). Remove the "
            "options-scoping tasks first with 'python scripts/ops_remove_scoping_tasks.py "
            "--task-id <id> --apply', then run the downgrade again."
        )

    op.drop_constraint("ck_option_status_basis_object", "option", type_="check")
    op.drop_constraint("ck_option_status_also_in_array", "option", type_="check")
    op.drop_constraint("ck_option_status", "option", type_="check")
    op.drop_column("option", "status_basis")
    op.drop_column("option", "would_be_new")
    op.drop_column("option", "status_also_in")
    op.drop_column("option", "status")
    for table in _NEW_TABLES:
        op.drop_table(table)  # their indexes go with them
    op.drop_column("task_source_snapshot", "card")
