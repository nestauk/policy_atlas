"""The scheduled function: the day's token figure, the pruning job, an unknown job."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Engine

from policy_atlas.core.schema import token_day
from policy_atlas.ops import scheduled
from tests.ops.test_prune_snapshots import _counts, _Seeder, seeder

__all__ = ["seeder"]


def _name(query: dict[str, Any]) -> str:
    return str(query["MetricStat"]["Metric"]["MetricName"])


class FakeCloudWatch:
    """CloudWatch's ``get_metric_data`` over set daily sums, in two pages."""

    def __init__(self, sums: dict[str, list[float]]) -> None:
        self.sums = sums
        self.requests: list[dict[str, Any]] = []

    def get_metric_data(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        results = [
            {"Id": query["Id"], "Values": self.sums.get(_name(query), [])}
            for query in kwargs["MetricDataQueries"]
        ]
        if "NextToken" not in kwargs:
            return {"MetricDataResults": results[:1], "NextToken": "more"}
        return {"MetricDataResults": results[1:]}


@pytest.fixture
def no_token_rows(engine: Engine) -> Any:
    with engine.begin() as conn:
        conn.execute(token_day.delete())
    yield
    with engine.begin() as conn:
        conn.execute(token_day.delete())


@pytest.mark.usefixtures("no_token_rows")
def test_the_token_job_writes_todays_weighted_tokens_and_overwrites_them_later(
    engine: Engine,
) -> None:
    cloudwatch = FakeCloudWatch(
        {
            "InputTokenCount": [12_000],
            "CacheWriteInputTokenCount": [2_000],
            "OutputTokenCount": [300],
        }
    )
    answer = scheduled.handler(
        {"job": "token_day"}, None, engine=lambda: engine, cloudwatch=lambda: cloudwatch
    )
    assert answer == {"job": "token_day", "weighted_tokens": 12_000 + 2_000 + 10 * 300}

    request = cloudwatch.requests[0]
    assert request["StartTime"] == request["EndTime"].replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    assert request["EndTime"].tzinfo is UTC
    stats = {_name(query): query["MetricStat"] for query in request["MetricDataQueries"]}
    assert set(stats) == {"InputTokenCount", "CacheWriteInputTokenCount", "OutputTokenCount"}
    assert all(
        stat["Metric"]["Namespace"] == "AWS/Bedrock" and stat["Metric"]["Dimensions"] == []
        and stat["Stat"] == "Sum"
        for stat in stats.values()
    )

    cloudwatch.sums["OutputTokenCount"] = [400]
    scheduled.handler(
        {"job": "token_day"}, None, engine=lambda: engine, cloudwatch=lambda: cloudwatch
    )
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                token_day.c.day,
                token_day.c.weighted_tokens,
                text("now() - read_at < interval '1 minute'"),
            )
        ).all()
    assert [tuple(row) for row in rows] == [(datetime.now(UTC).date(), 18_000, True)]


@pytest.mark.usefixtures("no_token_rows")
def test_a_day_with_no_model_call_writes_zero(engine: Engine) -> None:
    scheduled.handler(
        {"job": "token_day"}, None, engine=lambda: engine, cloudwatch=lambda: FakeCloudWatch({})
    )
    with engine.connect() as conn:
        assert conn.execute(select(token_day.c.weighted_tokens)).scalar_one() == 0


def test_the_pruning_job_deletes_old_unlinked_full_texts_and_keeps_linked_ones(
    engine: Engine, seeder: _Seeder
) -> None:
    unlinked = seeder.snapshot()
    envelope = seeder.snapshot(basis="abstract_only", chunks=1)
    linked = seeder.snapshot()
    seeder.link(envelope=envelope, full_text=linked)

    answer = scheduled.handler({"job": "prune_snapshots"}, None, engine=lambda: engine)

    assert answer["job"] == "prune_snapshots" and answer["snapshots"] >= 0
    assert _counts(engine, unlinked) == (0, 0, 0)
    assert _counts(engine, linked) == (1, 2, 2)
    assert _counts(engine, envelope) == (1, 1, 1)


@pytest.mark.parametrize("event", [{"job": "backup"}, {}])
def test_an_unknown_job_is_an_error_that_names_the_known_ones(event: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="'token_day' or 'prune_snapshots'"):
        scheduled.handler(event, None, engine=lambda: pytest.fail("no engine"))
