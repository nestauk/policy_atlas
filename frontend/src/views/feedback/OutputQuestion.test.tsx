/**
 * The question of an output page: the follow-up when one is due for the
 * reader, else the use-intent question. The dialog itself is tested in
 * `UseIntentPrompt.test.tsx`.
 */
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { firstShownAt } from "../../lib/useIntent";
import { OutputQuestion } from "./OutputQuestion";
import { REPORT_QUESTIONS, TOC_QUESTIONS } from "./questions";

type Stored = { target_id: string; payload: Record<string, unknown> };
const state = vi.hoisted(() => ({
  elements: [] as string[],
  due: { data: [] as unknown[] | undefined, isPending: false },
  records: {} as Record<string, Stored[]>,
  followUpsRead: vi.fn(),
  submit: vi.fn(),
  shown: vi.fn(),
}));
vi.mock("../../lib/feedback", () => ({
  feedbackEnabled: (element: string) => state.elements.includes(element),
}));
vi.mock("../../api/feedback", () => ({
  useFollowUps: (taskId?: string) => {
    state.followUpsRead(taskId);
    return state.due;
  },
  useMarkFollowUpsShown: () => ({ mutate: state.shown }),
  useFeedback: (_taskId: string, kind: string) => ({ data: state.records[kind] ?? [] }),
  useSubmitFeedback: () => ({
    // As the real hook: `onSuccess` runs when the save succeeded.
    mutate: (body: unknown, options?: { onSuccess?: () => void }) => {
      state.submit(body);
      options?.onSuccess?.();
    },
    isPending: false,
    isSuccess: true,
    isError: false,
  }),
}));
vi.mock("../../auth", () => ({ useAuth: () => ({ user: { sub: "ada" } }) }));

const INTENT = REPORT_QUESTIONS.intent.title;
const OUTCOME = "Did you use this report in your work?";
const DUE = { task_id: "task-1", target_type: "report", target_id: "report-1" };

/** The callbacks of the observers that the dialog made, in order. */
let observers: Array<(entries: Array<{ isIntersecting: boolean }>) => void> = [];

function renderQuestion() {
  return render(
    <>
      <section id="conclusions" />
      <OutputQuestion
        taskId="task-1"
        artefactId="report-1"
        questions={REPORT_QUESTIONS}
        triggerId="conclusions"
      />
    </>,
  );
}

/** The reader scrolls down as far as the trigger. */
function reachTrigger() {
  act(() => observers[observers.length - 1]([{ isIntersecting: true }]));
}

