import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { useSyncExternalStore } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createInitialRunStreamState } from "../store";
import { TooltipProvider } from "../ui/radix/Tooltip";
import { ArtefactView } from "./ArtefactView";
import { mockBaseline, mockBaselineArtefact } from "../mock/fixtures";
import { baselineMarkdown } from "./artefactPresentation";
import { measuresMarkdown, sectionList } from "./baseline/baselinePresentation";
import { basisLine } from "../ui/brand/measures";
import * as queries from "../api/queries";
import * as store from "../store";
import * as conversationState from "./workspace/chat/conversationState";

/**
 * Result for an options-scoping baseline: the question as its title, Key
 * findings first, closed sections with their summaries, the stored measures
 * and changes in groups, the reader's corrections while the check-in is
 * open, and a flagged sentence's mark.
 */

const TASK_ID = "02da1b53-7104-4724-9944-f145e165b847";

vi.mock("../api/queries", async (importOriginal) => {
  const actual = await importOriginal<typeof queries>();
  return {
    ...actual,
    useToc: () => ({ data: undefined }),
    useTask: vi.fn(),
    useArtefact: vi.fn(),
    useConversations: vi.fn(),
    useLandscape: vi.fn(),
    useApiClient: vi.fn(),
    useEvidence: vi.fn(),
    useFindings: vi.fn(),
    useSourceDossier: vi.fn(),
    useFunnel: vi.fn(),
    usePlan: vi.fn(),
    useRuns: vi.fn(),
    useLonglist: vi.fn(),
    useBaseline: vi.fn(),
    useTaskReport: vi.fn(),
  };
});

vi.mock("../store", async (importOriginal) => {
  const actual = await importOriginal<typeof store>();
  return { ...actual, useRunStream: vi.fn() };
});

vi.mock("./workspace/chat/conversationState", async (importOriginal) => {
  const actual = await importOriginal<typeof conversationState>();
  return {
    ...actual,
    useActiveConversation: vi.fn(),
    useConversationMutations: vi.fn(),
  };
});

vi.mock("../lib/title", () => ({ useDocumentTitle: vi.fn() }));

// The use question has its own tests; this file only checks where it mounts.
vi.mock("./feedback/OutputQuestion", () => ({ OutputQuestion: () => <div>Use question</div> }));

// The report view has its own tests; the switch only has to mount it.
vi.mock("./longlist/ReportView", () => ({
  ReportView: ({ taskId }: { taskId: string }) => <div>Report view for {taskId}</div>,
}));

// The longlist view is Phase 6.2's; the switch only has to mount it.
vi.mock("./longlist/LonglistView", () => ({
  LonglistView: ({ taskId, longlist }: { taskId: string; longlist: { run_id: string } }) => (
    <div>
      Longlist view for {taskId} from {longlist.run_id}
    </div>
  ),
}));

const GATE_WALK = {
  capability_run_id: "10000000-0000-4000-8000-000000000001",
  status: "paused",
  started_at: "2026-09-09T10:00:00Z",
  ended_at: null,
  plan_version: 1,
  // Synthesise (and the artefact it writes) has already happened by the
  // time the walk parks on the gate (task 044 review, C6).
  artefact_id: mockBaselineArtefact.artefact_id,
};

