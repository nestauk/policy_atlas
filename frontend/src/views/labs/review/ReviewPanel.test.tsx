import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../../../ui/radix/Tooltip";
import * as labsApi from "../labsApi";
import { ReviewPanel } from "./ReviewPanel";

vi.mock("../../../api/queries", () => ({ useTask: () => ({ data: { name: "School meals letter" } }) }));
vi.mock("../labsApi", () => ({
  useLabsObjects: vi.fn(),
  useLabsObject: vi.fn(),
  useLabsOp: vi.fn(),
  useLabsProgress: vi.fn(),
}));

const TEXT = "Thank you for your letter about language. Tutoring raised scores. It is the best plan in a generation.";

const judgement = (passage: string, support: string, title: string, quote: string) => ({
  passage_id: passage,
  source: { title, year: 2021, url: `https://doi.org/10.1/${passage}`, origin: "task" },
  support,
  relevance: 2,
  quote,
  note: "",
  quote_verified: support !== "not_about",
  weight: 0.8,
});

const REVIEW = {
  id: "r_1",
  kind: "review",
  status: "done",
  title: "Briefing",
  created_at: "2026-12-19T10:00:00Z",
  payload: {
    title: "Briefing",
    text: TEXT,
    claims: [
      {
        claim: "Tutoring raised reading scores.",
        quote: "Tutoring raised scores.",
        start: 42,
        end: 65,
        kind: "what_works",
        checked: true,
        verdict: "not_sure_mixed",
        near_threshold: false,
        summary: "Two trials disagree on whether tutoring raised reading.",
        judgements: [
          judgement("p1", "strong", "A tutoring trial", "tutoring raised reading by four months"),
          judgement("p2", "refutes", "A second trial", "no effect on reading"),
          judgement("p3", "not_about", "An unrelated survey", "children like books"),
        ],
      },
      {
        claim: "It is the best plan in a generation.",
        quote: "It is the best plan in a generation.",
        start: 66,
        end: 102,
        kind: "opinion",
        checked: false,
        verdict: null,
        near_threshold: false,
        judgements: [],
      },
    ],
  },
};

const checkSentence = vi.fn();

beforeEach(() => {
  vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [REVIEW] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
  vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: REVIEW } as unknown as ReturnType<typeof labsApi.useLabsObject>);
  vi.mocked(labsApi.useLabsProgress).mockReturnValue({ chat: undefined, updates: [], running: false, failed: false, latest: null, runs: [] });
  vi.mocked(labsApi.useLabsOp).mockImplementation(
    (_task, name) =>
      ({ mutate: name === "review.check_sentence" ? checkSentence : vi.fn(), isPending: false, error: null }) as unknown as ReturnType<typeof labsApi.useLabsOp>,
  );
});

function renderPanel() {
  render(
    <TooltipProvider>
      <MemoryRouter initialEntries={["/tasks/t1/labs/review"]}>
        <Routes>
          <Route path="/tasks/:taskId/labs/review" element={<ReviewPanel />} />
        </Routes>
      </MemoryRouter>
    </TooltipProvider>,
  );
}

describe("ReviewPanel", () => {
  it("opens a claim's verdict and the sources that bear on it, leaving out passages not about it", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Claim, Mixed: Tutoring raised reading scores." }));

    const panel = screen.getByRole("complementary", { name: "Evidence for this claim" });
    expect(within(panel).getByText("Verdict").nextElementSibling).toHaveTextContent("Mixed");
    expect(within(panel).getByText("Two trials disagree on whether tutoring raised reading.")).toBeInTheDocument();
    expect(within(panel).getByText("Sources · 2")).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: /A tutoring trial/ })).toHaveAttribute("href", "https://doi.org/10.1/p1");
    expect(within(panel).getByText("no effect on reading")).toBeInTheDocument();
    expect(within(panel).queryByText(/An unrelated survey/)).not.toBeInTheDocument();
  });

  it("titles a review nobody named with the task's name, not the first words of its text", () => {
    const untitled = { ...REVIEW, payload: { ...REVIEW.payload, title: REVIEW.payload.text.slice(0, 20) } };
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: untitled } as unknown as ReturnType<typeof labsApi.useLabsObject>);
    renderPanel();

    expect(screen.getByRole("heading", { name: "School meals letter" })).toBeInTheDocument();
  });

  it("marks an opinion as not checked", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Claim, Not checked: It is the best plan in a generation." }));

    const panel = screen.getByRole("complementary", { name: "Evidence for this claim" });
    expect(within(panel).getByText(/This is an opinion, not a factual claim/)).toBeInTheDocument();
  });

  it("while the review runs, shows the claims found so far, one still being checked without a verdict", () => {
    const [mixed, opinion] = REVIEW.payload.claims;
    const running = {
      ...REVIEW,
      status: "running",
      payload: { ...REVIEW.payload, claims: [{ ...mixed, verdict: null, judgements: [], pending: true }, opinion] },
    };
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: running } as unknown as ReturnType<typeof labsApi.useLabsObject>);
    renderPanel();

    expect(screen.getByText("0 of 1 claims checked")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Claim, Checking: Tutoring raised reading scores." }));
    const panel = screen.getByRole("complementary", { name: "Evidence for this claim" });
    expect(within(panel).getByText("Checking…")).toBeInTheDocument();
    // Until the review is done, the other sentences are plain text.
    expect(screen.queryByRole("button", { name: "Thank you for your letter about language." })).not.toBeInTheDocument();
  });

  it("checks any other sentence of the text with its offsets", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: "Thank you for your letter about language." }));
    fireEvent.click(screen.getByRole("button", { name: "Check this sentence" }));

    expect(checkSentence).toHaveBeenCalledWith({ id: "r_1", start: 0, end: 41 }, expect.anything());
  });

  it("with no review and nothing running, points to the Agent tab and offers no form", () => {
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    renderPanel();

    expect(screen.getByText("No reviews yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Agent tab" })).toHaveAttribute("href", "/tasks/t1");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("with several reviews, opens the newest and switches to another", () => {
    const older = { ...REVIEW, id: "r_0", title: "Older letter", payload: { ...REVIEW.payload, title: "Older letter" } };
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [REVIEW, older] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    vi.mocked(labsApi.useLabsObject).mockImplementation(
      (_task, id) => ({ isPending: false, isError: false, data: id === "r_0" ? older : REVIEW }) as unknown as ReturnType<typeof labsApi.useLabsObject>,
    );
    renderPanel();

    expect(screen.getByRole("heading", { name: "Briefing" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Older letter/ }));
    expect(screen.getByRole("heading", { name: "Older letter" })).toBeInTheDocument();
  });
});
