# Design annex: 074-scaling-robustness

The script for the new states that this task adds to the product's pages (contract L9, L12,
L13). The contract pins the behaviours; where each state shows and its words live here.

> **Version:** 2, by the lead, 2026-12-10. The owner ruled on the three open questions
> (end of file). No mock: every state reuses a part that exists. Polish rounds: _log below_.

## Rules for this slice

- No new look and no new component. A state is shown by a part the page already has: the
  status mark and word, the run strip's stage line, the stage row, the notice line under a
  control, the page's retry card.
- A state adds a word only where nothing on the page already says it. No pill, no eyebrow
  text, no explainer under a label.
- Copy is one plain sentence: what is happening, then what the person can do, if anything.
  No apology, no "please", no exclamation mark, no fragment for effect.
- The person never sees the words "worker", "queue", "lease", "process", "deploy" or a status
  code. A run "waits to start", "continues" and "was stopped".
- A state that ends by itself says so and shows no button. A state the person must act on
  has one action.
- Times are not promised. "Shortly" is not used for a wait that can last minutes.
- The status mark's tones today are running, paused, complete, failed and idle. No tone is
  added.

## States

Each state has a frontend test (rubric L9). "Run strip" is `RunStatusBar`; "status word" is
`taskStatusWord`; "notice" is the line an action shows when it fails.

### 1. A run waits to start (`queued`)

| Where | What shows |
|---|---|
| Task list row; task header | Status word **"Waiting to start"**, tone running, no stage label |
| Run strip | Shown, not ticking. Stage line: "Waiting to start. Other runs are in progress." With a reason from the server: `token_limit` gives state 13; `deploy` gives "Waiting to start. Policy Atlas is being updated."; no reason and `no_worker` give the plain line |
| Agent pane composer | As for a running run ("Replanning unlocks…") |
| Tabs | As for a running run |
| Finish alerts | Tracked, as a running run |
| Theory of change canvas | Its "Queued" state, as today |

The line appears only after the run has waited 5 s, so a run that starts at once never
flashes it.

### 2. A paused run continues and waits

The same as state 1. The person answered a check-in; the card closes as today. The words are
state 1's: nothing says "continuing", because the stage line will say what runs next.

### 3. Cancel a run

| Where | What shows |
|---|---|
| Agent pane, for the task's owner, while the run is waiting, running or paused | One quiet text button: **"Stop"**. The run strip has no Stop control |
| On press | A confirm in the pane itself (no dialog): "Stop this run? Work finished so far is kept." with **"Stop run"** and "Keep running" |

Theory of change keeps its own "Stop the check" control; it calls the same route. A reader
who is not the owner sees no button.

### 4. Cancel requested, the run is finishing its step

Run strip stage line: "Stopping after this step." The Stop button in the Agent pane goes. The stage row keeps
ticking until the step ends. A waiting or paused run skips this state.

### 5. A run the person stopped (`aborted` after a cancel)

Status word **"Stopped"**, tone idle (as `aborted` today). The run's last row in the Agent
pane: "You stopped this run." No banner. The plan is open to change, as after a check-in
abort today.

### 6. A run that resumed

| Where | What shows |
|---|---|
| Stage list | The cut step's row is replaced by its new attempt (`stage.restarted` drops the partial output; the row starts again). No second row |
| Agent pane, one line in the run's trace at the point of the resume | "The run was interrupted and continued from **Screening**." (the step's own label) |
| Status word, run strip | Unchanged: the run is running |

No toast and no banner: the person lost nothing.

### 7. A run interrupted after three resumes

Status word **"Stopped"**, tone failed (as `interrupted` today). The partial banner that an
interrupted run shows today, with this sentence: "This run was interrupted several times and
could not continue. Start it again to carry on from the plan." Finish alert, as today:
"stopped before finishing".

### 8. A request to the assistant was lost

One sentence under the control that sent it, with the control enabled again. It shows when
the failure frame arrives, or when the browser has waited 3 minutes with no result.

| Request | Sentence |
|---|---|
| Task Agent turn | The turn shows its failed line with Retry, as today |
| Plan change | "The plan change did not finish. Try again." |
| Check-in free text | "Your answer could not be prepared. Send it again." |
| Add an option | The longlist's existing notice: "The option couldn't be added. Try again." (no option exists when its design is lost) |
| Theory of change diagram upload | "The diagram could not be read. Upload it again." |
| Theory of change review | "The review did not finish. Run it again." |

### 9. The server is busy (503 `busy`)

- **A read:** nothing shows while the two retries run. After them, the view's retry card,
  with its usual words.
- **An action:** notice "Policy Atlas is busy. Try again in a moment." The control stays
  enabled.

### 10. Blocked by the firewall (429)

One line in the app shell's connection notice (where "Reconnecting…" shows today): "Too many
requests from your network. Policy Atlas will reconnect by itself." It clears when a
request succeeds. Reads and the stream back off and recover with no action from the person.
An action pressed while blocked gets the notice "Too many requests from your network. Try
again in a minute."

### 11. Access ended on the stream (403 or 404)

The page's existing "not found or no access" view replaces the task view, as a reload would
show. No extra sentence.

