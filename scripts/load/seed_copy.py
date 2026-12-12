#!/usr/bin/env python3
"""Fill the copy's database to production's size, so the load test meets tables of real size.

Run it from ``backend/`` with ``uv run python ../scripts/load/seed_copy.py --prefix P
--counts COUNTS.json``; ``DATABASE_URL`` must point at the copy's database.

In plain words: the counts file says how many rows production holds in each table
(``{"task": 150, "capability_run": 730, ...}``; a person reads them from production;
``seed_counts.example.json`` shows the shape, with assumed numbers). The script works
out the size of an average task from them (documents, walks, events, findings,
options, Theory of change boxes and links) and writes that many tasks of that size
in one transaction, with bulk SQL (``generate_series``) that keeps every foreign key
and check rule. Every seeded walk has ended, so no worker picks one up. Then it prints
the rows each table holds, to compare with the counts.

Seeded rows are marked: their ids come from ``--tag`` (a new one each run), their
owners are ``<prefix>-seed-user-N``, and their document addresses are on
``seed.invalid``. Removing the copy removes them; they never exist anywhere else.

Guard: it refuses unless the prefix is a load-test prefix and the database's name
starts with ``<prefix>_`` or its server's name with ``<prefix>-``.
"""

# ruff: noqa: T201, E501  (a script prints its report; the SQL keeps its long lines)
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guards import Refused, check_database, check_prefix  # noqa: E402

#: Tables the script fills; a counts file may name any of them.
TABLES = (
    "task", "plan", "evidence_scope", "capability_run", "runs", "source_snapshot",
    "task_source_snapshot", "artefact", "selection_result", "extraction_result",
    "grouping_result", "characterisation_result", "synthesis_result",
    "search_coverage_record", "source_classification_result", "source_appraisal_result",
    "source_tag", "source_extraction_record", "intervention_outcome_finding",
    "implementation_context_finding", "intervention_profile_record", "option",
    "option_relation", "toc_box", "toc_link", "toc_pathway", "toc_pathway_link",
    "toc_item_evidence", "event_log",
)

