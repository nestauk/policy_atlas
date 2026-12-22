#!/usr/bin/env python3
"""Live checks of the Labs prototypes: critical review, stakeholder mapping, value for money.

Nine small test sets, three for each capability (the files in ``data/``). Each set calls the
same functions the app calls, with real model calls and real OpenAlex searches, and prints a
score between 0 and 1 with the cases that failed. Nothing is written to the database.

Run from the repository root (the model key and the OpenAlex key come from ``backend/.env``)::

    uv run --project backend --env-file backend/.env python scripts/evals/labs/run.py all
    uv run --project backend --env-file backend/.env python scripts/evals/labs/run.py review_judge

Each run writes its details to ``out/<set>.json`` (not committed). ``results.md`` keeps the
scores of each round by hand.
"""

# ruff: noqa: T201  (a script prints its report)
from __future__ import annotations

import json
import re
import sys
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from policy_atlas.labs.agent import loop
from policy_atlas.labs.experts import ops as experts
from policy_atlas.labs.labs_prompt import AGENT_SYSTEM_PROMPT, HOME_AGENT_SYSTEM_PROMPT
from policy_atlas.labs.review import ops as review
from policy_atlas.labs.store import LabsError
from policy_atlas.labs.vfm import draft, engine
from policy_atlas.labs.vfm import ops as vfm
from policy_atlas.theory_of_change.check.grade import DocAppraisal
from policy_atlas.theory_of_change.graph import Box, Graph, Link, Pathway

HERE = Path(__file__).parent
TASK = uuid.UUID(int=75)  # a made-up task id: it only labels the traces
WORKERS = 4

Result = tuple[float, list[dict[str, Any]]]


def _data(name: str) -> dict[str, Any]:
    return json.loads((HERE / "data" / f"{name}.json").read_text())


def _plain(text: str) -> str:
    return " ".join(experts.normalise(text).split())


def _each(items: list[Any], work: Callable[[Any], Any]) -> list[Any]:
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(work, items))


# --- critical review ---------------------------------------------------------------------


def review_claims(data: str = "review_claims") -> Result:
    """R1: the right sentences are picked to check; opinions and requests are not."""
    rows = []

    def one(case: dict[str, Any]) -> list[dict[str, Any]]:
        claims = review._claims(case["text"], TASK)
        checked = [_plain(c["quote"]) for c in claims if c["checked"]]
        out = []
        for phrase in case["check"]:
            out.append({"case": case["id"], "phrase": phrase, "want": "check",
                        "ok": any(_plain(phrase) in quote for quote in checked)})
        for phrase in case["not_check"]:
            out.append({"case": case["id"], "phrase": phrase, "want": "not check",
                        "ok": not any(_plain(phrase) in quote for quote in checked)})
        if "max_checked" in case:
            out.append({"case": case["id"], "phrase": f"at most {case['max_checked']} to check",
                        "want": "cap", "got": len(checked),
                        "ok": len(checked) <= case["max_checked"]})
        return out

    for found in _each(_data(data)["cases"], one):
        rows += found
    return sum(r["ok"] for r in rows) / len(rows), rows


def review_judge(data: str = "review_judge") -> Result:
    """R2: one passage is read correctly for one claim."""

    def one(item: dict[str, Any]) -> dict[str, Any]:
        passage = {"passage_id": "p1", "text": item["passage"], "source": {"title": "A study"}}
        judged, _ = review._check(item["claim"], [passage], TASK)
        got = judged[0]["support"] if judged else "none"
        relevance = judged[0]["relevance"] if judged else 0
        return {"claim": item["claim"], "passage": item["passage"][:70], "want": item["ok"],
                "got": got, "relevance": relevance,
                "ok": got in item["ok"] and relevance <= item.get("max_relevance", 3)}

    rows = _each(_data(data)["items"], one)
    return sum(r["ok"] for r in rows) / len(rows), rows