function renderBaseline({
  runs = [GATE_WALK],
  planVersion = 1,
  baselineConfirmed = null as { artefact_id: string; plan_version: number } | null,
  artefact = mockBaselineArtefact as unknown,
  hasLonglist = false,
  options = [] as unknown[],
  report = null as unknown,
  path = `/tasks/${TASK_ID}/result`,
  baseline = mockBaseline() as ReturnType<typeof mockBaseline> | null,
  readBaseline = undefined as (() => unknown) | undefined,
} = {}) {
  if (readBaseline === undefined)
    vi.mocked(queries.useBaseline).mockReturnValue({ data: baseline } as unknown as ReturnType<typeof queries.useBaseline>);
  else vi.mocked(queries.useBaseline).mockImplementation(readBaseline as typeof queries.useBaseline);
  vi.mocked(queries.useTask).mockReturnValue({
    data: {
      task_id: TASK_ID,
      name: "Cutting NEET numbers in Tower Hamlets",
      capability: "options_scoping",
      latest_run: { capability_run_id: GATE_WALK.capability_run_id, status: "paused" },
      is_owner: true,
      has_longlist: hasLonglist,
    },
  } as unknown as ReturnType<typeof queries.useTask>);
  vi.mocked(queries.useLonglist).mockReturnValue({
    isPending: false,
    data: hasLonglist ? { run_id: "run-longlist", options } : null,
  } as unknown as ReturnType<typeof queries.useLonglist>);
  vi.mocked(queries.useTaskReport).mockReturnValue({
    isPending: false,
    data: { report, reason: report === null ? "not_written" : null, option: null, to_assess: 0 },
  } as unknown as ReturnType<typeof queries.useTaskReport>);
  vi.mocked(queries.useArtefact).mockReturnValue({
    isPending: false,
    isError: false,
    data: artefact,
  } as unknown as ReturnType<typeof queries.useArtefact>);
  vi.mocked(queries.usePlan).mockReturnValue({
    data: { version: planVersion, scoping: { baseline_confirmed: baselineConfirmed } },
  } as unknown as ReturnType<typeof queries.usePlan>);
  vi.mocked(queries.useRuns).mockReturnValue({
    data: { data: runs },
  } as unknown as ReturnType<typeof queries.useRuns>);
  vi.mocked(queries.useConversations).mockReturnValue({
    data: { data: [] },
  } as unknown as ReturnType<typeof queries.useConversations>);
  vi.mocked(queries.useLandscape).mockReturnValue({ data: undefined } as unknown as ReturnType<
    typeof queries.useLandscape
  >);
  vi.mocked(queries.useFunnel).mockReturnValue({ data: undefined } as unknown as ReturnType<
    typeof queries.useFunnel
  >);
  vi.mocked(queries.useApiClient).mockReturnValue({} as ReturnType<typeof queries.useApiClient>);
  vi.mocked(store.useRunStream).mockReturnValue(createInitialRunStreamState());
  vi.mocked(conversationState.useActiveConversation).mockReturnValue({
    setActiveConversation: vi.fn(),
    openDraftChat: vi.fn(),
  } as unknown as ReturnType<typeof conversationState.useActiveConversation>);
  vi.mocked(conversationState.useConversationMutations).mockReturnValue({
    create: vi.fn(),
  } as unknown as ReturnType<typeof conversationState.useConversationMutations>);

  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <TooltipProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/tasks/:taskId/result" element={<ArtefactView />} />
          </Routes>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

const TITLE = mockBaselineArtefact.title;

/** The section with this heading, its own disclosure opened. */
async function openSection(user: ReturnType<typeof userEvent.setup>, title: string): Promise<HTMLElement> {
  const heading = screen.getByRole("heading", { level: 2, name: new RegExp(`^${title}`) });
  const section = heading.closest("section") as HTMLElement;
  const toggle = within(heading).queryByRole("button");
  if (toggle !== null && toggle.getAttribute("aria-expanded") === "false") await user.click(toggle);
  return section;
}

/** The section with this heading, it and every group of measures in it opened. */
async function openMeasures(user: ReturnType<typeof userEvent.setup>, title: string): Promise<HTMLElement> {
  const section = await openSection(user, title);
  for (const group of groupToggles(section)) if (group.getAttribute("aria-expanded") === "false") await user.click(group);
  return section;
}

/** The Show or Hide buttons of a section's groups of measures. */
function groupToggles(section: HTMLElement): HTMLElement[] {
  return within(section)
    .getAllByRole("button")
    .filter((button) => button.closest("h3, h4, h5") !== null);
}

type BaselineRead = { data: ReturnType<typeof mockBaseline>; isFetching: boolean };

/** The baseline read as a store the test sets, so the list read again after a
 *  write can land after the form has shut, as it does over the network. */
function storedBaseline(initial: BaselineRead) {
  let read = initial;
  const listeners = new Set<() => void>();
  function useStoredBaseline() {
    return useSyncExternalStore(
      (listener) => {
        listeners.add(listener);
        return () => listeners.delete(listener);
      },
      () => read,
    );
  }
  const land = (next: BaselineRead) =>
    act(() => {
      read = next;
      listeners.forEach((listener) => listener());
    });
  return { useStoredBaseline, land };
}

/** An API client whose measure writes all succeed. */
function succeedingWrites() {
  const ok = async () => ({ data: {}, error: undefined, response: { ok: true, status: 200 } });
  vi.mocked(queries.useApiClient).mockReturnValue({ PATCH: ok, DELETE: ok } as unknown as ReturnType<
    typeof queries.useApiClient
  >);
}

/** The name of the measure a pencil belongs to. */
function rowName(pencil: HTMLElement): string {
  return within(pencil.closest("tr") as HTMLElement).getAllByRole("button")[0].textContent ?? "";
}

describe("ArtefactView — the options-scoping baseline", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("is titled with its stored title and the line under it, with Key findings first", () => {
    renderBaseline();
    expect(screen.getByRole("heading", { level: 1, name: TITLE })).toBeInTheDocument();
    expect(screen.getByText(/^Current policy and where things stand, at \d+ \w+ \d{4}\.$/)).toBeInTheDocument();
    const outline = screen.getByRole("navigation", { name: /contents/i });
    expect(within(outline).getAllByRole("link")[0]).toHaveTextContent("Key findings");
    expect(screen.getByText(/^Around one young person in eight/)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Executive summary" })).not.toBeInTheDocument();
  });

  it("shows a closed section's summary in place of its text", () => {
    renderBaseline();
    expect(screen.getByText("Nearly a million young people are NEET, and the share who are inactive has grown.")).toBeInTheDocument();
    expect(screen.queryByText(/^In October to December 2024/)).not.toBeInTheDocument();
  });

  it("sets the trend's assumptions under their own sub-heading", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const section = await openSection(user, "Trend if nothing changes");
    expect(within(section).getByRole("heading", { level: 3, name: "What this trend assumes" })).toBeInTheDocument();
    expect(within(section).getAllByRole("listitem")).toHaveLength(2);
  });

  it("groups the measures in force by driver and the changes by where they stand, each with its count", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const inPlace = await openSection(user, "What is in place");
    expect(within(inPlace).getByRole("heading", { name: "Measures in force" })).toBeInTheDocument();
    const groups = within(inPlace).getAllByRole("button", { expanded: false }).concat(within(inPlace).getAllByRole("button", { expanded: true }));
    const names = groups.map((button) => button.textContent ?? "");
    expect(names.some((name) => name.startsWith("Leaving school without level 2 qualifications2 measures"))).toBe(true);
    expect(names.some((name) => name.startsWith("Local measures2 measures"))).toBe(true);
    const changing = await openSection(user, "What is already changing");
    const changeNames = within(changing).getAllByRole("button").map((button) => button.textContent ?? "");
    expect(changeNames.some((name) => name.startsWith("Announced3 changes"))).toBe(true);
    expect(changeNames.some((name) => name.startsWith("Being consulted on1 change"))).toBe(true);
    expect(changeNames.some((name) => name.startsWith("Dropped1 change"))).toBe(true);
  });

  it("starts every group of measures closed", async () => {
    const user = userEvent.setup();
    renderBaseline();
    for (const title of ["What is in place", "What is already changing"]) {
      const section = await openSection(user, title);
      expect(groupToggles(section).length).toBeGreaterThan(0);
      for (const group of groupToggles(section)) expect(group).toHaveAttribute("aria-expanded", "false");
      expect(within(section).queryByRole("table")).not.toBeInTheDocument();
    }
  });

  it("opens a row to its responsible body and its sources", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const inPlace = await openMeasures(user, "What is in place");
    await user.click(within(inPlace).getByRole("button", { name: "16 to 19 Bursary Fund" }));
    expect(within(inPlace).getByText("Responsible body")).toBeInTheDocument();
    expect(within(inPlace).getAllByText("Department for Education").length).toBeGreaterThan(0);
    expect(within(inPlace).getByText("Sources")).toBeInTheDocument();
    expect(within(inPlace).getByRole("button", { name: "Participation in education, training and employment age 16-18" })).toBeInTheDocument();
  });

  it("says a date the documents do not confirm, and why", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const inPlace = await openSection(user, "What is in place");
    await user.click(within(inPlace).getByRole("button", { name: /^Long-term health conditions/ }));
    await user.hover(within(inPlace).getByText("Not confirmed"));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(
      "The documents give a planned date of April 2025 and do not show that it started.",
    );
  });

  it("marks a corrected measure as the reader's, with what it was, and moves it to the changes", async () => {
    const user = userEvent.setup();
    const baseline = mockBaseline();
    const guarantee = baseline.measures[0];
    guarantee.changed_from = { state: "in_force", applies_in: guarantee.applies_in, events: guarantee.events, name: guarantee.name };
    guarantee.state = "announced";
    renderBaseline({ baseline });
    const changing = await openMeasures(user, "What is already changing");
    const row = within(changing).getByRole("button", { name: "Youth Guarantee" }).closest("tr") as HTMLElement;
    await user.hover(within(row).getByText("Changed by you"));
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Was: In force.");
  });

  it("marks a measure the reader added as added by them", async () => {
    const user = userEvent.setup();
    const baseline = mockBaseline();
    const bursary = baseline.measures.find((measure) => measure.name === "16 to 19 Bursary Fund");
    if (bursary === undefined) throw new Error("the fixture holds the bursary");
    bursary.origin = "user";
    renderBaseline({ baseline });
    const inPlace = await openMeasures(user, "What is in place");
    const row = within(inPlace).getByRole("button", { name: "16 to 19 Bursary Fund" }).closest("tr") as HTMLElement;
    expect(within(row).getByText("Added by you")).toBeInTheDocument();
    expect(within(row).queryByText("Changed by you")).not.toBeInTheDocument();
  });

  it("offers the pencil, Add a measure and Remove this measure while the check-in is open", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const inPlace = await openMeasures(user, "What is in place");
    expect(within(inPlace).getByRole("button", { name: "Add a measure" })).toBeInTheDocument();
    await user.click(within(inPlace).getAllByRole("button", { name: "Edit this measure" })[0]);
    expect(within(inPlace).getByRole("button", { name: "Remove this measure" })).toBeInTheDocument();
    expect(within(inPlace).getByRole("button", { name: "Save" })).toBeInTheDocument();
  });

  it("moves focus into a measure's form when it opens and back to its pencil when it shuts", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const inPlace = await openMeasures(user, "What is in place");
    const pencil = within(inPlace).getAllByRole("button", { name: "Edit this measure" })[0];
    await user.click(pencil);
    expect(document.activeElement).toBe(within(inPlace).getByRole("combobox", { name: "State" }));
    await user.click(within(inPlace).getByRole("button", { name: "Cancel" }));
    expect(document.activeElement).toBe(within(inPlace).getAllByRole("button", { name: "Edit this measure" })[0]);
  });

  it("moves focus into the new measure's form and back to Add a measure when it shuts", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const inPlace = await openSection(user, "What is in place");
    await user.click(within(inPlace).getByRole("button", { name: "Add a measure" }));
    expect(document.activeElement).toBe(within(inPlace).getByRole("textbox", { name: "Measure" }));
    await user.click(within(inPlace).getByRole("button", { name: "Cancel" }));
    expect(document.activeElement).toBe(within(inPlace).getByRole("button", { name: "Add a measure" }));
  });

  it("after a save, waits for the list read again and moves focus back to the measure's pencil", async () => {
    const user = userEvent.setup();
    const baseline = mockBaseline();
    const { useStoredBaseline, land } = storedBaseline({ data: baseline, isFetching: false });
    renderBaseline({ baseline, readBaseline: useStoredBaseline });
    succeedingWrites();
    const inPlace = await openMeasures(user, "What is in place");
    const name = rowName(within(inPlace).getAllByRole("button", { name: "Edit this measure" })[0]);
    await user.click(within(inPlace).getAllByRole("button", { name: "Edit this measure" })[0]);
    land({ data: baseline, isFetching: true });
    await user.click(within(inPlace).getByRole("button", { name: "Save" }));
    land({ data: { ...baseline, measures: [...baseline.measures] }, isFetching: false });
    await waitFor(() => expect(rowName(document.activeElement as HTMLElement)).toBe(name));
    expect(document.activeElement).toHaveAccessibleName("Edit this measure");
  });

  it("after a remove, moves focus to Add a measure once the list read again has dropped the row", async () => {
    const user = userEvent.setup();
    const baseline = mockBaseline();
    const { useStoredBaseline, land } = storedBaseline({ data: baseline, isFetching: false });
    renderBaseline({ baseline, readBaseline: useStoredBaseline });
    succeedingWrites();
    const inPlace = await openMeasures(user, "What is in place");
    const name = rowName(within(inPlace).getAllByRole("button", { name: "Edit this measure" })[0]);
    await user.click(within(inPlace).getAllByRole("button", { name: "Edit this measure" })[0]);
    land({ data: baseline, isFetching: true });
    await user.click(within(inPlace).getByRole("button", { name: "Remove this measure" }));
    land({ data: { ...baseline, measures: baseline.measures.filter((measure) => measure.name !== name) }, isFetching: false });
    expect(within(inPlace).queryByRole("button", { name })).not.toBeInTheDocument();
    await waitFor(() => expect(document.activeElement).toBe(within(inPlace).getByRole("button", { name: "Add a measure" })));
  });

  it("after a change is removed, moves focus to its section's heading, as that list has no Add a measure", async () => {
    const user = userEvent.setup();
    const baseline = mockBaseline();
    const { useStoredBaseline, land } = storedBaseline({ data: baseline, isFetching: false });
    renderBaseline({ baseline, readBaseline: useStoredBaseline });
    succeedingWrites();
    const changing = await openMeasures(user, "What is already changing");
    const name = rowName(within(changing).getAllByRole("button", { name: "Edit this measure" })[0]);
    await user.click(within(changing).getAllByRole("button", { name: "Edit this measure" })[0]);
    land({ data: baseline, isFetching: true });
    await user.click(within(changing).getByRole("button", { name: "Remove this measure" }));
    land({ data: { ...baseline, measures: baseline.measures.filter((measure) => measure.name !== name) }, isFetching: false });
    const heading = screen.getByRole("heading", { level: 2, name: /^What is already changing/ });
    await waitFor(() => expect(document.activeElement).toBe(within(heading).getByRole("button")));
  });

  it("names no kind over its title and still offers the download", () => {
    renderBaseline();
    const header = screen.getByRole("heading", { level: 1, name: TITLE }).closest("header") as HTMLElement;
    expect(within(header).queryByText("Baseline")).not.toBeInTheDocument();
    expect(within(header).getByRole("button", { name: /download/i })).toBeInTheDocument();
  });

  it("renders no edit control once the list is read-only", async () => {
    const user = userEvent.setup();
    renderBaseline({ baseline: { ...mockBaseline(), correctable: false } });
    const inPlace = await openMeasures(user, "What is in place");
    expect(within(inPlace).queryByRole("button", { name: "Edit this measure" })).not.toBeInTheDocument();
    expect(within(inPlace).queryByRole("button", { name: "Add a measure" })).not.toBeInTheDocument();
  });

  it("keeps a flagged sentence in place with its mark, which says why", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const section = await openSection(user, "What is in place");
    expect(within(section).getByText(/^The Youth Guarantee applies across England/)).toBeInTheDocument();
    const mark = within(section).getByRole("button", { name: "Unsupported: We could not confirm this in the cited document." });
    await user.hover(mark);
    await waitFor(() => expect(screen.getByRole("tooltip")).toHaveTextContent("We could not confirm this in the cited document."));
  });

  it("says a flagged figure was not found in the cited lines", async () => {
    const user = userEvent.setup();
    renderBaseline();
    const section = await openSection(user, "The problem now");
    expect(within(section).getByText(/^In England, 1.2 million 16 to 18 year olds/)).toBeInTheDocument();
    expect(
      within(section).getByRole("button", { name: "Unsupported: This figure was not found in the cited lines." }),
    ).toBeInTheDocument();
  });

  it("is dated by when the baseline was written, not by a run", () => {
    renderBaseline({ runs: [], artefact: { ...mockBaselineArtefact, created_at: "2026-11-30T10:00:00Z" } });
    expect(screen.getByText("Current policy and where things stand, at 30 November 2026.")).toBeInTheDocument();
  });

  it("opens at its top with focus on its title, and a report does not", () => {
    const view = renderBaseline();
    const title = screen.getByRole("heading", { level: 1, name: TITLE });
    expect(title).toHaveAttribute("tabindex", "-1");
    expect(document.activeElement).toBe(title);
    view.unmount();
    renderBaseline({ artefact: { ...mockBaselineArtefact, template: null } });
    expect(screen.getByRole("heading", { level: 1 })).not.toHaveAttribute("tabindex");
    expect(screen.getByRole("heading", { name: "Executive summary" })).toBeInTheDocument();
  });

  it("asks no use question on a baseline, and asks it on a report", () => {
    const view = renderBaseline();
    expect(screen.queryByText("Use question")).not.toBeInTheDocument();
    view.unmount();
    renderBaseline({ artefact: { ...mockBaselineArtefact, template: null } });
    expect(screen.getByText("Use question")).toBeInTheDocument();
  });

  it("states the basis at the foot", () => {
    renderBaseline();
    expect(screen.getByText("297 documents read: 118 in full, 179 as abstract only.")).toBeInTheDocument();
  });

  it("opens what was searched for at the foot, group by group, and shows nothing without a plan", async () => {
    const user = userEvent.setup();
    const { unmount } = renderBaseline();
    await user.click(screen.getByRole("button", { name: "What we searched for" }));
    expect(screen.getByRole("heading", { level: 3, name: "Department for Education" })).toBeInTheDocument();
    expect(screen.getByText("Young Person's Guarantee Scotland")).toBeInTheDocument();
    unmount();
    renderBaseline({ baseline: { ...mockBaseline(), search_plan: null } });
    expect(screen.queryByRole("button", { name: "What we searched for" })).not.toBeInTheDocument();
  });
});

