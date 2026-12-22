import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as labsApi from "../labsApi";
import { ExpertsPanel } from "./ExpertsPanel";

vi.mock("../../../api/queries", () => ({ useTask: () => ({ data: { name: "Early language experts" } }) }));
vi.mock("../labsApi", () => ({
  useLabsObjects: vi.fn(),
  useLabsObject: vi.fn(),
  useLabsProgress: vi.fn(() => ({ running: false, latest: null, updates: [], failed: false })),
}));

const ADA = {
  name: "Ada Lovelace",
  institution: "UCL",
  country: "GB",
  tier: "core",
  works: [{ id: "w1", title: "A trial of early language", year: 2023, url: "https://doi.org/10.1/w1" }],
  scores: { relevance: 2, recent_works: 4, recent_works_from: "openalex" },
  profile: {
    openalex_id: "https://openalex.org/A1",
    orcid: "https://orcid.org/0000-0001-0000-0001",
    h_index: 52,
    works_count: 310,
    cited_by_count: 12345,
    key_works: [{ title: "Language at school entry", year: 2016, cited_by_count: 1639, url: "https://doi.org/10.1/k1" }],
    prominent: true,
  },
  prominent: true,
  summary: "Studies language in young children. Leads a national trial of nursery talk.",
  reasons: ["Wrote two of this task's sources."],
};

const BOB = { ...ADA, name: "Bob Smith", tier: "related", profile: null, prominent: false, summary: null, reasons: ["Wrote one source."] };

const CARA = {
  ...ADA,
  name: "Cara Jones",
  tier: "related",
  profile: { ...ADA.profile, orcid: "0000-0002-0000-0002", h_index: 60, cited_by_count: 800 },
  summary: "Studies reading.",
};

/** The names down the list, in order. */
const order = () =>
  within(screen.getByRole("table", { name: "Experts" }))
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("button")[0].textContent);

const MAP = {
  id: "em_1",
  kind: "expert_map",
  status: "done",
  payload: { experts: [ADA, BOB], counts: { sources: 3, experts: 2, core: 1, prominent: 1 }, looked_up: true },
};

beforeEach(() => {
  vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [MAP] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
  vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: MAP } as unknown as ReturnType<typeof labsApi.useLabsObject>);
});

