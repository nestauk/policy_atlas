# PostHog in Policy Atlas

PostHog is the product analytics service we use. This guide tells you what it does in Policy
Atlas, how to turn it on, and how to do the three common jobs: read usage data, control a
feature with a flag, and run an A/B test.

## What PostHog does here

1. **Records use.** It records each page view and each click, and it records some named
   events (for example, a download).
2. **Controls features.** A *feature flag* is a switch in PostHog. The app asks PostHog for the
   value and shows or hides a feature. You change the switch in PostHog; you do not deploy.
3. **Runs A/B tests.** PostHog shows different versions of a feature to different people and
   compares the results. PostHog calls this an *experiment*.

There are two senders. The browser sends page views, clicks and download events. The API sends
events for actions that change data (for example, sharing a task). The two senders identify a
person with the same value (the `sub` claim of the sign-in token), so PostHog shows one person
with one timeline. The browser also gives PostHog the email address of the person, as a
property of the person. PostHog shows the person by that address. The API cannot do this: the
email address is not in the token that the API receives.

## Turn it on

### On your computer

1. The API: set `POSTHOG_PROJECT_TOKEN` and `POSTHOG_HOST` in `backend/.env`.
2. The browser: create the file `frontend/.env.local` with the same two values:

   ```
   VITE_POSTHOG_PROJECT_TOKEN=phc_...
   VITE_POSTHOG_HOST=https://eu.i.posthog.com
   ```

3. Start the app again with `make dev`. Vite reads `.env.local` only when it starts.

Git ignores `frontend/.env.local`. The project token is public by design: it can only send
events and read flag values. It cannot read your data.

If one of the two values is missing, PostHog does not start in the browser. The app works as
usual, sends nothing, and each feature flag uses its fallback (see "Feature flags").

PostHog also does not start in mock mode (`VITE_MOCK=1`) or in the unit tests.

### On staging and production

PostHog is on in an environment when two things are true:

1. `infra/pa_config.json` has `posthog_host` for that environment. The only value that the
   stack accepts is `https://eu.i.posthog.com`, because the privacy notice says that the data
   is stored in the European Union.
2. The app secret (`policy_atlas_v3/app` in AWS Secrets Manager) has the field
   `POSTHOG_PROJECT_TOKEN`.

Add the token to the secret first. Then set the host and merge. The deploy reads the token
before it changes anything, and stops if the field is missing.

From these two values the deploy does three things. It gives the API its two `POSTHOG_*`
variables. It gives the frontend build its two `VITE_POSTHOG_*` variables. It lets the browser
talk to PostHog (`connect-src` in `infra/infra/components/security_headers.py`).

Staging has the host. Production does not, so PostHog is off there: read "Before you turn it
on for real people" at the end of this guide before you add it. The ingest function gets no
PostHog values, so PostHog is off in it.

## Tell the environments apart

All environments send to one PostHog project. Each event has the property `environment`, so
you can keep them apart:

| Value | Sent by |
| --- | --- |
| `prod` | The production deployment. |
| `staging` | The staging deployment. |
| `local` | A developer's computer. |

To see only real use, filter an insight on `environment` = `prod`. To do this for every
insight, open **Settings**, then **Project**, then "Filter out internal and test users", and
add the same filter there. Each insight then has a switch that applies it.

Where the value comes from:

- **The browser.** The deploy script (`scripts/deploy.sh`) gives the frontend build the name
  of the environment as `VITE_ENVIRONMENT`. A build without it says `local`.
- **The API and the worker.** `posthog_environment()` in
  `backend/src/policy_atlas/core/posthog_ai.py` reads `LANGFUSE_TRACING_ENVIRONMENT`, the
  variable in which the stack already gives each service its name. A process without it
  says `local`.

One kind of event does not have the property: a model call made with `boto3` (the
embeddings). It goes to PostHog by a different route, which adds no properties of ours.

To send nothing from your computer, remove the two PostHog values from `backend/.env` and
from `frontend/.env.local`.

## What is recorded

### Automatic

The browser SDK (the PostHog library, `posthog-js`) records these with no code from us:

