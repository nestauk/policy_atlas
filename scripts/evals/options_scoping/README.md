# Options scoping evals

These scripts compare what Options scoping produces with answer keys made by people. They **record** numbers for a person to read; they never pass or fail a run, and nothing here runs in continuous integration (CI) except the offline self-tests.

There are two checks:

| Check | What it compares | Answer key |
|---|---|---|
| `checks/baseline_measures.py` | A task's baseline ledger (the table of government measures already in place) with a reference list of measures | `reference/uk-childhood-obesity-measures.json` |
| `checks/option_briefing.py` | One option's assessment page with a reference briefing written by people | `reference/options/<slug>.json` |

## 1. Baseline measures

**The answer key.** `reference/uk-childhood-obesity-measures.json` lists 53 UK childhood obesity measures across England, Scotland, Wales, Northern Ireland and the whole UK, as of the date in the file. A researcher built it from government, legislation and public-body pages (the House of Commons Library briefing could not be opened, so a measure only it lists may be missing). Each entry has the measure's name, its nation, the reference's own state label, that label mapped to one of the product's ledger states (`in_force`, `announced`, `consulted_on`, `paused_or_delayed`, `ended`, `not_clear`), the dates and the source links.

The key is made by a script, `reference/build_measures_key.py`, from the research table. The mapping is by the label the State cell starts with ("In force" → `in_force`, "Delayed" → `paused_or_delayed`, "Dropped" → `ended` with a note, "Not confirmed" → `not_clear`, and so on). Two rows whose cell starts otherwise are set by hand in the script, with the reason. The research table itself is not in the repository.

**What the check does.** For each of the 53 reference measures:

1. Code picks the ledger rows that might be it: every row whose name shares a meaningful word with the measure's name, plus the ten rows with most words in common.
2. One model call (prompt `scoping_measures_match_v2`) says which of those rows, if any, is the same measure, and whether it is `sure` or `uncertain`.
3. Code compares the matched row's state with the key's state: `right` only when they are the same.

The model is the route's `standard` tier at `low` reasoning effort, through the product's own model client. The route comes from `backend/.env` as in the app.

**What it reports.** Per measure: the matched row or none, sure or uncertain, the key's state, the ledger's state, and right or wrong. In total: held (sure), held (with uncertain), right state among the sure matches and among all matches, and the measures missing per nation.

**Run it:**

```bash
uv run --project backend --env-file backend/.env python \
    scripts/evals/options_scoping/checks/baseline_measures.py --task <task id>
```

`--max-usd` (default 1) stops the run before a call once that much has been spent; `--only m01 m02` runs a few measures. It costs about 0.2 US dollars for a ledger of about 240 rows. The database is opened read-only.

## 2. Option briefing

**What it reports**, for one option of one task:

- **Key points stated**: one model call per key point (prompt `scoping_briefing_point_v1`) says whether the assessment page states it: `yes`, `partly` (close, but missing the size, condition or scope) or `no`, and in which section.
- **References held**: by code, each of the key's references is looked for among the task's documents, by DOI (Digital Object Identifier, the permanent ID of a published paper) when the key gives one, else by its title with case and punctuation removed. Of the ones found, it says which the page cites.
- **Points we add**: the sentences of the page's Key findings, listed for a person to read against the briefing. No model call.

The page is read from the stored assessment (tables `option_assessment`, `artefact`, `block`, `addressable_unit`, `annotation`, `citation`) by plain SQL. On a database without those tables it stops with a message saying so.

**Run it:**

```bash
uv run --project backend --env-file backend/.env python \
    scripts/evals/options_scoping/checks/option_briefing.py \
    --task <task id> --option <option id> \
    --key scripts/evals/options_scoping/reference/options/<slug>.json
```

It makes one call per key point, each with the whole page: about 0.01 US dollars a point.

### Adding an option's answer key

Copy `reference/options/_example.json` (made-up content, shape only) to `reference/options/<slug>.json` and fill in:

- `option` and `question`: the option as the task names it, and the policy question;
- `source`: the briefing's title, publisher, year, link, and a note on its licence;
- `key_points`: each with an `id` and one sentence **in our own words**;
- `references`: each with a `title`, and a `doi` or `url` where there is one.

**Licence rule.** This repository is public. Commit only our own key points and the references with their links. Do not copy the briefing's text beyond a short key point written in our own words, and copy no text at all from a source without a clear licence. Do not name real people other than as authors in a reference's title.

## Results

Each run writes a JSON file and a Markdown table to `results/` (named after the check, the task and the time). The folder is ignored by git; copy a result into a task's verification notes when it matters. Each result records the task, the time, the model and route, the prompt version and the cost, priced from the token counts the provider returns.

## Self-tests

`tests/test_options_scoping_evals.py` checks the key (53 entries, allowed states), the state comparison, the row picking, the reference matcher and the summary sums, with no network, database or model. `make eval-check` runs it with `ruff`.
