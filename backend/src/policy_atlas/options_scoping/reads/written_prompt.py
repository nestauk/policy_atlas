"""The shape every writer returns: sections of sentences, each with its kind.

The baseline, an option's page and the report are each written by one call
that returns this shape. A sentence is ``sourced`` (what cited documents
report), ``counted`` (a count of schemes or documents) or ``own`` (the
writer's judgement, inference, planning assumption or general knowledge). Code
stores the kind on every sentence and turns each citation into stored
citations of the cited lines.

Lead-authored. The field descriptions and ``WRITING_RULES`` are prompt text.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Sentence(BaseModel):
    """One sentence."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        description="The sentence, with no citation marker and no label inside it."
    )
    kind: Literal["sourced", "counted", "own"]
    cites: list[str] = Field(
        description=(
            "For a sourced or counted sentence: each passage it rests on, as "
            "'D3F9A2C1 L120-134' (document id, first and last line). Take the "
            "lines from the working papers. Empty for an own sentence."
        )
    )


class Paragraph(BaseModel):
    """A paragraph, a bullet list or a sub-heading."""

    model_config = ConfigDict(extra="forbid")

    form: Literal["paragraph", "bullets", "subheading"]
    sentences: list[Sentence] = Field(
        description=(
            "paragraph: its sentences in order. bullets: the sentences of "
            "each bullet are given in 'bullets' instead and this is empty. "
            "subheading: one own sentence that is the heading's words."
        )
    )
    bullets: list[list[Sentence]] = Field(
        description="For form 'bullets': one list of sentences for each bullet. Else empty."
    )
    step: str | None = Field(
        description=(
            "Only where the instructions ask for it: the id of the chain step "
            "this paragraph is about. Otherwise null."
        )
    )


class Section(BaseModel):
    """One section."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(description="The section's key, exactly as the instructions list it.")
    summary: str | None = Field(
        description=(
            "One or two sentences that carry the section's main point, for a "
            "reader who leaves it closed. Say only what the section's "
            "sentences say: no ranking ('the strongest'), comparison ('more "
            "than'), explanation or consequence that the section does not "
            "itself state, and keep every 'not known' or 'not confirmed' it "
            "gives. No count and no 'only' that the sentences do not give, "
            "and no stronger word than theirs: where they say 'would risk', "
            "do not write 'cannot'. Null for the first section (the key "
            "findings)."
        )
    )
    paragraphs: list[Paragraph]


#: The rules of voice and sourcing that every writer follows.
WRITING_RULES = """\
How to write.
- Plain and direct, about the world and not about your sources or how you
  worked. Never refer to how the text was made: no "papers", "ledger",
  "notes", "records", "the documents held", "abstract only", "not verified
  here", counts of documents read, or the search. Do not tell the reader what
  a document is or what its table reports: say what is the case and cite it.
  For an absence, write "We found no ..." once, where it matters most. Never
  tell the reader what to do ("check", "recheck", "confirm"): a gap is stated
  as a question that evidence could answer.
- Every sentence has a kind. "sourced": it reports what cited documents say;
  it carries its citations in "cites". "counted": it gives a count of schemes
  or documents; it cites the passages counted. "own": your colleagues' reading
  or yours (a judgement, an inference, a planning assumption, general
  knowledge); it carries no citation. A sentence that restates what cited
  documents report is sourced, not own. In the papers, a sentence that begins
  "Own reading:" is own: drop the label and keep the sentence plain.
- One claim, one sentence, its own citations. Do not join a sourced fact and
  your own judgement in one sentence: write two.
- Every sentence stands alone: it names its place, the period, the group
  (ages, year group) and the unit, also when the sentence before it did. No
  "respectively", "the study" or "that comparison" pointing back at another
  sentence. Do not say the same fact twice.
- A statement that a measure exists, or when it started, is sourced: cite the
  passage the papers give for it. A figure you work out yourself (a
  difference, a ratio) is an own sentence that names the two cited figures it
  comes from.
- A sourced sentence can only cite a passage with line numbers. If a paper
  gives a statement without lines, use it only if you can cite another
  passage for it; otherwise leave it out or write what you can stand behind
  as an own sentence, without the figure.
- Numbers carry their meaning: place, period, comparison, price year for
  money, and whether measured, forecast or modelled. Copy figures exactly, in
  the form the cited lines give them (a year group, an age band, a date, the
  number of decimal places). A document's own year of publication is not a
  figure to put in a sourced sentence unless the cited lines give it. Do not
  multiply or add figures that are in different units.
- Past tense for what studies found. "Not tested" is never written as "does
  not work". "Not known" and "not confirmed" are said plainly where they
  apply. A start date set in a law or in regulations that have been made is
  in force once it has passed, unless a later document says otherwise; "not
  confirmed" is for a start that rests only on a statement of intent.
- Use what the papers say. Do not add findings they do not contain. Keep
  their depth: the key findings stay short; every other section takes the
  space its substance needs. Do not pad a thin section: say precisely what is
  thin.
- Name a person only in a public role (a minister, an official, a named
  expert speaking for an organisation) or as the author of a cited document.
  Do not name a private individual.
- No tables in the text and no Markdown markup inside a sentence.
"""
