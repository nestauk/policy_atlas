# Labs live checks: results

Route `bedrock`, 21 December 2026.

| Set | Round 1 (baseline) | Final |
|---|---|---|
| review_claims | 96% (26/27) | 100% (27/27) |
| review_judge | 94% (17/18) | 100% (18/18) |
| review_e2e | 75% (9/12) | 92% (11/12) |
| experts_grouping | 70% (7/10) | 100% (10/10) |
| experts_recall | 48% (12/25) | 80% (20/25) |
| experts_dossier | 94% (15/16) | 100% (16/16) |
| vfm_sketch | 100% (32/32) | 100% (32/32) |
| vfm_scale | 93% (28/30), see note | 100% (36/36) |
| vfm_figures | 100% (19/19) | 100% (19/19) |

## What the first round showed, and what changed

**Critical review**

- A search for the claim's own words finds papers that assert it. "Teaching to learning
  styles improves learning" came out *Supported*, against the reviews. Fix: a second
  OpenAlex search asks for reviews of the claim; the two lists are taken in turn.
- An OpenAlex abstract had the lowest quality weight, so most verdicts were "Not enough
  evidence". Fix: the claim check also reads the study type (review, trial, observational,
  other), and that sets the abstract's quality in the theory of change's weighing rule.
- 5 abstracts were too few (one claim had none with an abstract). Now 15 are asked for and up
  to 8 judged.
- The check missed a number mismatch (10,644 of 16,800 schools against "nine in ten"). The
  prompt now says to work the figure out before judging.
- A budget request ("requests £12m") was picked as a claim. The prompt now leaves out what
  the text itself asks for or plans.
- Remaining miss: the DARE claim comes out *Mixed*, not against. The abstracts found do
  disagree (a newer version of the programme has positive trials).

**Stakeholder mapping**

- "Margaret J. Snowling" and "Margaret Snowling" were two people. Fix: people are matched on
  surname and first name at one institution; an initial joins the one full name it fits.
- With no context task, a single search of 50 papers missed half the known researchers, and
  people with the same number of papers were ranked alphabetically. Fix: a search by meaning
  (50 papers) plus a keyword search (200 papers); authors are matched by OpenAlex id, so one
  person's papers from two institutions count together; ties keep the search order.
- Remaining misses: 5 of 25 named researchers are outside the first 30 (3 are found lower
  down).

**Value for money**

- Note on round 1: the check then allowed any benefit-cost ratio from 0.05. All six models
  were between 0.00 and 0.23, because the effect and the money value used different units.
  The check now also asks for a named outcome unit.
- Fix: the draft names one outcome unit ("a smoker who has quit") and the effect, its
  duration and its money value all use it. The draft now sees the question, keeps to its
  stated reach and budget, and is told to count value that comes later in life.
- Ratios are now between 0.26 and 2.7. They lean low: the draft is told to be cautious, and
  with no study figures every number is an assumption.

## Not tested

- A review or a map that reads a context task's sources (these runs used OpenAlex only).
- Whether a benefit-cost ratio matches a published appraisal.
- The Policy Agent.

# The harder round

Route `bedrock`, 21 December 2026. Fourteen new sets: a harder version of each first set, and
five new kinds (a review with a context task, dossier summaries, a published benefit-cost
ratio, and two for the Policy Agent). Run them with `run.py hard`.

| Set | First run | Final |
|---|---|---|
| review_claims_hard | 100% (35/35) | 100% (35/35) |
| review_judge_hard | 95% (19/20) | 95% (19/20) |
| review_e2e_hard | 89% (17/19) | 100% (19/19) |
| review_context | 0% (0/6) | 100% (6/6) |
| experts_grouping_hard | 67% (10/15) | 100% (15/15) |
| experts_recall_hard | 73% (36/49) | 82% (40/49) |
| experts_dossier_hard | 97% (34/35) | 100% (35/35) |
| experts_summary_hard | 100% (51/51), after a fix to the test | 100% (51/51) |
| vfm_sketch_hard | 95% (39/41) | 98% (40/41) |
| vfm_scale_hard | 96% (48/50) | 100% (50/50) |
| vfm_figures_hard | 90% (35/39) | 92% (36/39) |
| vfm_published | 20% (2/10) | 60% (6/10) |
| agent_task | 94% (16/17) | 100% (17/17) |
| agent_home | 83% (10/12) | 100% (12/12) |

The first nine sets in the same final run: review_claims 100%, review_judge 94%, review_e2e
83%, experts_grouping 100%, experts_recall 88%, experts_dossier 100%, vfm_sketch 100%,
vfm_scale 100%, vfm_figures 100%.

