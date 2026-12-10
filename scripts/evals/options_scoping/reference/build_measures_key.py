"""Build the baseline answer key from the research table of UK childhood obesity measures.

The source is a Markdown table written during the design research (it sits in a
gitignored research folder, so only this script and its output are committed). Each
row becomes one entry of ``uk-childhood-obesity-measures.json``: an id, the measure's
name (the table's abbreviations spelled out), its nation, the reference's own state label and that label mapped to the
product's ledger states, the dates and the source links.

Run once after the table changes:

    uv run --project backend python \
        scripts/evals/options_scoping/reference/build_measures_key.py [--source PATH]
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
DEFAULT_SOURCE = (
    REPO
    / "docs/tasks/059-scoping-assessment/research/feasibility/reference-uk-measures.md"
)
OUT = HERE / "uk-childhood-obesity-measures.json"
EXPECTED_ROWS = 53

#: The reference's leading state label, matched at the start of the State cell (in
#: this order), and the ledger state it maps to, with a note where the two differ.
LABELS: tuple[tuple[str, str, str | None], ...] = (
    ("in force", "in_force", None),
    (
        "legislated, not yet in force",
        "announced",
        "The reference says legislated but not yet in force; the ledger has no such "
        "state, so this counts as announced.",
    ),
    ("announced", "announced", None),
    ("consulted on", "consulted_on", None),
    ("delayed", "paused_or_delayed", None),
    (
        "dropped",
        "ended",
        "The reference says dropped; the ledger has no such state, so this counts "
        "as ended.",
    ),
    ("ended", "ended", None),
    ("not confirmed", "not_clear", None),
)

#: Rows whose State cell does not start with one of the labels: the state is
#: decided here, with the reason, and reported when the script runs.
STATE_BY_HAND: dict[int, tuple[str, str]] = {
    20: (
        "in_force",
        "The cell gives two states: the current standards are in force and their "
        "revision is delayed. The measure is the standards, so in force.",
    ),
    43: (
        "in_force",
        "The cell starts with 'Framework in force'; the framework is the measure.",
    ),
}

#: Our own wording for a name whose table text quotes a government page.
NAME_BY_HAND: dict[int, str] = {
    32: "Free school meals income threshold for Universal Credit families raised; "
    "universal free school meals ruled out for now",
}

#: The table's own abbreviations, spelled out once in each name so a reader (and
#: the word overlap that picks the ledger rows to compare) sees the full words.
ABBREVIATIONS = {
    "SDIL": "Soft Drinks Industry Levy",
    "HFSS": "high in fat, sugar or salt",
    "NPM": "nutrient profiling model",
    "FSM": "free school meals",
    "UC": "Universal Credit",
    "NCMP": "National Child Measurement Programme",
    "OOH": "out of home",
    "DHSC": "Department of Health and Social Care",
}

NATIONS = ("UK", "England", "Scotland", "Wales", "Northern Ireland", "NI")


def _plain(cell: str) -> str:
    return re.sub(r"\s+", " ", cell.replace("**", "")).strip()


def map_state(label: str) -> tuple[str | None, str | None]:
    """Map a reference State cell to a ledger state by its leading label.

    Args:
        label: The State cell, Markdown bold removed.

    Returns:
        The ledger state and an optional note, or ``(None, None)`` when the cell
        starts with none of the known labels.
    """
    low = label.lower()
    for prefix, state, note in LABELS:
        if low.startswith(prefix):
            return state, note
    return None, None


def spell_out(name: str) -> str:
    """Write each of the table's abbreviations in a name as ``full words (ABBR)``, once."""
    for short, full in ABBREVIATIONS.items():
        name = re.sub(rf"\b{short}\b", f"{full} ({short})", name, count=1)
    return name


def nation_of(cell: str) -> str:
    """The first nation named at the start of a Nation(s) cell ("NI" spelled out)."""
    hits = [(cell.find(n), n) for n in NATIONS if n in cell]
    first = min(hits)[1] if hits else cell
    return "Northern Ireland" if first == "NI" else first


def build(source: Path) -> tuple[dict, list[str]]:
    """Read the table and return the key and the rows mapped by hand.

    Args:
        source: The Markdown file holding the reference table.

    Returns:
        The key as a JSON-ready dict, and one line for each row whose state or name
        was set by hand rather than by the label rule.

    Raises:
        ValueError: If a row's state cannot be mapped or the count is not 53.
    """
    text = source.read_text(encoding="utf-8")
    as_of = re.search(r"\(as of ([^)]+)\)", text.splitlines()[0])
    entries, by_hand = [], []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 7 or not cells[0].isdigit():
            continue
        number, measure, nations, state_cell, dates, urls, source_date = cells
        row = int(number)
        label = _plain(state_cell)
        state, note = map_state(label)
        if row in STATE_BY_HAND:
            state, note = STATE_BY_HAND[row]
            by_hand.append(f"m{row:02d} state set by hand: {note}")
        if state is None:
            raise ValueError(f"row {row}: no ledger state for {label!r}")
        name = NAME_BY_HAND.get(row, spell_out(_plain(measure)))
        if row in NAME_BY_HAND:
            by_hand.append(f"m{row:02d} name reworded: the table quotes the page")
        entries.append(
            {
                "id": f"m{row:02d}",
                "name": name,
                "nation": nation_of(_plain(nations)),
                "nations_as_written": _plain(nations),
                "state": state,
                "reference_state": label,
                "state_note": note,
                "dates": _plain(dates),
                "source_date": _plain(source_date),
                "sources": re.findall(r"https?://[^\s;]+", urls),
            }
        )
    if len(entries) != EXPECTED_ROWS:
        raise ValueError(f"expected {EXPECTED_ROWS} rows, read {len(entries)}")
    key = {
        "as_of": as_of.group(1) if as_of else None,
        "question": "Which government measures on childhood obesity are in force, "
        "announced, consulted on, delayed or ended in the four UK nations?",
        "how_made": "A researcher opened government, legislation and public-body "
        "pages for the four nations and listed each measure with its state and "
        "dates; the House of Commons Library briefing could not be opened, so "
        "measures only it lists may be missing.",
        "measures": entries,
    }
    return key, by_hand


def main() -> None:
    """Write the key and print the rows set by hand."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    args = parser.parse_args()
    key, by_hand = build(args.source)
    OUT.write_text(json.dumps(key, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(key['measures'])} measures to {OUT.name}")
    for line in by_hand:
        print(line)


if __name__ == "__main__":
    main()
