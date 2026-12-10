# Design annex: 068-ops-announcements

The script for the Announcements pages on the ops site and the unsubscribe page on the
public site. The contract cites this file by version. Looks live here and in the mock, not
in the contract.

On the ops pages an announcement is called an **email** (owner ruling, after the build):
the section, titles and messages say "Emails", "New email" and so on. Headings here keep
the word "announcement"; routes and code names do too.

> **Version:** 3 · Mock: https://claude.ai/artifact/9eoXRJFp9XeTTKM9tATZmq (private to the
> owner) · Frozen: 2026-11-25 (owner approved the journey; picture field and the cuts below
> added the same day; version 2: the not-signed-in rule; version 3: the reply address) · Polish rounds: log below

## Rules for this slice

- Every surface in this annex and every screen of the mock belongs to part 068a (send).
  Part 068b (receive) has no screen. The explainer page marks each section 068a or 068b.

- The pages use the ops pages' existing parts (`frontend/src/ops/ui.tsx`): page header,
  table, dialog, field, row menu, toast. No new look.
- One primary button on each page.
- A status is a mark and a word, never a colour alone.
- Every count on a page comes from the server. The page never counts recipients itself.
- No page says "delivered". "Sent" means the mail service accepted the email.
- No announcement is sent without the confirm dialog. A test to the operator's own
  address is the one exception.
- **Long lists (all ops tables):** People, Organisations, Cohorts, Waitlist, the
  Emails list, the result page's recipients and the compose page's "See the
  list" show their first 50 rows, and "Show more" (the main app's list foot) adds 50
  more. The server still sends every row: search, filters and sort work on the whole
  list, and a change to any of them goes back to the first 50. "Select all" ticks every
  match and shows them all; a ticked row is never hidden. After "Show more", focus moves
  to the first new row. A list of 50 or fewer looks as before. The names listed in a
  bulk action's confirm dialog stay whole.

## Fixed example data

Every scene and every test uses this one example.

- Operator: Ana Ruiz (has the ops role).
- Announcement: kind **Product update**, subject "What's new: theory of change maps",
  button "Open Policy Atlas".
- Chosen: cohort "Spring pilot" (18 people), organisation "Nesta" (64 people), person
  Tomás Ferreira. One person is in both groups. **82 chosen.**
- Left out: 2 unsubscribed from product updates, 1 deactivated. **79 get the email.**
- Result: 77 sent, 2 failed.
- As a **Service notice** the same choice gives 81 (only the deactivated person is left out).
- All 82 people have signed in at least once.

## Surfaces and states

### Top bar

- A fifth section, **Emails**, between Cohorts and Waitlist. Address `/announcements`.

### Announcements list (`/announcements`)

- **At rest:** title "Emails"; primary **New email**; a table of sent emails,
  newest first: Subject · Kind · Who · Sent by · When · Result.
- **Result cell:** "N sent" · "N sent · M failed" · "Sending: N of M".
- **Empty:** "No emails yet."
- **Row click:** opens the result page.
- **Drafts:** when at least one draft exists, a "Drafts" table sits above the sent
  table, which then gets the heading "Sent". Columns: Subject (a link that opens the
  draft; "(no subject)" in the quiet style when empty) · Kind · Last edited, one cell with
  who and when ("Ana Ruiz · 2 h ago", "You" for the operator, the time alone without a
  name). It takes "Show more" like the other tables. A failed load of the drafts says
  "Could not load the drafts." with Try again and leaves the sent table as it is. With
  no drafts the page has no headings, as before. The two tables share column widths:
  Subject and Kind line up, and Last edited takes the rest of the row.

### Compose (`/announcements/new`, `/announcements/drafts/:id`)

Three numbered groups and a preview. The page title is "New email"; an opened draft's
title is "Draft". The "See the list", confirm and delete dialogs return focus to the
control that opened them.

