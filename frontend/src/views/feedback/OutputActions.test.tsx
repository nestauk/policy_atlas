import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { OutputActions } from "./OutputActions";

type Stored = {
  feedback_event_id: string;
  target_type: string;
  target_id: string;
  payload: object;
};
const state = vi.hoisted(() => ({
  ratings: [] as Stored[],
  submit: vi.fn(),
  retract: vi.fn(),
}));
const track = vi.hoisted(() => vi.fn());
vi.mock("../../lib/analytics", () => ({ track }));

vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: state.ratings }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: state.retract, isPending: false, isError: false }),
}));

const BODY = {
  kind: "rating",
  surface: "report_claim_sidebar",
  task_id: "task-1",
  artefact_id: "report-1",
  target_type: "claim",
  target_id: "claim-1",
};

function renderRow(withReport = true) {
  return render(
    <OutputActions
      taskId="task-1"
      artefactId="report-1"
      target={{ type: "claim", id: "claim-1" }}
      surface="report_claim_sidebar"
      noun="claim"
      copyText="A claim."
      report={withReport ? (close) => <button onClick={close}>Close the form</button> : undefined}
    />,
  );
}

beforeEach(() => {
  state.ratings = [];
  state.submit.mockReset();
  state.retract.mockReset();
  track.mockReset();
});

describe("OutputActions", () => {
  it("copies the text and says so", async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
    renderRow();

    await user.click(screen.getByRole("button", { name: "Copy claim" }));

    expect(writeText).toHaveBeenCalledWith("A claim.");
    expect(await screen.findByRole("status")).toHaveTextContent("Copied");
    // The event names the type of output and the task. It has no text.
    expect(track.mock.calls).toEqual([["output_copied", { task_id: "task-1", output_type: "claim" }]]);
  });

  it("saves a thumb on the first click, then the optional note", async () => {
    const user = userEvent.setup();
    renderRow();

    await user.click(screen.getByRole("button", { name: "Bad claim" }));
    expect(state.submit.mock.calls[0][0]).toEqual({ ...BODY, rating: "down", note: null });

    await user.type(screen.getByLabelText(/Tell us more/), "Too sure");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(state.submit.mock.calls[1][0]).toEqual({ ...BODY, rating: "down", note: "Too sure" });
    expect(screen.queryByLabelText(/Tell us more/)).not.toBeInTheDocument();
  });

  it("does not save again when the note is empty", async () => {
    const user = userEvent.setup();
    renderRow();

    await user.click(screen.getByRole("button", { name: "Bad claim" }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(state.submit).toHaveBeenCalledOnce();
  });

  it("shows the saved thumb as pressed, and a second click retracts it", async () => {
    state.ratings = [
      // The same id on another type of output is not this output's rating.
      { feedback_event_id: "event-0", target_type: "report", target_id: "claim-1", payload: { rating: "down" } },
      { feedback_event_id: "event-1", target_type: "claim", target_id: "claim-1", payload: { rating: "up" } },
    ];
    const user = userEvent.setup();
    renderRow();
    const up = screen.getByRole("button", { name: "Good claim" });

    expect(up).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Bad claim" })).toHaveAttribute("aria-pressed", "false");
    await user.click(up);

    expect(state.retract).toHaveBeenCalledWith("event-1");
    expect(state.submit).not.toHaveBeenCalled();
  });

  it("opens the caller's report form from Report, and the form can close it", async () => {
    const user = userEvent.setup();
    renderRow();
    const report = screen.getByRole("button", { name: "Report claim" });

    expect(report).toHaveAttribute("aria-expanded", "false");
    await user.click(report);
    expect(report).toHaveAttribute("aria-expanded", "true");
    await user.click(screen.getByRole("button", { name: "Close the form" }));

    expect(screen.queryByRole("button", { name: "Close the form" })).not.toBeInTheDocument();
  });

  it("has no Report button without a report form", () => {
    renderRow(false);

    expect(screen.queryByRole("button", { name: "Report claim" })).not.toBeInTheDocument();
  });

  it("saves a thumbs-up and opens no panel", async () => {
    const user = userEvent.setup();
    renderRow();

    await user.click(screen.getByRole("button", { name: "Good claim" }));

    expect(state.submit.mock.calls[0][0]).toEqual({ ...BODY, rating: "up", note: null });
    expect(screen.queryByLabelText(/Tell us more/)).not.toBeInTheDocument();
  });

  describe("on an output with reasons, in the quiet form", () => {
    const FINDING = {
      kind: "rating",
      surface: "findings_row",
      task_id: "task-1",
      target_type: "finding",
      target_id: "finding-1",
    };

    function renderQuiet() {
      return render(
        <div className="group">
          <p>A finding.</p>
          <OutputActions
            taskId="task-1"
            target={{ type: "finding", id: "finding-1" }}
            surface="findings_row"
            noun="finding"
            copyText="A finding."
            reasons={{ wrong_number: "Wrong number", other: "Other" }}
            quiet
          />
        </div>,
      );
    }

    it("saves a thumbs-down on the click, then the chosen reasons and the note", async () => {
      const user = userEvent.setup();
      renderQuiet();

      await user.click(screen.getByRole("button", { name: "Bad finding" }));
      expect(state.submit.mock.calls[0][0]).toEqual({ ...FINDING, rating: "down", note: null });

      await user.click(screen.getByRole("button", { name: "Wrong number" }));
      await user.click(screen.getByRole("button", { name: "Other" }));
      await user.click(screen.getByRole("button", { name: "Other" }));
      await user.click(screen.getByRole("button", { name: "Save" }));

      expect(state.submit.mock.calls[1][0]).toEqual({
        ...FINDING,
        rating: "down",
        reasons: ["wrong_number"],
        note: null,
      });
    });

    it("sends the copy event with its own type of output and no text", async () => {
      const user = userEvent.setup();
      vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
      renderQuiet();

      await user.click(screen.getByRole("button", { name: "Copy finding" }));

      await screen.findByRole("status");
      expect(track.mock.calls).toEqual([["output_copied", { task_id: "task-1", output_type: "finding" }]]);
    });

    it("has no Report button and no words, and the keyboard reaches it", async () => {
      const user = userEvent.setup();
      const { container } = renderQuiet();
      const row = container.querySelector(".group > div");

      expect(screen.queryByRole("button", { name: "Report finding" })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Copy finding" })).toHaveTextContent("");
      // Hidden by opacity only: the buttons stay in the tab order.
      expect(row).toHaveClass("opacity-0", "group-hover:opacity-100", "group-focus-within:opacity-100");
      await user.tab();
      expect(screen.getByRole("button", { name: "Copy finding" })).toHaveFocus();
    });

    it("stays visible when the output has a rating", () => {
      state.ratings = [
        { feedback_event_id: "event-1", target_type: "finding", target_id: "finding-1", payload: { rating: "up" } },
      ];
      const { container } = renderQuiet();

      expect(container.querySelector(".group > div")).not.toHaveClass("opacity-0");
      expect(screen.getByRole("button", { name: "Copy finding" })).toHaveTextContent("Copy");
    });
  });
});
