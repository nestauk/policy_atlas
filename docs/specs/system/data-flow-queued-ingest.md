---
type: System contract
title: Data flow of the queued full-text ingest
description: What the queued full-text reading stage sends between the process that walks the run, the queue, the function, the document store and the publishers; what is kept where and for how long; which identifiers appear where. The input to the owner's DPIA addendum (task 057).
tags: [system, data-flow, privacy, dpia, ingest, queue, "057"]
timestamp: 2026-12-10
---

# Data flow: queued full-text ingest (task 057)

One page for the owner's Data Protection Impact Assessment (DPIA) addendum. It names the
services the full-text reading stage now uses, what data moves between them, where it is
kept and for how long, and which identifiers appear where. Written at the build (step 6) and moved from `docs/agentic-ops/` to the system specs on 2026-11-04 (it describes the app's data flow, not the development conventions);
the owner's DPIA addendum gates the merge (contract G7).

## What changed

Before task 057 the web server fetched and parsed every full-text document itself. Now, in
the cloud (`ingest_mode = queued`, staging first), the process that walks the run (a worker, or the API where runs are
walked inside it) puts one message per document on a queue and a function fetches, parses
and writes that document; that process embeds the text as documents land. On laptops and in tests (`ingest_mode =
in_process`) the same per-document code runs on threads inside the process that walks the run, so the data
never leaves the machine.

## Services and what each sees

| Service | Role | Data it handles | Kept for |
|---|---|---|---|
| Amazon SQS queue `policy-atlas-v3-ingest` | Holds one message per document until a function takes it | The message body only: `link_row_id` (a row id), `run_id` (a run id), `schema` (a version number). Each message also carries a **group id**: the id of the run the document is for (the run a person started, not one of its steps). The queue serves the groups fairly, so one run's documents do not wait behind another run's backlog. How many copies of the function run at once (the fetch cap) is a setting for each environment. No URL, no document text, no user identifier. Encrypted at rest with SQS-managed keys; transport is TLS only. | At most 4 days; normally seconds |
| Dead-letter queue `policy-atlas-v3-ingest-dlq` | Receives a message after its second failed attempt | The same three fields | 14 days |
| AWS Lambda function `policy-atlas-v3-ingest` | Fetches the document from the publisher, parses it, writes the text into the database | The document's bytes and parsed text, in memory only, for one invocation (at most 3 minutes); no bytes are kept after parsing (data-model rule "no original bytes retained") | Nothing persists in the function |
| Amazon Aurora (the existing database) | The document store | The parsed text (`source_snapshot`, `chunk`), the vectors (`chunk_embedding`), and the link from a task to its documents (`task_source_snapshot`) | As today; see the retention rule |
| AWS Secrets Manager | Gives the function the database connection string at start | The database secret only. The function holds no model-provider credential and no permission to call Amazon Bedrock. | n/a |
| Amazon CloudWatch Logs `/policy_atlas_v3/ingest` | The function's log | Structured JSON lines: message ids, the two row ids above, status and reason codes, timings, byte counts. Publisher URLs are redacted to their scheme, host and path (the query string, which is where access tokens would be, is dropped; the same redaction the web server applies today). No document text, no prompts. | 30 days |
| Publishers (the open web, as today) | The source of the documents | The function sends the same requests the web server sent before: the document URL, from the NAT instance's address. Same hosts, same data, from a new place (contract G1). | n/a |

Not used by the function: Amazon S3 (no bucket), any model provider. The network has an S3
gateway endpoint (a private route from the private subnets to Amazon S3, so traffic to S3 does
not pass through the NAT, network address translation, instances); the function reads and
writes no bucket through it.

## Identifiers

- The queue and the dead-letter queue carry two pseudonymous ids (a link-row id and a run
  id) and a schema number. Both ids are meaningless outside the database.
- The function reads the document's candidate URLs and its PubMed Central id from the
  database (the link row's envelope snapshot), never from the message.
- The shared document store row (`source_snapshot`) carries no task id, no user id and no
  run id: those live on the task's own link row (`ingested_by_run_id`, `fetched_from`). The
  shared row's `source_locator` is the address the bytes were fetched from by the first task
  that stored them (the final URL after redirects, query string included), as the column held
  before task 057; whether to drop the query string on the shared row is an open owner item
  from the task 057 review.
- Logs name message ids and the two row ids; a URL appears as its scheme, host and path only.
- The group id is a run id, as pseudonymous as the two ids in the body.
- The message carries no trace id of its own. The function looks up the run its step belongs
  to (the same run as the group id) and puts that run's trace id on its log lines, so they
  join the run's trace. The function writes no trace spans.
- Outside the function, the log lines that start and end a run carry an opaque user id: the
  sign-in service's subject id, never a name or an email address.

## Retention rule for the store

A full-text snapshot that no task links any more (no link row through either of its two
snapshot columns), that no citation quotes and that no extraction record names, is deleted
with its chunks and vectors once it is older than 90 days. A scheduled job runs the pruning
once a day; an operator can also run it by hand. It locks each candidate and re-checks for a
link inside the same transaction, so a link racing in cannot be orphaned.

## Where the rules live

- Contract: `docs/tasks/057-queued-ingest/contract.md` (N1, N2, N9, N11, N12, D3, D5, G1).
- Infrastructure as code: `infra/infra/components/ingest_worker.py` (queue, function, log
  group, alarms) with tests pinning every value; `infra/DEPLOYMENT.md` for the operator
  commands (dead-letter drain, `ingest_mode` per environment).
- Code: `backend/src/policy_atlas/ops/ingest_worker.py` (the function's handler),
  `evidence_search/sourcing/ingest_document.py` (the per-document function),
  `evidence_search/sourcing/ingest_queue.py` (the queue clients).
