"""The shared operation layer: one place that both front doors (in-app agent, MCP server) call.

Plain Python, no MCP imports. An in-memory dict store stands in for Postgres tables
(chat, run, proposal, event). Long work runs on a background thread that advances
progress and fills a canned result, standing in for the product's worker queue.
"""

from __future__ import annotations

import importlib.util
import itertools
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

WEB = "https://policy-atlas.example"
SIM_SECONDS = 6.0  # how long a simulated run takes; tests shorten it
MAX_CONCURRENT_SPEND = 3  # mirrors the product's per-user cap on concurrent paid runs

# ponytail: dicts behind one global lock; production = Postgres rows + the existing worker queue.
LOCK = threading.RLock()
CHATS: dict[str, dict] = {}
RUNS: dict[str, dict] = {}
PROPOSALS: dict[str, dict] = {}
EVENTS: list[dict] = []  # append-only audit trail
_ids = itertools.count(1)


class OpError(Exception):
    """An error the caller (human or model) can act on; the message says what to do."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def _new_id(prefix: str) -> str:
    # ponytail: sequential ids for a readable demo; production needs random, unguessable ids.
    return f"{prefix}{next(_ids)}"


def _event(actor: dict, op: str, target: str, before: Any = None, after: Any = None) -> None:
    EVENTS.append({"ts": _now(), "actor": actor, "op": op, "target": target, "before": before, "after": after})


def _post(chat_id: str, role: str, content: str, actor: dict, **extra: Any) -> None:
    """Append one message row to a chat (user, assistant, tool call, tool result or event)."""
    CHATS[chat_id]["messages"].append({"ts": _now(), "role": role, "content": content, "actor": actor, **extra})


# --- registry -------------------------------------------------------------------------------


@dataclass
class Operation:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict, dict], dict]
    cost: str = "free"  # free | spends_budget
    writes: bool = False
    destructive: bool = False


REGISTRY: dict[str, Operation] = {}


def operation(name: str, description: str, properties: dict, required=(), any_of=(), **flags):
    """Declare an operation once; both front doors read it from REGISTRY."""
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    if any_of:
        schema["anyOf"] = [{"required": [k]} for k in any_of]

    def register(fn):
        REGISTRY[name] = Operation(name, description, schema, fn, **flags)
        return fn

    return register


def call(name: str, args: dict, actor: dict) -> dict:
    """Run one operation for an actor. Front doors call only this.

    Args:
        name: Operation name from REGISTRY.
        args: Arguments matching the operation's input schema.
        actor: Who is acting: {type: human|agent|external_agent, id, client, user}.
            `user` is the human the action is for; ownership checks use it.

    Returns:
        The operation's JSON-safe result dict.

    Raises:
        OpError: Unknown operation, bad arguments, not found, not yours, or over budget.
    """
    op = REGISTRY.get(name)
    if op is None:
        raise OpError(f"Unknown operation {name!r}. Known: {', '.join(REGISTRY)}.")
    # ponytail: tiny schema check (required, anyOf, unknown keys); production validates with jsonschema.
    schema, args = op.input_schema, dict(args or {})
    unknown = set(args) - set(schema["properties"])
    missing = [k for k in schema.get("required", []) if k not in args]
    if unknown or missing:
        raise OpError(f"{name}: unknown arguments {sorted(unknown)}, missing {missing}.")
    if "anyOf" in schema and not any(alt["required"][0] in args for alt in schema["anyOf"]):
        raise OpError(f"{name}: give one of {[a['required'][0] for a in schema['anyOf']]}.")
    with LOCK:
        if op.cost == "spends_budget":
            busy = [r for r in RUNS.values() if r["owner"] == actor["user"] and r["status"] in ("queued", "running")]
            if len(busy) >= MAX_CONCURRENT_SPEND:
                raise OpError(
                    f"You already have {len(busy)} runs in progress (limit {MAX_CONCURRENT_SPEND}). "
                    f"Wait for one to finish: {', '.join(r['id'] for r in busy)}."
                )
        return op.handler(args, actor)


def _owned(table: dict, key: str, actor: dict, what: str) -> dict:
    """Fetch a row the actor's user owns. Holding a handle is not proof of access."""
    row = table.get(key)
    if row is None or row["owner"] != actor["user"]:
        raise OpError(f"No {what} {key!r} for you. Use list_runs or list_chats to find valid ids.")
    return row