SQL = r"""
CREATE FUNCTION pg_temp.u(text) RETURNS uuid LANGUAGE sql IMMUTABLE AS $$ SELECT md5('{tag}-'||$1)::uuid $$;

CREATE TEMP TABLE sz AS
SELECT t, pg_temp.u('task-'||t) AS task_id,
  (ARRAY['evidence_search','options_scoping','theory_of_change'])[t%3+1] AS cap,
  {ndocs} AS ndocs, {nwalks} AS nwalks, {nev} AS nev, {niof} AS niof, {nicf} AS nicf,
  {nipr} AS nipr, {nopt} AS nopt, {nrel} AS nrel, {nbox} AS nbox, {nlink} AS nlink,
  {npath} AS npath, 5 AS plen, {ndoc_per_link} AS ndoc_per_link, 10 AS ndoc_per_scope
FROM generate_series(0, {tasks}-1) t;

-- filler text so heap rows have a realistic inline width (large JSON is TOASTed in production)
CREATE TEMP TABLE f AS SELECT repeat('lorem ipsum ', 25) AS x;

INSERT INTO task (task_id, created_at, name, question, status, updated_at, owner_user_id, visibility, is_public, capability)
SELECT task_id, now() - ({tasks}-t) * interval '1 day', 'Task '||t, 'Question '||t, 'active', now(), '{prefix}-seed-user-'||(t%20), 'private', false, cap FROM sz;

INSERT INTO plan (plan_id, task_id, version, status, payload, created_at, created_by, approved_at)
SELECT pg_temp.u('plan-'||t), task_id, 1, 'approved', '{{}}'::jsonb, now(), 'seed', now() FROM sz;

INSERT INTO evidence_scope (evidence_scope_id, task_id, intent, context, created_at, purpose, plan_id)
SELECT pg_temp.u('scope-'||t||'-'||s), task_id, 'intent '||s,
  CASE WHEN cap='options_scoping' AND s>0 THEN jsonb_build_object('option_id', pg_temp.u('opt-'||t||'-'||(s%nopt))) ELSE '{{}}'::jsonb END,
  now() - ({tasks}-t) * interval '1 day' + s * interval '1 minute',
  CASE cap WHEN 'evidence_search' THEN NULL WHEN 'options_scoping' THEN (CASE WHEN s=0 THEN 'longlist' ELSE 'targeted' END) ELSE 'toc' END,
  pg_temp.u('plan-'||t)
FROM sz, generate_series(0, nwalks-1) s;

INSERT INTO capability_run (capability_run_id, task_id, evidence_scope_id, capability, plan_id, plan_version, status, started_at, ended_at, parent_capability_run_id)
SELECT pg_temp.u('capr-'||t||'-'||w), task_id, pg_temp.u('scope-'||t||'-'||w), cap, pg_temp.u('plan-'||t), 1,
  CASE WHEN w%7=6 THEN 'degraded' ELSE 'succeeded' END,
  now() - ({tasks}-t) * interval '1 day' + w * interval '1 minute', now() - ({tasks}-t) * interval '1 day' + w * interval '2 minute',
  CASE WHEN cap='options_scoping' AND w>0 THEN pg_temp.u('capr-'||t||'-0') END
FROM sz, generate_series(0, nwalks-1) w ORDER BY t, w;

INSERT INTO runs (run_id, task_id, status, started_at, ended_at, capability_run_id)
SELECT pg_temp.u('run-'||t||'-'||w||'-'||r), task_id, 'succeeded',
  now() - ({tasks}-t) * interval '1 day' + (w*12+r) * interval '10 second', now(), pg_temp.u('capr-'||t||'-'||w)
FROM sz, generate_series(0, nwalks-1) w, generate_series(0, 11) r;

-- the shared document store: {nsnap} documents, which the tasks' documents point at in turn
INSERT INTO source_snapshot (source_snapshot_id, content_hash, text_basis, source_locator, metadata, created_at)
SELECT pg_temp.u('snap-'||s), md5('{tag}-snap-'||s), 'abstract', 'https://seed.invalid/doc/'||s,
  jsonb_build_object('title', 'Document '||s, 'abstract', (SELECT x FROM f)), now()
FROM generate_series(0, {nsnap}-1) s;

INSERT INTO task_source_snapshot (task_source_snapshot_id, task_id, source_snapshot_id, origin, run_id, ingested_at, full_text_status, ingested_by_run_id, card)
SELECT pg_temp.u('doc-'||t||'-'||d), task_id,
  pg_temp.u('snap-'||((t*ndocs+d) % {nsnap})),
  'search', pg_temp.u('run-'||t||'-0-1'), now(), 'not_attempted', pg_temp.u('run-'||t||'-0-1'), 'card '||d
FROM sz, generate_series(0, ndocs-1) d;

INSERT INTO artefact (artefact_id, task_id, title, created_at, summary, summary_status, capability_run_id)
SELECT pg_temp.u('art-'||t||'-'||w), task_id, 'Report '||w, now() - ({tasks}-t) * interval '1 day' + w * interval '1 minute',
  (SELECT x FROM f), 'verified', pg_temp.u('capr-'||t||'-'||w)
FROM sz, generate_series(0, nwalks-1) w WHERE cap <> 'theory_of_change';

INSERT INTO selection_result (selection_result_id, task_id, evidence_scope_id, run_id, strategy, budget, selection_provenance, selected, excluded, flags, created_at)
SELECT gen_random_uuid(), task_id, pg_temp.u('scope-'||t||'-'||w), pg_temp.u('run-'||t||'-'||w||'-5'), 'llm_rerank_v1', 30,
  jsonb_build_object('note', (SELECT x FROM f)), '[]'::jsonb, '[]'::jsonb, '{{}}'::jsonb, now()
FROM sz, generate_series(0, nwalks-1) w WHERE cap <> 'theory_of_change';

INSERT INTO extraction_result (extraction_result_id, task_id, evidence_scope_id, run_id, selection_run_id, extraction_provenance, docs, counts, flags, created_at)
SELECT gen_random_uuid(), task_id, pg_temp.u('scope-'||t||'-'||w), pg_temp.u('run-'||t||'-'||w||'-6'), pg_temp.u('run-'||t||'-'||w||'-5'),
  jsonb_build_object('note', (SELECT x FROM f)), '[]'::jsonb, '{{}}'::jsonb, '{{}}'::jsonb, now()
FROM sz, generate_series(0, nwalks-1) w WHERE cap <> 'theory_of_change';

INSERT INTO grouping_result (grouping_result_id, task_id, evidence_scope_id, run_id, extraction_run_id, grouping_provenance, groups, counts, flags, created_at)
SELECT gen_random_uuid(), task_id, pg_temp.u('scope-'||t||'-'||w), pg_temp.u('run-'||t||'-'||w||'-7'), pg_temp.u('run-'||t||'-'||w||'-6'),
  jsonb_build_object('note', (SELECT x FROM f)), '[]'::jsonb, '{{}}'::jsonb, '{{}}'::jsonb, now()
FROM sz, generate_series(0, nwalks-1) w WHERE cap <> 'theory_of_change';

INSERT INTO characterisation_result (characterisation_id, task_id, evidence_scope_id, run_id, grouping_provenance, coverage, themes, created_at)
SELECT gen_random_uuid(), task_id, pg_temp.u('scope-'||t||'-'||w), pg_temp.u('run-'||t||'-'||w||'-4'),
  jsonb_build_object('note', (SELECT x FROM f)), '{{}}'::jsonb, '{{"themes": []}}'::jsonb, now()
FROM sz, generate_series(0, nwalks-1) w WHERE cap <> 'theory_of_change';

INSERT INTO synthesis_result (synthesis_result_id, task_id, evidence_scope_id, run_id, characterisation_run_id, selection_run_id, extraction_run_id, grouping_run_id, artefact_id, synthesis_provenance, blocks, counts, flags, created_at)
SELECT gen_random_uuid(), task_id, pg_temp.u('scope-'||t||'-'||w), pg_temp.u('run-'||t||'-'||w||'-8'),
  pg_temp.u('run-'||t||'-'||w||'-4'), pg_temp.u('run-'||t||'-'||w||'-5'), pg_temp.u('run-'||t||'-'||w||'-6'), pg_temp.u('run-'||t||'-'||w||'-7'),
  pg_temp.u('art-'||t||'-'||w), jsonb_build_object('note', (SELECT x FROM f)), '[]'::jsonb, '{{}}'::jsonb, '{{}}'::jsonb, now()
FROM sz, generate_series(0, nwalks-1) w WHERE cap <> 'theory_of_change';

INSERT INTO search_coverage_record (search_coverage_record_id, evidence_scope_id, task_id, acquired_by_run_id, backends, scope_filters, stop_condition, adequacy_verdict, verdict_origin, created_at)
SELECT gen_random_uuid(), pg_temp.u('scope-'||t||'-'||w), task_id, pg_temp.u('run-'||t||'-'||w||'-1'),
  '["openalex"]'::jsonb, '{{}}'::jsonb, 'completed', 'adequate', 'model', now() + w * interval '1 second'
FROM sz, generate_series(0, nwalks-1) w;

-- labels: scope 0 covers every document; each later scope a slice of ndoc_per_scope documents
CREATE TEMP TABLE lbl AS
SELECT t, task_id, 0 AS s, d FROM sz, generate_series(0, ndocs-1) d
UNION ALL
SELECT t, task_id, s, (s*13 + j) % ndocs FROM sz, generate_series(1, nwalks-1) s, generate_series(0, ndoc_per_scope-1) j;

INSERT INTO source_classification_result (source_classification_result_id, evidence_scope_id, task_source_snapshot_id, task_id, classified_by_run_id, primary_evidence_type, classified_at)
SELECT gen_random_uuid(), pg_temp.u('scope-'||t||'-'||s), pg_temp.u('doc-'||t||'-'||d), task_id, pg_temp.u('run-'||t||'-'||s||'-2'),
  'Observational Research Studies', now() FROM lbl;

INSERT INTO source_appraisal_result (source_appraisal_result_id, evidence_scope_id, task_source_snapshot_id, task_id, appraised_by_run_id, quality_score, rubric_version, appraised_at, unrated)
SELECT gen_random_uuid(), pg_temp.u('scope-'||t||'-'||s), pg_temp.u('doc-'||t||'-'||d), task_id, pg_temp.u('run-'||t||'-'||s||'-3'),
  1 + d % 5, 'v1', now(), false FROM lbl;

INSERT INTO source_tag (source_tag_id, task_id, task_source_snapshot_id, tag, tag_type, asserted_by, created_by_run_id, created_at, theme_id)
SELECT gen_random_uuid(), task_id, pg_temp.u('doc-'||t||'-'||d),
  CASE WHEN k=0 THEN 'theme '||(d%10) ELSE 'rct' END,
  CASE WHEN k=0 THEN 'topic_theme' ELSE 'methodological_structural' END,
  'model', pg_temp.u('run-'||t||'-0-3'), now(),
  CASE WHEN k=0 THEN pg_temp.u('theme-'||t||'-'||(d%10)) END
FROM sz, generate_series(0, ndocs-1) d, generate_series(0, 1) k;

INSERT INTO source_extraction_record (extraction_record_id, task_id, source_snapshot_id, task_source_snapshot_id, extraction_fingerprint, status, basis, finding_count, run_id, created_at)
SELECT pg_temp.u('ser-'||t||'-'||d), task_id,
  pg_temp.u('snap-'||((t*ndocs+d) % {nsnap})),
  pg_temp.u('doc-'||t||'-'||d), 'fp1', 'extracted', 'full_text', 10, pg_temp.u('run-'||t||'-0-6'), now()
FROM sz, generate_series(0, ndocs-1) d WHERE cap <> 'theory_of_change';

INSERT INTO intervention_outcome_finding (finding_id, task_id, extraction_record_id, intervention, outcome, unit, comparator, effect_direction, estimate_level, study_design, stratum_qualifiers, statistics, field_coverage, grounding, created_at, setting)
SELECT gen_random_uuid(), task_id, pg_temp.u('ser-'||t||'-'||(k%ndocs)), 'Intervention '||(k%50), 'Outcome '||(k%30), 'pupils', 'usual practice',
  'increase', 'study', 'RCT', '[]'::jsonb, jsonb_build_object('note', (SELECT x FROM f)), '{{}}'::jsonb, '[]'::jsonb, now(), 'schools'
FROM sz, generate_series(0, niof-1) k WHERE cap <> 'theory_of_change';

INSERT INTO implementation_context_finding (finding_id, task_id, extraction_record_id, context_type, claim, intervention, outcome, unit, setting, field_coverage, grounding, created_at)
SELECT gen_random_uuid(), task_id, pg_temp.u('ser-'||t||'-'||(k%ndocs)), 'barrier', (SELECT x FROM f), 'Intervention '||(k%50), 'Outcome '||(k%30), 'pupils', 'schools',
  '{{}}'::jsonb, '[]'::jsonb, now()
FROM sz, generate_series(0, nicf-1) k WHERE cap <> 'theory_of_change';

INSERT INTO intervention_profile_record (record_id, task_id, extraction_record_id, intervention, role, design_features, components, outcome, unit, setting, field_coverage, grounding, created_at)
SELECT pg_temp.u('ipr-'||t||'-'||k), task_id, pg_temp.u('ser-'||t||'-'||(k%ndocs)), 'Intervention '||(k%50), 'evaluated',
  '[]'::jsonb, '[]'::jsonb, 'Outcome '||(k%30), 'pupils', 'schools', jsonb_build_object('note', (SELECT x FROM f)), '[]'::jsonb, now()
FROM sz, generate_series(0, nipr-1) k WHERE cap <> 'theory_of_change';

INSERT INTO option (option_id, task_id, name, description, design, outcomes, origin, secondary_lever_types, created_at, updated_at)
SELECT pg_temp.u('opt-'||t||'-'||k), task_id, 'Option '||k, (SELECT x FROM f), '{{}}'::jsonb, '[]'::jsonb, 'clustered', '[]'::jsonb, now(), now()
FROM sz, generate_series(0, nopt-1) k WHERE cap = 'options_scoping';

INSERT INTO option_relation (relation_id, task_id, from_option_id, to_option_id, kind, created_by, created_at)
SELECT gen_random_uuid(), task_id, pg_temp.u('opt-'||t||'-'||k), pg_temp.u('opt-'||t||'-'||((k+1)%nopt)),
  CASE WHEN k%2=0 THEN 'part_of' ELSE 'variant_of' END, 'seed', now() + k * interval '1 second'
FROM sz, generate_series(0, nrel-1) k WHERE cap = 'options_scoping';

INSERT INTO toc_box (box_id, task_id, layer, text, result_criteria, origin, created_at, updated_at)
SELECT pg_temp.u('box-'||t||'-'||k), task_id, 'output', 'Box '||k, '[]'::jsonb, 'drafted', now(), now()
FROM sz, generate_series(0, nbox-1) k WHERE cap = 'theory_of_change';

INSERT INTO toc_link (link_id, task_id, source_box_id, target_box_id, if_text, for_text, then_text, because_text, origin, created_at, updated_at)
SELECT pg_temp.u('link-'||t||'-'||k), task_id, pg_temp.u('box-'||t||'-'||(k%nbox)), pg_temp.u('box-'||t||'-'||((k+1+k/nbox)%nbox)),
  'if', 'for', 'then', 'because', 'drafted', now(), now()
FROM sz, generate_series(0, nlink-1) k WHERE cap = 'theory_of_change';

INSERT INTO toc_pathway (pathway_id, task_id, kind, status, label, origin, created_at, updated_at)
SELECT pg_temp.u('path-'||t||'-'||p), task_id, 'success', 'kept', 'Pathway '||p, 'drafted', now(), now()
FROM sz, generate_series(0, npath-1) p WHERE cap = 'theory_of_change';

INSERT INTO toc_pathway_link (pathway_id, task_id, position, link_id, created_at, updated_at)
SELECT pg_temp.u('path-'||t||'-'||p), task_id, pos, pg_temp.u('link-'||t||'-'||((p*plen+pos)%nlink)), now(), now()
FROM sz, generate_series(0, npath-1) p, generate_series(0, plen-1) pos WHERE cap = 'theory_of_change';

INSERT INTO toc_item_evidence (evidence_id, task_id, link_id, task_source_snapshot_id, capability_run_id, stance_elsewhere, stance_here, item_hash, created_at, updated_at, support, relevance, relevance_reason, status)
SELECT gen_random_uuid(), task_id, pg_temp.u('link-'||t||'-'||k), pg_temp.u('doc-'||t||'-'||((k*7+j)%ndocs)), pg_temp.u('capr-'||t||'-0'),
  'not_about', 'not_about', md5(k||'-'||j), now(), now(), 'not_about', j%4, (SELECT x FROM f), 'counted'
FROM sz, generate_series(0, nlink-1) k, generate_series(0, ndoc_per_link-1) j WHERE cap = 'theory_of_change';

INSERT INTO event_log (event_id, run_id, task_id, sequence, event_type, occurred_at, payload)
SELECT gen_random_uuid(),
  CASE WHEN k%50=49 THEN NULL ELSE pg_temp.u('run-'||t||'-'||((k%(nwalks*12))/12)||'-'||(k%12)) END,
  task_id, k+1,
  (ARRAY['run.started','component.started','component.completed','component.progress','component.progress',
         'source.acquired','source.acquired','source.screened','search.executed','component.progress'])[k%10+1],
  now() - ({tasks}-t) * interval '1 day' + k * interval '1 second',
  CASE WHEN k%10=2 THEN jsonb_build_object('component', 'acquire', 'acquired', 12, 'note', left((SELECT x FROM f), 150))
       ELSE jsonb_build_object('step', 'step '||(k%12), 'note', left((SELECT x FROM f), 150)) END
FROM sz, generate_series(0, nev-1) k;
"""