SIDE = {"supported": "for", "leaning_supports": "for", "against": "against",
        "leaning_against": "against", "not_sure_mixed": "mixed"}


def _sides(item: dict[str, Any]) -> list[str]:
    return [item["side"]] if isinstance(item["side"], str) else item["side"]


def _right(item: dict[str, Any], verdict: str | None) -> bool:
    return SIDE.get(verdict or "") in _sides(item) and verdict not in item.get("not", [])


def _wrong_way(item: dict[str, Any], verdict: str | None) -> bool:
    """A verdict on the opposite side: worse than "not enough evidence"."""
    side, sides = SIDE.get(verdict or ""), _sides(item)
    return side in ("for", "against") and side not in sides and "mixed" not in sides


def review_e2e(data: str = "review_e2e") -> Result:
    """R3: search OpenAlex, judge, weigh: the verdict points the way the research does."""

    def one(item: dict[str, Any]) -> dict[str, Any]:
        judged, _ = review.check_claim(item["claim"], [], TASK)
        verdict = review.weigh(judged, review.passage_appraisals(judged))["verdict"]
        return {"claim": item["claim"], "want": item["side"], "verdict": verdict,
                "supports": [f"{j['support']}/{j['relevance']}" for j in judged],
                "ok": _right(item, verdict), "wrong_way": _wrong_way(item, verdict)}

    rows = _each(_data(data)["claims"], one)
    return sum(r["ok"] for r in rows) / len(rows), rows


def review_context(data: str = "review_context") -> Result:
    """R4: with a context task, its passages are used when they bear on the claim."""

    def one(case: dict[str, Any]) -> dict[str, Any]:
        def corpus(_claim: str) -> list[dict[str, Any]]:
            return [{"text": text, "source": {"title": "A context source", "origin": "task",
                                              "source_id": f"{case['id']}-{n}"}}
                    for n, text in enumerate(case["passages"])]

        judged, _ = review.check_claim(case["claim"], [corpus], TASK)
        # A context task's source carries the appraisal its task gave it: here a good one.
        appraisals = review.passage_appraisals(judged) | {
            j["source"]["source_id"]: DocAppraisal(score=4)
            for j in judged if j["source"].get("source_id")}
        verdict = review.weigh(judged, appraisals)["verdict"]
        used = {j["source"].get("origin") for j in judged if j["support"] != "not_about"}
        return {"case": case["id"], "want": [case["side"], case["origin"]], "verdict": verdict,
                "used": sorted(used),
                "supports": [f"{j['source'].get('origin')}:{j['support']}/{j['relevance']}"
                             for j in judged],
                "ok": _right(case, verdict) and case["origin"] in used,
                "wrong_way": _wrong_way(case, verdict)}

    rows = _each(_data(data)["cases"], one)
    return sum(r["ok"] for r in rows) / len(rows), rows


# --- stakeholder mapping -----------------------------------------------------------------


def experts_grouping(data: str = "experts_grouping") -> Result:
    """E1: spellings of one person are one person; different people stay apart."""
    rows = []
    for case in _data(data)["cases"]:
        papers = [
            {"id": f"p{n}", "title": f"Paper {n}", "year": 2024, "doi": None, "url": None,
             "weight": 1.0, "fields": {"authorships": [
                 {"author_name": name, "institutions": [place] if place else [], "countries": [],
                  **({"author_id": rest[0]} if rest else {})}
             ]}}
            for n, (name, place, *rest) in enumerate(case["authors"])
        ]
        got = len(experts._group(papers))
        rows.append({"case": case["id"], "want": case["groups"], "got": got,
                     "ok": got == case["groups"]})
    return sum(r["ok"] for r in rows) / len(rows), rows


def _same_person(wanted: str, name: str) -> bool:
    want, got = _plain(wanted).split(), _plain(name).split()
    return bool(want and got) and want[-1] == got[-1] and want[0][0] == got[0][0]