### 12. Too many open tabs (the 11th stream)

Nothing shows. The tab falls back to a slow timer. Task lists and finish alerts still update,
later.

### 13. The day's limit is reached (`token_limit`)

State 1's places, with the stage line: "Waiting to start. Policy Atlas has reached today's
usage limit; the run starts when capacity returns." Runs in progress show nothing new.

### 14. Reconnecting, with busy and blocked

One connection notice at a time, in this order of precedence: blocked (state 10), then
"Reconnecting…" as today. Busy never shows there.

### 15. A planned update is announced

Uses the announcements banner of the ops pages (task 068). No new surface. The text is the
operator's.

### 16. An open tab with old code

When the tab learns of a newer release (a version field on a response it already makes), it
reloads at the next moment that loses nothing: on a route change, or when the tab becomes
visible again. It never reloads while a form holds unsent text. Nothing is shown. A run
status the tab does not know shows as **"In progress"**, tone running.

### 17. The service cannot be reached

Reads show their retry card after the retries. The connection notice shows "Reconnecting…"
as today. During the first deploy of this task the API is down for some minutes; the
operator's announcement (state 15) says so beforehand.

### L12. The agent pane's conflict sentences

No new words: the sentences in `conflictSentences` show, as they were always meant to.

## Words that change or go

- `conflictSentences.capacity` and the Theory of change line for the same code are deleted
  (the code no longer exists).
- `user_capacity` keeps its sentence; it now also counts runs that wait.

## Lead's additions after the build of the states (10 December)

- State 3, when the stop itself fails: the notice "The run could not be stopped. Try again."
- State 4, on the Agent tab (where the run strip steps aside): the trace slot that held Stop
  shows "Stopping after this step." until the run ends.
- State 5: the trace shows a stopped run with the idle tone, as the task list does.
- States 4, 5 and 7 read the run's `stop_requested` and `end_reason` from the server, so they
  show after a reload and in every tab. State 7 is built when those fields exist.
- State 15: the product has no in-app announcement banner (the ops announcements are emails),
  so nothing shows in the app. The operator's email carries the notice.

## Owner's rulings

1. The status word for a run that waits is "Waiting to start".
2. The Stop control is in the Agent pane only, not in the run strip.
3. A tab with old code reloads silently (state 16); no "new version" line.

## Polish log

Round 1 (frontend-designer, after the build; mock mode, 1280 and 400 wide):

- The trace's top line for a waiting run kept an empty time column, so "Waiting to start" wrapped at 400; with no time and no link the words now take the line.
- The waiting line in the run status bar reads as the bar's other lines: its first sentence in navy semibold, the second in grey, with a still square instead of the turning mark and no clock.
- The Stop confirm reuses the archive confirm's form (the sentence at Body size, an outline "Stop run", a ghost "Keep running"); the focus goes to "Keep running" and back to Stop when the confirm closes.
- The resume line sits in the step list's frame (the spine and the rule above), with no mark of its own, so it does not read as a step.

Round 2 (frontend-designer, after the read-driven stop and end states; mock mode, 1280 and 400 wide):

- No change to the look. "Stopping after this step." takes Stop's slot in the trace in the stopped line's style (Meta, navy, on the words' indent), so the slot reads the same from the stop asked to the run stopped.
- Not shown in the app: state 7's sentence. Once a run ends `interrupted`, the Result tab locks and moves the reader to the Agent tab, so the partial banner that carries the sentence is not reachable there (see the report to the lead).

Round 3 (frontend-designer, the lead's ruling on state 7; mock mode, 1280 and 400 wide):

- A run interrupted too often to continue says so in its trace, under "Stopped" in the stopped line's slot and style, to every reader; the mark keeps the failed tone. The Result tab is locked for that run, so the report's banner does not carry the sentence.

Round 4 (frontend-designer, the full set of states again; mock mode, 1280 and 400 wide):

- The resume line stays in the trace once the run pauses or ends (state 6): the run's next status frame had dropped where it continued from, so the line went at the first check-in.
- The run strip's waiting and stopping lines wrap instead of being cut with an ellipsis, so at 400 the day's limit line (state 13) still says when the run starts; the live step line keeps one line.

### Owner's rulings, 11 December (second set)

- A waiting run's reason also shows on the Agent tab: in the run trace, in the slot and style of "Stopping after this step.", with the run status bar's own sentence, after the same 5 s. A stop line wins over a wait reason. A screen reader hears "Waiting to start." and then the reason.
- A task whose read answers that it is gone shows the existing "This task is unavailable" view with no task name and no task tabs, on every tab, whether access ended while the tab was open or the page was loaded fresh. (Before, a fresh load showed the tabs and an empty body.)

### Owner's polish pass and sign-off, 12 December

The owner reviewed the screenshots of every state (mock mode, light theme, 1280 and 400 wide; the agent's four rounds and the three later changes included) and signed off: "I've taken a look at the screenshots and it looks fine". No notes. The pass was on screenshots, not on the live app, and the owner ruled that it stands as the build phase's owner pass ("Screenshots stand"). The owner then looked at the live app too, the same day: "I've looked on the live app and it's fine." Both polish passes run again at the end of the review.
