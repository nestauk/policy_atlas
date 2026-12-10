import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { PublicViewProvider } from "../publicView";
import { OutputRating } from "./OutputRating";

type Stored = { feedback_event_id: string; target_type: string; target_id: string; payload: object };
const state = vi.hoisted(() => ({
  elements: ["rating_section"] as string[],
  ratings: [] as Stored[],
  submit: vi.fn(),
}));
vi.mock("../../lib/feedback", () => ({
  feedbackEnabled: (element: string) => state.elements.includes(element),
}));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: state.ratings }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));

function renderRow(publicView = false, blockId: string | undefined = "block-1") {
  return render(
    <PublicViewProvider value={publicView}>
      <OutputRating taskId="task-1" type="section" id={blockId} copyText="A section." />
    </PublicViewProvider>,
  );
}

const thumb = () => screen.queryByRole("button", { name: "Bad section" });

beforeEach(() => {
  state.elements = ["rating_section"];
  state.ratings = [];
  state.submit.mockReset();
});

describe("OutputRating", () => {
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

  it("has its own flag, surface and reasons for each type of output", async () => {
    state.elements = ["rating_finding", "rating_assessment"];
    render(
      <>
        <OutputRating taskId="task-1" type="finding" id="finding-1" copyText="A finding." />
        <OutputRating taskId="task-1" type="assessment" id="page-1" copyText="A page." />
        <OutputRating taskId="task-1" type="toc_link" id="link-1" copyText="A link." />
      </>,
    );

    expect(screen.queryByRole("button", { name: "Bad link" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Report/ })).not.toBeInTheDocument();
    // Always visible, with its words: not the quiet form.
    expect(screen.getByRole("button", { name: "Copy assessment" })).toHaveTextContent("Copy");
    screen.getByRole("button", { name: "Bad finding" }).click();
    expect(state.submit.mock.calls[0][0]).toMatchObject({
      surface: "findings_row",
      target_type: "finding",
      target_id: "finding-1",
    });
    expect(await screen.findByRole("button", { name: "Wrong direction of effect" })).toBeInTheDocument();
  });

  it("reads a link as rated only for the evidence version on the page", () => {
    state.elements = ["rating_toc_link"];
    state.ratings = [
      { feedback_event_id: "event-1", target_type: "toc_link", target_id: "link-1:old", payload: { rating: "up" } },
    ];
    const link = (version: string) => (
      <OutputRating taskId="task-1" type="toc_link" id="link-1" storedId={`link-1:${version}`} copyText="A link." />
    );
    const shown = render(link("old"));
    expect(screen.getByRole("button", { name: "Good link" })).toHaveAttribute("aria-pressed", "true");

    shown.rerender(link("new"));
    expect(screen.getByRole("button", { name: "Good link" })).toHaveAttribute("aria-pressed", "false");
  });
});