beforeEach(() => {
  state.elements = ["use_intent", "use_follow_up"];
  state.due = { data: [], isPending: false };
  state.records = {};
  state.followUpsRead.mockReset();
  state.submit.mockReset();
  state.shown.mockReset();
  observers = [];
  window.localStorage.clear();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: (entries: Array<{ isIntersecting: boolean }>) => void) {
        observers.push(callback);
      }
      observe() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("OutputQuestion", () => {
  it("asks the follow-up in place of the use-intent question when one is due", async () => {
    state.due.data = [DUE];
    const user = userEvent.setup();
    renderQuestion();
    expect(state.followUpsRead).toHaveBeenCalledWith("task-1");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(state.shown).not.toHaveBeenCalled();

    reachTrigger();

    expect(screen.getByRole("dialog", { name: OUTCOME })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: INTENT })).not.toBeInTheDocument();
    // The API stores the first show of a follow-up. The browser's store is for the other question.
    expect(state.shown).toHaveBeenCalledWith([{ target_type: "report", target_id: "report-1" }]);
    expect(firstShownAt("ada", "report-1")).toBeNull();
    for (const answer of ["Yes, as it was", "Yes, with edits", "No", "Not yet", "Not now"]) {
      expect(screen.getByRole("button", { name: answer })).toBeInTheDocument();
    }

    await user.click(screen.getByRole("button", { name: "Yes, with edits" }));

    expect(state.submit).toHaveBeenCalledWith({
      kind: "use_outcome",
      surface: "output_follow_up",
      task_id: "task-1",
      artefact_id: "report-1",
      use_outcome: "with_edits",
    });
    await user.click(screen.getByRole("button", { name: "Informed a briefing or submission" }));
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(state.submit).toHaveBeenLastCalledWith(
      expect.objectContaining({
        use_outcome: "with_edits",
        how_used: ["informed_briefing"],
        note: null,
      }),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Did you use this report?" })).toBeInTheDocument();
  });

  it("confirms Not yet with no second step, and records Not now as dismissed", async () => {
    state.due.data = [DUE];
    const user = userEvent.setup();
    renderQuestion();
    reachTrigger();

    await user.click(screen.getByRole("button", { name: "Not yet" }));

    expect(state.submit).toHaveBeenCalledWith(expect.objectContaining({ use_outcome: "not_yet" }));
    expect(screen.getByRole("status")).toHaveTextContent("Your answer is saved.");
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Back" }));
    await user.keyboard("{Escape}");
    // Escape after an answer has nothing new to record.
    expect(state.submit).toHaveBeenCalledOnce();
  });

  it("lets the owner change a stored follow-up answer from the corner button", async () => {
    state.due.data = [{ ...DUE, outcome_event_id: "event-1" }];
    state.records = {
      use_outcome: [
        { target_id: "report-1", payload: { use_outcome: "no", why_not: ["no_longer_needed"] } },
      ],
      // The stored use-intent answer is not the answer to this question.
      use_intent: [{ target_id: "report-1", payload: { use_intent: "as_is" } }],
    };
    const user = userEvent.setup();
    renderQuestion();

    // An answered follow-up does not open by itself.
    expect(observers).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Did you use this report?" }));

    expect(screen.getByRole("status")).toHaveTextContent("Recorded as “No · No longer needed”.");
    await user.click(screen.getByRole("button", { name: "Yes, as it was" }));
    expect(state.submit).toHaveBeenCalledWith(expect.objectContaining({ use_outcome: "as_is" }));
  });

  it("asks the use-intent question when no follow-up is due for this output", async () => {
    // A follow-up of the same task, about a newer report than the one on the page.
    state.due.data = [{ ...DUE, target_id: "report-2" }];
    const user = userEvent.setup();
    renderQuestion();

    reachTrigger();

    expect(screen.getByRole("dialog", { name: INTENT })).toBeInTheDocument();
    expect(state.shown).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Yes, as it is" }));
    expect(state.submit).toHaveBeenCalledWith({
      kind: "use_intent",
      surface: "report_key_findings",
      task_id: "task-1",
      artefact_id: "report-1",
      use_intent: "as_is",
      shown_at: firstShownAt("ada", "report-1"),
    });
  });

  it("asks nothing until it knows whether a follow-up is due", () => {
    state.due = { data: undefined, isPending: true };

    renderQuestion();

    expect(observers).toHaveLength(0);
  });

  it("asks the use-intent question when the read of the follow-ups failed", () => {
    state.due = { data: undefined, isPending: false };
    renderQuestion();

    reachTrigger();

    expect(screen.getByRole("dialog", { name: INTENT })).toBeInTheDocument();
  });

  it("asks only the follow-up when the use-intent question is off", () => {
    state.elements = ["use_follow_up"];
    const { unmount } = renderQuestion();
    // Not due: nothing to ask.
    expect(observers).toHaveLength(0);
    unmount();

    state.due.data = [DUE];
    renderQuestion();
    reachTrigger();

    expect(screen.getByRole("dialog", { name: OUTCOME })).toBeInTheDocument();
  });

  it("reads no follow-up when the follow-up is off", () => {
    state.elements = ["use_intent"];
    state.due.data = [DUE];
    renderQuestion();

    reachTrigger();

    expect(state.followUpsRead).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: INTENT })).toBeInTheDocument();
  });

  it("is not on the page when both flags are off", () => {
    state.elements = [];
    const { container } = renderQuestion();

    expect(observers).toHaveLength(0);
    expect(container.querySelector("button")).toBeNull();
  });

  it("asks the follow-up of a theory of change about the task", async () => {
    state.elements = ["use_intent_toc", "use_follow_up"];
    state.due.data = [{ task_id: "task-1", target_type: "task", target_id: "task-1" }];
    const user = userEvent.setup();
    render(
      <>
        <section id="end" />
        <OutputQuestion taskId="task-1" questions={TOC_QUESTIONS} triggerId="end" />
      </>,
    );

    reachTrigger();

    expect(
      screen.getByRole("dialog", { name: "Did you use this theory of change in your work?" }),
    ).toBeInTheDocument();
    expect(state.shown).toHaveBeenCalledWith([{ target_type: "task", target_id: "task-1" }]);
    await user.click(screen.getByRole("button", { name: "No" }));
    const sent = state.submit.mock.calls[0][0];
    expect(sent).toMatchObject({ kind: "use_outcome", task_id: "task-1", use_outcome: "no" });
    expect(sent.artefact_id).toBeUndefined();
    expect(sent.shown_at).toBeUndefined();
    expect(screen.getByRole("button", { name: "Missing steps or outcomes" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Used another source" })).toBeInTheDocument();
  });
});
