"""Let workers take runs again after a full-stop deploy.

Run as ``python -m policy_atlas.ops.deploy_resume``.

What it does, in plain words: it sets ``no_claims = false`` on the one row of
``deploy_state``, so workers take waiting runs again (it fails if the row is
missing: the first deploy's take-over has not run). A run that a deploy
stopped loses its ``deploy`` flag when a worker takes it. It needs only
``DATABASE_URL``.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

import structlog
from sqlalchemy.engine import Engine

from policy_atlas.core import claims
from policy_atlas.core.logging import configure_logging
from policy_atlas.ops.deploy_stop import engine_from_environment

log = structlog.get_logger()


def resume_claims(engine: Engine) -> None:
    """Set ``no_claims = false``.

    Args:
        engine: Database engine.
    """
    with engine.begin() as conn:
        claims.hold_claims(conn, held=False)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command.

    Args:
        argv: Command-line arguments without the program name (none are taken).

    Returns:
        0 on success, 1 on any failure.
    """
    configure_logging()
    argparse.ArgumentParser(description="Let workers take runs again after a deploy.").parse_args(
        argv
    )
    try:
        engine = engine_from_environment()
        try:
            resume_claims(engine)
        finally:
            engine.dispose()
    except Exception as error:  # noqa: BLE001 - the command must return a failure status
        log.error("deploy_resume.failed", error_class=type(error).__name__)
        return 1
    log.info("deploy_resume.done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
