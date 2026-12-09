import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ClaimActions, ClaimFlagProvider, ClaimHoverActions, ViewedSource } from "./ClaimFlag";

type Stored = { feedback_event_id: string; target_id: string; payload: object };
const state = vi.hoisted(() => ({
  flags: [] as Stored[],
  submit: vi.fn(),
  retract: vi.fn(),
}));
vi.mock("../../api/feedback", () => ({
  // The claim has no rating in these tests: `OutputActions` has its own.
  useFeedback: (_taskId: string, kind: string) => ({
    data: kind === "claim_flag" ? state.flags : [],
  }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: state.retract, isPending: false, isError: false }),
}));

const BODY = {
  kind: "claim_flag",
  surface: "report_claim_sidebar",
  task_id: "task-1",
  artefact_id: "report-1",
  claim_id: "claim-1",
};

/** The sheet's flag parts: two cited sources, then the action row. */
function renderSheet(openAtFlag = false) {
  return render(
    <ClaimFlagProvider
      taskId="task-1"
      artefactId="report-1"
      claimId="claim-1"
      openAtFlag={openAtFlag}
    >
      <ViewedSource citationIds={["cit-1", "cit-2"]}>
        <p>Source one</p>
      </ViewedSource>
      <ViewedSource citationIds={["cit-3"]}>
        <p>Source two</p>
      </ViewedSource>
      <ClaimActions copyText="A claim." />
    </ClaimFlagProvider>,
  );
}

beforeEach(() => {
  state.flags = [];
  state.submit.mockReset();
  state.retract.mockReset();
});
afterEach(() => vi.unstubAllGlobals());

describe("the claim report", () => {
  it("is closed until Report is pressed", async () => {
    const user = userEvent.setup();
    renderSheet();

    expect(screen.queryByLabelText("What is the problem?")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Report claim" }));

    expect(screen.getByLabelText("What is the problem?")).toBeInTheDocument();
  });

  it("requires the text", async () => {
    const user = userEvent.setup();
    renderSheet();

    await user.click(screen.getByRole("button", { name: "Report claim" }));
    await user.click(screen.getByRole("button", { name: "Submit report" }));

    expect(screen.getByRole("alert")).toHaveTextContent("Say what the problem is.");
    expect(state.submit).not.toHaveBeenCalled();
  });

  it("submits the text with the sources that came into view", async () => {
    const observers: Array<(entries: Array<{ isIntersecting: boolean }>) => void> = [];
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
    const user = userEvent.setup();
    renderSheet();

    // The second source scrolls into view; the first one never does.
    act(() => observers[1]([{ isIntersecting: true }]));
    await user.click(screen.getByRole("button", { name: "Report claim" }));
    await user.type(screen.getByLabelText("What is the problem?"), " The source says may ");
    await user.click(screen.getByRole("button", { name: "Submit report" }));

    expect(state.submit.mock.calls[0][0]).toEqual({
      ...BODY,
      provenance_viewed: ["cit-3"],
      note: "The source says may",
    });
  });

  it("shows an existing report, which can be changed or removed", async () => {
    state.flags = [
      { feedback_event_id: "event-0", target_id: "claim-9", payload: { note: "Other claim" } },
      { feedback_event_id: "event-1", target_id: "claim-1", payload: { note: "Too sure" } },
    ];
    const user = userEvent.setup();
    renderSheet();

    await user.click(screen.getByRole("button", { name: "Report claim" }));
    expect(screen.getByText("You reported this claim.")).toBeInTheDocument();
    expect(screen.getByText("Too sure")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByLabelText("What is the problem?")).toHaveValue("Too sure");

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Report claim" }));
    await user.click(screen.getByRole("button", { name: "Remove report" }));

    expect(state.retract.mock.calls[0][0]).toBe("event-1");
  });

  it("opens the form and scrolls to it when the sheet opens from the flag control", () => {
    const scrolled = vi.fn();
    const original = window.HTMLElement.prototype.scrollIntoView;
    window.HTMLElement.prototype.scrollIntoView = scrolled;
    try {
      renderSheet(true);
      expect(scrolled).toHaveBeenCalledOnce();
      expect(screen.getByLabelText("What is the problem?")).toBeInTheDocument();
    } finally {
      window.HTMLElement.prototype.scrollIntoView = original;
    }
  });
});

describe("ClaimHoverActions", () => {
  it("saves a thumb with no note panel, and Report opens the sheet at the report form", async () => {
    const onFlag = vi.fn();
    const user = userEvent.setup();
    render(
      <ClaimHoverActions
        taskId="task-1"
        artefactId="report-1"
        claimId="claim-1"
        copyText="A claim."
        onFlag={onFlag}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Good claim" }));
    expect(state.submit).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "rating", target_id: "claim-1", rating: "up", note: null }),
    );
    // The hover preview has no room for a form, and closes when the pointer leaves.
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Report claim" }));
    expect(onFlag).toHaveBeenCalledOnce();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy claim" })).toBeInTheDocument();
  });

  it("shows that the reader reported the claim", () => {
    state.flags = [{ feedback_event_id: "event-1", target_id: "claim-1", payload: {} }];
    render(
      <ClaimHoverActions
        taskId="task-1"
        artefactId="report-1"
        claimId="claim-1"
        copyText="A claim."
        onFlag={() => undefined}
      />,
    );

    expect(screen.getByRole("button", { name: "Report claim" }).className).toContain("bg-blue-tint-2");
  });
});
