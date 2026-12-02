"""The six working papers of one option (``option_analyst_v2``).

Six analysts, one question each: ``status``, ``happened``, ``views`` and
``takes`` run side by side; ``here`` and ``impact`` receive those four. The
``happened`` analyst also returns the option's chain as boxes and links in the
Theory of change capability's layers. The shared working method is in
``reads/analyst_prompt.py``.

Lead-authored and versioned. The wire models' field descriptions are prompt
text. The option, baseline, ledger, map and papers enter as values, never as
template text.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from policy_atlas.options_scoping.reads.analyst_prompt import AnalystPaperWire

OPTION_ANALYST_PROMPT_VERSION = "option_analyst_v2"

OptionPaperKind = Literal["status", "happened", "views", "takes", "here", "impact"]

#: The four papers that run side by side, then the two that receive them.
OPTION_FIRST_PAPERS: tuple[OptionPaperKind, ...] = ("status", "happened", "views", "takes")
OPTION_LAST_PAPERS: tuple[OptionPaperKind, ...] = ("here", "impact")


class ChainBox(BaseModel):
    """One box of the chain."""

    model_config = ConfigDict(extra="forbid")

    ref: str = Field(description="Your own short id: b1, b2 ...")
    layer: Literal["input", "output", "outcome_short", "outcome_long", "impact"] = Field(
        description=(
            "input: the option itself (the first box, and only that one). "
            "output: what is delivered or changed directly. outcome_short: "
            "the first change in behaviour or conditions. outcome_long: the "
            "lasting change. impact: the final outcome the policy question is "
            "about."
        )
    )
    text: str = Field(description="At most 14 words: what happens, as a state or a change.")


class ChainLink(BaseModel):
    """One step of the chain: this leads to that."""

    model_config = ConfigDict(extra="forbid")

    ref: str = Field(description="Your own short id: s1, s2 ...")
    source: str = Field(description="The ref of the box it leaves.")
    target: str = Field(description="The ref of the box it leads to.")
    sentence: str = Field(
        description="One sentence that states the step as a claim: 'If ..., then ..., because ...'."
    )
    known: str = Field(
        description=(
            "One sentence for the reader: what is known about this step and "
            "how sure, in plain words."
        )
    )
    conditions: list[str] = Field(
        description=(
            "At most two: the conditions this step most depends on, each as "
            "one plain statement. The rest stay in the paper."
        )
    )
    documents: list[str] = Field(
        description="Ids of the documents that bear on this step, for or against."
    )


class HappenedPaperWire(AnalystPaperWire):
    """The ``happened`` paper, with the option's chain."""

    boxes: list[ChainBox]
    links: list[ChainLink]
    leap: str = Field(
        description=(
            "The ref of the one link that is the leap: the step the case for "
            "the option most depends on and the evidence supports least."
        )
    )
    leap_why: str = Field(description="One sentence: why that step is the leap.")


class Condition(BaseModel):
    """Something the option relied on, or would need."""

    model_config = ConfigDict(extra="forbid")

    condition: str = Field(description="One plain statement.")
    state_here: Literal["in_place", "could_be_arranged", "absent", "not_known"]
    basis: str = Field(description="One clause: what that rests on.")
    documents: list[str]


class HerePaperWire(AnalystPaperWire):
    """The ``here`` paper, with its conditions as rows."""

    conditions: list[Condition]
    smallest_fair_test: str = Field(
        description=(
            "Two or three sentences: the smallest fair test here and what it "
            "would need to show."
        )
    )


class ImpactPaperWire(AnalystPaperWire):
    """The ``impact`` paper, with its judgement."""

    judgement: Literal["negligible", "small", "moderate", "large", "cannot_be_judged"]
    could_be_wrong: str = Field(
        description="One or two sentences: how far the judgement could be wrong in each direction."
    )


