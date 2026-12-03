"""Shared code for the options scoping evals: answer keys, matching, sums and the judge.

Everything here except :class:`Judge` and :func:`read_only_connection` is pure (no
database, network or model), so the self-tests in ``tests/`` can import it directly.
Those two import the product's code only when they are used.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
MEASURES_KEY = ROOT / "reference" / "uk-childhood-obesity-measures.json"
RESULTS = ROOT / "results"

#: The product's ledger states (``baseline/ledger_prompt.py``).
STATES = (
    "in_force",
    "announced",
    "consulted_on",
    "paused_or_delayed",
    "ended",
    "not_clear",
)

#: Words that say nothing about which measure a row is. Nation names are here
#: because a shared nation is not a shared measure.
_STOP = set(
    """a an and are as at be by for from in into is it its of on or the to with
    was were will this that these those not no new all any more than over under
    per up out each other own
    uk england english scotland scottish wales welsh northern ireland ni britain
    national government policy policies measure measures scheme programme
    plan strategy children child childhood young people food foods drink drinks
    health healthy""".split()
)


def tokens(text: str | None) -> set[str]:
    """The meaningful lower-case words of a text (three letters or more, no stopwords).

    Args:
        text: Any text, or ``None``.

    Returns:
        The set of words.
    """
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) >= 3 and w not in _STOP}


def load_key(path: Path = MEASURES_KEY) -> dict[str, Any]:
    """Read the baseline answer key.

    Args:
        path: The key file.

    Returns:
        The key, with its ``measures`` list.
    """
    return json.loads(path.read_text(encoding="utf-8"))


def state_right(key_state: str, ledger_state: str | None) -> bool:
    """Whether a matched ledger row has the key's state (exact code match).

    Args:
        key_state: The key's mapped ledger state.
        ledger_state: The ledger row's state, or ``None``.

    Returns:
        True when the two are the same state.
    """
    return ledger_state == key_state


def candidates(
    reference: dict[str, Any], rows: list[dict[str, Any]], closest: int = 10
) -> list[dict[str, Any]]:
    """The ledger rows the judge sees for one reference measure.

    Every row whose name shares a meaningful word with the reference's name, plus
    the ``closest`` other rows with the most words in common between the
    reference's name and the row's name and what it does.

    Args:
        reference: One key entry (``name``).
        rows: Ledger rows (``id``, ``name``, ``what_it_does``).
        closest: How many extra rows to add by word overlap.

    Returns:
        The rows, in ledger order.
    """
    words = tokens(reference["name"])
    named = {r["id"] for r in rows if words & tokens(r["name"])}
    scored = sorted(
        (
            -len(words & (tokens(r["name"]) | tokens(r.get("what_it_does")))),
            i,
            r["id"],
        )
        for i, r in enumerate(rows)
        if r["id"] not in named
    )
    extra = {rid for score, _, rid in scored[:closest] if score < 0}
    return [r for r in rows if r["id"] in named | extra]


def summarise(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum the per-measure results of the baseline check.

    Args:
        results: One dict per reference measure with ``nation``, ``match`` (a row
            id or ``None``), ``sure`` (``"sure"`` or ``"uncertain"``) and
            ``state_right`` (bool, or ``None`` when unmatched).

    Returns:
        ``total``; ``held_sure`` and ``held_with_uncertain``; ``right_state_sure``
        and ``right_state_with_uncertain`` (counted among those held);
        ``missing_by_nation`` as ``{nation: "missing of total"}``.
    """
    held = [r for r in results if r["match"]]
    sure = [r for r in held if r["sure"] == "sure"]
    totals = Counter(r["nation"] for r in results)
    missing = Counter(r["nation"] for r in results if not r["match"])
    return {
        "total": len(results),
        "held_sure": len(sure),
        "held_with_uncertain": len(held),
        "right_state_sure": sum(bool(r["state_right"]) for r in sure),
        "right_state_with_uncertain": sum(bool(r["state_right"]) for r in held),
        "missing_by_nation": {
            n: f"{missing[n]} of {totals[n]}" for n in sorted(totals)
        },
    }


def normalise_doi(doi: str | None) -> str | None:
    """A DOI in lower-case bare form (no ``https://doi.org/`` or ``doi:``)."""
    if not doi:
        return None
    d = doi.strip().lower()
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", d)
    return d or None


def normalise_title(title: str | None) -> str:
    """A title in lower case with punctuation and extra spaces removed."""
    return " ".join(re.findall(r"[a-z0-9]+", (title or "").lower()))


