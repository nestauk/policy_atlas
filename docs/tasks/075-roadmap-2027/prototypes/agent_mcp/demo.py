"""End-to-end scenario through the in-app front door, printed as a transcript.

Run: uv run --no-project python demo.py   (about 20 seconds: three simulated runs)
"""

from __future__ import annotations

import json
import time

import operations as ops
from agent_loop import Agent, ScriptedModel, last_result

QUESTION = "What would it take to cut early-language gaps at school entry, and is it value for money?"


def call(tool, **args):
    return lambda msgs: {"tool": tool, "args": args}


def call_with(tool, make_args):
    return lambda msgs: {"tool": tool, "args": make_args(msgs)}


def say(text_fn):
    return lambda msgs: {"text": text_fn(msgs) if callable(text_fn) else text_fn}


def run_id_of(tool):
    return lambda msgs: last_result(msgs, tool)["run_id"]


SCRIPT = [
    # Turn 1: user question -> start evidence search, check it once, end the turn.
    call("start_evidence_search", question=QUESTION),
    call_with("get_run", lambda m: {"run_id": run_id_of("start_evidence_search")(m)}),
    say(lambda m: f"I've started an evidence search ({last_result(m, 'get_run')['url']}). "
                  "I'll carry on when it finishes."),
    # Turn 2: woken by the evidence run's completion event.
    call_with("get_run", lambda m: {"run_id": run_id_of("start_evidence_search")(m)}),
    call_with("start_theory_of_change", lambda m: {"question": QUESTION,
                                                   "evidence_run_id": run_id_of("start_evidence_search")(m)}),
    say(lambda m: f"Evidence found: {last_result(m, 'get_run')['summary']} Building a theory of change next."),
    # Turn 3: woken by the theory-of-change completion event.
    call_with("start_value_model", lambda m: {"theory_of_change_run_id": run_id_of("start_theory_of_change")(m),
                                              "option_label": "Oral-language programme in reception"}),
    say("Theory of change is ready. Now estimating value for money for the reception programme."),
    # Turn 4: woken by the value model completion event.
    call_with("get_run", lambda m: {"run_id": run_id_of("start_value_model")(m)}),
    say(lambda m: f"Value for money: {last_result(m, 'get_run')['summary']}"),
    # Turn 5: user asks to drop a weak source -> proposal, never a silent edit.
    call_with("remove_sources", lambda m: {"run_id": run_id_of("start_evidence_search")(m), "source_ids": ["s4"],
                                           "reason": "Pilot with 38 children is too small to rely on."}),
    say(lambda m: f"I've proposed removing s4 ({last_result(m, 'remove_sources')['proposal_id']}). "
                  "Accept it and I'll flag the reports that need a re-run."),
]


def wait_for_event(chat_id: str, run_id: str, timeout: float = 30) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        with ops.LOCK:
            if any(m.get("run_id") == run_id for m in ops.CHATS[chat_id]["messages"]):
                return
        time.sleep(0.2)
    raise TimeoutError(f"run {run_id} did not finish")


def newest_run(chat_id: str) -> str:
    return ops.CHATS[chat_id]["run_ids"][-1]


def show(chat_id: str) -> None:
    chat = ops.CHATS[chat_id]
    print(f"\n=== Chat {chat['id']}: {chat['title']} (owner {chat['owner']}) ===")
    for m in chat["messages"]:
        who = f"{m['actor']['type']}:{m['actor']['id']}"
        body = m["content"] if len(m["content"]) < 160 else m["content"][:157] + "..."
        tag = f"{m['role']}{'/' + m['name'] if 'name' in m else ''}"
        print(f"[{m['ts']}] {tag:<32} {who:<20} {body}")
    print("\n--- Runs in this chat ---")
    for rid in chat["run_ids"]:
        r = ops.RUNS[rid]
        print(f"{rid} {r['capability']:<17} {r['status']:<5} stale={r['stale']!s:<5} by {r['actor']['type']:<6} "
              f"depends_on={r['depends_on']} {r['url']}")
    print("\n--- Audit trail (append-only) ---")
    for e in ops.EVENTS:
        print(f"[{e['ts']}] {e['actor']['type']:<6} {e['actor']['id']:<13} {e['op']:<26} {e['target']:<4} "
              f"before={json.dumps(e['before'])} after={json.dumps(e['after'])[:80]}")


def main() -> None:
    agent = Agent(ScriptedModel(SCRIPT), user="u-amira")
    chat_id = agent.new_chat(QUESTION)
    agent.user_says(chat_id, QUESTION)
    for _ in range(3):  # evidence -> theory of change -> value model, each wakes the agent
        wait_for_event(chat_id, newest_run(chat_id))
        agent.turn(chat_id)
    agent.user_says(chat_id, "Please drop the small book-sharing pilot, it's too weak to lean on.")
    proposal_id = last_result(ops.CHATS[chat_id]["messages"], "remove_sources")["proposal_id"]
    # The user clicks Accept in the web app: a human actor calls the same operation.
    with ops.LOCK:
        ops._post(chat_id, "user", f"(clicked Accept on {proposal_id})", agent.human)
    accepted = ops.call("accept_proposal", {"proposal_id": proposal_id}, agent.human)
    with ops.LOCK:
        ops._post(chat_id, "event", f"Proposal accepted; stale runs: {accepted['stale_runs']}", agent.human)
    show(chat_id)

    runs = [ops.RUNS[r] for r in ops.CHATS[chat_id]["run_ids"]]
    assert [r["capability"] for r in runs] == ["evidence_search", "theory_of_change", "value_model"]
    assert all(r["status"] == "done" for r in runs)
    assert [r["stale"] for r in runs] == [False, True, True], "ToC and value model must be stale"
    assert "s4" not in [s["id"] for s in runs[0]["result"]["sources"]]
    assert {e["actor"]["type"] for e in ops.EVENTS} >= {"human", "agent"}
    print("\ndemo ok")


if __name__ == "__main__":
    main()
