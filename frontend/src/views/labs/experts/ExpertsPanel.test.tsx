import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it, vi } from "vitest";

import * as labsApi from "../labsApi";
import { ExpertsPanel } from "./ExpertsPanel";

vi.mock("../labsApi", () => ({
  useLabsObjects: vi.fn(),
  useLabsObject: vi.fn(),
  useLabsOp: vi.fn(() => ({ mutate: vi.fn(), isPending: false, error: null })),
}));

function expert(name: string, overlooked: boolean) {
  return {
    name,
    institution: "UCL",
    country: "GB",
    works: [{ id: `w-${name}`, title: `Paper by ${name}`, year: 2025, url: null }],
    scores: { relevance: 1, recent_works: 1, recent_works_from: "task", impact: 1.2, policy_visibility: overlooked ? 0 : 2 },
    reasons: [`Reason for ${name}.`],
    overlooked,
    openalex_id: null,
  };
}

const MAP = {
  id: "em_1",
  kind: "expert_map",
  status: "done",
  payload: {
    experts: [expert("Ada Lovelace", true), expert("Bob Smith", false)],
    counts: { sources: 2, policy_documents: 1, experts: 2, overlooked: 1 },
    enriched: false,
  },
};

describe("ExpertsPanel", () => {
  it("narrows the table to overlooked experts", () => {
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [MAP] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: MAP } as unknown as ReturnType<typeof labsApi.useLabsObject>);

    render(
      <MemoryRouter initialEntries={["/tasks/t1/labs/experts"]}>
        <Routes>
          <Route path="/tasks/:taskId/labs/experts" element={<ExpertsPanel />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(screen.getByRole("button", { name: "Bob Smith" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "Overlooked only" }));

    expect(screen.queryByRole("button", { name: "Bob Smith" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ada Lovelace" }));
    expect(screen.getByText("Reason for Ada Lovelace.")).toBeInTheDocument();
  });
});
