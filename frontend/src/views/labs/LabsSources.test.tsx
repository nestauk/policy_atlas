import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LabsSources } from "./LabsSources";

type Row = { id: string; status: string; payload: Record<string, unknown> };

const state = vi.hoisted(() => ({
  capability: "critical_review",
  objects: {} as Record<string, unknown>,
  refetch: vi.fn(),
}));

vi.mock("../../api/queries", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/queries")>()),
  useTask: () => ({ data: { task_id: "t1", name: "Labs task", capability: state.capability } }),
}));
vi.mock("./labsApi", () => ({
  useLabsObjects: (_taskId: string, kind: string) => state.objects[kind] ?? { data: [], isPending: false, isError: false },
}));

function rows(kind: string, data: Row[]) {
  state.objects = { [kind]: { data, isPending: false, isError: false, refetch: state.refetch } };
}

function renderSources(path = "/tasks/t1/sources") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/tasks/:taskId/sources/*" element={<LabsSources />} />
      </Routes>
    </MemoryRouter>,
  );
}

const judgement = (source: Record<string, unknown>) => ({ source });

beforeEach(() => {
  state.objects = {};
  state.refetch.mockClear();
});

describe("LabsSources, critical review", () => {
  beforeEach(() => {
    state.capability = "critical_review";
  });

  it("lists each weighed source once across settled reviews, with the claims it was evidence on", () => {
    const paper = { title: "Phonics at scale", year: 2021, url: "https://example.org/phonics", source_id: "s1", origin: "task" };
    const alex = { title: "Class size and outcomes", year: "2019", doi: "10.1/abc", origin: "openalex" };
    rows("review", [
      { id: "r_run", status: "running", payload: { claims: [{ judgements: [judgement({ title: "Not yet settled", source_id: "s9" })] }] } },
      {
        id: "r_2",
        status: "done",
        payload: { claims: [{ judgements: [judgement(paper), judgement(alex)] }, { judgements: [judgement(paper), judgement(paper)] }] },
      },
      { id: "r_1", status: "done", payload: { claims: [{ judgements: [judgement(paper)] }] } },
    ]);
    renderSources();

    const table = screen.getByRole("table", { name: "Sources" });
    const links = within(table).getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual(["https://example.org/phonics", "https://doi.org/10.1/abc"]);
    expect(within(table).getByText("Evidence on 3 claims")).toBeInTheDocument();
    expect(within(table).getByText("Evidence on 1 claim")).toBeInTheDocument();
    expect(within(table).getByText("OpenAlex")).toBeInTheDocument();
    expect(within(table).queryByText("Not yet settled")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/^2 sources$/);
  });

  it("shows the empty state before a review has weighed any source, on every Sources sub-path", () => {
    rows("review", []);
    renderSources("/tasks/t1/sources/landscape");
    expect(screen.getByText("No sources yet")).toBeInTheDocument();
    expect(screen.getByText("They appear here once a review has checked its claims.")).toBeInTheDocument();
  });

  it("shows the loading state, then the error state with a retry", async () => {
    state.objects = { review: { data: undefined, isPending: true, isError: false } };
    const first = renderSources();
    expect(screen.getByRole("status", { name: "Loading sources" })).toBeInTheDocument();
    first.unmount();

    state.objects = { review: { data: undefined, isPending: false, isError: true, refetch: state.refetch } };
    renderSources();
    expect(screen.getByRole("alert")).toHaveTextContent("Sources couldn't be loaded.");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(state.refetch).toHaveBeenCalled();
  });
});

describe("LabsSources, stakeholder mapping", () => {
  beforeEach(() => {
    state.capability = "stakeholder_mapping";
  });

  it("lists the newest settled map's papers once, with their authors capped, and counts them against the papers searched", () => {
    const shared = { id: "W1", title: "Early language gaps", year: 2020, url: null, doi: "https://doi.org/10.2/xyz" };
    rows("expert_map", [
      { id: "m_run", status: "running", payload: { experts: [{ name: "Running Rae", works: [{ id: "W9", title: "In flight" }] }] } },
      {
        id: "m_new",
        status: "succeeded",
        payload: {
          counts: { sources: 40 },
          experts: [
            ...["Ana", "Ben", "Cai", "Dee", "Eve"].map((name) => ({ name, works: [shared] })),
            { name: "Fay", works: [{ id: "W2", title: "Home learning visits", year: 2018, url: "https://example.org/w2", doi: null }] },
          ],
        },
      },
      { id: "m_old", status: "succeeded", payload: { experts: [{ name: "Old Oli", works: [{ id: "W7", title: "From the old map" }] }] } },
    ]);
    renderSources();

    const table = screen.getByRole("table", { name: "Sources" });
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(within(table).getByRole("link", { name: /Early language gaps/ })).toHaveAttribute("href", "https://doi.org/10.2/xyz");
    expect(within(table).getByText("By Ana, Ben, Cai +2")).toBeInTheDocument();
    expect(within(table).getByText("By Fay")).toBeInTheDocument();
    expect(within(table).queryByText("From the old map")).not.toBeInTheDocument();
    expect(within(table).queryByText("In flight")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/^2 of the 40 papers searched$/);
  });
});

describe("LabsSources, value for money", () => {
  beforeEach(() => {
    state.capability = "value_for_money";
  });

  it("lists the distinct sources the parameters cite, with the parameters using each, and never an assumption", () => {
    const stats = { title: "EYFS profile results", url: "https://example.gov/eyfs", quote: "576,700 children" };
    rows("value_model", [
      {
        id: "v_b",
        status: "active",
        payload: {
          parameters: [
            { label: "Children in a year group", evidence: "sourced", source: stats },
            { label: "Family take-up", evidence: "assumed", source: null },
          ],
        },
      },
      {
        id: "v_a",
        status: "active",
        payload: {
          parameters: [
            { label: "Children in a year group", evidence: "sourced", source: stats },
            { label: "Share at the expected level", evidence: "sourced", source: { ...stats, title: "EYFS profile results, Figure 3" } },
          ],
        },
      },
    ]);
    renderSources();

    const table = screen.getByRole("table", { name: "Sources" });
    expect(within(table).getAllByRole("link")).toHaveLength(1);
    expect(within(table).getByText("Used for Children in a year group, Share at the expected level")).toBeInTheDocument();
    expect(within(table).queryByText(/Family take-up/)).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/^1 source$/);
  });

  it("also lists the publications a sift kept, with the question each was found for", () => {
    rows("sift", [
      {
        id: "s_a",
        status: "done",
        payload: { question: "What does captioning a video cost?", publications: [{ title: "Captioning costs", year: 2020, doi: "10.1/c" }] },
      },
    ]);
    renderSources();
    const table = screen.getByRole("table", { name: "Sources" });
    expect(within(table).getByRole("link", { name: /Captioning costs/ })).toBeInTheDocument();
    expect(within(table).getByText("Found for “What does captioning a video cost?”")).toBeInTheDocument();
  });

  it("says plainly when the models cite no source", () => {
    rows("value_model", [
      { id: "v_a", status: "active", payload: { parameters: [{ label: "Family take-up", evidence: "assumed", source: null }] } },
    ]);
    renderSources();
    expect(screen.getByText("No sources cited")).toBeInTheDocument();
    expect(screen.getByText("No parameter in this task's cost-benefit models cites a source.")).toBeInTheDocument();
  });
});