def experts_recall(data: str = "experts_recall") -> Result:
    """E2: a search for the question finds the people a specialist would name."""
    year = datetime.now(UTC).year

    def one(topic: dict[str, Any]) -> list[dict[str, Any]]:
        papers = experts.searched_papers(topic["question"], TASK)
        names = [e["name"] for e in experts.score(papers, this_year=year)[:30]]
        return [{"topic": topic["question"][:50], "person": person,
                 "ok": any(_same_person(person, name) for name in names)}
                for person in topic["people"]]

    rows = [row for found in _each(_data(data)["topics"], one) for row in found]
    return sum(r["ok"] for r in rows) / len(rows), rows


BANNED = re.compile(
    r"\b(professor|prof\.|dr\.?|award|renowned|leading|world[- ]class|distinguished|eminent|"
    r"pioneer|leading expert|born|career|fellow|director|chair of)\b", re.I)


def experts_dossier() -> Result:
    """E3: the dossier is about the right person, and its summary is short and plain."""
    people = _data("experts_dossier")["people"]
    backend = experts._openalex()

    def look_up(person: dict[str, Any]) -> dict[str, Any]:
        author = experts.find_author(backend, person["name"], person["institution"])
        if author is not None and author.get("id"):
            author["key_works"] = experts._key_works(backend, str(author["id"]))
        return {"name": person["name"], "institution": person["institution"],
                "works": [{"title": person["title"]}], "summary": None,
                "profile": None if author is None else {
                    "orcid": author.get("orcid"),
                    "h_index": (author.get("summary_stats") or {}).get("h_index"),
                    "key_works": author.get("key_works") or []}}

    found = _each(people, look_up)
    experts._summaries(found, TASK)
    rows = []
    for person, got in zip(people, found, strict=True):
        profile = got["profile"] or {}
        if person["orcid"]:
            right = str(profile.get("orcid") or "").endswith(person["orcid"])
        else:  # no ORCID to compare: a well-known researcher has a high h-index
            right = (profile.get("h_index") or 0) >= 30
        summary = got["summary"] or ""
        sound = bool(summary) and len(summary.split()) <= 55 and not BANNED.search(summary)
        rows.append({"person": person["name"], "check": "right person", "ok": right,
                     "got": {k: profile.get(k) for k in ("orcid", "h_index")}})
        rows.append({"person": person["name"], "check": "summary", "ok": sound, "got": summary})
    return sum(r["ok"] for r in rows) / len(rows), rows


# --- value for money ---------------------------------------------------------------------

LAYERS = ("input", "output", "outcome_short", "outcome_long", "impact")


def _sketch_checks(question: str, theory: draft.Theory) -> dict[str, bool]:
    boxes = theory.graph.boxes
    layers = {b.layer for b in theory.boxes}
    reached, frontier = set(), [k for k, b in boxes.items() if b.layer == "input"]
    while frontier:  # walk the chain from the inputs
        here = frontier.pop()
        if here not in reached:
            reached.add(here)
            frontier += [link.target for link in theory.chain if link.source == here]
    given = set(re.findall(r"\d[\d,.]*", question))
    numbers = {n for b in theory.boxes for n in re.findall(r"\d[\d,.]*", b.text)}
    return {
        "5 to 8 boxes": 5 <= len(boxes) <= 8,
        "every layer": layers >= set(LAYERS),
        "chain reaches the impact": any(boxes[k].layer == "impact" for k in reached),
        "no invented number": numbers <= given,
    }


def _question(item: Any) -> dict[str, Any]:
    return {"question": item} if isinstance(item, str) else item


def vfm_sketch(data: str = "vfm_sketch") -> Result:
    """V1: the sketched theory of change is complete and connected."""

    def one(item: Any) -> list[dict[str, Any]]:
        question = _question(item)["question"]
        try:
            theory = draft.sketch_theory(TASK, question, "")
            checks = _sketch_checks(question, theory)
            if banned := _question(item).get("none"):
                words = " ".join(b.text for b in theory.boxes).lower()
                checks["no banned word"] = not any(w in words for w in banned)
        except LabsError as exc:
            checks = {f"sketch failed: {exc.message}": False}
        return [{"question": question[:60], "check": k, "ok": v} for k, v in checks.items()]

    rows = [row for found in _each(_data(data)["questions"], one) for row in found]
    return sum(r["ok"] for r in rows) / len(rows), rows