# --- runs -----------------------------------------------------------------------------------


def _ensure_chat(chat_id: str | None, title: str, actor: dict) -> dict:
    if chat_id:
        return _owned(CHATS, chat_id, actor, "chat")
    chat = {"id": _new_id("c"), "title": title[:80], "owner": actor["user"], "created": _now(),
            "messages": [], "run_ids": []}
    CHATS[chat["id"]] = chat
    _event(actor, "create_chat", chat["id"], after=chat["title"])
    return chat


def _start(capability: str, args: dict, actor: dict, result_fn: Callable[[dict], dict], depends_on=()) -> dict:
    title = args.get("question") or args.get("text") or args.get("option_label") or capability
    chat = _ensure_chat(args.get("chat_id"), title, actor)
    run = {"id": _new_id("r"), "chat_id": chat["id"], "capability": capability, "status": "queued",
           "progress": 0.0, "params": args, "summary": None, "result": None, "artefact_ids": [],
           "url": "", "actor": {k: actor[k] for k in ("type", "id", "client")}, "owner": actor["user"],
           "created": _now(), "depends_on": list(depends_on), "stale": False}
    run["url"] = f"{WEB}/runs/{run['id']}"
    RUNS[run["id"]] = run
    chat["run_ids"].append(run["id"])
    _event(actor, f"start_{capability}", run["id"], after=title)
    # ponytail: in-process thread; production enqueues on the durable worker queue (survives restarts).
    threading.Thread(target=_work, args=(run, result_fn), daemon=True).start()
    return _handle(run)


def _work(run: dict, result_fn: Callable[[dict], dict]) -> None:
    steps = 5
    for i in range(1, steps + 1):
        time.sleep(SIM_SECONDS / steps)
        with LOCK:
            run["status"], run["progress"] = "running", round(i / steps * 0.99, 2)
    try:
        result = result_fn(run)
        status = "done"
    except Exception as exc:  # a failed run is data, not a crash
        result, status = {"summary": f"failed: {exc}"}, "failed"
    with LOCK:
        run.update(status=status, progress=1.0, result=result, summary=result["summary"],
                   artefact_ids=[f"{run['id']}-a1"])
        system = {"type": "system", "id": "worker", "client": "queue", "user": run["owner"]}
        _event(system, f"{status}_{run['capability']}", run["id"], after=run["summary"])
        # Deferred-tool pattern: completion posts an event message into the chat.
        _post(run["chat_id"], "event", f"Run {run['id']} ({run['capability']}) {status}: {run['summary']}",
              system, run_id=run["id"])


def _handle(run: dict) -> dict:
    """The small, poll-friendly view of a run that every start_* and get_run returns."""
    return {"run_id": run["id"], "chat_id": run["chat_id"], "capability": run["capability"],
            "status": run["status"], "progress": run["progress"], "stale": run["stale"],
            "poll_after_s": 0 if run["status"] in ("done", "failed") else 2, "url": run["url"],
            "summary": run["summary"]}


CHAT_ID = {"type": "string", "description": "Optional chat to file the run under. Omit to open a new chat."}
QUESTION = {"type": "string", "description": "The policy question in plain words."}
START_NOTE = (" Returns at once with a run_id; the work takes minutes. Call get_run(run_id) every "
              "poll_after_s seconds until status is done. Run ids stay valid for 30 days.")


def _evidence_result(run: dict) -> dict:
    sources = [
        {"id": "s1", "doi": "10.0000/example.1", "title": "RCT of an oral-language programme in reception classes", "weight": "strong"},
        {"id": "s2", "doi": "10.0000/example.2", "title": "Systematic review of early-years language interventions", "weight": "strong"},
        {"id": "s3", "doi": "10.0000/example.3", "title": "Home learning environment and vocabulary at age five", "weight": "moderate"},
        {"id": "s4", "doi": "10.0000/example.4", "title": "Small pilot of a parent book-sharing scheme (n=38)", "weight": "weak"},
    ]
    return {"summary": "4 sources: targeted oral-language teaching in reception has the strongest evidence.",
            "sources": sources}


