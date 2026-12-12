import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MissingPaperPrompt, ScreeningOverrideButton } from "./MissingPaper";

type Resolution = { failure_stage: string | null; resolved_id: string | null };
const record = (resolution: Resolution) => ({ feedback_event_id: "event-1", resolution });

const state = vi.hoisted(() => ({
  reported: undefined as object | undefined,
  stored: undefined as object | undefined,
  failed: false,
  error: null as unknown,
  overrides: [] as Array<{ feedback_event_id: string; target_id: string }>,
  submit: vi.fn(),
  reset: vi.fn(),
  retract: vi.fn(),
}));
vi.mock("../../api/feedback", () => ({
  useSubmitFeedback: () => ({
    mutate: state.submit,
    reset: state.reset,
    data: state.reported,
    isPending: false,
    isError: false,
  }),
  useReportMissingPaper: () => ({
    mutate: state.submit,
    reset: state.reset,
    data: state.reported,
    stored: state.stored,
    isPending: false,
    isError: state.failed,
    error: state.error,
  }),
  useFeedback: () => ({ data: state.overrides }),
  useRetractFeedback: () => ({ mutate: state.retract, isPending: false, isError: false }),
}));

function renderForm() {
  return render(
    <MemoryRouter>
      <MissingPaperPrompt taskId="task-1" artefactId="artefact-1" surface="report_foot" />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  state.reported = undefined;
  state.stored = undefined;
  state.failed = false;
  state.error = null;
  state.overrides = [];
  state.submit.mockReset();
  state.reset.mockReset();
  state.retract.mockReset();
});

describe("MissingPaperPrompt", () => {
  it.each([
    [{ status: 503, code: "busy" }, "Policy Atlas is busy. Try again in a moment."],
    [{ status: 429 }, "Too many requests from your network. Try again in a minute."],
    [{ status: 500, code: "internal" }, "We could not send this. Try again."],
  ])("says busy or blocked when the server said so, else its own sentence (%o)", (error, words) => {
    state.failed = true;
    state.error = Object.assign(new Error("raw"), error);

    renderForm();

    expect(screen.getByRole("alert")).toHaveTextContent(words);
  });

  it("says that it is checking while the resolution is pending", () => {
    state.stored = record({ failure_stage: null, resolved_id: null });

    renderForm();

    expect(screen.getByRole("status")).toHaveTextContent("Checking where this paper went");
  });

  it("says that the report is saved when the check did not finish", () => {
    state.stored = record({ failure_stage: null, resolved_id: null });
    state.failed = true;

    renderForm();

    expect(screen.getByRole("status")).toHaveTextContent(
      "We couldn't check this just now. Your report is saved.",
    );
  });

  it.each([
    ["not_cited", "The search found this paper, but the report does not cite it."],
    ["not_selected", "The search found this paper, but the report does not cite it."],
    ["cited", "This paper is in the report's references."],
  ])("links a found paper (%s) to All sources", (stage, words) => {
    state.reported = record({ failure_stage: stage, resolved_id: "doc-7" });

    renderForm();

    expect(screen.getByRole("status")).toHaveTextContent(words);
    expect(screen.getByRole("link", { name: "Open it in All sources" })).toHaveAttribute(
      "href",
      "/tasks/task-1/sources/all?status=all&source=doc-7",
    );
  });

  it.each([
    ["screened_out_s1", "Recorded as a screening override."],
    ["screened_out_s2", "Recorded as a screening override."],
    ["not_retrieved", "Added to the checks we run on every search update."],
    ["unresolved", "Thanks — we couldn't match this automatically; we'll review it."],
  ])("confirms %s with no link", (stage, words) => {
    state.reported = record({ failure_stage: stage, resolved_id: "x" });

    renderForm();

    expect(screen.getByRole("status")).toHaveTextContent(words);
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("shows the stage that the lookup's answer brings", () => {
    state.stored = record({ failure_stage: null, resolved_id: null });
    state.reported = record({ failure_stage: "not_retrieved", resolved_id: "10.1000/x" });

    renderForm();

    expect(screen.getByRole("status")).toHaveTextContent("The search did not find this paper.");
  });

  it("sends the input, with the reason only after it is opened", async () => {
    const user = userEvent.setup();
    renderForm();
    const send = screen.getByRole("button", { name: "Check this search" });
    expect(send).toBeDisabled();
    expect(screen.queryByLabelText(/Why does it matter/)).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("Expected a paper that isn't here?"), " 10.1000/x ");
    await user.click(screen.getByRole("button", { name: "Add why it matters (optional)" }));
    await user.type(screen.getByLabelText(/Why does it matter/), "The main UK trial");
    await user.click(send);

    expect(state.submit).toHaveBeenCalledWith({
      kind: "missing_paper",
      surface: "report_foot",
      task_id: "task-1",
      artefact_id: "artefact-1",
      raw_input: "10.1000/x",
      why: "The main UK trial",
    });
  });

  it("replaces the row with the confirmation and Add another", async () => {
    state.reported = record({ failure_stage: "not_cited", resolved_id: "doc-7" });
    const user = userEvent.setup();
    renderForm();

    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open it in All sources" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add another" }));
    expect(state.reset).toHaveBeenCalledOnce();
  });
});

describe("ScreeningOverrideButton", () => {
  it("records the override with no free text", async () => {
    const user = userEvent.setup();
    render(<ScreeningOverrideButton taskId="task-1" sourceId="doc-1" title="A paper" />);
    const button = screen.getByRole("button", { name: "Should have been kept: A paper" });
    expect(button).toHaveAttribute("aria-pressed", "false");

    await user.click(button);

    expect(state.submit).toHaveBeenCalledWith({
      kind: "screening_override",
      surface: "screened_out_row",
      task_id: "task-1",
      source_id: "doc-1",
    });
  });

  it("shows a stored override as pressed, and a second click retracts it", async () => {
    state.overrides = [{ feedback_event_id: "event-3", target_id: "doc-1" }];
    const user = userEvent.setup();
    render(<ScreeningOverrideButton taskId="task-1" sourceId="doc-1" title="A paper" />);
    const button = screen.getByRole("button", { name: "Should have been kept: A paper" });
    expect(button).toHaveAttribute("aria-pressed", "true");

    await user.click(button);

    expect(state.retract).toHaveBeenCalledWith("event-3");
  });
});