## What the harder round showed, and what changed

**Critical review**

- A claim stated as a negative got the wrong verdict. "E-cigarettes do not help smokers to
  quit" came out *Supported*: the judge wrote the right note for each paper ("found higher
  quit rates") and then marked it as support. Fix: for such a claim the judge names the
  positive statement it denies and judges that; the code turns the result round.
- With a context task, a claim its sources say nothing about got "Not enough evidence". The
  context search always returns its nearest passages, so OpenAlex was never asked. Fix: when
  no context passage bears on the claim, OpenAlex is searched as well.
- From the Codex review: several passages of one source counted as several documents (now
  one passage for each source); a source's title went into the prompt unchecked; a quote on a
  "not about" passage was marked verified without a check.
- Not stable: the learning-styles claim came out *Supported* in one of three runs (the other
  two: leaning against). The verdict is close to a threshold and one judgement flips it.

**Stakeholder mapping**

- The profile lookup searched by name even when the paper's own author id was known. Fix:
  the lookup takes the author id from the search, or reads it from one of the person's
  papers; the name search is the last resort and now needs the name to match.
- Names: "O'Connor" and "OConnor", "Smith Jr.", "Snowling, Margaret", "JE Dockrell" and "The
  University of ..." are now matched.
- A question in everyday words ("get back into work") missed the field's own papers. Fix: one
  small model call writes up to 3 search phrases in researchers' words, and each is searched.
- Limit of the recall sets: on cash transfers the map lists other well-known researchers
  (Handa, Peterman, Pega) in place of the four named in the set. The set counts that as a miss.

**Value for money**

- The drafted ratios were 3 to 10 times below the published ones (2 of 10 within 3 times).
  Cautious values multiplied together, and the outcome was valued too narrowly. Fix: the draft
  gives best estimates and puts the doubt in the range, counts every benefit of one outcome
  unit, and checks its own rough ratio. Now 6 of 10; the 4 misses are all still low (0.35 to
  0.91 against 2.3 to 3.5). The model's fixed chain has one outcome, so it cannot count a
  benefit that every participant gets during delivery (for example the work done in a
  Kickstart placement). That would need a second benefit line in the model.
- A figure in percentage points went in as 8.1, not 0.081, and the wider problem's size
  (4,200 rough sleepers) was taken as the reach (900 tenancies). Both fixed in the prompt.
- Still open: a value worked out from a risk ratio is right but marked as an assumption; a
  take-up figure was not used.

**Policy Agent**

- On the New page the agent refused to offer a value-for-money task without a theory of
  change, and offered an evidence search in place of a stakeholder map. Its prompt still
  described the old rules. Fixed.
- Inside a task it once started a critical review of a question. The prompt now says a
  question about the research is for an evidence search.

## Not tested

- A full run through the app and the database (the sets call the functions directly).
- The Policy Agent beyond its next step: no test follows a whole turn or checks that a
  write becomes a proposal against a real database.
- A context task's real passage search (the set stands in for it with fixed passages).

# Round 3: linked tasks, whole chats, a live chain and MCP

21 December 2026. MCP is the Model Context Protocol: the way an outside assistant such as
Claude Code calls Policy Atlas.

## What was built

- **A second benefit line in a drafted value model.** `direct_value` is what every
  participant gets from taking part itself (the work done in a subsidised job, a meal). It is 0
  for most options. The drafts use it as intended (Kickstart: about £4,200 a placement;
  training and advice: 0). No other value-for-money set moved. `vfm_published` is 7 of 10 in
  the final run (5 to 7 across runs; Kickstart now lands in range). The misses are drafts
  below 1.0 against published ratios above 2; the drafted numbers read as fair first guesses,
  so no more tuning was done against this set.
- **`task_summary`**, one read operation for any task: an evidence search's report, a scoping
  task's options, a theory of change's boxes and links, a review's verdicts, a value model's
  numbers and ratio. The Policy Agent and MCP clients use it to answer from earlier work and to
  carry a chosen option into the next task's question. A value-for-money draft gets the same
  text as context, for its sketch and for the numbers that have no study figure.
- **A task is its own first context.** A review or a map started on an evidence search reads
  that search's sources.
- **One project for each chat.** The first task a New-page chat offers makes a private
  project named after the chat; every later offer carries it. An offer can carry several
  context tasks. The chat page lists "Tasks from this chat".
- **Long results are shortened by their lists**, not cut mid-way, for the agent and for MCP.

## The new set