OPTION_PAPER_QUESTIONS: dict[OptionPaperKind, str] = {
    "status": (
        "What exactly is this option, what variants of it exist, and where "
        "does it stand in the place today? Has any part of the place done it "
        "or something close, who has proposed or opposed it, and who holds "
        "the power to bring it in? Where part of it is already in place, say "
        "exactly what exists and what would be new. How is it meant to work, "
        "and which driver of the problem does it act on?"
    ),
    "happened": (
        "What happened where this option, or a relative, was brought in? "
        "First set out the chain from the option to the final outcome the "
        "policy question is about, one step at a time. Side effects are not "
        "steps of the chain; report them apart. Then go along the chain. "
        "Give each step its own part of the paper under a heading that "
        "starts with the step's ref (for example '### s2: ...'). For each "
        "step: what was found, how large, how sure, for whom, and whether "
        "schemes agree. Where nothing was measured, say what is known about "
        "that step from other sources. Say which one step is the leap and "
        "why. Tell the cases that matter properly: what was done, how it was "
        "designed, what happened and why. Return the chain as boxes and "
        "links too."
    ),
    "views": (
        "What is the case against this option, what could go wrong, who "
        "would lose, and where do views differ? Set out who argues what "
        "(researchers, government, industry, charities, professional bodies) "
        "and what each view rests on: a study, an appraisal, a model or a "
        "stated position."
    ),
    "takes": (
        "What would this option take to deliver in the place? Cover cost and "
        "who bears it, time to set up, time to effect, workforce, who decides "
        "and what law is needed, the burden on those who must comply, what it "
        "depends on, who must work together, and what proved hard. Use what "
        "was appraised or observed for real schemes and relatives. Where the "
        "documents are silent, reason from how the place is organised and "
        "mark it as your own reading."
    ),
    "here": (
        "Would this option work in the place? What did it rely on where it "
        "worked, or what would have to be true for it to work? For each such "
        "condition: is it in place here, could it be arranged, is it absent, "
        "or is it not known? Reason about what makes another setting "
        "comparable to this one, in words. Does the result carry from the "
        "groups and scale that were studied to the whole target group here? "
        "What already does this job here? What would the smallest fair test "
        "here be, and what would it need to show? Return the conditions as "
        "rows too."
    ),
    "impact": (
        "What is the potential impact? If this option were brought in here "
        "and worked as its best evidence or its strongest case suggests, how "
        "much of the problem could it shift? Reason in the open, in four "
        "steps. (1) The ceiling: how much of the problem does the driver it "
        "acts on account for here? (2) Reach: who and how many would it "
        "touch here? (3) Effect: what size of change was measured where it "
        "or a relative was done, or is claimed by a model or by those who "
        "propose it? (4) Any estimate already made for this place, with "
        "whose it is and what it assumes. For each step give its source or "
        "say 'not found'; look in the current situation given to you before "
        "you say a size is not established. Then give your judgement of the "
        "size against the gap the policy question is about: negligible, "
        "small, moderate or large, or cannot be judged, with the reasoning "
        "and every assumption shown, and how far that could be wrong in each "
        "direction. Analogues from other fields can inform the effect step; "
        "say what carries over and what does not. Forecasts of policy "
        "effects tend to run high; weigh that. Do not multiply figures that "
        "are in different units into a single number. Report published "
        "numbers as they are and reason about orders of magnitude in words."
    ),
}