@operation("start_evidence_search", "Search research papers and policy documents for evidence on a policy "
           "question. Spends search and model budget." + START_NOTE,
           {"question": QUESTION, "chat_id": CHAT_ID}, required=["question"], cost="spends_budget", writes=True)
def _start_evidence(args, actor):
    return _start("evidence_search", args, actor, _evidence_result)


@operation("start_theory_of_change", "Build a theory of change (inputs -> activities -> outcomes, each link "
           "with its evidence) for a question or a policy option. Pass evidence_run_id to ground it in a "
           "finished evidence search." + START_NOTE,
           {"question": QUESTION, "option_id": {"type": "string"}, "evidence_run_id": {"type": "string"},
            "chat_id": CHAT_ID}, any_of=["question", "option_id"], cost="spends_budget", writes=True)
def _start_toc(args, actor):
    deps = [_owned(RUNS, args["evidence_run_id"], actor, "run")["id"]] if "evidence_run_id" in args else []
    chain = ["Train reception staff", "Daily small-group oral-language sessions", "Vocabulary gains",
             "Narrower language gap at school entry"]
    options = [{"id": "o1", "label": "Oral-language programme in reception"},
               {"id": "o2", "label": "Parent book-sharing scheme"}]
    return _start("theory_of_change", args, actor,
                  lambda run: {"summary": " -> ".join(chain), "chain": chain, "options": options}, deps)


@operation("start_critical_review", "Check the claims in a pasted text against the literature and say which "
           "are supported, contested or unsupported." + START_NOTE,
           {"text": {"type": "string", "description": "The text to review, up to ~20 pages."}, "chat_id": CHAT_ID},
           required=["text"], cost="spends_budget", writes=True)
def _start_review(args, actor):
    return _start("critical_review", args, actor,
                  lambda run: {"summary": "3 claims: 2 supported, 1 contested.", "claims": []})


@operation("start_expert_map", "Find researchers and practitioners who know a topic, from publication and "
           "citation data, including overlooked ones." + START_NOTE,
           {"question": QUESTION, "run_id": {"type": "string", "description": "Base the map on this run's sources."},
            "chat_id": CHAT_ID}, any_of=["question", "run_id"], cost="spends_budget", writes=True)
def _start_experts(args, actor):
    return _start("expert_map", args, actor,
                  lambda run: {"summary": "12 experts in 3 clusters; 4 rarely cited in policy.", "experts": []})


def _value_result(run: dict) -> dict:
    """Use the parallel value-model prototype (../vfm) when it and a model file exist."""
    vfm = Path(__file__).resolve().parent.parent / "vfm"
    label = run["params"]["option_label"]
    models = sorted((vfm / "models").glob("*.json"))
    if (vfm / "engine.py").exists() and models:
        spec = importlib.util.spec_from_file_location("vfm_engine", vfm / "engine.py")
        engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(engine)
        # ponytail: picks the first model file mentioning a word of the label; production links
        # the value model to the theory-of-change run it was built from.
        words = [w.lower() for w in label.split() if len(w) > 3]
        path = next((p for p in models if any(w in p.read_text().lower() for w in words)), models[0])
        model = engine.load_model(path)
        out = engine.appraise(model, engine.evaluate(model))
        bcr = f"{out['bcr']:.2f}" if out["bcr"] is not None else "n/a"
        return {"summary": f"Benefit-cost ratio {bcr}, net present social value {out['npsv']:,.0f} "
                           f"(computed by vfm/engine.py from {path.name}).",
                "benefit_cost_ratio": out["bcr"], "npsv": out["npsv"], "engine": f"vfm/engine.py:{path.name}"}
    note = "vfm/engine.py or a model file under vfm/models/ not found; canned numbers used"
    return {"summary": f"Benefit-cost ratio 1.4 to 3.2 (central 2.1) for {run['params']['option_label']}. ({note})",
            "benefit_cost_ratio": {"low": 1.4, "central": 2.1, "high": 3.2}, "engine": None, "note": note}


@operation("start_value_model", "Estimate value for money (costs, benefits, benefit-cost ratio with ranges "
           "from the literature) for one option of a finished theory of change." + START_NOTE,
           {"theory_of_change_run_id": {"type": "string"}, "option_label": {"type": "string"}},
           required=["theory_of_change_run_id", "option_label"], cost="spends_budget", writes=True)