def sizes(counts: dict[str, int]) -> dict[str, int]:
    """The size of an average task, from production's row counts.

    Tasks are a third each Evidence search, Options scoping and Theory of change.

    Args:
        counts: Table name to rows; ``task`` is required.

    Returns:
        The values the SQL takes.

    Raises:
        Refused: ``task`` is missing or a table is unknown or negative.
    """
    unknown = set(counts) - set(TABLES)
    if unknown:
        raise Refused(f"the counts file names tables the seed does not fill: {sorted(unknown)}")
    if any(not isinstance(v, int) or v < 0 for v in counts.values()):
        raise Refused("every count must be a whole number, 0 or more")
    tasks = counts.get("task", 0)
    if tasks < 3:
        raise Refused("the counts file needs \"task\" of 3 or more")
    toc = tasks // 3
    options = (tasks + 1) // 3
    not_toc = tasks - toc

    def per(table: str, among: int, default: int, low: int = 1) -> int:
        if table not in counts or among == 0:
            return default
        return max(low, round(counts[table] / among))

    nlink = per("toc_link", toc, 20, 2)
    out = {
        "tasks": tasks,
        "nwalks": per("capability_run", tasks, 4),
        "ndocs": per("task_source_snapshot", tasks, 50),
        "nev": per("event_log", tasks, 4000),
        "niof": per("intervention_outcome_finding", not_toc, 200, 0),
        "nicf": per("implementation_context_finding", not_toc, 100, 0),
        "nipr": per("intervention_profile_record", not_toc, 100, 0),
        "nopt": per("option", options, 10, 2),
        "nrel": per("option_relation", options, 5, 0),
        "nbox": per("toc_box", toc, 15, 2),
        "nlink": nlink,
        "npath": per("toc_pathway", toc, 3),
        "ndoc_per_link": per("toc_item_evidence", toc * nlink, 10, 0),
    }
    out["nsnap"] = max(1, counts.get("source_snapshot", tasks * out["ndocs"]))
    return out


