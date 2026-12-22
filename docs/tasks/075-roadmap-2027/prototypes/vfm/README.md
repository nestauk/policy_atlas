# Value for money (VfM) prototype

A throwaway prototype for the planned "Value for money" capability. **A value model is a
theory of change (ToC) with numbers**: a separate file, built from a ToC snapshot, whose
parameters and steps point at ToC boxes and links. So the explorer can draw the model in
ToC layers and show the computed number inside each box.

**Some numbers come from publications, the rest are our assumptions.** Each sourced parameter
carries the publication, its link and a word-for-word quote (found on 2026-12-21; the EEF and
NFER sites refused automated access, so some quotes were read from PDF copies and a few from
text extracted from web pages: check them by eye before relying on them). Each assumed
parameter says why we chose its value. The research notes are not kept in the repository.

## Run it

```sh
python3 -m unittest test_engine   # 5 tests
python3 export.py                 # writes golden.json (Python results for every model + the package)
python3 build_explorer.py         # writes explorer.html (template + engine.js + golden.json inlined)
node engine.js                    # optional: re-runs golden.json in JavaScript, prints parity
open explorer.html
```

You need only Python 3 (standard library) and, for the optional parity check, node. When
the page loads it re-runs every model in JavaScript, compares the results with
`golden.json`, and shows a badge reading "Matches Python engine: N/N checks". The
tolerance is 1e-9, relative.

## Files

| File | What it is |
|---|---|
| `models/*.json` | The three example options for one problem (fewer children start school behind in early language): A oral language programme in reception (like NELI), B health-visitor home learning support, C extra funded nursery hours |
| `appraisal.json` | Shared settings: price year, appraisal period (10 years), discount schedule (3.00% for years 0–30, 2.50% for years 31–75) and the 2% a year uprating of health effects. Both are quoted from the Green Book discount rate review 2026 and marked "check before use" |
| `engine.py` | The Python engine: formula grammar, `evaluate`, `appraise`, `waterfall`, `tornado`, `simulate`, `switching`, `package`, `check`, `report` |
| `engine.js` | The same engine in JavaScript (no `eval`), used by the page and by `node engine.js` |
| `export.py` | Writes `golden.json` |
| `build_explorer.py`, `explorer_template.html` | Build `explorer.html` |
| `test_engine.py` | A hand-computed model (exact NPSV and BCR, health uprating), grammar rejection, random-number reproducibility, and a check that package overlap never goes over the base |

## Model format

```jsonc
{
  "id", "title", "plain",
  "toc_ref": {"task_id", "revision"},
  "toc": {"boxes": [{"id", "layer", "text"}], "links": [{"id", "from", "to", "text"}]},
  // layer: input | output | outcome_short | outcome_long | impact
  "channel": {"id", "base", "basis"},   // shared outcome pool, used for packages
  "parameters": [{"id", "label", "value", "low", "high", "unit",
                  "kind": "effect|delivery|additionality|cost|value|scale|choice",
                  "evidence": "sourced|assumed", "source": {"title", "url", "quote"} | null,
                  "assumption": "reason" | null, "toc": {"box": id} | {"link": id} | null,
                  "neutral": 1}],      // optional; used by the waterfall (default 1 delivery, 0 additionality)
  "steps": [{"id", "label", "formula", "unit", "toc"}],   // run in order; may use parameters and earlier steps
  "streams": [{"step", "type": "cost|benefit", "who": "public|private|individuals",
               "profile": "one_off|annual", "start_year", "end_year", "health": false}],
  "headline": "step id"
}
```

**Formulas** may use numbers, names, `+ - * / **`, unary minus, brackets, and the functions
`min`, `max`, `abs`, `exp`, `log`, `sqrt` and `clip(x, lo, hi)`. Anything else is rejected
with an error: Python checks against an `ast` whitelist, and JavaScript uses a small
hand-written parser.

**What the engine computes**
- **Appraisal.** A one-off stream counts in its start year. An annual stream counts from
  its start year to its end year, cut off at the end of the appraisal period. The discount
  factor compounds year by year from the schedule, and year 0 is not discounted. Health
  benefits are multiplied by 1.02^t. The outputs are present values (PV) of costs and
  benefits, NPSV (net present social value: PV benefits minus PV costs), BCR (benefit-cost
  ratio: PV benefits ÷ PV costs) and PV split by who pays or gains.
- **Waterfall.** Every delivery and additionality parameter starts at its neutral value.
  Each one is then switched to its central value, one at a time, and the headline figure
  is recorded after each switch.
- **Tornado.** NPSV with each parameter at its low and at its high value, all others
  central. Sorted by swing (the gap between the two).
- **Simulation.** 2,000 draws. Each parameter is drawn from a triangular distribution
  (low, central, high), independently of the others. The random numbers come from
  mulberry32, a small generator that gives identical draws in Python and JavaScript. Design
  choices (`kind: choice`) are held at their value. The outputs are the 10th, 50th and
  90th percentiles (p10/p50/p90) of NPSV, BCR and the headline, plus the share of draws in
  which NPSV is above 0.
- **Switching value.** The value of one parameter at which NPSV = 0. Found by bisection
  (repeatedly halving the range) over 0 to 10 × its high value, or "none in range".
- **Package.** Merges the options into one model, with ids prefixed by the option id, so
  every function above works on it too. Costs add. Options that share a channel combine on
  a shrinking pool: `base * (1 - prod(1 - e_i / base))`. Each option's benefits are then
  scaled by the combined effect ÷ the sum of the separate effects.

## What is skipped (and when to add it)

- **Interaction between options.** The model handles multiplicative overlap only, so a
  child who gets two kinds of help gains no extra boost. Add sourced interaction factors
  when evidence exists (marked `ponytail:` in `package`).
- **Correlated uncertainty.** Draws are independent. For example, the effect size and its
  conversion to "children reaching the expected level" probably move together. Add
  correlations if the ranges matter for a decision.
- **Shared parameter registry.** Each model carries its own copy of the shared figures:
  the year group, the lifetime value per child, and the conversion from standard
  deviations (SD) to children reaching the expected level. Add a registry once more than a
  few models share figures.
- **Effects building up and fading.** Each option's lifetime value is booked in the year
  its cohort reaches age 5, as one figure. The model does not show the effect building up
  over time or fading out, and it does not trace value over a child's life course.
- **Optimism bias, the 76–125 year discount band, price-year conversion, the Five Case
  Model and distributional weights** (weighting gains to poorer groups more) are not
  modelled.
- **The ToC link.** It is a static `toc` block plus `toc_ref`. Nothing yet syncs a model
  with a live Policy Atlas ToC or flags it when the ToC changes.
- **"Cost per extra child".** The Compare tab works this out in the page only (it is not
  part of the engine or `golden.json`): PV costs ÷ extra children over the period, not
  discounted.
