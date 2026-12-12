"""The day's model tokens against the account's daily cap, and the guard on new runs.

In plain terms: the AWS account may use only so many weighted model tokens in
one day (UTC). A scheduled job reads the account's own figure every five
minutes and writes it to the ``token_day`` table. Before a worker takes a new
run it reads that row: when today's tokens are above a set share of the cap
(the settings ``TOKEN_DAY_CAP`` and ``TOKEN_DAY_SHARE``), no new run starts and
waiting runs say why. Runs already going are never stopped by it.

A figure older than :data:`STALE_AFTER_S` cannot be trusted, so it opens the
guard (runs go through) and its age is reported for an alarm. No row for
today counts as zero tokens.
"""

from __future__ import annotations

import structlog
from sqlalchemy import text
from sqlalchemy.engine import Connection

from policy_atlas.core import limits, metrics

log = structlog.get_logger()

#: A figure older than this (seconds) opens the guard.
STALE_AFTER_S = 20 * 60.0

#: The account's token metrics (CloudWatch names) and the weight of each in the
#: daily cap. Prompt tokens read from the provider's cache are not counted.
TOKEN_WEIGHTS = {"InputTokenCount": 1, "CacheWriteInputTokenCount": 1, "OutputTokenCount": 10}


def weighted_tokens(*, prompt: int, cached: int, cache_write: int, completion: int) -> int:
    """One call's tokens as the daily cap weighs them (:data:`TOKEN_WEIGHTS`).

    Args:
        prompt: Prompt tokens, cache reads and writes included.
        cached: Prompt tokens read from the provider's cache (not counted).
        cache_write: Prompt tokens written into the provider's cache.
        completion: Output tokens, reasoning included.

    Returns:
        The weighted tokens.
    """
    weights = TOKEN_WEIGHTS
    return (
        (prompt - cached - cache_write) * weights["InputTokenCount"]
        + cache_write * weights["CacheWriteInputTokenCount"]
        + completion * weights["OutputTokenCount"]
    )


# Today is the UTC day by the database's clock; the age is measured on it too.
_TODAY = text(
    """
    SELECT weighted_tokens, extract(epoch FROM now() - read_at) AS age_s
    FROM token_day WHERE day = (now() AT TIME ZONE 'UTC')::date
    """
)


def read_today(conn: Connection) -> tuple[int, float] | None:
    """Return today's weighted tokens and the figure's age in seconds, or ``None``.

    Args:
        conn: An open database connection.

    Returns:
        ``(weighted tokens, age in seconds)``, or ``None`` when today has no row.
    """
    row = conn.execute(_TODAY).one_or_none()
    return None if row is None else (int(row.weighted_tokens), float(row.age_s))


def guard_open(conn: Connection) -> bool:
    """Whether a new run may start under the day's token cap.

    Args:
        conn: An open database connection (the claim's, under its lock).

    Returns:
        ``True`` when no cap is set, today has no row, the figure is stale, or
        today's tokens are at or below the set share of the cap.
    """
    cap = limits.current().token_day_cap
    if cap is None:
        return True
    today = read_today(conn)
    if today is None:
        return True
    tokens, age_s = today
    metrics.gauge("WeightedTokensDay", tokens)
    metrics.gauge("TokenDayAgeSeconds", age_s)
    if age_s > STALE_AFTER_S:
        log.warning("token_day.stale", age_s=round(age_s), weighted_tokens=tokens)
        return True
    return tokens <= cap * limits.current().token_day_share
