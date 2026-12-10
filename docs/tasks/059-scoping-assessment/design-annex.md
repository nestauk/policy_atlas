# Design annex: 059-scoping-assessment

The lead's script for the screens of task 059: every state, transition and line of copy the
build must produce. The contract cites this file by version; looks live here, not in the
contract. Owner feedback rounds edit this file first, then the mock or the app.

> **Version:** 6 · Direction settled by the owner 2026-11-30 (refinement continues in the build) · Mock v5: https://claude.ai/artifact/2BMs5jkRcvC1X3t4T5UPGX (built from version 6) · Mock v4: https://claude.ai/artifact/CeceB7msMziSkmfCgdvKEQ · Mock v3: https://claude.ai/artifact/JVLaXXWYoDq1y2p1dFwgTV · Mock v2: https://claude.ai/artifact/AT8sfHWeaXvbZ6xVcMQjNF · Frozen: _not yet_ · Polish rounds: _log below_

## Rules for this slice

- The baseline, an assessment and the report read as reports: prose first, a table only
  where rows are compared.
- No eyebrow text, no pills, no label that restates what the page already shows.
- No countdown and no percent bar. A count is shown only where the total is known.
- Words for status, certainty and size are defined once under `ui/brand` and imported.
- A sourced sentence carries its citation. A sentence with no citation is the model's own
  reasoning. Nothing else marks it: no label in the prose and no line of text that explains
  the rule. So the writer cites sentence by sentence, never a whole paragraph at once.
- The baseline, an assessment and the report share the Evidence search report's structure:
  "Key findings" first; each later section can be closed, and a closed section shows its
  one or two sentence summary.
- A flagged claim stays visible with its flag. Nothing is hidden.
- No pause during the assessment run. Pages open as they finish.
- Reduced motion is honoured.

## Fixed example data

Real output of the feasibility rounds, under `research/feasibility/` (gitignored). Two
example tasks, because no single question has every part at full depth yet.

- **Task A, "What interventions could reduce childhood obesity?", the United Kingdom.**
  Baseline: `r12b/obesity/baseline.json`. Longlist statuses: `r11/in-place/arm-b.json` (25
  options). Used for the baseline and longlist scenes.
- **Task B, "How can the UK cut carbon emissions from home heating?", the United Kingdom.**
  Pages: `r12/a/heating/ban-on-fossil-fuel-boilers-in-new-and-re-top.json` (in depth) and
  `r11/heating/assessments/minimum-energy-efficiency-standards-at-t.json`. Report:
  `r11/heating/report/report.json`. Used for the assessment, run and report scenes.
- **An untried option, for the side-by-side scene:** `r12/b/licensing-top.json` (licensing
  of the most advanced AI models).

The evidence-balance chart has no real data yet. The mock uses made-up placements for two
outcomes of the boiler ban and says so in the scene caption.

## Surfaces and states

### Baseline