describe("the baseline's Markdown download", () => {
  it("carries the title line, the measures and changes as lists, the basis and the citations", () => {
    const baseline = mockBaseline();
    const text = baselineMarkdown(
      mockBaselineArtefact,
      TITLE,
      "Current policy and where things stand, at 1 December 2026.",
      (title) => {
        const list = sectionList(title);
        return list === null ? [] : measuresMarkdown(baseline, list);
      },
      basisLine(baseline.basis),
    );
    expect(text).toContain(`# ${TITLE}`);
    expect(text).toContain("Current policy and where things stand, at 1 December 2026.");
    expect(text).toContain("### Measures in force");
    expect(text).toContain("- **Youth Guarantee** · Applies in England · Since April 2025");
    expect(text).toContain("### Announced");
    expect(text).toContain("297 documents read: 118 in full, 179 as abstract only.");
    expect(text).toMatch(/\[1\]/);
    expect(text).toContain("## References");
  });
});

describe("ArtefactView — the Result's view switch (task 045, deliverable 9)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("before a longlist exists there is no switch: the Result is the baseline", () => {
    renderBaseline();
    expect(screen.queryByRole("tablist", { name: "Result view" })).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 1, name: TITLE }),
    ).toBeInTheDocument();
  });

  it("once a longlist exists: Baseline · Longlist · Shortlist · Report, opening on the longlist, Report not yet available", () => {
    renderBaseline({ hasLonglist: true });
    const tabs = within(screen.getByRole("tablist", { name: "Result view" })).getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      "Baseline",
      "Longlist",
      "Shortlist",
      "Report",
    ]);
    expect(tabs[1]).toHaveAttribute("aria-selected", "true");
    // Locked as a lifecycle stage is, with no note.
    expect(tabs[3]).toBeDisabled();
    expect(screen.getByText(`Longlist view for ${TASK_ID} from run-longlist`)).toBeInTheDocument();
    expect(
      screen.queryByRole("heading", { level: 1, name: TITLE }),
    ).not.toBeInTheDocument();
  });

  it("switches to the baseline and back", async () => {
    const { default: userEvent } = await import("@testing-library/user-event");
    const user = userEvent.setup();
    renderBaseline({ hasLonglist: true });
    await user.click(screen.getByRole("tab", { name: "Baseline" }));
    expect(
      screen.getByRole("heading", { level: 1, name: TITLE }),
    ).toBeInTheDocument();
    expect(screen.queryByText(`Longlist view for ${TASK_ID} from run-longlist`)).not.toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Longlist" }));
    expect(screen.getByText(`Longlist view for ${TASK_ID} from run-longlist`)).toBeInTheDocument();
  });

  it("opens on the report once one is written, and ?view=longlist still opens the longlist", () => {
    const assessed = [{ option_id: "o1", assessment: { state: "assessed" } }];
    const { unmount } = renderBaseline({ hasLonglist: true, options: assessed, report: { report_id: "r1" } });
    expect(screen.getByRole("tab", { name: "Report" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText(`Report view for ${TASK_ID}`)).toBeInTheDocument();
    unmount();
    renderBaseline({ hasLonglist: true, options: assessed, report: { report_id: "r1" }, path: `/tasks/${TASK_ID}/result?view=longlist` });
    expect(screen.getByRole("tab", { name: "Longlist" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText(`Longlist view for ${TASK_ID} from run-longlist`)).toBeInTheDocument();
  });

  it("?view=baseline opens the baseline directly", () => {
    renderBaseline({ hasLonglist: true, path: `/tasks/${TASK_ID}/result?view=baseline` });
    expect(screen.getByRole("tab", { name: "Baseline" })).toHaveAttribute("aria-selected", "true");
    expect(
      screen.getByRole("heading", { level: 1, name: TITLE }),
    ).toBeInTheDocument();
  });
});