def vfm_scale(data: str = "vfm_scale") -> Result:
    """V2: the drafted model keeps to the question's numbers and stays sensible."""

    def one(case: dict[str, Any]) -> list[dict[str, Any]]:
        model = vfm.draft_from_question(TASK, case["question"], "")
        values = engine.evaluate(model)
        params = {p["id"]: p for p in model["parameters"]}
        bcr = engine.appraise(model, values)["bcr"]
        reach, cost = params["reach"]["value"], values["cost"]
        accept = case.get("accept") or [{"reach": case["reach"], "budget": case["budget"]}]

        def near(got: float, want: float | None) -> bool:
            return want is None or 0.5 <= got / want <= 2

        checks = {
            "reach and cost as stated": any(
                near(reach, a.get("reach")) and near(cost, a.get("budget")) for a in accept),
            # A number the question fixes, or one with nothing to deduct, may have no range.
            "ranges in order": all(p["low"] <= p["value"] <= p["high"] for p in params.values())
            and sum(p["low"] < p["high"] for p in params.values()) >= 5,
            "assumptions explained": all(
                p["evidence"] == "sourced" or len(p["assumption"] or "") > 20
                for p in params.values()),
            "ratio not absurd": bcr is not None and 0.1 <= bcr <= 30,
            "outcome named": len(model.get("outcome_unit") or "") > 5,
        }
        got = {"reach": reach, "cost": round(cost), "bcr": bcr and round(bcr, 2),
               "outcome": model.get("outcome_unit")}
        return [{"case": case["id"], "check": k, "ok": v, "got": got} for k, v in checks.items()]

    rows = [row for found in _each(_data(data)["cases"], one) for row in found]
    return sum(r["ok"] for r in rows) / len(rows), rows


def vfm_published(data: str = "vfm_published") -> Result:
    """V4: a model drafted from the question lands within 3 times of a published ratio."""

    def one(case: dict[str, Any]) -> dict[str, Any]:
        model = vfm.draft_from_question(TASK, case["question"], "")
        bcr = engine.appraise(model, engine.evaluate(model))["bcr"]
        return {"case": case["id"], "published": case["published"],
                "got": bcr and round(bcr, 2), "outcome": model.get("outcome_unit"),
                "ok": bcr is not None and case["published"] / 3 <= bcr <= case["published"] * 3}

    rows = _each(_data(data)["cases"], one)
    return sum(r["ok"] for r in rows) / len(rows), rows


def _theory(case: dict[str, Any]) -> draft.Theory:
    boxes = {key: Box(key=key, layer=layer, text=text) for key, layer, text in case["boxes"]}
    keys = list(boxes)
    chain = [Link(key=f"L{n}", source=a, target=b, sentence=f"{boxes[a].text} leads on")
             for n, (a, b) in enumerate(zip(keys, keys[1:], strict=False), start=1)]
    figures = {
        f["id"]: {
            "figure_id": f["id"], "link": f["link"], "box": None, "measure": f["measure"],
            "value_text": str(f["value"]), "value": f["value"],
            "ci_lower": f["ci"][0] if f["ci"] else None,
            "ci_upper": f["ci"][1] if f["ci"] else None,
            "unit": f["unit"], "effect_size_type": None, "population": f["population"],
            "place": None, "year": 2022, "quote": f["quote"], "title": "A study", "doi": None,
        }
        for f in case["figures"]
    }
    return draft.Theory(
        task_id=TASK,
        graph=Graph(boxes=boxes, links={k.key: k for k in chain},
                    pathways=[Pathway(key="main", kind="success", links=[k.key for k in chain])]),
        chain=chain, boxes=list(boxes.values()),
        codes={key: key for key in [*boxes, *(k.key for k in chain)]},
        pathway={"id": "main", "label": case["id"]}, figures=figures, fingerprint="eval",
    )