function renderPanel() {
  render(
    <MemoryRouter initialEntries={["/tasks/t1/labs/experts"]}>
      <Routes>
        <Route path="/tasks/:taskId/labs/experts" element={<ExpertsPanel />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ExpertsPanel", () => {
  it("narrows the list to core experts", () => {
    renderPanel();
    expect(screen.getByRole("button", { name: /Bob Smith/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Core only" }));

    expect(screen.queryByRole("button", { name: /Bob Smith/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Ada Lovelace/ })).toBeInTheDocument();
  });

  it("lists each researcher's first summary sentence, h-index, citations and ORCID link", () => {
    const map = { ...MAP, payload: { ...MAP.payload, experts: [ADA, CARA] } };
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: map } as unknown as ReturnType<typeof labsApi.useLabsObject>);
    renderPanel();
    const row = screen.getByRole("button", { name: "Ada Lovelace" }).closest("tr") as HTMLElement;

    expect(within(row).getByText("Studies language in young children.")).toBeInTheDocument();
    expect(within(row).queryByText(/national trial/)).not.toBeInTheDocument();
    expect(within(row).getByText("52")).toBeInTheDocument();
    expect(within(row).getByText("12,345")).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: "Ada Lovelace on ORCID (opens in a new tab)" })).toHaveAttribute(
      "href",
      "https://orcid.org/0000-0001-0000-0001",
    );
    // An ORCID given as a bare id links to its address too.
    expect(screen.getByRole("link", { name: "Cara Jones on ORCID (opens in a new tab)" })).toHaveAttribute(
      "href",
      "https://orcid.org/0000-0002-0000-0002",
    );
  });

  it("shows dashes and no summary or ORCID link for a researcher who was not looked up", () => {
    renderPanel();
    const row = screen.getByRole("button", { name: "Bob Smith" }).closest("tr") as HTMLElement;

    expect(within(row).getAllByText("–")).toHaveLength(2);
    expect(within(row).queryByRole("link")).not.toBeInTheDocument();
    expect(within(row).queryByText(/Studies/)).not.toBeInTheDocument();
  });

  it("sorts by a column, flips it on a second press, and keeps people without a value last", () => {
    const map = { ...MAP, payload: { ...MAP.payload, experts: [BOB, ADA, CARA] } };
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: map } as unknown as ReturnType<typeof labsApi.useLabsObject>);
    renderPanel();
    expect(order()).toEqual(["Bob Smith", "Ada Lovelace", "Cara Jones"]);
    const sortByHIndex = screen.getByRole("button", { name: "Sort by h-index" });

    fireEvent.click(sortByHIndex);
    expect(order()).toEqual(["Cara Jones", "Ada Lovelace", "Bob Smith"]);
    expect(sortByHIndex.closest("th")).toHaveAttribute("aria-sort", "descending");

    fireEvent.click(sortByHIndex);
    expect(order()).toEqual(["Ada Lovelace", "Cara Jones", "Bob Smith"]);
    expect(sortByHIndex.closest("th")).toHaveAttribute("aria-sort", "ascending");
  });

  it("opens an expert's dossier: their record, why they are suggested and their works", () => {
    renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /Ada Lovelace/ }));

    const dossier = screen.getByRole("complementary", { name: "Dossier" });
    expect(within(dossier).getByText("52")).toBeInTheDocument();
    expect(within(dossier).getByRole("link", { name: /ORCID/ })).toHaveAttribute("href", "https://orcid.org/0000-0001-0000-0001");
    expect(within(dossier).getByText("Wrote two of this task's sources.")).toBeInTheDocument();
    expect(within(dossier).getByRole("link", { name: /Language at school entry/ })).toHaveAttribute("href", "https://doi.org/10.1/k1");
    expect(within(dossier).getByRole("link", { name: /A trial of early language/ })).toHaveAttribute("href", "https://doi.org/10.1/w1");
  });

  it("while the map builds, shows the names grouped so far and says the record is being looked up", () => {
    const grouped = { ...ADA, profile: null, summary: null };
    const running = {
      ...MAP,
      status: "running",
      payload: { experts: [grouped, BOB], counts: MAP.payload.counts, looked_up: true, searched: true },
    };
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: running } as unknown as ReturnType<typeof labsApi.useLabsObject>);
    renderPanel();

    expect(screen.getByText("These researchers come from an OpenAlex search for the task's question.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Ada Lovelace/ }));
    const dossier = screen.getByRole("complementary", { name: "Dossier" });
    expect(within(dossier).getByText("Looking up…")).toBeInTheDocument();
    expect(within(dossier).queryByText("52")).not.toBeInTheDocument();
  });

  it("shows the map under the task's title with its counts", () => {
    renderPanel();
    expect(screen.getByRole("heading", { level: 1, name: "Early language experts" })).toBeInTheDocument();
    expect(screen.getByText("Researchers").nextElementSibling).toHaveTextContent("2");
    expect(screen.getByText("Prominent").nextElementSibling).toHaveTextContent("1");
  });

  it("lists the organisations that published policy documents, with their marks, count and examples", () => {
    const organisations = [
      {
        name: "Education Endowment Foundation",
        type: "think tank",
        country: "United Kingdom",
        documents: 1234,
        examples: [
          { title: "Early language guidance", year: 2021, url: "https://example.org/guidance" },
          { title: "Nursery talk review", year: null, url: null },
        ],
      },
    ];
    const map = { ...MAP, payload: { ...MAP.payload, organisations, counts: { ...MAP.payload.counts, organisations: 1 } } };
    vi.mocked(labsApi.useLabsObject).mockReturnValue({ isPending: false, isError: false, data: map } as unknown as ReturnType<typeof labsApi.useLabsObject>);
    renderPanel();
    const table = screen.getByRole("table", { name: "Organisations" });
    const row = within(table).getByText("Education Endowment Foundation").closest("tr") as HTMLElement;

    expect(screen.getByRole("heading", { level: 2, name: "Organisations" })).toBeInTheDocument();
    expect(within(row).getByText("Think tank · United Kingdom")).toBeInTheDocument();
    expect(within(row).getByText("1,234")).toBeInTheDocument();
    expect(within(row).getByRole("link", { name: /Early language guidance/ })).toHaveAttribute("href", "https://example.org/guidance");
    expect(within(row).getByText("(2021)")).toBeInTheDocument();
    expect(within(row).getByText("Nursery talk review")).toBeInTheDocument();
    expect(within(row).getAllByRole("link")).toHaveLength(1);
    expect(screen.getByText("Organisations", { selector: "dt" }).nextElementSibling).toHaveTextContent("1");
  });

  it("shows no organisations section or count when the map has none", () => {
    renderPanel();

    expect(screen.queryByRole("table", { name: "Organisations" })).not.toBeInTheDocument();
    expect(screen.queryByText("Organisations")).not.toBeInTheDocument();
  });

  it("opens an older map from the switch when the task has more than one", () => {
    const older = { ...MAP, id: "em_0", title: "First map", payload: { ...MAP.payload, experts: [BOB] } };
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [{ ...MAP, title: "Second map" }, older] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    vi.mocked(labsApi.useLabsObject).mockImplementation((_task, id) => ({ isPending: false, isError: false, data: id === "em_0" ? older : MAP }) as unknown as ReturnType<typeof labsApi.useLabsObject>);
    renderPanel();
    expect(screen.getByRole("button", { name: /Ada Lovelace/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("combobox", { name: "Expert map" }));
    fireEvent.click(screen.getByRole("option", { name: "First map" }));
    expect(screen.queryByRole("button", { name: /Ada Lovelace/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Bob Smith/ })).toBeInTheDocument();
  });

  it("with no map and nothing running, points to the Policy Agent", () => {
    vi.mocked(labsApi.useLabsObjects).mockReturnValue({ isPending: false, isError: false, data: [] } as unknown as ReturnType<typeof labsApi.useLabsObjects>);
    renderPanel();

    expect(screen.getByRole("status")).toHaveTextContent("No expert map yet. Ask the Policy Agent to build one.");
    expect(screen.getByRole("link", { name: "Policy Agent" })).toHaveAttribute("href", "/tasks/t1");
  });
});
