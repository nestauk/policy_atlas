"""Checks that keep the load-test scripts off staging's and production's real data.

The temporary copy of the stack has its own name prefix (``name_prefix`` in
``infra/pa_config.json``: 1 to 8 lowercase letters or digits; staging and
production have none). Every script that writes or deletes takes that prefix
and refuses anything whose name does not carry it.
"""

from __future__ import annotations

import importlib.util
import re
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


def check_database(url: str, prefix: str) -> None:
    """Refuse a database whose name, or server name, does not carry the prefix.

    The database name must start with ``<prefix>_``, or the server's name with
    the copy's cluster name, ``<prefix>-policy-atlas-v3-db-cluster``.

    Args:
        url: The database URL.
        prefix: The checked prefix.

    Raises:
        Refused: The prefix is not a copy's, or neither name carries it.
    """
    check_prefix(prefix)
    parts = urlsplit(url)
    database = parts.path.lstrip("/")
    host = parts.hostname or ""
    cluster = f"{prefix}-{CLUSTER_IDENTIFIER}"
    if not (database.startswith(f"{prefix}_") or host.startswith(cluster)):
        raise Refused(
            f"database {database!r} on {host!r} does not carry the prefix {prefix!r} "
            f"(name {prefix}_... or server {cluster}...)"
        )