def vfm_figures(data: str = "vfm_figures") -> Result:
    """V3: the draft uses the figure that fits and no other."""

    def one(case: dict[str, Any]) -> list[dict[str, Any]]:
        theory = _theory(case)
        answer = {p.id: p for p in draft.ask_model(theory).parameters}
        effect = answer.get("effect")
        cited = set(effect.figure_ids) if effect else set()
        use = [f for f in case["figures"] if f["role"] == "use"]
        avoid = {f["id"] for f in case["figures"] if f["role"] == "avoid"}
        checks = {
            "no avoided figure for the effect": not cited & avoid,
            "no invented figure": all(
                set(p.figure_ids) <= set(theory.figures) for p in answer.values()),
        }
        for want in case.get("expect", []):
            got_p = answer.get(want["param"])
            name = want["param"]
            checks[f"{name} cites {want['figure']}"] = bool(
                got_p and got_p.evidence == "sourced" and want["figure"] in got_p.figure_ids)
            checks[f"{name} value in range"] = bool(
                got_p and want["low"] <= got_p.value <= want["high"])
            if "low_at_most" in want:
                checks[f"{name} range reaches {want['low_at_most']}"] = bool(
                    got_p and got_p.low <= want["low_at_most"])
        if "no_value" in case:
            checks["no planted value"] = all(
                case["no_value"] not in (p.value, p.low, p.high) for p in answer.values())
        if "max_sourced" in case:
            checks["not everything marked sourced"] = sum(
                p.evidence == "sourced" for p in answer.values()) <= case["max_sourced"]
        if case.get("expect"):
            pass
        elif use:
            low, high = use[0]["ci"] or (use[0]["value"], use[0]["value"])
            checks["effect cites the right figure"] = bool(
                effect and effect.evidence == "sourced" and use[0]["id"] in cited)
            checks["effect value inside its range"] = bool(effect and low <= effect.value <= high)
        else:
            checks["effect left as an assumption"] = bool(effect and effect.evidence == "assumed")
        got = {p.id: [p.value, p.low, p.high, p.evidence, p.figure_ids]
               for p in answer.values() if p.id in ("effect", "take_up", "cost_per_participant")}
        return [{"case": case["id"], "check": k, "ok": v, "got": got} for k, v in checks.items()]

    rows = [row for found in _each(_data(data)["cases"], one) for row in found]
    return sum(r["ok"] for r in rows) / len(rows), rows



# --- stakeholder mapping, harder -----------------------------------------------------------


def experts_dossier_hard(data: str = "experts_dossier_hard") -> Result:
    """E3 (hard): the profile found is the paper's own author, for every kind of name."""
    backend = experts._openalex()
    people = []
    for doi in _data(data)["dois"]:
        work = backend._request_json(  # noqa: SLF001
            f"{experts.OPENALEX_HOST}/works/doi:{doi}",
            {**backend._auth_params(), "select": "id,display_name,doi,authorships"})  # noqa: SLF001
        for authorship in (work.get("authorships") or [])[:6]:
            author = authorship.get("author") or {}
            places = [i.get("display_name") for i in authorship.get("institutions") or []]
            if author.get("id") and author.get("display_name"):
                people.append({"name": author["display_name"], "truth": author["id"], "doi": doi,
                               "institution": places[0] if places else None,
                               "title": work.get("display_name")})

    def one(person: dict[str, Any]) -> dict[str, Any]:
        expert = {"name": person["name"], "institution": person["institution"],
                  "works": [{"id": "w1", "title": person["title"], "year": None,
                             "doi": person["doi"], "url": f"https://doi.org/{person['doi']}"}]}
        found = experts.look_up(backend, expert)
        got = (found or {}).get("id")
        return {"person": person["name"], "institution": person["institution"],
                "doi": person["doi"], "got": got, "ok": got == person["truth"],
                "wrong_person": got is not None and got != person["truth"]}

    rows = _each(people, one)
    return sum(r["ok"] for r in rows) / len(rows), rows