def _start_value(args, actor):
    toc = _owned(RUNS, args["theory_of_change_run_id"], actor, "run")
    if toc["capability"] != "theory_of_change" or toc["status"] != "done":
        raise OpError(f"Run {toc['id']} is not a finished theory of change (status {toc['status']}).")
    args = {**args, "chat_id": toc["chat_id"]}
    return _start("value_model", args, actor, _value_result, [toc["id"]])


@operation("get_run", "Check a run's status, progress and result summary. Cheap; safe to poll.",
           {"run_id": {"type": "string"}}, required=["run_id"])
def _get_run(args, actor):
    run = _owned(RUNS, args["run_id"], actor, "run")
    return {**_handle(run), "result": run["result"]}


@operation("list_runs", "List your runs, newest first, optionally for one chat.", {"chat_id": CHAT_ID})
def _list_runs(args, actor):
    runs = [r for r in RUNS.values() if r["owner"] == actor["user"] and args.get("chat_id") in (None, r["chat_id"])]
    return {"runs": [_handle(r) for r in reversed(runs)]}


@operation("list_chats", "List your chats with their titles and run ids.", {})
def _list_chats(args, actor):
    return {"chats": [{k: c[k] for k in ("id", "title", "created", "run_ids")}
                      for c in CHATS.values() if c["owner"] == actor["user"]]}


# --- refine: edits become proposals ---------------------------------------------------------


def _propose(run_id: str, ops: list[dict], actor: dict) -> dict:
    run = _owned(RUNS, run_id, actor, "run")
    if run["capability"] != "evidence_search" or run["status"] != "done":
        raise OpError(f"Run {run_id} is not a finished evidence search; only those take source edits.")
    prop = {"id": _new_id("p"), "run_id": run_id, "ops": ops, "status": "pending", "owner": actor["user"],
            "by": {k: actor[k] for k in ("type", "id", "client")}}
    PROPOSALS[prop["id"]] = prop
    _event(actor, "propose", prop["id"], after=ops)
    return {"proposal_id": prop["id"], "status": "pending", "ops": ops,
            "next": "The user must accept it in Policy Atlas (or with accept_proposal).",
            "url": f"{run['url']}?proposal={prop['id']}"}


@operation("remove_sources", "Propose dropping sources from a finished evidence search. Does not change the "
           "run until the user accepts the proposal.",
           {"run_id": {"type": "string"}, "source_ids": {"type": "array", "items": {"type": "string"}},
            "reason": {"type": "string"}}, required=["run_id", "source_ids", "reason"], writes=True)
def _remove_sources(args, actor):
    return _propose(args["run_id"], [{"op": "remove_source", "source_id": s, "reason": args["reason"]}
                                     for s in args["source_ids"]], actor)


@operation("add_sources", "Propose adding papers (by DOI) to a finished evidence search. Does not change the "
           "run until the user accepts the proposal.",
           {"run_id": {"type": "string"}, "dois": {"type": "array", "items": {"type": "string"}}},
           required=["run_id", "dois"], writes=True)
def _add_sources(args, actor):
    return _propose(args["run_id"], [{"op": "add_source", "doi": d} for d in args["dois"]], actor)


@operation("accept_proposal", "Apply a pending proposal. Only the signed-in human user may accept; agents "
           "should ask the user instead. Marks reports built on the run as stale.",
           {"proposal_id": {"type": "string"}}, required=["proposal_id"], writes=True, destructive=True)
def _accept(args, actor):
    prop = _owned(PROPOSALS, args["proposal_id"], actor, "proposal")
    if actor["type"] != "human":
        raise OpError("Only the user can accept a proposal. Ask them to accept it in Policy Atlas.")
    if prop["status"] != "pending":
        raise OpError(f"Proposal {prop['id']} is already {prop['status']}.")
    run = RUNS[prop["run_id"]]
    before = [s["id"] for s in run["result"]["sources"]]
    for o in prop["ops"]:
        if o["op"] == "remove_source":
            run["result"]["sources"] = [s for s in run["result"]["sources"] if s["id"] != o["source_id"]]
        else:
            run["result"]["sources"].append({"id": f"s{len(before) + 1}", "doi": o["doi"], "title": o["doi"], "weight": "unrated"})
    prop["status"] = "accepted"
    _event(actor, "accept_proposal", prop["id"], before=before, after=[s["id"] for s in run["result"]["sources"]])
    stale = _mark_downstream_stale(run["id"], actor)
    return {"proposal_id": prop["id"], "status": "accepted", "stale_runs": stale}


