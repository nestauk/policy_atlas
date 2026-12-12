"""Checks that keep the load-test scripts off staging's and production's real data.

The temporary copy of the stack has its own name prefix (``name_prefix`` in
``infra/pa_config.json``: 1 to 8 lowercase letters or digits; staging and
production have none). Every script that writes or deletes takes that prefix
and refuses anything whose name does not carry it.
"""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from urllib.parse import urlsplit


def _naming() -> ModuleType:
    """The infra's naming rules (``infra/infra/naming.py``), read from the checkout."""
    path = Path(__file__).resolve().parents[2] / "infra" / "infra" / "naming.py"
    spec = importlib.util.spec_from_file_location("infra_naming", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_NAMING = _naming()
#: The same rules as the infra's.
PREFIX_PATTERN = re.compile(_NAMING.NAME_PREFIX_PATTERN)
RESERVED_PREFIXES: frozenset[str] = _NAMING.RESERVED_PREFIXES
CLUSTER_IDENTIFIER: str = _NAMING.CLUSTER_IDENTIFIER


class Refused(SystemExit):
    """A guard refused; the script stops and prints the reason."""

    def __init__(self, message: str) -> None:
        super().__init__(f"refused: {message}")


def check_prefix(prefix: str | None) -> str:
    """Return the prefix if it is a load-test prefix.

    Args:
        prefix: The value of ``--prefix``.

    Returns:
        The prefix.

    Raises:
        Refused: Empty (that is staging or production), not the infra's
            pattern, or a word the real names begin with.
    """
    if not prefix:
        raise Refused("an empty prefix names staging or production; give the copy's prefix")
    if not PREFIX_PATTERN.fullmatch(prefix):
        raise Refused(f"prefix {prefix!r} is not 1 to 8 lowercase letters or digits")
    if prefix in RESERVED_PREFIXES:
        raise Refused(f"prefix {prefix!r} is a word the real names begin with")
    return prefix


#: Hosts that are this machine: a tunnel to the database ends here.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def server_instance(url: str) -> str:
    """Ask the database server which Aurora instance it is.

    Args:
        url: The database URL.

    Returns:
        The instance's name, for example ``load-policy-atlas-v3-db-writer``.

    Raises:
        Exception: The server cannot be reached, or is not Aurora (the
            function does not exist there).
    """
    from sqlalchemy import create_engine, text

    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            return str(
                connection.execute(text("SELECT aurora_db_instance_identifier()")).scalar_one()
            )
    finally:
        engine.dispose()


def check_database(
    url: str, prefix: str, *, instance_of: Callable[[str], str] = server_instance
) -> None:
    """Refuse a database whose name, or server, does not carry the prefix.

    It passes when the database name starts with ``<prefix>_``, or the server's
    name with the copy's cluster name, ``<prefix>-policy-atlas-v3-db-cluster``.
    Through a tunnel the server is ``localhost`` and the name is not prefixed,
    so the guard then asks the server which Aurora instance it is: the answer
    must start with ``<prefix>-``. A server that cannot answer is refused.

    Args:
        url: The database URL.
        prefix: The checked prefix.
        instance_of: Asks the server its instance name (tests pass their own).

    Raises:
        Refused: The prefix is not a copy's, or nothing shows the database is the copy's.
    """
    check_prefix(prefix)
    parts = urlsplit(url)
    database = parts.path.lstrip("/")
    host = parts.hostname or ""
    cluster = f"{prefix}-{CLUSTER_IDENTIFIER}"
    if database.startswith(f"{prefix}_") or host.startswith(cluster):
        return
    instance = ""
    if host in LOCAL_HOSTS:
        try:
            instance = instance_of(url)
        except Exception as error:  # noqa: BLE001 - any failure refuses
            instance = f"unknown ({type(error).__name__})"
        if instance.startswith(f"{prefix}-"):
            return
    raise Refused(
        f"database {database!r} on {host!r} does not carry the prefix {prefix!r} "
        f"(name {prefix}_..., server {cluster}..., or through a tunnel an Aurora instance "
        f"{prefix}-...{'; the server says ' + instance if instance else ''})"
    )
