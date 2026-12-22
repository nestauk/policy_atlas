# Labs live checks

Small tests of the three Labs prototypes with real model calls and real OpenAlex searches.
They call the same functions the app calls. Nothing is written to the database.

## Run

From the repository root. The model key and the OpenAlex key come from `backend/.env`.

```sh
uv run --project backend --env-file backend/.env python scripts/evals/labs/run.py all
uv run --project backend --env-file backend/.env python scripts/evals/labs/run.py review_e2e
```

A run of the first nine sets takes about 3 minutes and costs a few pence. Each set prints a score and the cases
that failed, and writes the details to `out/<set>.json` (not committed).

## The first nine sets

Each file in `data/` starts with an `about` line that says what it checks.

| Set | What it checks | Uses |
|---|---|---|
| `review_claims` | The review picks the claims to check, and leaves out opinions and requests | model |
| `review_judge` | One passage is read correctly for one claim (supports, mixed, refutes, not about) | model |
| `review_e2e` | A well-studied claim gets a verdict that points the way the research does | model, OpenAlex |
| `experts_grouping` | Spellings of one person are one person; different people stay apart | code only |
| `experts_recall` | With no context task, a search finds the researchers a specialist would name | OpenAlex |
| `experts_dossier` | The dossier is about the right person; its summary is short and plain | model, OpenAlex |
| `vfm_sketch` | With no theory of change, the sketched one is complete and connected | model |
| `vfm_scale` | The drafted model keeps to the question's numbers and its units are consistent | model |
| `vfm_figures` | Given study figures, the draft uses the one that fits and no other | model |

## The harder round

`run.py hard` runs fourteen more sets: a `_hard` version of each set above except the first
dossier set, and five new kinds.

| Set | What it checks | Uses |
|---|---|---|
| `review_context` | With a context task, its passages are used when they bear on the claim; when they do not, OpenAlex is | model, OpenAlex |
| `experts_dossier_hard` | The profile found is the paper's own author, also for very common names | OpenAlex |
| `experts_summary_hard` | A summary comes from its own titles only, also when twelve are written in one call | model |
| `vfm_published` | A model drafted from the question lands within 3 times of a published benefit-cost ratio | model |
| `agent_task`, `agent_home` | The Policy Agent's next step is the right operation, or the right kind of task | model |

`agent_sessions` plays six whole chats with the Policy Agent against a made-up set of tasks (the
full chain from evidence search to stakeholder map, two searches, a second option, and so on).

A full run of all 24 sets takes about 13 minutes; the OpenAlex searches are the slow part.

## Limits

- The sets are small (5 to 36 checks each) and were written by the same author who tuned the
  prompts against them. Treat a score as "no known failure of this kind", not as accuracy on
  new cases. Add cases from real use before relying on them.
- Scores move by one or two cases between runs: the models and the OpenAlex ranking are not
  fixed.
- `vfm_scale` checks that a model is coherent, not that its benefit-cost ratio is right.
  `vfm_published` compares ten ratios with published ones, in a wide band; the published
  ratios differ in what they count and over how many years.

`results.md` keeps the scores of each round and what was changed between them.
