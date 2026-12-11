"""self-signup: a switch for each domain and one for the whole sweep

Upgrade
    Adds ``organisation_domain.enabled`` (every existing domain stays on) and
    the one-row table ``self_signup_setting``, which holds the operator's
    choice for the whole sweep. No row means "use the configured value".

    The operations login ``pa_ops`` may now add and remove a domain, change a
    domain's switch, and read and write the setting. Until now only the
    command line tool could add or remove a domain.

Downgrade
    Refuses while a domain is off or the setting holds a row: without the
    column and the table every listed domain would be on again. Turn the
    domains on (or remove them) and delete the setting row first.

Revision ID: a9d2c4e6f8b1
Revises: e7b3a9c5d1f2
Create Date: 2026-12-10 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9d2c4e6f8b1"
down_revision: str | Sequence[str] | None = "e7b3a9c5d1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The release before writes domains without ``enabled`` (the default fills it) and
#: never reads the new table, so it runs on this schema.
compatible_with_previous = True


def upgrade() -> None:
    """Add the two switches and the operations login's grants on them."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "organisation_domain",
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.create_table(
        "self_signup_setting",
        sa.Column("only_row", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("only_row"),
        sa.CheckConstraint("only_row", name="ck_self_signup_setting_only_row"),
    )
    op.execute("GRANT INSERT, DELETE ON organisation_domain TO pa_ops")
    op.execute("GRANT UPDATE (enabled) ON organisation_domain TO pa_ops")
    op.execute("GRANT SELECT, INSERT, UPDATE ON self_signup_setting TO pa_ops")


def downgrade() -> None:
    """Remove the switches, unless one of them holds an operator's "off" or "on"."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    conn = op.get_bind()
    off = conn.execute(
        sa.text("SELECT count(*) FROM organisation_domain WHERE NOT enabled")
    ).scalar_one()
    stored = conn.execute(sa.text("SELECT count(*) FROM self_signup_setting")).scalar_one()
    if off or stored:
        raise RuntimeError(
            f"{off} self-signup domain(s) are off and the setting table holds {stored} row(s). "
            "A downgrade would turn every listed domain on again. Turn the domains on or "
            "remove them, and delete the setting row, then downgrade."
        )
    op.execute("REVOKE INSERT, DELETE ON organisation_domain FROM pa_ops")
    op.drop_table("self_signup_setting")
    op.drop_column("organisation_domain", "enabled")