- `$pageview`: each page a person opens, with the path of its address. The page title is
  not sent, and the part of an address after `?` or `#` is not sent (see "What is not
  recorded").
- `$autocapture`: each click on a button, link or form control. It records the type of the
  element and its position in the page. It does not record the text or the attributes of the
  element, because they can hold a task name (see "What is not recorded").
- `$pageleave`: when a person leaves a page.

Use these to answer "which pages". To count the use of one button, add a named event. In
PostHog, open **Activity** to see the events arrive.

### Named events

A named event is more reliable than a click, because it does not change when we change the
text of a button. Use named events for the numbers you care about.

| Event | Sent by | When | Properties |
| --- | --- | --- | --- |
| `file_downloaded` | Browser | A person selects an item in a Download menu, or selects "Download CSV" on the sources page. | `format`: the menu label, for example `PDF`, `Markdown`, `Sources (CSV)`. |
| `task_shared` | API | A task becomes shared. | `audience`: `organisation` or `public`. |
| `task_unshared` | API | A task stops being shared. | `audience`: `organisation` or `public`. |
| `project_shared` | API | A project becomes shared with the organisation. | `audience`: `organisation`. |
| `project_unshared` | API | A project becomes private. | `audience`: `organisation`. |
| `report_viewed` | Browser | A person opens the Result tab of a task. | `task_id`. `capability`: `evidence_search`, `options_scoping` or `theory_of_change`. |
| `evidence_report_loaded` | Browser | The finished report of an Evidence search task loads. | `task_id`. `claim_count`: the number of claims a person can select in the report. |
| `claim_opened` | Browser | A person selects a claim in a report, and the "Evidence for this claim" sheet opens. | `task_id`. `claim_id`. `claim_type`: for example `citation`, `gap`. |
| `source_opened` | Browser | A person selects a source in the claim sheet, and the source dossier opens. | `task_id`. `from`: `claim`. |
| `source_original_opened` | Browser | A person selects a link to the original document in a source dossier. | `source_id`. |
| `finding_opened` | Browser | A person expands a finding on the Findings page. | `task_id`. |
| `toc_link_opened` | Browser | A person selects a link of a theory of change, and its details open. | `task_id`. |
| `assessment_opened` | Browser | A person opens the assessment page of an option. | `task_id`. |
| `output_copied` | Browser | A person selects "Copy" in the action row of an output, and the text is on the clipboard. | `task_id`. `output_type`: `claim`, `chat_answer`, `section`, `finding`, `toc_link`, `assessment` or `source`. Never the copied text. |
| `planner_opened` | Browser | A person opens the Agent tab of a task. | `task_id`. |
| `sources_tab_opened` | Browser | A signed-in person opens the Sources tab of a task. | `task_id`. |
| `taskplan_approved`, `run_started` | API | A person starts a run. The app has no separate approval step, so the two events go together. | `task_id`. `capability`. |
| `run_completed`, `run_failed` | API | A run that a person started ends. An aborted or interrupted run sends nothing. | `task_id`. `status`: `succeeded`, `degraded` or `failed`. |
| `feedback_submitted` | API | A person submits in-app feedback. | `kind`. `surface`. Never the text of the feedback. |
| `onboarding_completed` | API | A person completes the onboarding form for the first time. It also sets the person properties `jobs` and `source` (codes, not typed text). A later edit only updates the two properties. | `source`. |
| `onboarding_skipped` | API | A person selects "Skip for now" on the onboarding form. | None. |

`report_viewed`, `claim_opened`, `source_opened` and `source_original_opened` are the steps of
the claim-checking funnel, in that order. To split the
funnel by the type of report, break it down by `capability`. Only `report_viewed` has that
property, so set the **Attribution type** of the breakdown to "First touchpoint". PostHog then
takes the value from the first step.

To find the share of a report's claims that a person opened, divide the number of different
`claim_id` values in that person's `claim_opened` events by the `claim_count` of
`evidence_report_loaded`, for the same `task_id`. `claim_count` leaves out the claim types that
the report shows as plain text, because nobody can open them.

`source_original_opened` does not count a middle-click or "Open link in new tab". The dossier
opens from many pages, so the event is sent from each of them, not only after a claim.

The API sends the share events only when the value changes. A request that is refused, or
that repeats the current value, sends nothing.

The API sent some events before this change (for example `run_started` and `task_archived`).
To find them all, search the backend for `capture_event(`.

### Model calls, errors and logs

The API also sends these:

- **Model calls.** One event for each call to a model, and one for each tool that the model
  uses. An event has the model name, the token counts, the time taken, and the task or
  conversation. It also has fixed technical details: the settings of the call (for example
  the maximum length of the answer), the list of tools that the product offers the model,
  the address of the model service, and the status and the reason the call stopped. It does
  not have the prompt, the answer, or what a tool read or returned.
- **Errors.** Each exception that the API does not handle, with its type and its stack
  trace (the list of code lines that led to the error). The message is removed (see "What
  is not recorded"): read it in the API logs.
- **Logs.** Three lines: the log link to PostHog is set up, the API is ready, and the API
  stops.

### What is not recorded

The privacy notice (`frontend/src/views/legal/PrivacyView.tsx`) says that we do not send the
content of a person's work to PostHog, and that analytics does not use cookies or browser
storage. These settings keep that promise. Do not remove one without a change to the notice.

| Setting | Where | What it stops |
| --- | --- | --- |
| `persistence: "memory"` | `frontend/src/lib/analytics.ts` | The cookie and the local storage. The cost: a visitor who is not signed in counts as a new person on each page load, and flags load again on each page load. |
| `mask_all_text: true` | `frontend/src/lib/analytics.ts` | The text of a clicked element. |
| `mask_all_element_attributes: true` | `frontend/src/lib/analytics.ts` | The attributes of a clicked element (for example an `aria-label` or a link address). |
| `privacy_mode=True` | `backend/src/policy_atlas/api/app.py`, `core/posthog_ai.py` | The prompt and the answer of each model call. It is set in three places: the API's client, the worker's client, and the span processor for model calls made with `boto3` (the embeddings). |
| `before_send=_before_send` | `backend/src/policy_atlas/api/app.py` | Two things. The message of each exception, which can quote what a person typed (`_remove_exception_messages`). The person's IP address, which PostHog's request middleware adds to each API event as `$ip`. `privacy_mode` covers neither. |
| `_NoClientIpMiddleware` | `backend/src/policy_atlas/api/app.py` | The person's IP address in a model-call span. A span for a model call made with `boto3` copies the request details by itself, and it does not pass through `_before_send`. This class empties `$ip` for the whole request. |
| `property_denylist: ["title"]` | `frontend/src/lib/analytics.ts` | The page title, which holds the task name. |
| `mask_personal_data_properties` with `custom_personal_data_properties` | `frontend/src/lib/analytics.ts` | Three values in a page address: the `token` of an unsubscribe link, and the `code` and `state` of a return from sign-in. The page removes them, but only after PostHog has read the address. If you add a secret to an address, add its name to this list. |
| `before_send` with `withoutQueries` | `frontend/src/lib/analytics.ts` | The part of each address after `?` or `#`, in each event from the browser. It can hold content of a person's work: a source title (`?source=`), a search query (`?query=`), a group label (`?group=`). PostHog gets the path only, for example `/tasks/<id>/sources`. |
| No input or output in `capture_tool_span` | `backend/src/policy_atlas/core/posthog_ai.py` | What a tool read or returned. `privacy_mode` does not cover this event, because we build it by hand. |

PostHog records the path of each page address, and nothing after it. Keep the path free of
content: it must hold identifiers only (a task id, a source id). The cost: PostHog cannot
tell which filter or which tab of a page a person used. Use a named event for that.

### Add a named event

In the browser, call `track` from `frontend/src/lib/analytics.ts`:

```ts
import { track } from "../lib/analytics";

track("report_printed", { pages: 12 });
```

In the API, call `capture_event` from `backend/src/policy_atlas/api/analytics.py`:

```python
capture_event(request, "report_printed", properties={"pages": 12})
```

Rules for names:

- Use `object_verb` in the past tense, in lower case with underscores: `file_downloaded`.
- Send the event from the API if the action changes data. An ad blocker can stop a browser
  event, but it cannot stop an API event.
- Do not put text that a person typed (a question, a task name) in a property.

## Feature flags

### Capabilities do not use PostHog flags

PostHog does not decide who can start "Options scoping" or "Theory of change". The API decides
that for each person, and an operator sets it on the ops pages. The app reads the answer from
`GET /api/v1/me` (`capabilityRows()` in `frontend/src/lib/capabilities.ts`). Architecture
decision record (ADR)
[0052](adr/0052-feature-access-for-people-cohorts-and-organisations.md) gives the design.

A flag named `options_scoping` or `theory_of_change` in PostHog has no effect on the app.

Use a PostHog flag for a change to the look of a page, or for an A/B test, as below.

### Put a new feature behind a flag

```tsx
import { useFeatureFlagEnabled } from "posthog-js/react";

function Toolbar() {
  const showExport = useFeatureFlagEnabled("new_export_button");
  return showExport ? <NewExportButton /> : null;
}
```

`useFeatureFlagEnabled` gives `undefined` when PostHog gives no answer. In the example,
`undefined` hides the feature. This is the safe choice for a feature that is not ready.

A flag in the browser only hides a control. It is not security. If people must not be able to
use a feature, the API must refuse the request too.

When a feature is released to all people, delete the flag from the code and from PostHog.

## A/B tests

An A/B test in PostHog is a feature flag with more than one value (PostHog calls the values
*variants*) and a goal. PostHog puts each person in one variant and keeps them there.

1. In PostHog, open **Experiments** and select **New experiment**. Give it a flag key, for
   example `share_button_wording`. PostHog makes the variants `control` and `test`.
2. Select the goal. This is one of our events, for example `task_shared`.
3. In the code, show a different version for each variant:

   ```tsx
   import { useFeatureFlagVariantKey } from "posthog-js/react";

   const variant = useFeatureFlagVariantKey("share_button_wording");
   const label = variant === "test" ? "Share with my team" : "Share with organisation";
   ```

4. Deploy, then start the experiment in PostHog. PostHog shows the result for each variant.
5. When the test ends, keep the better version and delete the flag from the code.

The app has no experiment today. This section tells you how to make the first one.

## Where the code is

| File | What it does |
| --- | --- |
| `frontend/src/lib/analytics.ts` | Starts PostHog in the browser. Has `track` and `identifyUser`. |
| `frontend/src/main.tsx` | Calls `initAnalytics()` before the app shows. |
| `frontend/src/App.tsx` | Tells PostHog who is signed in, and resets at sign-out. |
| `frontend/src/views/DownloadMenu.tsx`, `SourcesView.tsx` | Send `file_downloaded`. |
| `frontend/src/views/ArtefactView.tsx` | Sends `report_viewed`, `evidence_report_loaded`, `claim_opened` and `source_opened`. |
| `frontend/src/views/SourcesView.tsx` | Sends `source_original_opened`. |
| `backend/src/policy_atlas/api/app.py` | Starts PostHog in the API. |
| `backend/src/policy_atlas/api/auth.py` | Tells PostHog which person made each API request. |
| `backend/src/policy_atlas/api/analytics.py` | Has `capture_event`. |
| `backend/src/policy_atlas/api/routers/tasks.py`, `projects.py` | Send the share events. |

Session replay (a video-like record of a session) is off. We did not ask for it, and the
site's security policy stops the script that it needs.

## Before you turn it on for real people

These two items are open. Do the first before PostHog is on in an environment that real people
use. Staging is such an environment, because people can sign up there.

1. **The privacy notice.** The code keeps most of the promises of the notice (see "What is
   not recorded"). Three points are open. They come from
   `docs/tasks/069-privacy-notice/contract.md`, open points 1 and 3:
   - The notice says that PostHog does not store the IP address. This is a setting in
     PostHog, not in our code. In each PostHog project (one for staging, one for production),
     turn on "Discard client IP data".
     Then check that PostHog keeps no location (country, city). The setting is for events
     from the browser: PostHog sees the address of each request that a browser makes. Events
     from the API carry no IP address, because the API removes it.
   - The notice says that the data is stored in the European Union. The stack accepts only
     the host `https://eu.i.posthog.com`, so create each PostHog project in the EU cloud.
   - The notice says that the identifier of a signed-in person is the email address. The
     browser sends the address that the sign-in gives. On staging, sign in and open the
     person in PostHog. If the person has no `email` property, the sign-in token does not
     have the address: add `scope="openid email"` to the provider in
     `frontend/src/auth/OidcAuthProvider.tsx`.
2. **Ad blockers.** Many ad blockers stop requests to PostHog. For a person with an ad
   blocker, the browser sends no events, and each flag uses its fallback. On production the
   fallback is "off". If this is a problem, PostHog can be reached through our own address
   (a *reverse proxy*).

The ops pages (`frontend/src/ops/`) do not use PostHog.
