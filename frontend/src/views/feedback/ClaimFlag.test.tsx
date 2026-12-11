import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ClaimActions, ClaimHoverActions } from "./ClaimFlag";

const state = vi.hoisted(() => ({ submit: vi.fn(), retract: vi.fn() }));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: [] }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: state.retract, isPending: false, isError: false }),
}));

const CLAIM = { taskId: "task-1", artefactId: "report-1", claimId: "claim-1", copyText: "A claim." };

beforeEach(() => {
  state.submit.mockReset();
  state.retract.mockReset();
});

describe("ClaimActions", () => {
  it("has no Report button, and a thumbs-down asks for the reasons of a claim", async () => {
    const user = userEvent.setup();
    render(<ClaimActions {...CLAIM} />);

    expect(screen.queryByRole("button", { name: "Report claim" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Bad claim" }));
    await user.click(screen.getByRole("button", { name: "Overstated" }));
    await user.click(screen.getByRole("button", { name: "Misses nuance" }));
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(state.submit.mock.calls[1][0]).toEqual(
      expect.objectContaining({
        kind: "rating",
        target_type: "claim",
        target_id: "claim-1",
        rating: "down",
        reasons: ["overstated", "misses_nuance"],
      }),
    );
  });

  it("opens the panel and scrolls to it when the sheet opens from a thumbs-down", () => {
    const scrolled = vi.fn();
    const original = window.HTMLElement.prototype.scrollIntoView;
    window.HTMLElement.prototype.scrollIntoView = scrolled;
    try {
      render(<ClaimActions {...CLAIM} openAtPanel />);
      expect(scrolled).toHaveBeenCalledOnce();
      expect(screen.getByRole("group", { name: "What is wrong?" })).toBeInTheDocument();
    } finally {
      window.HTMLElement.prototype.scrollIntoView = original;
    }
  });
});

describe("ClaimHoverActions", () => {
  it("saves a thumb with no panel, and a thumbs-down opens the sheet", async () => {
    const onDown = vi.fn();
    const user = userEvent.setup();
    render(<ClaimHoverActions {...CLAIM} onDown={onDown} />);

    await user.click(screen.getByRole("button", { name: "Good claim" }));
    expect(state.submit).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "rating", target_id: "claim-1", rating: "up", note: null }),
    );
    expect(onDown).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Bad claim" }));
    expect(state.submit).toHaveBeenLastCalledWith(expect.objectContaining({ rating: "down" }));
    expect(onDown).toHaveBeenCalledOnce();
    // The hover preview has no room for a form, and closes when the pointer leaves.
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Report claim" })).not.toBeInTheDocument();
  });
});