- **At rest:** the baseline as a report. Title: the question. Under it one line: "Current
  policy and where things stand, at {date}." Sections in the order of contract BL5, with a
  list of sections to jump to. "What is in place" holds the measures, grouped by what they
  act on (the baseline's own drivers). A group is one line when closed: its name and "{n}
  measures". Open, it is a table: Measure · Applies in · Since; opening a row shows "Responsible body" and "Sources" (the documents). Measures of the home government and of the whole Where come
  first in a group. Measures of single councils or places sit together in a last group,
  "Local measures", closed at first. The groups sit under the plain heading "Measures in force". "What is already changing" is built from the same stored list, not from a table the writer writes: the changes are grouped by where they stand ("Announced" · "Being consulted on" · "Delayed or paused" · "Dropped"), each group one line when closed with its count ("{n} changes", "1 change"), soonest date first inside a group. A date the documents do not give reads "Not confirmed"; hover: "The documents do not give a date for it." Open, a row is: Change · Applies in · When; opening it shows "Responsible body", "Sources" and one sentence on what it would change. The edit icon works here as in "Measures in force". "Trend if
  nothing changes" ends with a short list headed "What this trend assumes"; each item has a
  second line that starts "It would be wrong if".
- **A date that is not confirmed:** the cell reads "Not confirmed". Hover or focus: "The
  documents give a planned date of {date} and do not show that it started.", or with no
  planned date: "The documents do not show when it started."
- **Correct a measure:** while the baseline check-in is open, and only then, each row has
  an edit icon (a pencil; its name for screen readers is "Edit this measure"). After the
  check-in is answered the icon, "Add a measure" and "Remove this measure" are gone. It opens the row for edit: State (In
  force · Announced · Consulted on · Paused or delayed · Ended · Not clear), Since, Applies
  in. Buttons: "Save" and "Cancel". Below the table: "Add a measure". In an open row:
  "Remove this measure".
- **After a correction:** the row shows "Changed by you" in its last cell. Hover or focus:
  "Was: {old value}." A removed measure stays as a struck-through row with "Removed by
  you"; hover: "Was: {old state}." A measure changed to "Announced", "Consulted on"
  or "Paused or delayed" moves to "What is already changing" with "Changed by you". One
  changed to "Ended" or "Not clear" stays as a struck-through row with "Changed by you";
  hover: "Was: In force." Under the table, when any row is changed: "Your changes are used in
  the longlist and in every assessment."
- **Check-in card:** heading as built, "Does the plan still look right now you have the
  baseline?". It shows the plan settings as built. It shows nothing from the baseline text.
- **Basis line** at the foot: "{n} documents read: {a} in full, {b} as abstract only."
- **Never:** a "Key assumption" section; a measure removed without a trace.

### Longlist card

- **At rest:** after the option's description, one status line and one line on what is new.
  - `in_place`: "In place in {where} since {date}." Without a date: "In place in {where}."
  - `in_place_in_part`: "In place in part: {phrase}." The phrase is written by the status
    step, at most 12 words, and names what exists and where.
  - `announced`: "Announced for {where}: {what, date}."
  - `ended`: "Was in place in {where} until {date}."
  - `none_found`: "No existing measure found."
  - Second line, when the status is not `none_found`: "Would be new: {sentence}."
  - Third line, when other nations have it: "Also in place in {nations}."
- **Group:** options that are `in_place` sit in a group at the foot of the list, headed
  "Already in place here", closed at first, with its count. An option in it can still be
  shortlisted.
- **Never:** a status shown as a verdict on the option's worth.

### Shortlist and the Assess action

- **Before a run:** button "Assess these {n}".
- **During a run:** the button is off and reads "Assessing". The progress card is above the
  list.
- **After a run, nothing new on the shortlist:** no button. Each shortlisted option reads
  "Assessed" with "Read the assessment".
- **After a run, {m} options without an assessment:** button "Assess {m} more".
- **More than ten on the shortlist:** the Assess button is off, with one line beside it:
  "You can assess up to 10 options. Take {k} off the shortlist." An option taken off keeps
  its assessment; its card reads "Assessed" with "Read the assessment".
- **A failed option:** "The assessment did not finish: {reason}." The reason is in plain
  words, for example "the page was too long to write in one go". It counts in "Assess {m}
  more".

### Progress card

- **At rest during a run:** heading "Assessing {n} options". One line for each option: its
  name and its state in words: "Waiting" · "Searching" · "Reading {k} documents" ·
  "Analysing" · "Writing" · "Ready" · "Did not finish". "Ready" is a link to the page. Last
  line: "Report" with "Waiting for the options" · "Writing" · "Ready".
- **When all are done:** the option lines go and the card reads "{n} options assessed. The report is ready." with
  "Open the report". When one failed: "{k} of {n} options assessed. One did not finish."
- **Never:** a percent, a time estimate, a pause.

### Assessment page (the option card, open)

- **Top:** the option's name; the headline sentence; the ratings line with six entries:
  Potential impact · How sure · Tried · In {where} now · Cost · Main condition. Each entry
  is the label and at most eight words.
- **Section names follow the evidence.** When the option itself has been brought in
  somewhere: "Where it has been tried". When it has not: "Comparable policies", and the
  first sentence says that the option itself has not been tried. When both exist: "Where
  it has been tried", with "Comparable policies" as a part inside it. The next section is
  "What the evidence shows" in every case. The rating label is "Tried" in every case; its words carry the answer.
- **Body:** Key findings, then the sections of contract B12 with a list of sections to jump to.
  Tables as the page gives them ("Where it has been tried" or "Comparable policies", "Would it work in {where}",
  "What it would take").
- **The chain** (in "How it is meant to work"): the option's early theory of change, stacked
  top to bottom, with the Theory of change canvas's own boxes and codes: the option first,
  then each step, to the final outcome, the layer named beside each box. Nothing is hidden
  behind a click. Beside each step, in plain text: one sentence on what is known about that
  step and how sure, in the analyst's words, and the link "Evidence for this step", which
  goes to that step's paragraph in "What the evidence shows". The link that is the leap
  carries the canvas's warning triangle, and its sentence says why it is the leap.
  Connections are plain lines: no verdict tones and no line key, because checking each
  connection is the Theory of change capability's work. Conditions are a list under the
  chain, headed "Conditions": each condition, then its state in the Where. The chain holds
  only the steps that lead to the final outcome; side effects are not steps. It is
  read-only here.
- **Evidence balance** sits in "What the evidence shows", in the paragraph of the step it
  belongs to, always visible.
- **Citation:** a small marker after a sourced sentence. Open: the document's card, year and
  publisher, the quoted lines, and "Open the document".
- **Own sentence:** plain, with no citation and no other mark.
- **Flagged claim:** the sentence keeps its place with a mark. Open: "We could not confirm
  this in the cited document." A number that was not found: "This figure was not found in
  the cited lines."
- **Evidence balance, the plot:** the same plot that Theory of change shows for a link
  (the BEAM plot), from the one shared component, with the analyst's words beside it. When
  the two differ: one sentence that starts "The count differs from our judgement because".
- **Your preferences:** in the header under the ratings, only when there are checks: the label
  "Your preferences", then one line for each: the preference, then "Met", "Not met" or
  "Cannot tell", then the reason. Not in the contents and never folded.
- **Basis line** at the foot: "{n} documents: {a} read in full, {b} as abstract only.
  {s} searches." With "What we searched for", which opens the search plan by lane: "Effects" ·
  "Schemes" · "In {where}" · "Delivery" · "The case against" · "Related schemes".
- **Download:** the built menu, with "PDF" and "Markdown".
- **Never:** a score, a traffic light for the option as a whole, a recommendation.

### Report tab

- **Before any assessment:** as built.
- **At rest:** the report as a report. Under the title, the scope in one or two sentences:
  the options compared and how many other longlist options were not assessed (at most 40
  words). Then Key
  findings, then the sections of contract R1, with the headings of an options paper.
  "Background: current policy" ends with "Read the full baseline".
  "Comparison of options" is a table with a row for each option, "Current policy continues"
  first, and five columns: Potential impact · Strength of evidence · Cost · Deliverability
  and timescale · Main risk. It must read well with ten options. An option's name
  in the table opens its assessment.
- **Out of date:** a line above the title: "This report covers {names}. Your shortlist has
  changed since." Then "Assess {m} more" when an option has no assessment, or "Rewrite the
  report" when all have one.
- **One option assessed:** no report. The tab reads "A report compares two or more assessed
  options." with "Read the assessment of {name}".
- **Every option acts on one driver:** the report's own sentence says so; no extra banner.
- **Never:** a sort control, a rank column, a total.

## Scenes (mock)

1. **Baseline** (Task A): the whole baseline at rest, measures table in view.
2. **Correct a measure:** a row open for edit, then saved with "Changed by you".
3. **Longlist with status** (Task A): cards showing each status as text lines, and the
   "Already in place here" group open.
4. **The run** (Task B): the progress card at three moments: early, one page ready, done.
5. **Assessment page** (Task B, boiler ban, in depth), with a section closed to show its
   summary. Ratings line in words only.
6. **Evidence balance** in "What happened", with made-up placements, on and off.
7. **Tried and untried side by side:** the boiler ban page and the AI licensing page, top of
   page and "Where it has been tried" beside "Comparable policies", to check that an untried option reads as fairly.
8. **Report** (Task B, the report of round 13b).
9. **Report out of date**, and a **failed option** on the shortlist.

## Owner rulings

- 2026-11-18, 2026-11-23: the option card grows and holds the assessment; the page reads
  like a report; the comparison lives only in the report; one progress card; no pause.
- 2026-11-26: general knowledge is marked by the screen like a citation, not by a label in
  the prose; ratings in plain words; the mock must show rated cards and table density.
- 2026-11-30, on mock v2: "Key findings" replaces "Summary", and closed sections show a
  summary, as in the Evidence search report; no line that explains unsourced sentences; the
  evidence balance uses the Theory of change BEAM plot; the measures table must not be one
  long table; the report's "Options not assessed" section is dropped (lead's proposal, a
  scope line replaces it); the report's headings are those of an options paper; the
  comparison table keeps options as rows and five columns, and is not widened.