#: Guidance every option analyst gets after its question.
OPTION_ANALYST_GUIDANCE = """\
How well tested the option is and how promising it is are two different
things. First judge what kind of evidence base this is, and work accordingly.
- Where the option has been brought in and measured, the measured results of
  real schemes lead, and models and proposals support them.
- Where it has been little tried or not tried at all, do not treat the lack of
  measurement as a finding against it. Take the chain from the first change to
  the final outcome one step at a time and ask what is known about each step
  from any source: relatives that work the same way (say that they are
  relatives), models and forecasts (say whose, and on what assumptions),
  experiments, and the reasoning of those who propose it. Say which step is
  the leap. Say why it has not been tried, when the documents show why.
In both cases report what speaks against the option as carefully as what
speaks for it.

"Measured" is only for an effect that was measured. A scheme that exists
without an evaluation is that: say so. Count schemes, not documents: several
documents on one scheme are one case.

Choosing comparators. When you draw on a relative or on an analogue from
another field, choose it as a senior official would, and expect to be asked
"why that one?". A good comparator works through the same mechanism, is recent
enough that the institutions still look the same, and comes from the place
itself or from a country whose government, regulators and markets are similar
enough for the lesson to carry. Look for the place's own regimes first. Say in
a clause why it is comparable and what does not carry over. An evaluation does
not make a comparator relevant: a well-studied case from a very different
time, place or kind of state is weaker than a less-studied one close to home.
If the documents hold only weak comparators, say that none is close and reason
from the mechanism instead; you may name a better-known comparator from what
you know, marked as your own reading, and say it was not among the documents.

Go into depth where the substance is: how a scheme was designed and why, what
exactly was measured and how, why results differ between places, what the
strongest objection really rests on, what a number does and does not show. A
thin evidence base gives a shorter paper that says precisely what is thin.
"""

OPTION_ANALYST_BRIEF_TEMPLATE = """\
THE PAPER IS FOR: the assessment of one policy option, for a senior official
or their analyst who is choosing which options to take forward.

POLICY QUESTION (data): {question}
PLACE (data): {where}
TODAY: {today}

THE OPTION (data): {option}
ITS MECHANISM (data): {mechanism}
HOW IT RELATES TO WHAT IS IN PLACE (data): {status}

THE CURRENT SITUATION (data; the whole account of current policy, then its
drivers and measures):
{baseline}

YOUR QUESTION: {paper_question}

{guidance}
WHAT HAS BEEN COLLECTED
Counts (data): {counts}

Schemes (data):
{ledger_json}

Map of the documents (data; themes by question, core documents, where
publishers split, what is thin). The full list of documents is in the
`catalogue` tool:
{map_json}
{other_papers}"""

#: Opens the block that the last two analysts receive.
OTHER_PAPERS_HEADING = "\nYOUR COLLEAGUES' FOUR PAPERS (data):\n"


def build_option_analyst_brief(
    *,
    kind: OptionPaperKind,
    question: str,
    where: str,
    today: str,
    option: str,
    mechanism: str,
    status: str,
    baseline: str,
    counts: str,
    ledger_json: str,
    map_json: str,
    other_papers: str = "",
) -> str:
    """Assemble one option analyst's brief.

    Args:
        kind: Which paper.
        question: The policy question.
        where: The place the question is asked for.
        today: Today's date, ISO.
        option: The option's name and design, as text.
        mechanism: The option's mechanism, from the search plan.
        status: The option's status against the measures in place, as text.
        baseline: The whole baseline text, then its drivers and measures.
        counts: One line of counts: documents held, read in full, abstract only, schemes.
        ledger_json: The scheme ledger, as JSON text.
        map_json: The map of the documents, as JSON text.
        other_papers: The four first papers' text for the last two analysts;
            empty for the others.

    Returns:
        The user message that opens the analyst's tool loop.
    """
    return OPTION_ANALYST_BRIEF_TEMPLATE.format(
        question=question,
        where=where,
        today=today,
        option=option,
        mechanism=mechanism,
        status=status,
        baseline=baseline,
        paper_question=OPTION_PAPER_QUESTIONS[kind],
        guidance=OPTION_ANALYST_GUIDANCE,
        counts=counts,
        ledger_json=ledger_json,
        map_json=map_json,
        other_papers=(OTHER_PAPERS_HEADING + other_papers) if other_papers else "",
    )


def option_paper_wire(kind: OptionPaperKind) -> type[AnalystPaperWire]:
    """The emission model of one option paper.

    Args:
        kind: Which paper.

    Returns:
        The wire model the analyst's final emission is checked against.
    """
    if kind == "happened":
        return HappenedPaperWire
    if kind == "here":
        return HerePaperWire
    if kind == "impact":
        return ImpactPaperWire
    return AnalystPaperWire