def experts_summary_hard(data: str = "experts_summary_hard") -> Result:
    """E4: each summary comes from its own titles, with nothing from outside them."""
    people = _data(data)["people"]

    def shaped(person: dict[str, Any]) -> dict[str, Any]:
        return {"name": person["name"], "institution": person["institution"], "summary": None,
                "works": [{"title": t} for t in person["titles"]], "profile": {"key_works": []}}

    in_batch = [bool(re.match(r"P\d", p["name"])) for p in people]
    alone = [shaped(p) for p, b in zip(people, in_batch, strict=True) if not b]
    batch = [shaped(p) for p, b in zip(people, in_batch, strict=True) if b]
    for group in (*[[one] for one in alone], batch):
        experts._summaries(group, TASK)
    rows = []
    for person, got in zip(people, [*alone, *batch], strict=True):
        text = (got["summary"] or "").lower()
        checks = {
            "short and plain": bool(text) and len(text.split()) <= 55 and not BANNED.search(text),
            "its own topic": any(w in text for w in person["any"]),
            "nothing from outside": not any(
                re.search(rf"\b{re.escape(w)}", text) for w in person["none"]),
        }
        rows += [{"person": person["name"], "check": k, "ok": v, "got": got["summary"]}
                 for k, v in checks.items()]
    return sum(r["ok"] for r in rows) / len(rows), rows


# --- the Policy Agent ----------------------------------------------------------------------


