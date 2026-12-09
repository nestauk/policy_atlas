/**
 * The follow-up on the tasks list (in-app feedback, element C): "Did you use
 * it in your work?", about an output that the reader made three weeks ago.
 *
 * A card above the list, with the three newest due follow-ups. An older one
 * waits for a later visit, so a person with many outputs is not asked about
 * each of them. It is not a dialog. One click on an answer saves it. The row then shows the
 * optional second step of the answer in place (the same one as the dialog of
 * the output page), and leaves. "Skip" is saved and the row leaves at
 * once. The reader can change an answer on the page of the output.
 */
import { useEffect, useId, useMemo, useRef, useState } from "react";

import {
  useFollowUps,
  useMarkFollowUpsShown,
  useSubmitFeedback,
  type FollowUp,
} from "../../api/feedback";
import { Button } from "../../ui/brand/Button";
import { Card } from "../../ui/brand/Card";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { QUESTIONS_OF, answerBody } from "./questions";
import { SecondStepForm } from "./UseIntentPrompt";

/** How many follow-ups the card shows. The API takes this many "shown" marks. */
const CARD_ROWS = 3;
const MS_IN_A_WEEK = 7 * 24 * 60 * 60 * 1000;
/** A follow-up is due from three weeks to about eight weeks after the output. */
const WEEKS_IN_WORDS = [
  "One week",
  "Two weeks",
  "Three weeks",
  "Four weeks",
  "Five weeks",
  "Six weeks",
  "Seven weeks",
  "Eight weeks",
];

/**
 * How long ago an output was completed, in whole weeks, as the start of a sentence.
 *
 * Args:
 *   completedAt: The ISO time when the output was completed.
 *   now: The current time, in milliseconds.
 *
 * Returns:
 *   "Three weeks ago" for 21 to 27 days. "This week" for less than a week
 *   (a test deployment can make a new output due at once).
 */
export function weeksAgo(completedAt: string, now: number): string {
  const weeks = Math.floor((now - Date.parse(completedAt)) / MS_IN_A_WEEK);
  if (weeks < 1) return "This week";
  return `${WEEKS_IN_WORDS[weeks - 1] ?? `${weeks} weeks`} ago`;
}

/** The card. It shows nothing when no follow-up is due. */
export function FollowUpCard() {
  const due = useFollowUps();
  const { mutate: markShown } = useMarkFollowUpsShown();
  // The rows that the reader answered or dismissed on this visit.
  const [left, setLeft] = useState<readonly string[]>([]);
  const rows = useMemo(
    () =>
      (due.data ?? [])
        .filter((row) => QUESTIONS_OF[row.capability] !== undefined)
        // The cut comes first: a row that leaves is not replaced by an older one.
        .slice(0, CARD_ROWS)
        .filter((row) => !left.includes(row.target_id)),
    [due.data, left],
  );

  // ponytail: when a row leaves, the rows that stay are sent again. The API
  // keeps the first show, so the repeat changes nothing.
  useEffect(() => {
    if (rows.length > 0) {
      markShown(rows.map(({ target_type, target_id }) => ({ target_type, target_id })));
    }
  }, [rows, markShown]);

  // A row that leaves takes the focus with it: give the focus to the card.
  const card = useRef<HTMLElement>(null);
  useEffect(() => {
    if (left.length > 0) card.current?.focus();
  }, [left]);

  if (rows.length === 0) return null;
  return (
    <section
      ref={card}
      tabIndex={-1}
      aria-label="Follow-up questions"
      className="mt-4 outline-none"
    >
      <Card className="px-4">
        <ul className="divide-y divide-line">
          {rows.map((row) => (
            <li key={row.target_id} className="py-4">
              <FollowUpRow
                row={row}
                onLeave={() => setLeft((gone) => [...gone, row.target_id])}
              />
            </li>
          ))}
        </ul>
      </Card>
    </section>
  );
}

function FollowUpRow({ row, onLeave }: { row: FollowUp; onLeave: () => void }) {
  // The card leaves out a capability with no questions, so there is one here.
  const question = QUESTIONS_OF[row.capability]!.outcome;
  const submit = useSubmitFeedback(row.task_id);
  // The answer that the reader chose, while its second step is open.
  const [chosen, setChosen] = useState<string | null>(null);
  const uid = useId();
  // The time of the first render: the sentence must not change under the reader.
  const [now] = useState(() => Date.now());
  const said = useRef<HTMLParagraphElement>(null);
  // The answer buttons are gone after the click: move the focus to what replaced them.
  useEffect(() => {
    if (chosen !== null) said.current?.focus();
  }, [chosen]);

  const send = (answer: string, second?: { chips: string[]; note: string | null }) =>
    submit.mutate(
      answerBody(
        question,
        {
          surface: "tasks_list_follow_up",
          taskId: row.task_id,
          artefactId: row.target_type === "report" ? row.target_id : undefined,
        },
        answer,
        second,
      ),
    );
  const error = submit.isError && (
    <p role="alert" className="mt-2 text-meta text-red">
      We could not save your answer. Try again.
    </p>
  );
  const ran = `${weeksAgo(row.completed_at, now)} you ran “${row.task_name}”.`;

  if (chosen === null) {
    return (
      <>
        <p id={uid} className="text-body text-navy">
          {ran} <span className="font-bold">Did you use it in your work?</span>
        </p>
        <div role="group" aria-labelledby={uid} className="mt-3 flex flex-wrap items-center gap-2">
          {Object.entries(question.answers).map(([answer, label]) => (
            <Button
              key={answer}
              variant="outline"
              className="min-h-11"
              disabled={submit.isPending}
              onClick={() => {
                send(answer);
                setChosen(answer);
              }}
            >
              {label}
            </Button>
          ))}
          <button
            type="button"
            className={`ml-2 min-h-11 text-meta ${LINK_CLASS}`}
            onClick={() => {
              send("dismissed");
              onLeave();
            }}
          >
            Skip
          </button>
        </div>
        {error}
      </>
    );
  }
  const step = question.steps[chosen];
  return (
    <>
      <p ref={said} tabIndex={-1} className="text-body text-navy outline-none">
        {ran} <span className="font-bold">You said: {question.answers[chosen]}</span>
      </p>
      {step === undefined ? (
        <>
          <p role="status" className="mt-2 text-body text-navy">
            Thank you. Your answer is saved.
          </p>
          {error}
          <Button variant="outline" className="mt-3 min-h-11" onClick={onLeave}>
            Close
          </Button>
        </>
      ) : (
        <SecondStepForm
          step={step}
          pending={submit.isPending}
          error={error}
          onSend={(chips, note) => {
            send(chosen, { chips, note });
            onLeave();
          }}
          onSkip={onLeave}
        />
      )}
    </>
  );
}
