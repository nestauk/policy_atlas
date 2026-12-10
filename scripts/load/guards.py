"""Checks that keep the load-test scripts off staging's and production's real data.

The temporary copy of the stack has its own name prefix (``name_prefix`` in
``infra/pa_config.json``: 1 to 8 lowercase letters or digits; staging and
production have none). Every script that writes or deletes takes that prefix
and refuses anything whose name does not carry it.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

#: The same rule as ``infra/infra/naming.py``.
PREFIX_PATTERN = re.compile(r"[a-z][a-z0-9]{0,7}")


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
        Refused: Empty (that is staging or production) or not the infra's pattern.
    """
    if not prefix:
        raise Refused("an empty prefix names staging or production; give the copy's prefix")
    if not PREFIX_PATTERN.fullmatch(prefix):
        raise Refused(f"prefix {prefix!r} is not 1 to 8 lowercase letters or digits")
    return prefix


def check_database(url: str, prefix: str) -> None:
    """Refuse a database whose name, or server name, does not carry the prefix.

    The database name must start with ``<prefix>_`` or the server's name with
    ``<prefix>-`` (the copy's database cluster is ``<prefix>-policy-atlas-v3-db-cluster``).

    Args:
        url: The database URL.
        prefix: The checked prefix.

    Raises:
        Refused: Neither name carries the prefix.
    """
    parts = urlsplit(url)
    database = parts.path.lstrip("/")
    host = parts.hostname or ""
    if not (database.startswith(f"{prefix}_") or host.startswith(f"{prefix}-")):
        raise Refused(
            f"database {database!r} on {host!r} does not carry the prefix {prefix!r} "
            f"(name {prefix}_... or server {prefix}-...)"
        )