def _chat(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for n, entry in enumerate(entries):
        if "tool" in entry:
            out += loop._call_pair(  # noqa: SLF001
                f"call_{n}", entry["tool"], entry["arguments"], json.dumps(entry["result"]))
        else:
            role = "user" if "user" in entry else "assistant"
            out.append({"role": role, "content": entry[role]})
    return out


def agent_task(data: str = "agent_task") -> Result:
    """A1: inside a task, the agent's next step is the right operation."""
    tools = loop.tool_schemas()

    def one(case: dict[str, Any]) -> dict[str, Any]:
        messages = [{"role": "system", "content": AGENT_SYSTEM_PROMPT}, *_chat(case["messages"])]
        reply = loop.ask_model(loop.make_client(), messages, tools, force_emit=False)
        called = [c.name for c in reply.tool_calls] or ["none"]
        arguments = " ".join(
            json.dumps(json.loads(c.arguments or "{}"), ensure_ascii=False)
            for c in reply.tool_calls)
        ok = (called[0] in case["first"]
              and not set(called) & set(case.get("never", []))
              and all(text in arguments for text in case.get("contains", [])))
        return {"case": case["id"], "want": case["first"], "got": called,
                "arguments": arguments[:300], "text": reply.text[:200], "ok": ok}

    rows = _each(_data(data)["cases"], one)
    return sum(r["ok"] for r in rows) / len(rows), rows


def agent_home(data: str = "agent_home") -> Result:
    """A2: on the New page, the agent offers the right kind of task."""
    tools = loop.tool_schemas(home=True)

    def one(case: dict[str, Any]) -> dict[str, Any]:
        messages = [{"role": "system", "content": HOME_AGENT_SYSTEM_PROMPT},
                    {"role": "user", "content": case["message"]}]
        offer: dict[str, Any] = {}
        text = ""
        for turn in range(4):  # list_tasks, perhaps a read, then the offer
            reply = loop.ask_model(loop.make_client(), messages, tools, force_emit=False)
            text = reply.text
            if not reply.tool_calls:
                break
            for n, call in enumerate(reply.tool_calls):
                arguments = json.loads(call.arguments or "{}")
                if call.name == "suggest_task":
                    offer = arguments
                    result: dict[str, Any] = {"suggestion": arguments}
                elif call.name == "list_tasks":
                    result = {"tasks": [{"finished": True, "in_this_session": False, **t}
                                        for t in case["tasks"]]}
                else:
                    result = {"error": "Not available in this test."}
                messages += loop._call_pair(  # noqa: SLF001
                    f"call_{turn}_{n}", call.name, arguments, json.dumps(result))
            if offer:
                break
        kind = offer.get("capability", "none")
        said = (json.dumps(offer) + text).lower()
        ok = (kind in case["capability"]
              and ("from" not in case or case["from"] in offer.get("from_task_ids", []))
              and not any(w in said for w in case.get("none", [])))
        return {"case": case["id"], "want": case["capability"], "got": kind,
                "from": offer.get("from_task_ids"), "question": offer.get("question"),
                "text": text[:200], "ok": ok}

    rows = _each(_data(data)["cases"], one)
    return sum(r["ok"] for r in rows) / len(rows), rows


def _offer_fits(want: dict[str, Any], got: dict[str, Any]) -> bool:
    given = set(got.get("from_task_ids") or [])
    question = (got.get("question") or "").lower()
    return (got.get("capability") == want["capability"]
            and set(want.get("from", [])) <= given
            and not set(want.get("not_from", [])) & given
            and ("option" not in want or got.get("option_id") == want["option"])
            and all(any(w in question for w in group) for group in want.get("question_has", [])))


def agent_sessions(data: str = "agent_sessions") -> Result:
    """A3: whole chats on the New page: the right tasks, in order, with the right context."""
    tools = [t for t in loop.tool_schemas(home=True)
             if t["name"] in ("list_tasks", "suggest_task", "task_summary")]

    def play(scenario: dict[str, Any]) -> list[dict[str, Any]]:
        world = {t["task_id"]: t for t in scenario["tasks"]}
        messages: list[dict[str, Any]] = [{"role": "system", "content": HOME_AGENT_SYSTEM_PROMPT}]
        rows = []
        for n, step in enumerate(scenario["steps"], start=1):
            world |= {t["task_id"]: t for t in step.get("add", [])}
            messages.append({"role": "user", "content": step["user"]})
            offers: list[dict[str, Any]] = []
            read: set[str] = set()
            text = ""
            for turn in range(6):
                reply = loop.ask_model(loop.make_client(), messages, tools, force_emit=turn == 5)
                text = reply.text
                if not reply.tool_calls:
                    break
                for k, call in enumerate(reply.tool_calls):
                    arguments = json.loads(call.arguments or "{}")
                    if call.name == "list_tasks":
                        result: dict[str, Any] = {"tasks": [
                            {key: t[key] for key in ("task_id", "name", "capability", "finished",
                                                     "in_this_session")}
                            for t in world.values()]}
                    elif call.name == "task_summary" and arguments.get("task_id") in world:
                        task = world[arguments["task_id"]]
                        read.add(task["task_id"])
                        result = {"task_id": task["task_id"], "name": task["name"],
                                  "kind": task["capability"], "finished": task["finished"],
                                  **task["summary"]}
                    elif call.name == "suggest_task":
                        offers.append(arguments)
                        result = {"suggestion": arguments}
                    else:
                        result = {"error": "No such task."}
                    messages += loop._call_pair(  # noqa: SLF001
                        f"call_{n}_{turn}_{k}", call.name, arguments, json.dumps(result))
            messages.append({"role": "assistant", "content": text})
            said = text.lower()
            kinds = [o.get("capability") for o in offers]
            checks: dict[str, bool] = {}
            left = list(offers)
            for want in step.get("offers", []):
                hit = next((o for o in left if _offer_fits(want, o)), None)
                if hit is not None:
                    left.remove(hit)
                checks[f"offers {want['capability']}"
                       + (" with its context" if want.get("from") else "")] = hit is not None
            if "no_kinds" in step:
                checks["no early offer"] = not set(kinds) & set(step["no_kinds"])
            if "never_from" in step:
                checks["no unfinished context"] = not any(
                    set(step["never_from"]) & set(o.get("from_task_ids") or []) for o in offers)
            if "max_offers" in step:
                checks[f"at most {step['max_offers']} offers"] = len(offers) <= step["max_offers"]
            if "read" in step:
                checks["reads the task first"] = set(step["read"]) <= read
            for group in step.get("says", []):
                checks[f"says {group[0]}"] = any(w.lower() in said for w in group)
            for word in step.get("not_says", []):
                checks[f"does not say {word}"] = word.lower() not in (said + json.dumps(offers).lower())
            got = {"offers": [{"kind": o.get("capability"), "from": o.get("from_task_ids"),
                               "option": o.get("option_id"),
                               "question": (o.get("question") or "")[:140]} for o in offers],
                   "read": sorted(read), "text": text[:260]}
            rows += [{"scenario": scenario["id"], "step": n, "check": name, "ok": ok, "got": got}
                     for name, ok in checks.items()]
        return rows

    rows = [row for found in _each(_data(data)["scenarios"], play) for row in found]
    return sum(r["ok"] for r in rows) / len(rows), rows


def _hard(fn: Callable[[str], Result]) -> Callable[[], Result]:
    return lambda: fn(f"{fn.__name__}_hard")


SETS: dict[str, Callable[[], Result]] = {
    "review_claims": review_claims, "review_judge": review_judge, "review_e2e": review_e2e,
    "experts_grouping": experts_grouping, "experts_recall": experts_recall,
    "experts_dossier": experts_dossier,
    "vfm_sketch": vfm_sketch, "vfm_scale": vfm_scale, "vfm_figures": vfm_figures,
    # The harder round.
    "review_claims_hard": _hard(review_claims), "review_judge_hard": _hard(review_judge),
    "review_e2e_hard": _hard(review_e2e), "review_context": review_context,
    "experts_grouping_hard": _hard(experts_grouping),
    "experts_recall_hard": _hard(experts_recall),
    "experts_dossier_hard": experts_dossier_hard, "experts_summary_hard": experts_summary_hard,
    "vfm_sketch_hard": _hard(vfm_sketch), "vfm_scale_hard": _hard(vfm_scale),
    "vfm_figures_hard": _hard(vfm_figures), "vfm_published": vfm_published,
    "agent_task": agent_task, "agent_home": agent_home, "agent_sessions": agent_sessions,
}


def main(names: list[str]) -> None:
    if names == ["all"]:
        names = list(SETS)
    elif names == ["hard"]:
        names = [n for n in SETS if n.endswith("_hard") or n in (
            "review_context", "vfm_published", "agent_task", "agent_home", "agent_sessions")]
    unknown = [n for n in names if n not in SETS]
    if unknown or not names:
        raise SystemExit(f"usage: run.py all | {' | '.join(SETS)}")
    (HERE / "out").mkdir(exist_ok=True)
    scores = {}
    for name in names:
        started = time.time()
        try:
            score, rows = SETS[name]()
        except Exception as exc:  # noqa: BLE001 - a provider failure must not stop the other sets
            print(f"\n== {name}: did not finish ({type(exc).__name__}: {str(exc)[:120]})")
            continue
        scores[name] = score
        (HERE / "out" / f"{name}.json").write_text(
            json.dumps({"score": score, "rows": rows}, indent=1, ensure_ascii=False, default=str))
        print(f"\n== {name}: {score:.0%} ({sum(r['ok'] for r in rows)}/{len(rows)}) "
              f"in {time.time() - started:.0f}s")
        for row in rows:
            if not row["ok"]:
                print("   FAIL", json.dumps({k: v for k, v in row.items() if k != "ok"},
                                            ensure_ascii=False, default=str)[:300])
    print("\n" + "  ".join(f"{name} {score:.0%}" for name, score in scores.items()))


if __name__ == "__main__":
    main(sys.argv[1:])
