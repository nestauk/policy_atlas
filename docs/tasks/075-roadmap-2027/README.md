# 075 — Technical roadmap for 2027

R&D planning task. No product code changes on this branch. Prototypes live under
`prototypes/` and are throwaway.

## Capabilities in scope

1. **Value for money** — simple deterministic models of an intervention's impact, costs and
   benefits, with value ranges taken from literature. Top priority. Prototype: `../policy_builder`.
2. **Policy Agent and MCP** — one chat interface over every capability, also open to outside AI
   assistants (Claude, ChatGPT, Codex) through the Model Context Protocol (MCP). Second priority.
3. **Critical review** — paste or upload a text; Policy Atlas finds the claims and checks each one
   against the literature.
4. **Stakeholder mapping** — find competent and overlooked experts from literature and citation
   data, less from web search. Prototype: `../stakeholder_atlas`.
5. **Iterative editing** — edit results after a run: remove or add sources, run another round.
6. **Collaboration** — edit, highlight and comment on results, with an audit trail. Guiding
   principle: "multi-player AI".

## Layout

- `research/` — background notes, one file per topic, every external claim with a URL.
- `roadmap.md` — the synthesis: sequence, technical challenges, how to overcome them.
- `open-questions.md` — decisions for the owner, each with a recommendation.
- `vision.html` — the vision page, published at https://claude.ai/artifact/Qd3bERSsLBVWrhFeqGXuWB
- `prototypes/vfm/` — value model engine (Python, standard library only) with a JavaScript mirror,
  shared golden cases (624 of 624 checks agree), three example models and a browser explorer,
  published at https://claude.ai/artifact/HMjLCXCjf3by1CxkSficzJ. Run `python3 -m unittest
  test_engine` and `node engine.js` in that folder.
- `prototypes/agent_mcp/` — one operation registry used by both a scripted Policy Agent loop and
  an MCP server (official MCP Python SDK 2.4.0, protocol 2026-07-28). Shows run handles, chats
  holding runs, proposals, staleness and the audit trail. Run `uv run --with mcp==2.4.0 python
  demo.py` and `... smoke_client.py` in that folder.

All numbers in the prototypes are illustrative unless a parameter is marked "sourced".
