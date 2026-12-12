# Load-test tools

These scripts run the load test: many runs at once against a temporary copy of the
stack, to find how many runs one worker can hold and where the system bends. The
copy is built from the same CDK (Cloud Development Kit, the code that describes our
AWS resources) as staging, with a short **name prefix** (`name_prefix` in
`infra/pa_config.json`, for example `load`) in front of every resource name. Staging
and production have no prefix, and every script here that writes or deletes refuses
a name that does not carry it.

## The pieces

| File | What it does |
|---|---|
| `backend/src/policy_atlas/stubs/` | **Stubs that behave like the providers.** In stub mode (`PA_BACKEND_MODE=stub`) with `STUB_PROFILE` set, each model call waits as long as a real call of its step, reports real-sized token counts, and can fail as a provider fails. Searches return records pointing at our own test documents. Without `STUB_PROFILE` the stubs answer at once, as before. |
| `stub_profile.json` | **The profile**: for each kind of call, how long it takes and how many tokens it uses, as a list of quantiles (see below). Its `"source"` field says where each number came from. |
| `build_stub_profile.py` | Rebuilds the profile from real runs, and compares stub step times with real ones. |
| `make_stub_documents.py` | Writes the test documents to a folder, to copy into our own bucket. |
| `make_test_users.py` | Makes K test users in the copy's sign-in pool (Amazon Cognito), lifts their own run and task limits, and writes their sign-in tokens to a file outside the repository. |
| `seed_copy.py` | Fills the copy's database to production's size from a counts file. |
| `run_load.py` | **The load script**: answers the Task Agent until each plan is approved (it waits on the task's event stream for each turn to end before sending the next), starts runs, holds their event streams open, writes one CSV row for each run, and checks whether a step is "steady". |
| `remove_copy.py` | Prints, and with `--apply` runs, every step that removes the copy. |
| `guards.py` | The prefix checks the other scripts share. |

Run the Python scripts from `backend/` with `uv run python ../scripts/load/<script>`, so
they use the backend's own packages. `remove_copy.py` needs only Python and runs from
the repository root.

### Quantiles, in one paragraph

A list like `[[0, 0.4], [0.5, 1.1], [0.9, 3.8], [1, 13.3]]` reads: the fastest call
took 0.4 s, half took under 1.1 s, nine in ten under 3.8 s, the slowest 13.3 s. A
stub call draws a random point on that list and waits that long (straight lines
between the points), so stub calls spread out the way real ones do.

### The stub switches

Set on the copy's backend and worker (environment variables, read when a process
starts; a bad value stops the start with a message naming it):

| Variable | Meaning |
|---|---|
| `STUB_PROFILE` | Path to the profile. Unset: the stubs answer at once. |
| `STUB_FAULT_THROTTLE_RATE` | Share of model calls refused for the provider's rate limit (HTTP 429, "too many requests"); half carry a `Retry-After` header. `0.05` is one in twenty. |
| `STUB_FAULT_TIMEOUT_RATE` | Share of model calls that hang until the step's timeout and fail. |
| `STUB_FAULT_SLOW_FACTOR` | Multiplies every wait; `2` makes everything twice as slow. |
| `STUB_DOCUMENT_COUNT` | Use only the first N of the 200 test documents (a smaller corpus for a quick run). |
| `STUB_SEED` | A whole number: the same draws on every start. |
| `STUB_DOCUMENTS` | Where test documents come from: unset, made in memory; a folder; or `s3://bucket/prefix`, our own bucket. Never another website. |

The faults are the provider's own error types and go through the app's one retry
layer, so a stub throttle is waited out and retried exactly as a real one.

**Why stub runs cannot spoil real data.** Stored documents are shared between
tasks, keyed by a fingerprint of their bytes (ADR 0043). Every test document carries
a marker line no real document has, so no test document can share a stored copy, or
its stored vectors, with a real one. The fetcher refuses a file without the marker.

## The live check, one command for each step

The steps are those of the plan's live check runbook (§ 8). `$P` is the copy's
prefix, `$ENV` its environment name in the infra config, and `$API` its API address.