1. **Kind.** Two choices, Product update first and chosen at the start.
   - Product update: "New features and news. The email has an unsubscribe link. People who
     unsubscribed or have not signed in yet do not get it."
   - Service notice: "Things people must know to use their account: downtime, security,
     changes to terms. No unsubscribe link."
2. **Who gets it.** "Everyone with an account" or "Chosen cohorts, organisations and
   people". The second shows the chosen items as removable chips and one search field,
   "Add a cohort, an organisation or a person".
   - Below: "**N** people get this email", then "M chosen. K left out: …" with the reasons
     and counts, then "A person in two groups gets one email." and a link "See the list".
   - The counts come from the server each time the kind or the choice changes.
   - Reasons, in these words: "unsubscribed from product updates" · "has not signed in yet" · "deactivated" ·
     "no email address" · "the address bounced before" · "marked our email as spam".
3. **Message.** Subject · Message (help line: "Use the buttons for bold, italic and
   links. Start a line with “- ” for a list.") · Picture (optional) · Button text
   (optional) · Button link.
   - **Bold, italic and links:** the message takes three marks, as the server reads them
     (`ops/mail.py`): `**bold**`, `*italic*` and `[words](https://address)`. A mark must
     hug its words and marks do not nest, so "2 * 3 * 4", a mark left open or a link
     that is not `https://` stays as typed.
   - **The buttons:** three icon buttons above the field, Bold, Italic and Link (a heavy
     B, a slanted I between bars, two chain links). Each is the system's 32 px icon
     button with a 1 px Line 2 outline, as the inputs have, 4 px apart. Bold and Italic wrap the selection in the mark, or take it off when it is
     already there; with nothing selected they write the pair with the caret inside.
     Link writes `[selection](https://)` with the caret after `https://`, or `[](https://)`
     with the caret in the brackets. Ctrl or Cmd+B and +I do what Bold and Italic do.
     The field keeps focus, and Undo takes a change back.
   - **Picture:** a button "Add a picture". After a choice: a small preview, a required
     field "Describe the picture" (help: "People see these words when their mail program
     hides pictures."), and "Remove". The browser shrinks the picture to at most 1200
     pixels wide; one still over 1 MB after that is not sent, and the field says "The
     picture must be under 1 MB."
   - A button link must start with `https://`. Button text and link go together.
- **Preview:** the email as the person gets it, with the "From:" line. The line
  shows the sender the server names (the short form "Policy Atlas <updates@…>" when the
  server has no sender settings). It follows the fields as the operator types, with bold,
  italic and links drawn as the email draws them (a link in the email's blue; in the
  preview it opens in a new tab). The footer changes with the kind. The button is drawn in
  blue, as in the email people get (owner ruling: an exception to the design system's one
  blue fill for each view).
- **Send a test to me:** sends the email to the operator's own address. Success shows
  "Test sent to you at HH:MM". An edit to any field after that clears the line.
- **Check and send** (primary): disabled until a test of the current text succeeded.
  While it is disabled, under **Send a test to me**: "You must send yourself a test before
  you can send the email."
- **Drafts (shared):** an unsent email is a draft on the server, so every operator sees
  it on the list and can continue it at `/announcements/drafts/:id` (the same page).
  - `/announcements/new` starts empty and stores nothing until the first real change;
    that change creates the draft and the address becomes the draft's, in place (focus,
    caret and text stay). After that a change saves by itself about a second after the
    operator stops typing; one save at a time, the latest text after it. A save's answer
    never changes what the operator is typing.
  - A draft holds the kind, the audience choice and the message fields (the picture's
    address and description, not the picture). It does not hold errors, the recipient
    count, the test line, open dialogs or an upload in progress. A draft with a picture
    opens with the grey box and its description.
  - **Save line**, under the title in Meta size, in a polite live region with its room
    kept: "Saving…", then "Saved"; a failed save says "Could not save the draft." with a
    quiet **Try again**. Leaving the page saves what is not saved yet; hiding the tab tries.
  - **Delete draft:** a quiet button at the right end of the same line, once the draft
    exists. It asks first: "Delete this draft?", "Other operators will no longer see it.",
    **Delete draft** and **Cancel**; then the page goes to the list.
  - **Someone else saved first:** saving stops and a dialog says "This draft changed",
    "{Name} saved this draft at {HH:MM}. Your latest changes are not saved." ("Someone
    else" without a name). **Load the saved version** takes their text; **Keep editing**
    goes on and the next save replaces theirs. A send or a delete carries the version the
    page last saved, so a send or delete of a draft a colleague saved since shows the same
    dialog, and nothing is sent or deleted.
  - **A save that finds the draft gone:** a dialog, not "Try again": "This draft is gone",
    "Someone sent or deleted it. Your latest changes are not saved.", **Save as a new
    draft** (primary) and **Back to Emails**. Escape does not close it: leaving would drop
    the unsaved text, so it takes a button.
  - **Opening a draft that is gone:** "This draft no longer exists. It was sent or
    deleted." with the way back to Emails.
  - **The send** carries the draft, after its latest text is saved, and the server deletes
    the draft with it. When that save does not succeed, nothing is sent: the confirm
    dialog closes and the save's own dialog or line shows. When the draft was already sent or deleted: "This draft is gone",
    "It was already sent or deleted. Nothing was sent now." and **Back to Emails**.
- **Expand preview / Collapse preview:** a quiet button on the preview's label line,
  shown only from the large breakpoint up, where the page has two columns; a window
  narrowed below that collapses the preview.
  Expand hides the form cards and moves the preview to the left edge, under the title,
  with the email at its own width (560 pixels, as the sent email) centred in its frame.
  "Check and send" stays under the preview's right edge. Collapse brings the two columns
  back with the form as it was. The page does not remember the choice.
  - The change eases in one move over 300 ms on the strong ease-out, as other blocks that
    open and close in the app: the form fades and its column closes while the preview
    widens. The preview stays where the eye is while the page's height changes. A second
    click during the move turns it back. Under reduced motion it is a cut. Focus stays on
    the button; the hidden form cannot be reached by keyboard or screen reader.
- **Errors:** a field error sits under its field. A failed test opens the ops pages'
  failure dialog with "Try again".

### Confirm dialog

- **Title:** "Send this email to N people?"
- **Body:** Subject · Kind · Who gets it · Left out, then the warning "You cannot take an
  email back after you send it."
- **Field:** "Type N to confirm". The send button is disabled until the number matches.
- **Buttons:** "Go back" · primary "Send to N people".
- **The list changed:** if the server's list is no longer the one shown (also when the
  count is the same), the dialog says "The list
  changed: it is now K people. Check it and confirm again." and shows the new numbers.

### Result page (`/announcements/:id`)

- **Head:** the subject; a facts line "Kind · Sent by · When · To …".
- **Summary line:** marks and words: "N sent", "N failed", "N left out", and while a send
  runs "N waiting".
- **While sending:** the page reads again every 3 seconds until nothing waits. The send
  counts as running while the counts keep changing, however long it takes; only after two
  minutes without a change does the page show the stopped state. A page opened late reads
  once more before it shows that state.
- **Action:** "Try the N failed again", shown only when N > 0 and nothing waits. A row a
  stopped server left in the middle shows "Not confirmed" and has no action.
- **Stopped with people waiting:** "The send stopped before it reached everyone." and
  "Send to the N still waiting". A failure of that action says "The emails were not sent.
  Try again."
- **Dialog:** "Show the message that was sent" returns focus to its link when it closes.
- **Filter:** All · Sent · Failed · Left out.
- **Table:** Name · Email · Organisation · Result. Result words: "Sent" · "Waiting" ·
  "Failed: <reason>" · "Not confirmed" · "Bounced: the address does not exist" ·
  "Marked as spam" · "Left out: <reason>".
- **Link:** "Show the message that was sent" opens the email preview.
- **Never:** an "opened" or "delivered" count.

### The email

- Head: the wordmark. Then the subject as a heading, the message, the picture, the button.
- Footer, product update: "You get this email because you have a Policy Atlas account.
  Unsubscribe from product updates. We still send service notices about your account."
- Footer, service notice: "You get this email because you have a Policy Atlas account.
  This is a service notice about your account."
- Last line: "Questions? Reply to this email or write to policyatlas@nesta.org.uk."
  A reply goes to that address (contract § Two parts).

### Unsubscribe page (public site, `/unsubscribe`)

No sign-in. The link alone changes nothing, because mail scanners open links.

- **Arrive:** "Stop product updates?" · "We still email you when there is something you
  must know about your account, for example planned downtime." · primary **Unsubscribe**.
- **After Unsubscribe:** "You will get no more product updates" · link "Changed your mind?
  Get product updates again".
- **After the link:** "You will get product updates again".
- **Bad or missing link:** "This link does not work. Write to policyatlas@nesta.org.uk and we will
  unsubscribe you."

## Scenes (mock)

1. The list, with three sent announcements.
2. Compose with the example filled in and a test sent. A change of kind changes the count
   (79 or 81) and the footer.
3. The confirm dialog for 79 people.
4. The result page: 77 sent, 2 failed, 3 left out.
5. The email, and the unsubscribe page after Unsubscribe.

## Owner rulings

- 2026-11-25 (1): two kinds of email, as scripted.
- 2026-11-25 (2): one optional picture is in this version.
- 2026-11-25 (3, lead's simplification, for the owner to confirm at the contract gate):
  no drafts on the server; the browser keeps unsent text. This replaces the mock's first
  "Draft" row and "Save as draft". *Replaced later by shared drafts on the server
  (owner approved; § Announcements list, Drafts and § Compose, Drafts).*
- 2026-11-25 (4): the owner wants product updates to leave out people who have not signed
  in yet. It is a fixed rule, with no box on the page. A service notice still reaches them.

## Polish log

| Round | Phase | Date | Notes applied | Sign-off |
|---|---|---|---|---|
| 1 | build, agent pass | 2026-11-26 | Field errors by the server's field name · result rows in attention-first order (failed, not confirmed, bounced, left out, waiting, sent) · counts on the result filter, as in the mock · full value on truncated cells · a fitting line on the failed-test dialog · title "Announcement" when the result fails to load · unsubscribe page: wrapped link aligned at 400 wide | lead |
| 2 | build, owner pass | | | owner |
| 3 | review stack | 2026-12-01 | The preview's button in blue, as in the sent email (owner ruling; an exception to the one-blue-fill rule) · the "This draft is gone" dialog for a save that finds the draft gone (Save as a new draft · Back to Emails; Escape does not close it) · "This draft changed" also for a send or delete of a draft a colleague saved since · an opened draft's title "Draft" · "Expand preview" only from the large breakpoint up · a picture still over 1 MB after the resize refused in the browser ("The picture must be under 1 MB.") · dialogs return focus to their opener · the result page stays "sending" while the counts keep changing and shows the stopped state only after two minutes without change · the Drafts and Sent tables share column widths | lead; owner (blue button, gone dialog) |
| 4 | review, owner pass | | | owner |

## Deferred polish

For the owner's pass (round 2):

- Compose: "Check and send" sits below the fold at 1280 by 900, because the preview
  column is tall and pinned. Options: do not pin the column, or move the button above
  the preview.
- Unsubscribe page: no tab title of its own ("Product updates · Policy Atlas"?); the
  busy button keeps the word "Unsubscribe"; the "again" state is a heading only.
- Unsubscribe page, after Unsubscribe: the line "We still email you when…" shows, as in
  the mock. The annex lists only the heading and the link for that state.
- Result page: the words of the stopped state (§ Result page, "Stopped with people
  waiting") have not had the owner's pass.
- Words used where the annex is silent (load failures, empty filter, picture errors,
  "N not confirmed"): listed in the build report; all plain, none changes a state.