| Set | First run | Final |
|---|---|---|
| agent_sessions (6 whole chats, 36 checks) | 92% (33/36) | 100% (36/36) |

The three first-run misses were in the test (a "distractor" task that was in fact on the
subject, and a too-narrow list of words for "not finished"). The six chats: the full chain;
two evidence searches with one unfinished; entering mid-chain with old tasks; questions
about finished results; a second option beside the first; several asks with nothing in place.

## The live chain (real runs, local server)

One chat, as a policymaker, on rough sleeping. Every task below is real and sits in one
project. Cost: one standard evidence search, one theory of change with its check, one options
scoping (it built its baseline in 30 minutes and then waits for the person to review it;
the test did not drive its review steps, so no real options were produced), and a few pence
of Labs calls.

1. "Where do I start?": the agent offered an evidence search. It ran: 300 found, 244 relevant.
2. "What did it find, and what are our options?": the agent read the report, gave three
   lines from it, and offered options scoping with the search as context.
3. "I want to look at Housing First": a theory of change, with the option's description
   written into its question. Drafted, then checked (31 runs).
4. "Is it worth the money, for 500 places at £9,000?": value for money with the theory of
   change and the search as context. The draft took its effect from a study figure in the
   theory's check (88% against 47% housed) and said where each assumption came from. Ratio 0.86.
5. "Who should we talk to?": the agent first asked "researchers, or local stakeholders?".
   Then a map from both tasks' sources: 730 sources, 200 people, 20 core. The top names
   (Hwang, Tsemberis, Fitzpatrick, Aubry, Parsell, Mackie) are the field's known researchers.
6. "Check this line for the mayor's speech": a critical review, context sources first.
7. "Summarise where we are": the agent read all six tasks and reported each, with the caveat
   on the value model, and said the speech line should not be used as written.

Found by the live chain, and fixed:

- A theory of change counted as finished once drafted, while its evidence check still ran.
  The server then refused the next task (`link_source_unfinished`). "Finished" now means what
  the link rule means: the task's latest run ended with a result.
- "Housing First cuts rough sleeping to zero" came out *Supported* from six weak passages,
  none of which showed it. Now a claim is *Supported* only with at least one strong passage
  (else "leaning"), and the judge is told that a claim of a size or an absolute needs a passage
  that reports the size.

## MCP, tried with a separate Claude Code process

The server is the app itself with `POLICY_ATLAS_LABS=1` and `POLICY_ATLAS_LABS_MCP=1`, at
`/mcp`. A call with no token gets 401. Claude Code listed all 20 tools and ran three sessions:

- drafted a value model, appraised it, changed take-up (the change became a proposal, the
  model stayed as it was), and left a comment;
- ran a critical review and a stakeholder map and reported both;
- read the whole live chain through `task_summary` and checked it.

All calls worked. Claude Code, as a second reader, found these, all fixed:

- 182 of 200 people were "core" on a searched map. The bar now rises with the top score.
- A dossier's key works held a namesake's papers (OpenAlex merges some authors). Key works
  are now the person's best matches for the map's topic.
- One result was 287,000 characters, too long to read. See "long results" above.
- `list_tasks` called a finished value-for-money task unfinished (a model has no status).
- One researcher appeared twice (two institutions). Entries that the lookup finds to be one
  OpenAlex author are now merged.
- A sourced effect had no range (low = high). The draft must now give one.

Not fixed, by design or for the owner:

- MCP has no tool to create a task. A client can work only on tasks that exist.
- Claims about administrative counts ("nine in ten schools use the programme") get "Not
  enough evidence": OpenAlex abstracts do not hold such figures. This is the case for adding
  official sources (the Office for National Statistics, the Education Endowment Foundation).

## Tasks, projects and chats: what is recommended

Built (no database change): the chat's project id is kept in the chat's own data; the project
is an ordinary private project. The Tasks list, with Labs on, shows one row for each chat in
place of its tasks.

For the owner to decide (each needs a schema or contract change):

- A theory of change cannot take a context task (the create rule refuses it), so the chosen
  option travels in its question text. Allowing context links there would let the theory's
  check start from the search's sources.
- Nothing records which option was chosen. The `task_link.option_id` column exists and is
  unused; it could carry the choice.
- A proper mark for "this project is a chat's project" (a column), in place of the id kept in
  the chat's data.

## Final run of all 24 sets

