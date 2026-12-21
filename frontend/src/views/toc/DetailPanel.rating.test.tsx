/**
 * The action row in a link's detail panel (in-app feedback): under the
 * link's evidence, always visible, and only for a link that a check has
 * given evidence.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../../ui/radix/Tooltip";
import { DetailPanel } from "./DetailPanel";
import { linkId, TASK_ID, tocEvidenceFixture, tocGraphFixture } from "./fixture";

const state = vi.hoisted(() => ({ on: true, publicView: false, submit: vi.fn() }));
vi.mock("../../lib/feedback", () => ({
  feedbackEnabled: (element: string) => state.on && element === "rating_toc_link",
}));
vi.mock("../publicView", () => ({ usePublicView: () => state.publicView }));
vi.mock("../../api/feedback", () => ({
  useFeedback: () => ({ data: [] }),
  useSubmitFeedback: () => ({ mutate: state.submit, isPending: false, isError: false }),
  useRetractFeedback: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));
vi.mock("../../api/queries", () => ({
  useTocDocumentContext: vi.fn(() => ({ isPending: false, isError: false, data: undefined })),
  useSourceDossier: vi.fn(() => ({ data: undefined, isPending: false, isLoading: false, isError: false })),
}));

const PANEL = { width: "400px", separatorProps: {} } as never;

function renderLink(n: number) {
  const graph = tocGraphFixture();
  return render(
    <MemoryRouter>
      <TooltipProvider>
        <DetailPanel
          taskId={TASK_ID}
          graph={graph}
          evidence={tocEvidenceFixture()}
          selection={{ kind: "link", id: linkId(n) }}
          onClose={vi.fn()}
          editor={null}
          panel={PANEL}
        />
      </TooltipProvider>
    </MemoryRouter>,
  );
}

const thumb = () => screen.queryByRole("button", { name: "Bad link" });

beforeEach(() => {
  state.on = true;
  state.publicView = false;
  state.submit.mockReset();
});

describe("the action row in a link's panel", () => {
  it("rates the link, with the reasons of a link and no Report button", async () => {
    renderLink(3);
    thumb()?.click();

    expect(state.submit.mock.calls[0][0]).toMatchObject({
      surface: "toc_link_panel",
      target_type: "toc_link",
      target_id: linkId(3),
      rating: "down",
    });
    expect(await screen.findByRole("button", { name: "Verdict too strong" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Report link" })).not.toBeInTheDocument();
    // Always visible, with its words: not the hover form.
    expect(screen.getByRole("button", { name: "Copy link" })).toHaveTextContent("Copy");
  });

  it("copies the full reference of each source of the evidence, not the title alone", async () => {
    // `userEvent.setup()` gives the test page a clipboard.
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue(undefined);
    renderLink(3);
    await user.click(screen.getByRole("button", { name: "Copy link" }));

    const copied = writeText.mock.calls[0][0];
    expect(copied).toContain(
      "Sources:\nSmith, Jones (2022). Household purchases after the Transport for London advertising restriction. https://example.org/doc-2\n" +
        "Smith, Jones (2021). Children's exposure after Chile's Law 20.606. https://example.org/doc-1",
    );
  });

  it("is not on a link that is still being checked", () => {
    renderLink(9);

    expect(thumb()).not.toBeInTheDocument();
  });

  it("is not on a public view, and not with the flag off", () => {
    state.publicView = true;
    renderLink(3).unmount();
    expect(thumb()).not.toBeInTheDocument();

    state.publicView = false;
    state.on = false;
    renderLink(3);
    expect(thumb()).not.toBeInTheDocument();
  });
});
