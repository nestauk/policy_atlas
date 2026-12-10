"""Alembic env — target metadata from schema.py; reads DATABASE_URL from environment."""

import os
from logging.config import fileConfig

from alembic import context
from dotenv import dotenv_values
from sqlalchemy import engine_from_config, pool, text

from policy_atlas.core.schema import metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = metadata

#: The key of the database lock a migration run holds, so that only one run
#: migrates a database at a time; a second run waits for it.
MIGRATION_LOCK_KEY = 740_740_001


def _get_url() -> str:
    # Explicit environment first; fall back to backend/.env WITHOUT mutating
    # os.environ — a blanket load_dotenv() here re-injected a developer's live
    # keys into the pytest process every time a fixture ran a migration,
    # flipping key-switched code paths live under socket-deny (task 025
    # live-check finding). dotenv_values() reads the file side-effect-free.
    url = os.environ.get("DATABASE_URL") or dotenv_values().get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    return url


def run_migrations_offline() -> None:
    context.configure(
        url=_get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    cfg = config.get_section(config.config_ini_section) or {}
    cfg["sqlalchemy.url"] = _get_url()
    connectable = engine_from_config(cfg, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        # A session lock, not a transaction lock: it must outlive the one
        # transaction for each revision. Commit so the revisions start clean.
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        connection.commit()
        try:
            # One transaction per revision (task 057): a long data revision commits
            # the revisions before it, so a failure there does not undo them, and
            # its own autocommit block never commits another revision's half-done work.
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                transaction_per_migration=True,
            )
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.rollback()
            connection.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY}
            )
            connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
