# Post-screening and synthesis evaluation

## Overview

These scripts measure the evidence search stages **after search & screening**: classify, appraise, screen_full, characterise, select, extract, group and synthesise.

The grounding judge in the production pipeline provides a measure of whether every claim in the report is justified. This eval goes in the opposite direction: given a set of facts that comprise the essential information that a policymaker would need in order to understand a policy question, is each and every one of these facts represented in the Policy Atlas report? This complements the separate [search](../search) and [screening](../screening) evaluations.

The approach is based on the method of checking summary completeness via atomic facts of [FineSurE](https://aclanthology.org/2024.acl-long.51/) and [factscore](https://aclanthology.org/2023.emnlp-main.741/).

## Ground truth dataset

We use as our ground truth a set of 15 [POST briefings](https://post.parliament.uk/type/postbrief/) covering various policy domains. Our assumption is that each of these briefing covers the most important and up-to-date information on a given policy topic, and that this information is summarised in a way that makes it digestible and presents the most important information to a policy audience.

### Dataset details

* Number of briefings: 15

* Test set: `eval/datasets/synthesis/inputs/POST_test_set.csv` (S3). This file is the source of truth for which briefings are in the eval. It has one row per briefing. Each row includes a research question that the briefing could plausibly answer, and that can be used as the input to a Policy Atlas search.

* Source briefing files: `eval/datasets/synthesis/inputs/briefings/` (S3)

* Langfuse dataset: `synthesis-coverage`

## Methodology

The experiment comprises four steps.

**1. Ground truth generation**

For each briefing, an LLM:

* Extracts its reference list.

* Identifies the briefing's key points and their supporting references.

* Decomposes these points into individual, self-contained facts.

The extracted references and facts are manually reviewed before inclusion in the evaluation.

The extraction prompts can be found in `scripts/evals/post_screening_and_synthesis/prompts/`

**2. Corpus construction**

The cited references are retrieved using OpenAlex and the production document-fetching pipeline.

Full-text documents are preferred, with abstracts used where full text is unavailable. References that cannot be retrieved are recorded and excluded from the ingested corpus.

**3. Pipeline execution**

Policy Atlas runs using the briefing's research question and the constructed corpus.

Search and initial screening are bypassed, allowing the evaluation to isolate the downstream stages, including full-text screening, extraction and synthesis.

**4. Evaluation**

An LLM judge compares the generated Policy Atlas report against each ground-truth fact, assigning one of five verdicts: fully_represented / partially_represented / not_represented / misrepresented / uncertain

TODO: dig into how well this judge is doing!

The judge prompt can be found at `scripts/evals/post_screening_and_synthesis/prompts/judge_v1.txt`. The judge and the ground-truth extraction use the fast tier of the `bedrock` route in `backend/src/policy_atlas/model_routes.toml` (GPT-6 Luna), at medium reasoning effort; each run records the model id in `eval_results.json`.

## Evaluation metrics

The primary metric is **fact coverage**: the proportion of ground-truth atomic facts represented in the generated Policy Atlas evidence report.

| Metric | Description |
|---|---|
| `coverage_all` | Proportion of all ground-truth facts fully represented. "All" = regardless of whether or not the sources for these facts could be obtained; it's therefore not guaranteed that the PA pipeline actually had access to the information needed to reproduce these facts. |
| `coverage_ingested` | Proportion of facts fully represented, restricted to facts whose key point cites at least one ingested reference. A fact carries every reference of its key point, so the reference that supports a given fact may be one that was not ingested. This metric can therefore count a retrieval failure as a synthesis miss: read it as a lower bound. |
| `coverage_all_refs_ingested` | As `coverage_ingested`, restricted to facts whose key point has every reference ingested. The PA pipeline had access to the source of each of these facts, so a miss here is a synthesis miss. The denominator is smaller, so the number is noisier; it is empty (`null`, no Langfuse score) for a briefing where every key point cites a reference that was not ingested. |
| `coverage_all_lenient` | As `coverage_all`, also counting partially represented facts |
| `coverage_ingested_lenient` | As `coverage_ingested`, also counting partially represented facts |
| `coverage_all_refs_ingested_lenient` | As `coverage_all_refs_ingested`, also counting partially represented facts |

The ingested-denominator metrics help distinguish failures of evidence synthesis from failures to retrieve source material. `coverage_ingested` is a lower bound on the coverage of facts that the PA pipeline had access to. `coverage_all_refs_ingested` is an estimate of it from a subset of facts (key points with few references are over-represented), not an upper bound.

## Running the experiment

All commands should be run from the repository root.

### Prerequisites

- Python dependencies installed via `uv`
- Bedrock (`AWS_BEARER_TOKEN_BEDROCK`) and Langfuse credentials in `backend/.env`. Every model call, the pipeline's and the eval's own, goes through Bedrock.
- Access to the evaluation S3 bucket (`discovery-policy-atlas`), with the AWS command-line tool logged in
- Local development database

### 1. Download the dataset

```bash
uv run --project backend python scripts/evals/sync_s3.py synthesis download
```

This copies the test set, the briefings, the ground truth and the cached reference text from S3 into this folder. The scripts read the local copy of `inputs/POST_test_set.csv`, so run this command again when the file changes on S3.

### 2. Run the evaluation

```bash
uv run --project backend --env-file backend/.env \
  python scripts/evals/post_screening_and_synthesis/02_run_evals.py \
  --docs airports_health_impacts \
  --depth deep \
  --run-label baseline \
  --description "Baseline for the deep analysis depth. No change to the pipeline or the judge."
```

Replace `airports_health_impacts` with the desired briefing ID.

**Naming a run.** `--run-label` is required. The script builds the run name `<date>-<depth>-<label>`, for example `2026-11-05-deep-judge-v2`. The results folder, the S3 prefix and the Langfuse run all use this one name. The Langfuse experiment name is always `synthesis-coverage`.

- Use lower-case letters, digits and hyphens.
- Say what differs from the baseline (`judge-v2`, `select-top20`), not what you expect to find. Use `baseline` for a run with no change.
- Leave out the git commit, the judge model and the judge prompt hash. The script records them as metadata on the run.
- Two runs with the same label, depth and date share one name. In Langfuse the second run adds its items to the first, so choose a new label when the code has changed.

**Describing a run.** `--description` is optional but recommended. The text goes to the Langfuse run and into each `eval_results.json`. Write one to three sentences before the run:

- Why: the question that the run answers.
- Change: what differs, and from which earlier run (give its run name).
- Scope: which briefings, when it is not the full set.
- Caveat: anything that makes the numbers hard to compare, for example a changed ground truth.

Do not put results in the description. The scores are attached to the run.

[TODO: Document standard experiment configuration, including analysis depth, model versions and which briefings to include.]

### 3. Visualise results

```bash
uv run --project backend python \
  scripts/evals/post_screening_and_synthesis/plot_coverage.py \
  --run <run-directory>
```

This writes `results/runs/<run-directory>/coverage_ingested.html`, an interactive chart of strict and lenient coverage per briefing. Open it in a browser.

### To update ground truth

To add a briefing:

1. Download the dataset (step 1), so that your local copy of the test set is up to date.
2. Add a row for the briefing to `inputs/POST_test_set.csv`. The columns are `Doc ID`, `Type`, `Title`, `URL`, `Published` and `Research question`.
3. Save the briefing file as `inputs/briefings/<Doc ID>.pdf` (or `.html`).

Then run:

```bash
uv run --project backend python scripts/evals/post_screening_and_synthesis/00_update_ground_truth.py
```

Manually review the generated references and key facts, then upload the approved data. This command also copies your edited `inputs/POST_test_set.csv` and the new briefing files to S3:

```bash
uv run --project backend --env-file backend/.env \
  python scripts/evals/post_screening_and_synthesis/01_upload_to_langfuse.py --upload
```

## Outputs

Results are saved under:

`results/runs/<run-id>/<briefing-id>/`

| File | Contents |
|---|---|
| `report.md` | Generated Policy Atlas report |
| `facts.csv` | Ground-truth facts, judge verdicts and explanations |
| `corpus.csv` | Ingested references and processing status |
| `eval_results.json` | Coverage scores, run description, run metadata and costs |

Evaluation runs and model calls are also tracked in Langfuse.

## TODOs

* Use a different model family for the judge, e.g. an Anthropic model on Bedrock, so it does not share a family with the pipeline

* Detailed error analysis - which facts were not captured by the Policy Atlas synthesis?

* Inspect the performance of the LLM judge. Is it consistently labelling fully represented vs. partially represented etc?