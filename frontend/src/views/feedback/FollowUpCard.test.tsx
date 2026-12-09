/**
 * The follow-up card of the tasks list: which rows it shows, what one click
 * saves, the second step in place, and when a row leaves.
 */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { FollowUp } from "../../api/feedback";
import { FollowUpCard, weeksAgo } from "./FollowUpCard";

const state = vi.hoisted(() => ({
  due: [] as unknown[] | undefined,
  submit: vi.fn(),
  shown: vi.fn(),
}));
vi.mock("../../api/feedback", () => ({
  useFollowUps: () => ({ data: state.due }),
  useMarkFollowUpsShown: () => ({ mutate: state.shown }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
}));

const DAY_MS = 24 * 60 * 60 * 1000;

/** A due follow-up on a report that was completed `days` ago. */
function followUp(n: number, overrides: Partial<FollowUp> = {}): FollowUp {
  return {
    task_id: `task-${n}`,
    task_name: `Task ${n}`,
    capability: "evidence_search",
    target_type: "report",
    target_id: `report-${n}`,
    completed_at: new Date(Date.now() - 22 * DAY_MS).toISOString(),
    outcome_event_id: null,
    ...overrides,
  };
}

/** The row of one task: the list item that holds its name. */
const row = (name: string) => screen.getByText(new RegExp(`you ran “${name}”`)).closest("li")!;
const rowNames = () =>
  screen.getAllByRole("listitem").map((item) => /“(.*)”/.exec(item.textContent ?? "")?.[1]);

beforeEach(() => {
  state.due = [1, 2, 3, 4, 5].map((n) => followUp(n));
  state.submit.mockReset();
  state.shown.mockReset();
});

describe("FollowUpCard", () => {
  it("shows at most three follow-ups, in the order of the API, and marks them as shown", () => {
    render(<FollowUpCard />);

    expect(screen.getByRole("region", { name: "Follow-up questions" })).toBeInTheDocument();
    expect(rowNames()).toEqual(["Task 1", "Task 2", "Task 3"]);
    expect(row("Task 1")).toHaveTextContent(
      "Three weeks ago you ran “Task 1”. Did you use it in your work?",
    );
    expect(state.shown).toHaveBeenCalledOnce();
    expect(state.shown).toHaveBeenCalledWith(
      [1, 2, 3].map((n) => ({ target_type: "report", target_id: `report-${n}` })),
    );
    // It is a part of the page, not a dialog.
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows nothing when no follow-up is due, or while the list loads", () => {
    state.due = [];
    const { container, rerender } = render(<FollowUpCard />);
    expect(container).toBeEmptyDOMElement();

    state.due = undefined;
    rerender(<FollowUpCard />);

    expect(container).toBeEmptyDOMElement();
    expect(state.shown).not.toHaveBeenCalled();
  });

  it("saves a Yes on one click, asks how in place, and the row leaves after Send", async () => {
    const user = userEvent.setup();
    render(<FollowUpCard />);

    await user.click(within(row("Task 2")).getByRole("button", { name: "Yes, as it was" }));

    expect(state.submit).toHaveBeenCalledOnce();
    expect(state.submit).toHaveBeenCalledWith({
      kind: "use_outcome",
      surface: "tasks_list_follow_up",
      task_id: "task-2",
      artefact_id: "report-2",
      use_outcome: "as_is",
    });
    // The row stays, with the second step. The other rows do not change.
    expect(rowNames()).toEqual(["Task 1", "Task 2", "Task 3"]);
    const second = within(row("Task 2"));
    expect(second.getByText("You said: Yes, as it was")).toBeInTheDocument();
    expect(second.getByRole("group", { name: /How did you use it\?/ })).toBeInTheDocument();
    expect(second.queryByRole("button", { name: "No" })).not.toBeInTheDocument();

    await user.click(second.getByRole("button", { name: "Shared with colleagues" }));
    await user.click(second.getByRole("button", { name: "Background understanding" }));
    await user.type(second.getByLabelText(/Anything else/), "In the spring briefing");
    await user.click(second.getByRole("button", { name: "Send" }));

    expect(state.submit).toHaveBeenLastCalledWith({
      kind: "use_outcome",
      surface: "tasks_list_follow_up",
      task_id: "task-2",
      artefact_id: "report-2",
      use_outcome: "as_is",
      how_used: ["shared", "background"],
      note: "In the spring briefing",
    });
    // The row left, and the next due follow-up took the free place.
    expect(rowNames()).toEqual(["Task 1", "Task 3"]);
    expect(state.shown).toHaveBeenLastCalledWith(
      [1, 3].map((n) => ({ target_type: "report", target_id: `report-${n}` })),
    );
  });

  it("asks why not after No, with the reasons of the capability and two more", async () => {
    state.due = [followUp(1, { capability: "options_scoping" })];
    const user = userEvent.setup();
    render(<FollowUpCard />);

    await user.click(screen.getByRole("button", { name: "No" }));

    const reasons = within(screen.getByRole("group", { name: /Why not\?/ }));
    for (const reason of ["Missing options", "Tone or format", "No longer needed", "Used another source"]) {
      expect(reasons.getByRole("button", { name: reason })).toBeInTheDocument();
    }
    expect(reasons.queryByRole("button", { name: "Missing steps or outcomes" })).not.toBeInTheDocument();

    await user.click(reasons.getByRole("button", { name: "Used another source" }));
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(state.submit).toHaveBeenLastCalledWith(
      expect.objectContaining({ use_outcome: "no", why_not: ["used_another_source"], note: null }),
    );
    // The last row left: the card is gone.
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  it("keeps the first answer when the second step is skipped", async () => {
    const user = userEvent.setup();
    render(<FollowUpCard />);

    await user.click(within(row("Task 1")).getByRole("button", { name: "Yes, with edits" }));
    // Each other row has a "Skip" of its own.
    await user.click(within(row("Task 1")).getByRole("button", { name: "Skip" }));

    expect(state.submit).toHaveBeenCalledOnce();
    expect(state.submit).toHaveBeenCalledWith(expect.objectContaining({ use_outcome: "with_edits" }));
    expect(rowNames()).toEqual(["Task 2", "Task 3"]);
  });

  it("confirms Not yet with no second step, and the row leaves on Close", async () => {
    const user = userEvent.setup();
    render(<FollowUpCard />);

    await user.click(within(row("Task 1")).getByRole("button", { name: "Not yet" }));

    expect(state.submit).toHaveBeenCalledWith(expect.objectContaining({ use_outcome: "not_yet" }));
    expect(within(row("Task 1")).getByRole("status")).toHaveTextContent("Your answer is saved.");
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();

    await user.click(within(row("Task 1")).getByRole("button", { name: "Close" }));

    expect(state.submit).toHaveBeenCalledOnce();
    expect(rowNames()).toEqual(["Task 2", "Task 3"]);
  });

  it("records Skip as dismissed, and the row leaves at once: an older one does not take its place", async () => {
    const user = userEvent.setup();
    render(<FollowUpCard />);

    await user.click(within(row("Task 3")).getByRole("button", { name: "Skip" }));

    expect(state.submit).toHaveBeenCalledOnce();
    expect(state.submit).toHaveBeenCalledWith(expect.objectContaining({ use_outcome: "dismissed" }));
    expect(rowNames()).toEqual(["Task 1", "Task 2"]);
  });

  it("answers about the task for a theory of change, which has no report", async () => {
    state.due = [
      followUp(1, { capability: "theory_of_change", target_type: "task", target_id: "task-1" }),
    ];
    const user = userEvent.setup();
    render(<FollowUpCard />);

    await user.click(screen.getByRole("button", { name: "No" }));

    const sent = state.submit.mock.calls[0][0];
    expect(sent).toMatchObject({ kind: "use_outcome", task_id: "task-1", use_outcome: "no" });
    expect(sent.artefact_id).toBeUndefined();
    expect(screen.getByRole("button", { name: "Links not plausible" })).toBeInTheDocument();
  });

  it("leaves out a follow-up of a capability that it has no words for", () => {
    state.due = [followUp(1, { capability: "a_new_capability" }), followUp(2)];

    render(<FollowUpCard />);

    expect(rowNames()).toEqual(["Task 2"]);
  });
});

describe("weeksAgo", () => {
  const now = Date.parse("2026-12-03T12:00:00Z");
  it.each([
    [0, "This week"],
    [6, "This week"],
    [7, "One week ago"],
    [21, "Three weeks ago"],
    [27, "Three weeks ago"],
    [28, "Four weeks ago"],
    [59, "Eight weeks ago"],
    [70, "10 weeks ago"],
  ])("says an output of %i days ago was %s", (days, words) => {
    expect(weeksAgo(new Date(now - days * DAY_MS).toISOString(), now)).toBe(words);
  });
});
