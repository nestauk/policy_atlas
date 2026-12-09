import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { StrengthFlag } from "./StrengthFlag";

const state = vi.hoisted(() => ({
  records: [] as Array<{ feedback_event_id: string; target_id: string }>,
  submit: vi.fn(),
  retract: vi.fn(),
}));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: state.records }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: state.retract, isPending: false, isError: false }),
}));

beforeEach(() => {
  state.records = [];
  state.submit.mockReset();
  state.retract.mockReset();
});

describe("StrengthFlag", () => {
  it("opens the text box on Disagree and sends the note", async () => {
    const user = userEvent.setup();
    render(<StrengthFlag taskId="task-1" sourceId="doc-1" />);
    expect(screen.queryByLabelText("Why do you disagree?")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Disagree" }));
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await user.type(screen.getByLabelText("Why do you disagree?"), " A small pilot. ");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(state.submit).toHaveBeenCalledWith(
      {
        kind: "strength_flag",
        surface: "sources_all",
        task_id: "task-1",
        source_id: "doc-1",
        note: "A small pilot.",
      },
      expect.anything(),
    );
  });

  it("retracts a saved flag on a second click", async () => {
    state.records = [{ feedback_event_id: "event-1", target_id: "doc-1" }];
    const user = userEvent.setup();
    render(<StrengthFlag taskId="task-1" sourceId="doc-1" />);

    const marked = screen.getByRole("button", { name: "Marked: you disagree" });
    expect(marked).toHaveAttribute("aria-pressed", "true");
    await user.click(marked);

    expect(state.retract).toHaveBeenCalledWith("event-1");
  });
});
