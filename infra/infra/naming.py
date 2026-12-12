"""The name prefix: lets a second copy of the stacks live in the same AWS account.

Every fixed resource name (stack ids, Parameter Store paths, the load
balancer, the database, services, log groups, queues, alarms and so on) goes
through ``prefixed``. Staging and production leave ``name_prefix`` empty in
pa_config.json, so their names, and their templates, are exactly as before.
"""
import re

# Short, because the load balancer and target group names allow 32 characters.
NAME_PREFIX_PATTERN = r"[a-z][a-z0-9]{0,7}"
# The first word of the fixed names (policy-atlas-v3-..., pa-v3-...,
# policy_atlas_db). As a prefix, a copy's names would read like staging's or
# production's, and the load-test scripts' guards would take the real ones.
RESERVED_PREFIXES = frozenset({"policy", "pa"})
# The database cluster's fixed name (scripts/load/guards.py reads it here too).
CLUSTER_IDENTIFIER = "policy-atlas-v3-db-cluster"


def check_name_prefix(name_prefix: str) -> str:
    """Return the prefix if it is empty or a short lowercase word.

    Args:
        name_prefix: The ``name_prefix`` value of pa_config.json.

    Returns:
        The same prefix.

    Raises:
        ValueError: If the prefix is not empty and not 1 to 8 lowercase letters
            or digits, or is a word the fixed names begin with.
    """
    if name_prefix and not re.fullmatch(NAME_PREFIX_PATTERN, name_prefix):
        raise ValueError(
            f"name_prefix must be empty or match {NAME_PREFIX_PATTERN}, got {name_prefix!r}."
        )
    if name_prefix in RESERVED_PREFIXES:
        raise ValueError(
            f"name_prefix {name_prefix!r} is a word the fixed names begin with; choose another."
        )
    return name_prefix


def prefixed(name_prefix: str, name: str) -> str:
    """Put the prefix in front of a fixed name; an empty prefix changes nothing.

    Args:
        name_prefix: The environment's ``name_prefix`` ("" for staging and production).
        name: Today's fixed name. A path (``/policy_atlas_v3/...``) gets the
            prefix as its first segment; any other name gets ``<prefix>-``.

    Returns:
        The name to use.
    """
    if not name_prefix:
        return name
    if name.startswith("/"):
        return f"/{name_prefix}{name}"
    return f"{name_prefix}-{name}"
