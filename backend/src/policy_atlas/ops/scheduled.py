"""The scheduled function: two small jobs that AWS runs on a timer.

In plain words: one AWS Lambda function (the backend image, started with
``python -m awslambdaric policy_atlas.ops.scheduled.handler``) that AWS's timer
service (EventBridge Scheduler) calls with one of two jobs:

* ``{"job": "token_day"}``, every 5 minutes. It adds up the AWS account's
  model tokens for today (the UTC day) from the account's own CloudWatch
  metrics (namespace ``AWS/Bedrock``, no dimension, so the whole account):
  ``InputTokenCount + CacheWriteInputTokenCount + 10 × OutputTokenCount``, the
  weighting the daily cap counts. It writes the figure to today's
  ``token_day`` row, which the run queue reads to hold new runs back near the
  cap (``core/token_day.py``), and publishes it as a metric.
* ``{"job": "prune_snapshots"}``, once a day. It deletes stored full texts
  that no task has linked to for 90 days (``ops/prune_snapshots.py``).

Any other job is an error. The database address comes from the database
secret (``POLICY_ATLAS_DB_SECRET_ARN``), as for the ingest function.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

import structlog
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool

from policy_atlas.core import metrics
from policy_atlas.core.logging import configure_logging

log = structlog.get_logger()

#: The account's token metrics and the weight of each in the daily cap.
TOKEN_WEIGHTS = {"InputTokenCount": 1, "CacheWriteInputTokenCount": 1, "OutputTokenCount": 10}
TOKEN_NAMESPACE = "AWS/Bedrock"
DAY_S = 86_400

_UPSERT = text(
    """
    INSERT INTO token_day (day, weighted_tokens, read_at) VALUES (:day, :tokens, now())
    ON CONFLICT (day) DO UPDATE
    SET weighted_tokens = EXCLUDED.weighted_tokens, read_at = EXCLUDED.read_at
    """
)


class MetricsReader(Protocol):
    """The one CloudWatch call the token job makes (boto3's client)."""

    def get_metric_data(self, **kwargs: Any) -> Mapping[str, Any]:
        """Return metric values (boto3's ``get_metric_data``)."""
        ...


def cloudwatch_client() -> MetricsReader:
    """Build the CloudWatch client (region from ``AWS_REGION``, set by Lambda)."""
    import boto3

    client: MetricsReader = boto3.client(
        "cloudwatch", region_name=os.environ.get("AWS_REGION") or "eu-west-2"
    )
    return client


def weighted_tokens_today(client: MetricsReader, now: datetime) -> int:
    """Sum the account's weighted model tokens from the start of the UTC day to ``now``.

    Args:
        client: The CloudWatch client.
        now: The time to read up to (timezone-aware).

    Returns:
        The day's weighted tokens (0 when no call was made).
    """
    start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    queries = [
        {
            "Id": name.lower(),
            "MetricStat": {
                "Metric": {"Namespace": TOKEN_NAMESPACE, "MetricName": name, "Dimensions": []},
                "Period": DAY_S,
                "Stat": "Sum",
            },
            "ReturnData": True,
        }
        for name in TOKEN_WEIGHTS
    ]
    weights = {name.lower(): weight for name, weight in TOKEN_WEIGHTS.items()}
    total = 0.0
    token: str | None = None
    while True:
        page = client.get_metric_data(
            MetricDataQueries=queries,
            StartTime=start,
            EndTime=now,
            **({"NextToken": token} if token else {}),
        )
        for result in page.get("MetricDataResults", []):
            total += weights[result["Id"]] * sum(result.get("Values", []))
        token = page.get("NextToken")
        if not token:
            return round(total)


def record_token_day(engine: Engine, client: MetricsReader, *, now: datetime) -> int:
    """Read the day's weighted tokens and write today's ``token_day`` row.

    Args:
        engine: Database engine.
        client: The CloudWatch client.
        now: The time of the read.

    Returns:
        The weighted tokens written.
    """
    tokens = weighted_tokens_today(client, now)
    with engine.begin() as conn:
        conn.execute(_UPSERT, {"day": now.astimezone(UTC).date(), "tokens": tokens})
    metrics.gauge("WeightedTokensDay", tokens)
    metrics.gauge("TokenDayAgeSeconds", 0.0)
    log.info("scheduled.token_day", weighted_tokens=tokens)
    return tokens


def prune(engine: Engine) -> dict[str, int]:
    """Delete stored full texts that nothing has linked to for 90 days, batch by batch.

    Args:
        engine: Database engine.

    Returns:
        The rows deleted (snapshots, chunks, embeddings) and the ones kept
        because they were busy or linked during the run.
    """
    from policy_atlas.ops.prune_snapshots import (
        DEFAULT_BATCH_SIZE,
        DEFAULT_OLDER_THAN_DAYS,
        cutoff,
        prune_batch,
    )

    with engine.connect() as conn:
        before = cutoff(conn, DEFAULT_OLDER_THAN_DAYS)
    totals = {"snapshots": 0, "chunks": 0, "embeddings": 0, "kept": 0}
    after = None
    while True:
        batch = prune_batch(engine, before, after, DEFAULT_BATCH_SIZE)
        if batch.last_key is None:
            break
        totals["snapshots"] += len(batch.deleted)
        totals["chunks"] += batch.chunks
        totals["embeddings"] += batch.embeddings
        totals["kept"] += batch.candidates - len(batch.deleted)
        after = batch.last_key
    log.info("scheduled.prune_snapshots", **totals)
    return totals


_ENGINE: Engine | None = None


def _engine() -> Engine:
    """The container's database engine, built once from the database secret."""
    global _ENGINE
    if _ENGINE is None:
        from policy_atlas.ops.ingest_worker import (
            DB_SECRET_ARN_ENV,
            database_url_from_secret,
            secrets_client,
        )

        configure_logging()
        secret_arn = os.environ.get(DB_SECRET_ARN_ENV)
        if not secret_arn:
            raise RuntimeError(f"{DB_SECRET_ARN_ENV} is not set")
        url = database_url_from_secret(secrets_client(), secret_arn)
        _ENGINE = create_engine(url, poolclass=NullPool, hide_parameters=True)
    return _ENGINE


def handler(
    event: Mapping[str, Any],
    context: Any,
    *,
    engine: Callable[[], Engine] = _engine,
    cloudwatch: Callable[[], MetricsReader] = cloudwatch_client,
) -> dict[str, Any]:
    """Run the job the schedule names.

    Args:
        event: ``{"job": "token_day"}`` or ``{"job": "prune_snapshots"}``.
        context: Lambda's context (not read).
        engine: Builds the database engine (tests pass their own).
        cloudwatch: Builds the CloudWatch client (tests pass a fake).

    Returns:
        What the job did: the job's name and its figures.

    Raises:
        ValueError: The event names no job this function knows.
    """
    del context
    job = event.get("job") if isinstance(event, Mapping) else None
    if job == "token_day":
        tokens = record_token_day(engine(), cloudwatch(), now=datetime.now(UTC))
        return {"job": job, "weighted_tokens": tokens}
    if job == "prune_snapshots":
        return {"job": job, **prune(engine())}
    raise ValueError(f"unknown job {job!r}: expected 'token_day' or 'prune_snapshots'")
