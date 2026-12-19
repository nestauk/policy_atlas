import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import * as labsApi from "../labsApi";
import { ReviewPanel } from "./ReviewPanel";

vi.mock("../labsApi", () => ({
  useLabsObjects: vi.fn(),
  useLabsObject: vi.fn(),
  useLabsOp: vi.fn(() => ({ mutate: vi.fn(), isPending: false, error: null })),
}));

const REVIEW = {
  id: "r_1",
  kind: "review",
  status: "done",
  title: "Briefing",
  created_at: "2026-12-19T10:00:00Z",
  payload: {
    title: "Briefing",
    text: "Intro. Tutoring raised scores. End.",
    claims: [
      {
        claim: "Tutoring raised reading scores.",
        quote: "Tutoring raised scores.",
        start: 7,
        end: 30,
        kind: "what_works",
        importance: "central",
        tally: { supports: 0, contradicts: 0, unclear: 1 },
        stances: [
          {
            passage_id: "p1",
            source: { title: "A tutoring trial", year: 2021, url: "https://doi.org/10.1/x", origin: "openalex" },
            stance: "unclear",
            quote: "tutoring had no effect",
            note: "Different age group.",
            quote_verified: false,
          },
        ],
      },
    ],
  },
};

describe("ReviewPanel", () => {
  it("opens a highlighted claim's sources, flagging a quote not found in its source", () => {
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [REVIEW] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: REVIEW } as unknown as ReturnType<typeof labsApi.useLabsObject>);

    render(
      <MemoryRouter initialEntries={["/tasks/t1/labs/review"]}>
        <Routes>
          <Route path="/tasks/:taskId/labs/review" element={<ReviewPanel />} />
        </Routes>
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Claim: Tutoring raised reading scores." }));

    expect(screen.getByRole("link", { name: /A tutoring trial/ })).toHaveAttribute("href", "https://doi.org/10.1/x");
    expect(screen.getByText("tutoring had no effect")).toBeInTheDocument();
    expect(screen.getByText(/quote was not found in the source/)).toBeInTheDocument();
  });
});