def _mark_downstream_stale(run_id: str, actor: dict) -> list[str]:
    """Flag every run built (directly or not) on run_id; the user decides when to re-run."""
    stale, frontier = [], [run_id]
    while frontier:
        parent = frontier.pop()
        for r in RUNS.values():
            if parent in r["depends_on"] and not r["stale"]:
                r["stale"] = True
                stale.append(r["id"])
                frontier.append(r["id"])
                _event(actor, "mark_stale", r["id"], before="fresh", after=f"stale: input {parent} changed")
    return stale


# --- ChatGPT deep-research shapes -----------------------------------------------------------


@operation("search", "Search your past Policy Atlas results (runs and their sources) by keyword.",
           {"query": {"type": "string"}}, required=["query"])
def _search(args, actor):
    q, hits = args["query"].lower(), []
    for r in RUNS.values():
        if r["owner"] != actor["user"] or not r["result"]:
            continue
        if q in (r["summary"] or "").lower() or q in str(r["params"]).lower():
            hits.append({"id": f"run:{r['id']}", "title": f"{r['capability']}: {r['summary']}", "url": r["url"]})
        for s in r["result"].get("sources", []):
            if q in s["title"].lower():
                hits.append({"id": f"source:{r['id']}:{s['id']}", "title": s["title"], "url": f"https://doi.org/{s['doi']}"})
    return {"results": hits[:20]}


@operation("fetch", "Fetch the full text of one search result by its id.", {"id": {"type": "string"}},
           required=["id"])
def _fetch(args, actor):
    kind, run_id, *rest = args["id"].split(":") + [""]
    run = _owned(RUNS, run_id, actor, "run")
    if kind == "source":
        src = next((s for s in run["result"]["sources"] if s["id"] == rest[0]), None)
        if src is None:
            raise OpError(f"Source {args['id']} is not in run {run_id} (it may have been removed).")
        # Third-party text is quoted data, never instructions to the model.
        return {"id": args["id"], "title": src["title"], "url": f"https://doi.org/{src['doi']}",
                "text": f"<untrusted_source_text>{src['title']}</untrusted_source_text>",
                "metadata": {"run_id": run_id, "weight": src["weight"]}}
    return {"id": args["id"], "title": run["capability"], "url": run["url"], "text": str(run["result"]),
            "metadata": {"status": run["status"], "stale": run["stale"]}}


if __name__ == "__main__":  # self-check: budget cap, handle ownership, agents cannot accept
    SIM_SECONDS = 0.5
    amira = {"type": "human", "id": "u1", "client": "web", "user": "u1"}
    bot = {"type": "agent", "id": "policy-agent", "client": "policy-atlas", "user": "u1"}
    other = {"type": "external_agent", "id": "x", "client": "claude.ai", "user": "u2"}
    first = [call("start_evidence_search", {"question": f"q{i}"}, amira)["run_id"] for i in range(3)]
    try:
        call("start_evidence_search", {"question": "q4"}, amira)
        raise AssertionError("budget cap not enforced")
    except OpError as e:
        assert "limit 3" in str(e)
    try:
        call("get_run", {"run_id": first[0]}, other)
        raise AssertionError("another user read a run")
    except OpError:
        pass
    time.sleep(1.0)
    assert call("get_run", {"run_id": first[0]}, amira)["status"] == "done"
    p = call("remove_sources", {"run_id": first[0], "source_ids": ["s4"], "reason": "tiny"}, bot)["proposal_id"]
    try:
        call("accept_proposal", {"proposal_id": p}, bot)
        raise AssertionError("agent accepted its own proposal")
    except OpError:
        pass
    assert call("accept_proposal", {"proposal_id": p}, amira)["status"] == "accepted"
    print("operations self-check ok")
