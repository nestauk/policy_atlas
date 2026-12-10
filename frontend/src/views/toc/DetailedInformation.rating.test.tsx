/**
 * The action row of each section of the theory-of-change report (in-app
 * feedback): Copy with the reference numbers, and the thumbs.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../../ui/radix/Tooltip";
import { ReportBody, tocSectionCopyText } from "./DetailedInformation";
import { TASK_ID, tocGraphFixture } from "./fixture";

const state = vi.hoisted(() => ({ submit: vi.fn() }));
vi.mock("../../lib/feedback", () => ({
  feedbackEnabled: (element: string) => element === "rating_section",
}));
vi.mock("../publicView", () => ({ usePublicView: () => false }));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: [] }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));
vi.mock("../../api/queries", () => ({
  useTocDocumentContext: vi.fn(() => ({ isPending: false, isError: false, data: undefined })),
  useSourceDossier: vi.fn(() => ({ data: undefined, isPending: false, isLoading: false, isError: false })),
}));

function renderReport(version: string | null) {
  const graph = tocGraphFixture();
  graph.report = { ...graph.report!, version };
  return render(
    <MemoryRouter>
      <TooltipProvider>
        <ReportBody taskId={TASK_ID} graph={graph} rows={new Map()} arriving="" onSelect={vi.fn()} onPathway={vi.fn()} onOpenReference={vi.fn()} />
      </TooltipProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => state.submit.mockReset());

describe("the action row of a theory-of-change report section", () => {
  it("gives each section of the report a row, and rates the section by its key", async () => {
    const user = userEvent.setup();
    renderReport("v1");
    await user.click(screen.getByRole("button", { name: "Show all" }));

    const downs = screen.getAllByRole("button", { name: "Bad section" });
    // Summary, Pathways, How it could fail, What to test first, How it could
    // be expanded, Supporting activities, Assumptions. The References have none.
    expect(downs).toHaveLength(7);
    await user.click(downs[1]);

    expect(state.submit.mock.calls[0][0]).toMatchObject({
      surface: "report_section",
      target_type: "toc_section",
      target_id: TASK_ID,
      section_key: "pathways",
      rating: "down",
    });
  });

  it("has no row for a report with no version", () => {
    renderReport(null);

    expect(screen.queryByRole("button", { name: "Bad section" })).not.toBeInTheDocument();
  });

  it("copies a section with its reference numbers, then each source that they name", () => {
    const sources = [
      { n: 1, citation: "Smith (2020) One.", url: "https://example.org/1", authors: [] },
      { n: 2, citation: "Lee (2021) Two.", url: null, authors: [] },
      { n: 3, citation: "Not cited.", url: null, authors: [] },
    ];

    expect(tocSectionCopyText(["It fell [1][2].", "", "It held [1]."], sources)).toBe(
      "It fell [1][2].\n\nIt held [1].\n\nSources:\n[1] Smith (2020) One. [https://example.org/1]\n[2] Lee (2021) Two.",
    );
    expect(tocSectionCopyText(["No numbers."], sources)).toBe("No numbers.");
  });
});