def match_references(
    references: list[dict[str, Any]], documents: list[dict[str, Any]]
) -> list[str | None]:
    """Find each key reference among the task's documents.

    A reference with a DOI matches a document with the same DOI and nothing else;
    one without a DOI matches a document whose normalised title is the same.

    Args:
        references: Key references (``title``, ``doi``).
        documents: The task's documents (``id``, ``title``, ``doi``).

    Returns:
        For each reference, the matching document's id or ``None``.
    """
    by_doi = {normalise_doi(d.get("doi")): d["id"] for d in documents if d.get("doi")}
    by_title = {
        normalise_title(d.get("title")): d["id"] for d in documents if d.get("title")
    }
    out: list[str | None] = []
    for ref in references:
        doi = normalise_doi(ref.get("doi"))
        if doi:
            out.append(by_doi.get(doi))
        else:
            out.append(by_title.get(normalise_title(ref.get("title"))) or None)
    return out


def save(stem: str, result: dict[str, Any], markdown: str) -> tuple[Path, Path]:
    """Write a result as JSON and Markdown under ``results/``.

    Args:
        stem: File name without extension.
        result: The JSON-ready result.
        markdown: The Markdown report.

    Returns:
        The two paths written.
    """
    RESULTS.mkdir(exist_ok=True)
    json_path, md_path = RESULTS / f"{stem}.json", RESULTS / f"{stem}.md"
    json_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    md_path.write_text(markdown)
    return json_path, md_path


def cell(text: Any) -> str:
    """Text safe for one Markdown table cell."""
    return str(text if text is not None else "").replace("|", "/").replace("\n", " ")


@contextmanager
def read_only_connection():
    """A database connection whose transaction refuses every write.

    Uses the product's own engine helper, so ``DATABASE_URL`` comes from the
    environment (``--env-file backend/.env``). Nothing is ever committed.
    """
    from policy_atlas.core.db import get_engine
    from sqlalchemy import text

    engine = get_engine()
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        try:
            yield conn
        finally:
            conn.rollback()
    engine.dispose()


class Judge:
    """One structured model call at a time, on the route's ``standard`` tier.

    The route comes from the environment as in the app (``POLICY_ATLAS_MODEL_ROUTE``);
    no product route step is used: the model is the route's ``standard`` tier and
    the effort is ``low``. Spend is summed from each answer's token usage.

    Args:
        max_usd: Stop (raise) before a call once this much has been spent.
    """

    EFFORT = "low"
    TIMEOUT_S = 120.0
    ATTEMPTS = 3

    def __init__(self, max_usd: float) -> None:
        from policy_atlas.core.model_routes import route
        from policy_atlas.core.openai_client import resolve_openai_client

        chosen = route()
        self.route = chosen.name
        self.model = chosen.tiers["standard"]
        self.client = resolve_openai_client(None, backend_name="options_scoping_eval")
        self.max_usd = max_usd
        self.usd = 0.0
        self.unpriced = False
        self.tokens = Counter()

    def ask(self, system: str, user: str, wire: type, label: str) -> Any:
        """Send one call and return the parsed answer.

        Args:
            system: The system message.
            user: The user message.
            wire: The Pydantic class the answer must fit.
            label: A name for errors and usage logs.

        Returns:
            The parsed answer.

        Raises:
            RuntimeError: If the spend cap is reached.
        """
        from policy_atlas.core.openai_client import parse_structured
        from policy_atlas.theory_of_change.cost import usd

        if self.usd >= self.max_usd:
            raise RuntimeError(f"spend cap of {self.max_usd} US dollars reached")
        for attempt in range(1, self.ATTEMPTS + 1):
            try:
                parsed, usage = parse_structured(
                    self.client,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    response_format=wire,
                    usage_event=f"{label}.usage",
                    label=label,
                    model=self.model,
                    reasoning_effort=self.EFFORT,
                    prompt_cache="off",
                    timeout_s=self.TIMEOUT_S,
                )
                break
            except Exception:
                if attempt == self.ATTEMPTS:
                    raise
                time.sleep(2 * attempt)
        counts = {
            "prompt": usage.prompt or 0,
            "cached": usage.cached or 0,
            "completion": usage.completion or 0,
        }
        self.tokens.update(counts)
        price = usd(self.model, counts)
        if price is None:
            self.unpriced = True
        self.usd += price or 0.0
        return parsed