1. **Build the copy** with the deploy script (outside these tools).
2. **Seed the database** (through the database tunnel to the copy's cluster,
   `DATABASE_URL` pointing at `localhost`; the scripts check the server is the copy's):
   `uv run python ../scripts/load/seed_copy.py --prefix $P --counts counts.json`
3. **Real runs** (backend in live mode): two or three Evidence searches, one Options
   scoping task, one Theory of change check, by hand. Then rebuild the profile from
   them:
   `uv run python ../scripts/load/build_stub_profile.py steps --since <start of the real runs> --out real-steps.json`
   and, with a Langfuse export of the same runs,
   `uv run python ../scripts/load/build_stub_profile.py langfuse export.jsonl --out stub_profile.json`
4. **Test documents and users, then stub mode.**
   `uv run python ../scripts/load/make_stub_documents.py /tmp/stub-docs` then
   `aws s3 sync /tmp/stub-docs s3://<documents bucket>/stub/`;
   `uv run python ../scripts/load/make_test_users.py --prefix $P --count 40 --pool-id <pool id>`;
   redeploy the copy with `PA_BACKEND_MODE=stub`, `STUB_PROFILE` and
   `STUB_DOCUMENTS=s3://<documents bucket>/stub`. Then one load step at a time:
   `uv run python ../scripts/load/run_load.py run --base-url $API --tokens ~/.policy_atlas_load/tokens.json --hold 5 --minutes 30 --out step-05.csv`
   and for each next step `--hold 10 ... --out step-10.csv --previous step-05.csv`
   (it prints the steady check at the end). Check the stubs against the real runs:
   `uv run python ../scripts/load/build_stub_profile.py steps --since <start of the stub step> --out stub-steps.json`
   then `... build_stub_profile.py compare real-steps.json stub-steps.json`.
5. **At 20 runs, one event at a time** (a deploy, a killed worker, faults on):
   `run_load.py run ... --hold 20 --minutes 30 --out event-<name>.csv` while the event
   happens. For faults, redeploy with `STUB_FAULT_THROTTLE_RATE=0.05` and
   `STUB_FAULT_TIMEOUT_RATE=0.01`.
6. **Two five-option assessments at once**: by hand, as the plan says.
7. **Remove the copy**: first read the steps,
   `python3 scripts/load/remove_copy.py --env-name $ENV --prefix $P --documents-bucket <documents bucket>`,
   then run them with `--apply`.

Other load shapes: `--runs N` starts N runs at once and waits for them; `--ramp A B
--minutes M` goes from A runs at once to B over M minutes. `--mix es=80,os=10,toc=10`
sets the share of each capability (the default). `run_load.py steady step-10.csv
step-05.csv` repeats the steady check for two files.

## The CSV, one row for each run

| Column | Meaning |
|---|---|
| `capability` | `evidence_search`, `options_scoping` or `theory_of_change` |
| `user` | The test user's label (never the token) |
| `task_id`, `run_id` | The task the script made, and its first walk |
| `start_accepted_at` | When Start answered (UTC) |
| `queue_wait_s` | Seconds the run waited for a worker (`first_claimed_at - started_at`) |
| `time_to_first_event_s` | Seconds from Start's answer to the first progress frame on the event stream, as the browser would see it |
| `wall_time_s` | Seconds from Start's answer to the end of the run. An Options scoping run confirms its baseline and ends with its longlist; a Theory of change run ends with the check that follows its draft |
| `outcome` | `succeeded`, `degraded` (finished with a part missing), `failed`, `aborted`, `timeout` (still going after `--run-timeout-minutes`), `start_refused` (Start answered with an error, for example a full queue) or `error` (the script could not drive the run, for example a Task Agent turn ended in `agent_turn.failed`) |
| `error` | A short reason, when there is one |
| `resumes` | `run.resumed` frames seen: times a worker picked the run up again after losing it |
| `reconnects` | Times the event stream dropped and was opened again |

**Steady** (the contract's term): over the last 10 minutes of a step, the 95th
percentile of queue wait and of time to first event are each within 20% of the step
before, and under 1% of runs failed. Failed here means `failed`, `aborted`,
`timeout`, `start_refused` or `error`; the counts are printed so a person can judge
whether a failure was caused by load.

## What a person must supply before the live check

- **Counts file**: production's row count for each table (`SELECT count(*)`), in the
  shape of `seed_counts.example.json`. That file's numbers are **assumed**, not
  production's.
- **Sign-in pool**: the copy's pool id. The copy's config needs `sign_in.mfa` set to
  `off`, and its app client must allow `ALLOW_ADMIN_USER_PASSWORD_AUTH`, or a script
  cannot sign in.
- **Database name**: the seed and user scripts accept a database only if its name
  starts with `<prefix>_`, or its server's name with the copy's cluster name,
  `<prefix>-policy-atlas-v3-db-cluster`. Through the database tunnel the server is
  `localhost`, so the scripts ask the server which Aurora instance it is
  (`SELECT aurora_db_instance_identifier()`); the answer must start with
  `<prefix>-`. A server that cannot answer is refused. The prefix may not be
  `policy` or `pa`, the first words of the real names.
- **Documents bucket**: a bucket whose name carries the prefix, readable by the
  copy's ingest function over HTTPS (through the network's S3 endpoint).
- **The profile**: most numbers in `stub_profile.json` are placeholders (its
  `"source"` says which). Replace them from the real runs of step 3.

## What this test cannot prove

The contract lists what a stubbed load test cannot show:

- provider throttles and quotas at load (the stubs throttle only when told to);
- the cap on document fetches against the NAT (the network address translation
  gateway; test documents come through the S3 endpoint instead);
- the processor cost of real answers;
- the spend of a step that runs twice;
- any change in the quality of answers.

From the plan (§ 8): it also cannot show production's 30-minute drain (the copy uses
5 minutes) or real users' timing. Stub answers are the stubs' own short answers: the
token counts are real-sized, the text is not. The real runs of step 3 cover what they
can of these; `verification.md` lists what stays unproven.