- 2026-11-30: the assessment stores the chain as an early theory of change, and the page
  draws it in the Theory of change visual language; the report reads the whole baseline.
- 2026-11-30, on mock v4: the chain is stacked top to bottom; no line key and no verdict
  tones on its connections; what a click used to open is shown in the open; Theory of
  change frontend code may be changed for sharing.
- 2026-11-30, on mock v3: the section is "Where it has been tried" only when the option
  itself has been; "Responsible body" and "Sources" replace "level" and "documents"; an edit icon
  replaces "Correct"; "Measures in force" is the heading; "What is already changing" is
  grouped like the measures; the baseline's cost of inaction moves up; the report's
  "Analysis" becomes "Key differences between the options"; the report's background is
  drawn from the baseline and links to it.
- 2026-11-30: the name is "Potential impact"; the pages are in depth; no "Key assumption"
  on the check-in card or in the baseline.

## Polish log

| Round | Phase | Date | Notes applied | Sign-off |
|---|---|---|---|---|
| 1 | build, agent pass | 2026-12-01 | Two screenshot rounds on the mock (1280 and 400; the app has no dark theme, so dark matches light): the measures table's date column widened and dates kept on one line; the last column widened so "Changed by you" and the pencil share a line; word spaces in date cells no longer widened by tabular figures; the mock's measure writes now read their body, so a correction lands and moves the row. Copy and direction proposals are in the agent's report, not applied. Shots: `research/polish/` (gitignored). | lead |
| 1 | build, agent pass (Assess, progress, page, report) | 2026-12-01 | Two screenshot rounds on the mock (`?mockAssessed=` scenes, 1280 and 400; no dark theme, so dark matches light): the chain set as mock v5 sets it (boxes and codes left, the layer and the step's words beside the box it leads to, the triangle on the line; on a phone the words run down beside the line), box words never clipped, the link only where the step has a paragraph, the step's outcome named over its plot; a table row's citations one bracketed marker like the prose's; "Shortlisting…" no longer shown while an assessment run works. Copy and direction proposals are in the agent's report, not applied. | lead |
| 2 | build, owner pass | | | owner |
| 3 | review, agent pass | | | lead |
| 4 | review, owner pass | | | owner |

## Deferred polish

None yet.