review_claims 100%, review_judge 100%, review_e2e 83%, experts_grouping 100%, experts_recall
88%, experts_dossier 100%, vfm_sketch 100%, vfm_scale 100%, vfm_figures 100%,
review_claims_hard 100%, review_judge_hard 90%, review_e2e_hard 95%, review_context 100%,
experts_grouping_hard 100%, experts_recall_hard 80%, experts_dossier_hard 100%,
experts_summary_hard 100%, vfm_sketch_hard 98%, vfm_scale_hard 100%, vfm_figures_hard 95%,
vfm_published 70%, agent_task 100%, agent_home 100%, agent_sessions 100%.

No verdict pointed the wrong way. The claim check's time limit went from 30 to 60 seconds
(it timed out often, and once stopped a whole run); a claim whose check fails no longer fails
the whole review.

# Round 4: the four decisions, and the scoping steps

21 December 2026. The owner approved the four changes listed at the end of round 3.

## What changed

- **A theory of change takes context tasks.** The create rule now refuses context tasks only
  for an evidence search. A theory of change may start from any finished tasks, like the Labs
  kinds. Its planning turn (the Task Agent, before the draft) reads what those tasks found: a
  scoped option's description, an evidence report. Its evidence check still runs its own
  searches: the check reads only sources that its own searches found.
- **The chosen option is recorded.** New column `task_link.source_option_id` (the option, of
  the source scoping task, that the new task is about). `POST /tasks` takes `from_option_id`;
  an offer from the Policy Agent carries `option_id`. The value-for-money draft and the theory
  of change's planning see that option marked "the option this task is about", with the other
  options named only.
- **MCP can create a task.** `create_task` makes a critical review, a stakeholder map or a
  value-for-money task, with context tasks and an option, and starts its work. Other kinds
  need the Task Agent's plan step, so a person starts those in the app. `wait_for_run` waits up
  to 50 seconds for a run: a client that cannot pause used up 40 calls in a minute of polling.
- **A chat's project is marked on the project.** New column `project.chat_id`; the projects
  API returns it.
- **Labs tasks in the Tasks list** now show Running, Complete or Failed (new `labs_status`
  on a task row), not "Not started".
- **A review says when official statistics are needed.** Its last progress message counts
  the claims that state a figure and found not enough evidence, and says that Policy Atlas does
  not search official statistics yet.

One migration, `a4d1c7e92b56`, adds the two columns. Both are empty for every existing row.

## The options scoping "bug"

It was a wrong step in my test, not a fault in the product. A scoping run pauses after its
baseline and counts as active while paused. The app moves it on by answering the pending
check-in (`POST /tasks/{id}/check-ins/{check_in_id}/response` with `confirm_plan`); that ends
the baseline run and opens the longlist run, which writes the options. My test had called
`/plan/confirm-baseline`, which is for a later case and refuses while a run is active.

A scoping task has about four steps for the person: approve the plan; confirm the baseline;
review the shortlist and start the assessments; and, if wanted, ask for more or a rewrite.

## Live runs in this round (local server, real model and search calls)

- **The scoping, resumed the right way.** Answering the baseline check-in opened the longlist
  run; 31 minutes later the task had 25 options (Housing First, rapid rehousing, street
  outreach, and so on).
- **Picking a real option.** In the same chat: "Let's take the rapid rehousing option." The
  agent offered a theory of change with the scoping and the search as context and the
  option's id. The link recorded the option. The theory's planning took the intervention from
  the option's description and asked nothing. After its check (44 runs), the agent offered
  value for money from the theory, the scoping and the search, again with the option; the
  draft was about that option (ratio 1.24, every number an assumption with its reason).
- **Two evidence searches in one chat** (teenage vaping: drivers, and what works). The agent
  offered both at once; both ran. It then summarised each from its own report and offered
  options scoping and a stakeholder map, each from both searches. Both were created; the map
  read 191 sources from the two searches and named the field's known researchers (McNeill,
  Krishnan-Sarin, Halpern-Felsher). On one local server the second search waited 13 minutes
  in the queue behind the first.
- **MCP with the new tools.** Claude Code found a real option with `task_summary`, created a
  value-for-money task for it with `create_task` (two context tasks and the option), waited
  with `wait_for_run`, read the result and proposed a change: 7 calls, no errors. The task
  said which option it was about. An earlier session without `wait_for_run` ran out of its 40
  calls while polling.

Found in these runs and fixed: 86 of 200 people were "core" on a map from 191 sources (core
now needs half of the top score); a draft stated its own undiscounted ratio in a note (it is
told not to); the task summary now gives each result's revision, which a change needs.

Checks: 6,095 backend tests and 2,585 frontend tests pass; the simulated chats are 36 of 36.
