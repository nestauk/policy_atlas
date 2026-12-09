import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PublicViewProvider } from "../publicView";
import { SectionRating } from "./SectionRating";

const state = vi.hoisted(() => ({ elements: ["rating_section"] as string[], submit: vi.fn() }));
vi.mock("../../lib/feedback", () => ({
  feedbackEnabled: (element: string) => state.elements.includes(element),
}));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: [] }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));

function renderRow(publicView = false, blockId: string | undefined = "block-1") {
  return render(
    <PublicViewProvider value={publicView}>
      <SectionRating taskId="task-1" blockId={blockId} copyText="A section." />
    </PublicViewProvider>,
  );
}

const thumb = () => screen.queryByRole("button", { name: "Bad section" });

beforeEach(() => {
  state.elements = ["rating_section"];
  state.submit.mockReset();
});

describe("SectionRating", () => {
  it("rates the section's first block, and has no Report button", () => {
    renderRow();
    thumb()?.click();

    expect(state.submit).toHaveBeenCalledWith({
      kind: "rating",
      surface: "report_section",
      task_id: "task-1",
      target_type: "section",
      target_id: "block-1",
      rating: "down",
      note: null,
    });
    expect(screen.queryByRole("button", { name: "Report section" })).not.toBeInTheDocument();
  });

  it("opens the reasons of a section after a thumbs-down", async () => {
    renderRow();
    thumb()?.click();

    expect(await screen.findByRole("button", { name: "Wrong emphasis" })).toBeInTheDocument();
  });

  it("is not on a public view, with the flag off, or on a section with no prose", () => {
    renderRow(true).unmount();
    expect(thumb()).not.toBeInTheDocument();

    renderRow(false, undefined).unmount();
    expect(thumb()).not.toBeInTheDocument();

    state.elements = [];
    renderRow();
    expect(thumb()).not.toBeInTheDocument();
  });
});