def seed(dsn: str, *, prefix: str, counts: dict[str, int], tag: str) -> dict[str, int]:
    """Write the rows in one transaction and return each table's row count after.

    Args:
        dsn: The copy's database (a plain ``postgresql://`` address).
        prefix: The checked prefix.
        counts: Production's row counts.
        tag: Makes this run's ids differ from an earlier run's.

    Returns:
        Table name to rows now held.
    """
    import psycopg

    statement = SQL.format(prefix=prefix, tag=tag, **sizes(counts))
    with psycopg.connect(dsn) as conn:
        conn.execute(statement)  # type: ignore[arg-type]
        conn.commit()
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("ANALYZE")
        return {
            table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # type: ignore[index]
            for table in TABLES
        }


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and seed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--prefix", required=True, help="the copy's name prefix")
    parser.add_argument("--counts", type=Path, required=True, help="production's row counts")
    parser.add_argument("--tag", default=f"seed{int(time.time())}", help="marks this run's ids")
    args = parser.parse_args(argv)
    prefix = check_prefix(args.prefix)
    url = os.environ.get("DATABASE_URL", "")
    check_database(url, prefix)
    counts: dict[str, Any] = json.loads(args.counts.read_text(encoding="utf-8"))
    counts = {k: v for k, v in counts.items() if not k.startswith("_")}
    held = seed(url.replace("+psycopg", ""), prefix=prefix, counts=counts, tag=args.tag)
    for table, rows in held.items():
        target = counts.get(table)
        print(f"{table:32} {rows:>12,}" + (f"   (counts file: {target:,})" if target else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
