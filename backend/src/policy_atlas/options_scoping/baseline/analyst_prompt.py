"""The baseline's five working papers (``baseline_analyst_v1``).

Five analysts, one question each: the problem now; the drivers; what is in
place, what is changing and who holds the powers; how well current measures
work, the trend and the cost of inaction; what is contested. The first four
run side by side; the last receives them. The ``in_place`` analyst also
corrects the measures ledger, and the ``drivers`` analyst lists the drivers.

Lead-authored and versioned. The wire models' field descriptions are prompt
text. Ledger, catalogue and papers enter as values, never as template text.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from policy_atlas.options_scoping.baseline.ledger_prompt import MeasureRow, MeasureState
from policy_atlas.options_scoping.reads.analyst_prompt import AnalystBrief, AnalystPaperWire

BASELINE_ANALYST_PROMPT_VERSION = "baseline_analyst_v2"

BaselinePaperKind = Literal["now", "drivers", "in_place", "outlook", "contested"]

#: The four papers that run side by side, then the one that receives them.
BASELINE_FIRST_PAPERS: tuple[BaselinePaperKind, ...] = ("now", "drivers", "in_place", "outlook")
BASELINE_LAST_PAPER: BaselinePaperKind = "contested"


class DriverRow(BaseModel):
    """One cause of the problem."""

    model_config = ConfigDict(extra="forbid")

    name: str
    evidence: str = Field(description="One or two sentences: what the evidence for it is.")
    size: str | None = Field(
        description=(
            "Its size in the source's own terms (the share of the problem it "
            "accounts for, or how much the outcome moves with it), with how "
            "that was worked out; null when no document gives a size."
        )
    )
    documents: list[str]


class DriversPaperWire(AnalystPaperWire):
    """The ``drivers`` paper, with the drivers as rows."""

    drivers: list[DriverRow]


class LedgerChange(BaseModel):
    """A correction to one ledger row. Give only the fields that change."""

    model_config = ConfigDict(extra="forbid")

    row: str = Field(description="The row's id in the ledger, for example M012.")
    state: MeasureState | None
    replace_with: MeasureRow | None = Field(
        description="The whole corrected row, when more than the state changes; else null."
    )
    reason: str = Field(description="One clause, with the document that shows it.")


class LedgerJoin(BaseModel):
    """Rows that are one measure."""

    model_config = ConfigDict(extra="forbid")

    rows: list[str] = Field(description="The ids of the rows to join; the first is kept.")
    reason: str


class LedgerRemoval(BaseModel):
    """A row that is not a measure of this place, or does not bear on the question."""

    model_config = ConfigDict(extra="forbid")

    row: str
    reason: str


class PowerRow(BaseModel):
    """What one level of government can decide."""

    model_config = ConfigDict(extra="forbid")

    level: str = Field(description="The government or tier, for example 'Scottish Government'.")
    body: str = Field(description="The department or body that mainly holds the power.")
    powers: str = Field(
        description=(
            "One or two sentences: what it can decide for itself on this "
            "question, and what is reserved to another level."
        )
    )
    documents: list[str]


class InPlacePaperWire(AnalystPaperWire):
    """The ``in_place`` paper, with its corrections to the ledger and the powers."""

    changes: list[LedgerChange]
    joins: list[LedgerJoin]
    removals: list[LedgerRemoval]
    additions: list[MeasureRow]
    powers: list[PowerRow]


BASELINE_PAPER_QUESTIONS: dict[BaselinePaperKind, str] = {
    "now": (
        "Where does the problem stand in the place today? Give the main "
        "measures of it, the most recent level and the trend to date, for the "
        "place as a whole and for each nation or area where they differ. Who "
        "is affected, and how is the burden distributed across groups and "
        "places? What target or commitment has any government set, and how "
        "large is the gap between where things stand and that target?"
    ),
    "drivers": (
        "What drives the problem in the place? For each driver: what the "
        "evidence for it is, how large it is (the share of the problem it "
        "accounts for, or how much the outcome moves with it, in the source's "
        "own terms and with how that was worked out), who it affects most, "
        "and whether it is growing or shrinking. Say plainly where no size "
        "has been estimated. Which drivers do current measures act on, and "
        "which does nothing act on? Return the drivers as rows too."
    ),
    "in_place": (
        "What is in place in the place today that bears on the problem, what "
        "is already changing without a new decision, and who holds the "
        "powers? Start from the measures ledger and check it against the "
        "documents: correct states and dates, join rows that are one measure, "
        "add what is missing, remove what is not a measure of this place, and "
        "say what you could not confirm. Cover every department and tier of "
        "government that acts on the problem, not only the lead department. "
        "For each nation or tier, say what it can decide for itself and what "
        "is reserved to another government. Set out what has been announced, "
        "consulted on, delayed or dropped, with dates. A start date set in a "
        "law or in regulations that have been made counts as started once it "
        "has passed, unless a later document says it was delayed or revoked. "
        "A start that rests only on a statement of intent, with no later "
        "document, stays 'not confirmed'. Return your "
        "corrections to the ledger and the powers as rows too; a row you do "
        "not mention stays as it is."
    ),
    "outlook": (
        "How well are current measures working, where is the problem heading "
        "if nothing new is decided, and what does inaction cost? For the main "
        "measures in force: what has been evaluated, what was found, how "
        "sure. Then the trend if nothing changes: any official or independent "
        "projection and your reasoned view where there is none. List what the "
        "trend assumes and, for each assumption, what would show it to be "
        "wrong. Then the cost of inaction: to health or wellbeing, to public "
        "services, to the economy and to particular groups, with whose "
        "estimate each figure is and what it counts."
    ),
    "contested": (
        "What is contested about the current situation? Set out where "
        "researchers, governments, industry, charities and professional "
        "bodies disagree about the size of the problem, its causes, how well "
        "current policy works, or whose job it is to act, and what each view "
        "rests on. Then say what is not known: the gaps in your colleagues' "
        "four papers that matter most, each as something that could be "
        "checked."
    ),
}

#: What the baseline papers share; it opens each brief.
BASELINE_ANALYST_SHARED_TEMPLATE = """\
THE PAPER IS FOR: the baseline, the account of where things stand in the place
before any new option is chosen. Every option will later be judged against it,
so it must be right about what already exists.

