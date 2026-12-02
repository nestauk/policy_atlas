"""The baseline's stored measures, drivers and powers, and the user's corrections.

Under ``/api/v1/tasks/{task_id}``: ``GET /baseline`` reads them;
``POST /baseline/measures``, ``PATCH /baseline/measures/{measure_id}`` and
``DELETE /baseline/measures/{measure_id}`` add, change and remove a measure
while the baseline check-in is open (409 ``check_in_not_open`` otherwise).
A measure's states and what a dated event marks are the ledger's own sets.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from policy_atlas.api.contract.read_models import AssessmentSearchOut, ThemeSourceOut
from policy_atlas.core.tags import has_control_character
from policy_atlas.options_scoping.baseline.ledger_prompt import MeasureEvent, MeasureState

#: What a dated event marks: the ledger's set.
EVENT_MARKS: tuple[str, ...] = get_args(MeasureEvent.model_fields["marks"].annotation)
#: A date as ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``.
DATE_PATTERN = r"^\d{4}(-\d{2}(-\d{2})?)?$"


def _mark(value: str) -> str:
    if value not in EVENT_MARKS:
        raise ValueError(f"an event marks one of {', '.join(EVENT_MARKS)}")
    return value


def _plain(value: str) -> str:
    # Postgres cannot store NUL, and no measure field is meant to hold a control character.
    if has_control_character(value):
        raise ValueError("the text holds a control character")
    return value


#: A measure's text field: no control characters.
MeasureText = Annotated[str, AfterValidator(_plain)]

EventMark = Annotated[
    str, AfterValidator(_mark), Field(json_schema_extra={"enum": list(EVENT_MARKS)})
]


class MeasureEventIO(BaseModel):
    """One dated event in a measure's life.

    Args:
        date: ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``.
        marks: What it marks: announced, consulted on, due to start, started, ended.
        confirmed: Whether a document written after the date says it happened.
    """

    model_config = ConfigDict(extra="forbid")

    date: str = Field(pattern=DATE_PATTERN)
    marks: EventMark
    confirmed: bool = False


class BaselineMeasureOut(BaseModel):
    """One measure of the baseline's ledger.

    Args:
        measure_id: The measure.
        name: Its usual name.
        what_it_does: One sentence: what it does, to whom.
        responsible_body: The body it belongs to.
        applies_in: Where it applies.
        tier: The level of government.
        state: Its state.
        events: Its dated events.
        newest_support: The date of the newest document that supports it.
        sources: The task's documents behind it.
        origin: `model` (from the documents) or `user` (added by the user).
        removed: Removed by the user; the row is kept.
        changed_from: The values before the user's first change; `null` when
            the user has not changed a model row.
    """

    measure_id: uuid.UUID
    name: str
    what_it_does: str | None = None
    responsible_body: str | None = None
    applies_in: str | None = None
    tier: str | None = None
    state: MeasureState | None = None
    events: list[MeasureEventIO] = Field(default_factory=list)
    newest_support: date | None = None
    sources: list[ThemeSourceOut] = Field(default_factory=list)
    origin: Literal["model", "user"]
    removed: bool = False
    changed_from: dict[str, Any] | None = None


class BaselineDriverOut(BaseModel):
    """One driver of the problem.

    Args:
        driver_id: The driver.
        name: Its name.
        evidence: Its evidence.
        size: Its size, or `null` when no document gives one.
        measure_ids: The measures that act on it.
        sources: The task's documents behind it.
    """

    driver_id: uuid.UUID
    name: str
    evidence: str
    size: str | None = None
    measure_ids: list[uuid.UUID] = Field(default_factory=list)
    sources: list[ThemeSourceOut] = Field(default_factory=list)


class BaselinePowerOut(BaseModel):
    """Who holds a power, by level.

    Args:
        power_id: The row.
        level: The level of government.
        body: The body.
        powers: What it can do.
        sources: The task's documents behind it.
    """

    power_id: uuid.UUID
    level: str
    body: str
    powers: str
    sources: list[ThemeSourceOut] = Field(default_factory=list)


class BaselineBasisOut(BaseModel):
    """What the baseline rests on: the documents given a first read.

    Args:
        documents_read: Documents read for the baseline.
        in_full: Of those, read from their full text.
        abstract_only: Of those, read from the abstract only.
    """

    documents_read: int
    in_full: int
    abstract_only: int


class BaselineSearchGroupOut(BaseModel):
    """One group of the baseline's search plan ("What we searched for").

    Args:
        covers: The department, policy area, nation or tier it covers.
        need: ``figures``, ``drivers``, ``policy`` or ``tried``.
        searches: Its searches, as an assessment lane's are (no ``why``).
    """

    covers: str
    need: str
    searches: list[AssessmentSearchOut]


class BaselineOut(BaseModel):
    """The baseline's stored measures (removed ones included), drivers and powers.

    Args:
        correctable: Whether the baseline check-in is open, so the measures
            can be corrected now.
        measures: Every measure, in the ledger's order.
        drivers: The drivers, in order.
        powers: The powers, in order.
        basis: What the baseline rests on.
        search_plan: The searches planned for it, group by group; `null`
            when no plan is stored.
    """

    correctable: bool
    basis: BaselineBasisOut
    measures: list[BaselineMeasureOut]
    drivers: list[BaselineDriverOut]
    powers: list[BaselinePowerOut]
    search_plan: list[BaselineSearchGroupOut] | None = None


class MeasureIn(BaseModel):
    """A measure the user adds.

    Args:
        name: Its name.
        what_it_does: What it does, to whom.
        responsible_body: The body it belongs to.
        applies_in: Where it applies.
        tier: The level of government.
        state: Its state.
        events: Its dated events.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: MeasureText = Field(min_length=1, max_length=300)
    what_it_does: MeasureText | None = Field(default=None, max_length=1000)
    responsible_body: MeasureText | None = Field(default=None, max_length=300)
    applies_in: MeasureText | None = Field(default=None, max_length=300)
    tier: MeasureText | None = Field(default=None, max_length=120)
    state: MeasureState | None = None
    events: list[MeasureEventIO] = Field(default_factory=list, max_length=20)


class MeasurePatch(BaseModel):
    """The user's correction of a measure: omitted fields stay as they are.

    Args:
        name: Its name.
        what_it_does: What it does, to whom.
        responsible_body: The body it belongs to.
        applies_in: Where it applies.
        tier: The level of government.
        state: Its state.
        events: Its dated events, replacing the stored list.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: MeasureText | None = Field(default=None, min_length=1, max_length=300)
    what_it_does: MeasureText | None = Field(default=None, max_length=1000)
    responsible_body: MeasureText | None = Field(default=None, max_length=300)
    applies_in: MeasureText | None = Field(default=None, max_length=300)
    tier: MeasureText | None = Field(default=None, max_length=120)
    state: MeasureState | None = None
    events: list[MeasureEventIO] | None = Field(default=None, max_length=20)