POLICY QUESTION (data): {question}
PLACE (data): {where}
TODAY: {today}

WHAT HAS BEEN COLLECTED
Counts (data): {counts}

Measures ledger (data; each row has an id):
{ledger_json}

Catalogue (data; id, year, publisher kind, text held, card):
{catalogue}
"""

#: The four first papers, for the last analyst; after the shared part.
# Each part opens with a line break: the provider joins the parts with nothing between.
BASELINE_ANALYST_COLLEAGUES_TEMPLATE = "\nYOUR COLLEAGUES' FOUR PAPERS (data):\n{other_papers}\n"

#: The paper's own question; it ends each brief.
BASELINE_ANALYST_OWN_TEMPLATE = "\nYOUR QUESTION: {paper_question}"


def build_baseline_analyst_brief(
    *,
    kind: BaselinePaperKind,
    question: str,
    where: str,
    today: str,
    counts: str,
    ledger_json: str,
    catalogue: str,
    other_papers: str = "",
) -> AnalystBrief:
    """Assemble one baseline analyst's brief, in its parts.

    Args:
        kind: Which paper.
        question: The policy question.
        where: The place the question is asked for.
        today: Today's date, ISO.
        counts: One line of counts: documents held, read in full, abstract only.
        ledger_json: The merged measures ledger, as JSON text with row ids.
        catalogue: One line for each held document.
        other_papers: The four first papers' text for the last analyst; empty
            for the others.

    Returns:
        The shared part (the same for the papers given the same ledger), the
        colleagues' papers when given, and the paper's own question.
    """
    shared = BASELINE_ANALYST_SHARED_TEMPLATE.format(
        question=question,
        where=where,
        today=today,
        counts=counts,
        ledger_json=ledger_json,
        catalogue=catalogue,
    )
    return AnalystBrief(
        shared=shared,
        own=BASELINE_ANALYST_OWN_TEMPLATE.format(paper_question=BASELINE_PAPER_QUESTIONS[kind]),
        colleagues=(
            BASELINE_ANALYST_COLLEAGUES_TEMPLATE.format(other_papers=other_papers)
            if other_papers
            else None
        ),
    )


def baseline_paper_wire(kind: BaselinePaperKind) -> type[AnalystPaperWire]:
    """The emission model of one baseline paper.

    Args:
        kind: Which paper.

    Returns:
        The wire model the analyst's final emission is checked against.
    """
    if kind == "drivers":
        return DriversPaperWire
    if kind == "in_place":
        return InPlacePaperWire
    return AnalystPaperWire
