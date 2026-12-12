import { useState } from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { awaitJob, watchFrames } from "../../api/frameBus";
import type { components } from "../../api/gen/types";
import type { SseFrame } from "../../api/sseFrame";
import { COPY } from "../../lib/vocabulary";
import { TooltipProvider } from "../../ui/radix/Tooltip";
import { PlanDocument } from "./PlanDocument";
import * as queries from "../../api/queries";

type PlanDraft = components["schemas"]["PlanDraft"];
type PlanOut = components["schemas"]["PlanOut"];

vi.mock("../../api/queries", () => ({
  usePlan: vi.fn(),
  useTask: vi.fn(),
  useRuns: vi.fn(),
  useLonglist: vi.fn(),
  useTocUploadFile: vi.fn(() => ({ data: undefined, isError: false })),
}));

const { patchMutate, confirmMutate, patchState } = vi.hoisted(() => ({
  patchMutate: vi.fn(),
  confirmMutate: vi.fn(),
  patchState: { isPending: false },
}));

vi.mock("../../api/mutations", () => ({
  useStartRun: () => ({ mutate: vi.fn(), isPending: false }),
  usePatchPlan: () => ({ mutate: patchMutate, isPending: patchState.isPending }),
  useConfirmBaseline: () => ({ mutate: confirmMutate, isPending: false }),
}));

const TASK_ID = "11111111-1111-1111-1111-111111111111";

const PANEL_LABELS = ["Research question", "Settings", "Search filters", "Screening rules"];

function emptyPlan(): PlanDraft {
  return {
    analysis_depth: null,
    assumptions: null,
    backend_scope: null,
    component_rationale: null,
    components: null,
    expected_artefact_shape: null,
    extract_profiles: null,
    grouping_facets: null,
    question: null,
    ready: false,
    scope_constraints: null,
    scoping_notes: null,
    screening_criteria: null,
    search_effort: null,
    section_budget: null,
    steering_mode: null,
    steps: [],
    time_band: null,
    title: null,
  };
}

function fullPlan(): PlanDraft {
  return {
    ...emptyPlan(),
    question: "How effective are school meals at raising uptake?",
    ready: true,
    scoping_notes: ["Primary schools only", "England"],
    screening_criteria: ["Peer-reviewed", "Published after 2015"],
    scope_constraints: {
      author_affiliation_countries: ["GB"],
      country_group: null,
      published_after: "2015-01-01",
      published_before: "2024-01-01",
      publisher_country: "GB",
      publisher_source: null,
    },
    search_effort: "standard",
    analysis_depth: "standard",
    backend_scope: "both",
    steering_mode: "moderate",
    time_band: "2-3 days",
    // The server's steps (task 058, N17): the labels and the card rows are
    // its words; search and screen share one row.
    steps: [
      { stage: "acquire", label: "Searching and screening", blurb: "Querying academic and policy databases.", row: "search_screen" },
      { stage: "screen", label: "Searching and screening", blurb: "Checking each title and abstract against your question.", row: "search_screen" },
      { stage: "synthesise", label: "Writing", blurb: "A cited report, checked claim by claim.", row: "synthesise" },
    ],
  };
}

function mockUsePlan(overrides: { data?: PlanOut | null; isPending?: boolean; isError?: boolean }) {
  vi.mocked(queries.usePlan).mockReturnValue(
    {
      data: undefined,
      isPending: false,
      isError: false,
      refetch: vi.fn(),
      ...overrides,
    } as unknown as ReturnType<typeof queries.usePlan>,
  );
}

function planOut(plan: PlanDraft): PlanOut {
  return { capability: "evidence_search", plan, status: "approved", version: 1 };
}

function renderPlan(onOverlayChange = vi.fn(), overlay = {}) {
  return render(
    <TooltipProvider delayDuration={0}>
      <PlanDocument
        taskId={TASK_ID}
        onClose={vi.fn()}
        overlay={overlay}
        onOverlayChange={onOverlayChange}
      />
    </TooltipProvider>,
  );
}

// --- Options scoping fixtures (task 044) ----------------------------------

type ScopingPlanDraft = components["schemas"]["ScopingPlanDraft"];
type ScopingConstraintOut = components["schemas"]["ScopingConstraintOut"];
type TaskLinkOut = components["schemas"]["TaskLinkOut"];
type RunOut = components["schemas"]["RunOut"];

function fullScopingPlan(overrides: Partial<ScopingPlanDraft> = {}): ScopingPlanDraft {
  return {
    title: "Cutting NEET numbers",
    question: "How can we reduce the number of young people not in education, employment or training?",
    intended_change: { text: "Fewer young people are NEET six months after leaving school.", origin: "from_your_question" },
    target_unit: { text: "16-24 year-olds at risk of becoming NEET", origin: "assumed" },
    where: { text: "United Kingdom", origin: "assumed" },
    outcomes: [{ text: "NEET rate at 6 months", origin: "from_your_question" }],
    constraints: [
      {
        text: "Only options a council can fund directly",
        kind: "boundary",
        origin: "your_call",
        checked_at: "longlist",
        country_group: null,
        published_after: null,
        published_before: null,
        languages: null,
        setting: false,
        default: null,
        aspect: null,
        hard: false,
      },
      {
        text: "Prefer a lower cost per participant",
        kind: "preference",
        origin: "your_call",
        checked_at: "assessment",
        country_group: null,
        published_after: null,
        published_before: null,
        languages: null,
        setting: false,
        default: null,
        aspect: null,
        hard: false,
      },
      {
        text: "UK evidence only",
        kind: "evidence_restriction",
        origin: "assumed",
        checked_at: "retrieval",
        country_group: null,
        published_after: null,
        published_before: null,
        languages: ["English"],
        setting: false,
        default: null,
        aspect: null,
        hard: false,
      },
    ],
    your_context: [
      { text: "We already run a careers service in every school.", type: "present_fact", turn_index: 1, test_as_condition: false },
      { text: "We plan to expand apprenticeships next year.", type: "commitment", turn_index: 2, test_as_condition: true },
    ],
    your_options: null,
    entry_branch: "explore",
    linked_task_ids: [],
    steering_mode: "moderate",
    steer_point_defaults: [],
    assumptions: [],
    steps: [
      { stage: "acquire", label: "Searching and screening", blurb: "Queries out to academic and policy databases.", row: "search_screen" },
      { stage: "synthesise", label: "Writing the baseline", blurb: "Setting out what happens if nothing changes.", row: "synthesise" },
    ],
    time_band: "10-15 minutes",
    baseline_confirmed: null,
    risk_appetite: "mostly_tried",
    ready: true,
    ...overrides,
  };
}

function scopingPlanOut(overrides: Partial<ScopingPlanDraft> = {}, version = 1): PlanOut {
  return {
    capability: "options_scoping",
    plan: null,
    scoping: fullScopingPlan(overrides),
    status: "approved",
    version,
  };
}

function mockUseTask(
  links: TaskLinkOut[] = [],
  activity: { has_longlist?: boolean; active_run?: RunOut | null } = {},
) {
  vi.mocked(queries.useTask).mockReturnValue(
    {
      data: { links, capability: "options_scoping", has_longlist: false, active_run: null, ...activity },
    } as unknown as ReturnType<typeof queries.useTask>,
  );
}

function mockUseLonglist(
  longlist: { plan_version: number; options: number; plan_inputs_changed?: boolean } | null,
) {
  vi.mocked(queries.useLonglist).mockReturnValue(
    {
      data:
        longlist === null
          ? null
          : {
              plan_version: longlist.plan_version,
              counts: { options: longlist.options },
              plan_inputs_changed: longlist.plan_inputs_changed ?? false,
            },
    } as unknown as ReturnType<typeof queries.useLonglist>,
  );
}

function mockUseRuns(runs: RunOut[] = []) {
  vi.mocked(queries.useRuns).mockReturnValue(
    { data: { data: runs } } as unknown as ReturnType<typeof queries.useRuns>,
  );
}

function baselineRun(overrides: Partial<RunOut> = {}): RunOut {
  return {
    capability_run_id: "run-1",
    task_id: TASK_ID,
    plan_id: "plan-1",
    plan_version: 1,
    status: "succeeded",
    started_at: "2026-09-01T00:00:00Z",
    ended_at: "2026-09-01T00:20:00Z",
    // The default status is `succeeded`, which can only have happened by
    // reaching synthesise (task 044 review, C6) — carries an artefact unless
    // a test overrides it.
    artefact_id: "artefact-1",
    ...overrides,
  };
}

beforeEach(() => {
  vi.mocked(queries.usePlan).mockReset();
  mockUseTask([]);
  mockUseRuns([]);
  mockUseLonglist(null);
  confirmMutate.mockReset();
});

describe("PlanDocument", () => {
  it("renders the trimmed plan sections", () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    renderPlan();
    for (const label of PANEL_LABELS) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.queryByText("How findings are grouped")).toBeNull();
    expect(screen.getByText("Plan steps")).toBeInTheDocument();
    // The band is the plan draft's own (task 058, N20: one table, on the server).
    expect(screen.getByText("Expected run time: 2-3 days")).toBeInTheDocument();
    // One line per card row, in the server's words.
    expect(screen.getAllByText("Searching and screening")).toHaveLength(1);
    expect(screen.getByText("Querying academic and policy databases.")).toBeInTheDocument();
    expect(screen.getByText("Writing")).toBeInTheDocument();
    expect(screen.getByText("2015–2024")).toBeInTheDocument();
    expect(screen.getByText("Source geography")).toBeInTheDocument();
    expect(screen.getByText("Academic + Policy (OpenAlex, Overton)")).toBeInTheDocument();
    expect(screen.getByText("Thoroughness")).toBeInTheDocument();
    expect(screen.getByText("Standard report")).toBeInTheDocument();
    expect(screen.getByText("Analysis level")).toBeInTheDocument();
    expect(screen.getByText("Full-text synthesis")).toBeInTheDocument();
  });

  it("shows none-selected for unset year and geography filters", () => {
    mockUsePlan({ data: planOut(emptyPlan()) });
    renderPlan();
    expect(screen.getByText("Publication years")).toBeInTheDocument();
    expect(screen.getByText("No preference")).toBeInTheDocument();
    expect(screen.getByText("None selected")).toBeInTheDocument();
    expect(screen.getAllByText(COPY.notDecided).length).toBeGreaterThan(0);
  });

  it("keeps the plan draft's own band while local settings change (N20)", () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    renderPlan(vi.fn(), { search_effort: "rapid", analysis_depth: "deep" });
    expect(screen.getByText("Expected run time: 2-3 days")).toBeInTheDocument();
    expect(screen.getByText("Custom")).toBeInTheDocument();
  });

  it("closes on Escape, and says so at the side panel's top right (task 058, N15)", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument taskId={TASK_ID} placement="side" onClose={onClose} overlay={{}} onOverlayChange={vi.fn()} />
      </TooltipProvider>,
    );
    expect(screen.queryByText("Esc closes")).toBeNull();
    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  // Owner, round 13: a press anywhere outside the plan closes it, as the
  // shared Sheet's outside press does; focus goes back to "See plan".
  it("closes on a press outside it, not on one inside it, in its menus or on a control that opens it", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(
      <TooltipProvider delayDuration={0}>
        <button type="button" data-plan-opener="">
          See plan
        </button>
        <p>The page</p>
        <PlanDocument taskId={TASK_ID} placement="side" onClose={onClose} overlay={{}} onOverlayChange={vi.fn()} />
      </TooltipProvider>,
    );
    await user.click(screen.getByRole("heading", { name: "Search plan" }));
    await user.click(screen.getByRole("button", { name: "See plan" }));
    await user.click(screen.getAllByRole("button", { name: "Edit" })[1]);
    await user.click(screen.getByRole("button", { name: "Search scope" }));
    await user.click(screen.getByRole("option", { name: "Focused" }));
    expect(onClose).not.toHaveBeenCalled();
    await user.click(screen.getByText("The page"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("gives focus back to the control that opened it when it closes", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const user = userEvent.setup();
    function Host() {
      const [open, setOpen] = useState(false);
      return (
        <TooltipProvider delayDuration={0}>
          <button type="button" data-plan-opener="" onClick={() => setOpen(true)}>
            See plan
          </button>
          {open && (
            <PlanDocument taskId={TASK_ID} placement="side" onClose={() => setOpen(false)} overlay={{}} onOverlayChange={vi.fn()} />
          )}
        </TooltipProvider>
      );
    }
    render(<Host />);
    await user.click(screen.getByRole("button", { name: "See plan" }));
    await user.click(screen.getByRole("button", { name: "Close the search plan" }));
    expect(screen.queryByRole("dialog", { name: "Search plan" })).toBeNull();
    expect(screen.getByRole("button", { name: "See plan" })).toHaveFocus();
  });

  it("takes focus as it opens, and closes when keyboard focus leaves it", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const user = userEvent.setup();
    function Host() {
      const [open, setOpen] = useState(false);
      return (
        <TooltipProvider delayDuration={0}>
          <button type="button" data-plan-opener="" onClick={() => setOpen(true)}>
            See plan
          </button>
          {open && (
            <PlanDocument taskId={TASK_ID} placement="side" onClose={() => setOpen(false)} overlay={{}} onOverlayChange={vi.fn()} />
          )}
          <button type="button">A control on the page</button>
        </TooltipProvider>
      );
    }
    render(<Host />);
    await user.click(screen.getByRole("button", { name: "See plan" }));
    const plan = screen.getByRole("dialog", { name: "Search plan" });
    expect(plan).toHaveFocus();
    await user.tab();
    expect(plan).toContainElement(document.activeElement as HTMLElement);
    act(() => screen.getByRole("button", { name: "A control on the page" }).focus());
    expect(screen.queryByRole("dialog", { name: "Search plan" })).toBeNull();
    expect(screen.getByRole("button", { name: "A control on the page" })).toHaveFocus();
  });

  // Owner, round 14: every open starts at the plan's top, its title in view.
  it("opens at its own top, and goes back there when its content first arrives", () => {
    const set = vi.fn();
    const original = Object.getOwnPropertyDescriptor(Element.prototype, "scrollTop");
    Object.defineProperty(Element.prototype, "scrollTop", {
      configurable: true,
      get: () => 0,
      set(value: number) {
        if ((this as Element).getAttribute("data-testid") === "plan-pane") set(value);
      },
    });
    mockUsePlan({ isPending: true, data: undefined });
    const view = render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument taskId={TASK_ID} placement="side" onClose={vi.fn()} overlay={{}} onOverlayChange={vi.fn()} />
      </TooltipProvider>,
    );
    expect(set).toHaveBeenCalledWith(0);
    set.mockClear();
    mockUsePlan({ data: planOut(fullPlan()) });
    view.rerender(
      <TooltipProvider delayDuration={0}>
        <PlanDocument taskId={TASK_ID} placement="side" onClose={vi.fn()} overlay={{}} onOverlayChange={vi.fn()} />
      </TooltipProvider>,
    );
    expect(set).toHaveBeenCalledWith(0);
    if (original !== undefined) Object.defineProperty(Element.prototype, "scrollTop", original);
  });

  it("leaves Escape to a field being edited", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument taskId={TASK_ID} placement="side" onClose={onClose} overlay={{}} onOverlayChange={vi.fn()} />
      </TooltipProvider>,
    );
    await user.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    await user.click(screen.getByRole("textbox"));
    await user.keyboard("{Escape}");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("picks a settings option from the app-chrome menu, not a native select", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onOverlayChange = vi.fn();
    const user = userEvent.setup();
    renderPlan(onOverlayChange);

    const edits = screen.getAllByRole("button", { name: "Edit" });
    await user.click(edits[1]);
    expect(screen.queryByRole("combobox")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Search scope" }));
    await user.click(screen.getByRole("option", { name: "Focused" }));
    expect(screen.getByRole("button", { name: "Thoroughness" })).toHaveTextContent("Custom");
    await user.click(screen.getByRole("button", { name: "Save" }));

    // Only the field that actually changed (rapid vs. the plan's "standard")
    // enters the overlay — analysis_depth and steering_mode are unchanged
    // from the plan's own values, so a dirty-only save omits them.
    expect(onOverlayChange).toHaveBeenCalledWith({ search_effort: "rapid" });
  });

  it("snaps both axes when a research-approach preset is picked", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onOverlayChange = vi.fn();
    const user = userEvent.setup();
    renderPlan(onOverlayChange);

    const edits = screen.getAllByRole("button", { name: "Edit" });
    await user.click(edits[1]);
    await user.click(screen.getByRole("button", { name: "Thoroughness" }));
    await user.click(screen.getByRole("option", { name: "Rapid overview" }));
    expect(screen.getByRole("button", { name: "Search scope" })).toHaveTextContent("Focused");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(onOverlayChange).toHaveBeenCalledWith(
      expect.objectContaining({ search_effort: "rapid", analysis_depth: "landscape" }),
    );
  });

  it("keeps the search-scope caps in an info hover, not as body copy", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const user = userEvent.setup();
    renderPlan();
    expect(screen.queryByText(/up to 100 papers and 50 policy documents/)).toBeNull();
    await user.hover(screen.getByRole("button", { name: "About Search scope" }));
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Focused: up to 100 papers and 50 policy documents");
  });

  it("keeps the analysis-level descriptions in an info hover, not as body copy", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const user = userEvent.setup();
    renderPlan();
    expect(screen.queryByText(/Themes, coverage and gaps across the screened evidence/)).toBeNull();
    await user.hover(screen.getByRole("button", { name: "About Analysis level" }));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(
      "Overview: Themes, coverage and gaps across the screened evidence",
    );
  });

  it("saves the research question locally without a task_agent turn", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onOverlayChange = vi.fn();
    const user = userEvent.setup();
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument
          taskId={TASK_ID}
          onClose={vi.fn()}
          overlay={{}}
          onOverlayChange={onOverlayChange}
        />
      </TooltipProvider>,
    );
    const [questionEdit] = screen.getAllByRole("button", { name: "Edit" });
    await user.click(questionEdit);
    const field = screen.getByDisplayValue("How effective are school meals at raising uptake?");
    await user.clear(field);
    await user.type(field, "A new question");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(onOverlayChange).toHaveBeenCalledWith({ question: "A new question" });
  });

  it("calls onClose when the close button is clicked", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument
          taskId={TASK_ID}
          onClose={onClose}
          overlay={{}}
          onOverlayChange={vi.fn()}
        />
      </TooltipProvider>,
    );
    await user.click(screen.getByRole("button", { name: "Close the search plan" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("docks from the centre overlay and offers Start search", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onDock = vi.fn();
    const user = userEvent.setup();
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument
          taskId={TASK_ID}
          placement="center"
          onClose={vi.fn()}
          onDock={onDock}
          overlay={{}}
          onOverlayChange={vi.fn()}
        />
      </TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: "Start search" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Move the plan to the side" }));
    expect(onDock).toHaveBeenCalledTimes(1);
  });

  it("hides the dock control when already on the side", () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument
          taskId={TASK_ID}
          placement="side"
          onClose={vi.fn()}
          onDock={vi.fn()}
          overlay={{}}
          onOverlayChange={vi.fn()}
        />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: "Move the plan to the side" })).toBeNull();
    expect(screen.getByRole("button", { name: "Start search" })).toBeInTheDocument();
  });

  it("keeps the title in the same column as the sections", () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument
          taskId={TASK_ID}
          placement="center"
          onClose={vi.fn()}
          onDock={vi.fn()}
          overlay={{}}
          onOverlayChange={vi.fn()}
        />
      </TooltipProvider>,
    );
    const title = screen.getByRole("heading", { name: "Search plan" });
    const column = title.closest("header")?.parentElement?.parentElement;
    expect(column).toContainElement(screen.getByRole("heading", { name: "Research question" }));
  });

  it("edits screening rules as separate inputs with add/remove", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onOverlayChange = vi.fn();
    const user = userEvent.setup();
    renderPlan(onOverlayChange);

    const edits = screen.getAllByRole("button", { name: "Edit" });
    await user.click(edits[3]);

    expect(screen.getByDisplayValue("Peer-reviewed")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Published after 2015")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Remove rule 2" }));
    expect(screen.queryByDisplayValue("Published after 2015")).toBeNull();

    await user.click(screen.getByRole("button", { name: "+ Add rule" }));
    const newField = screen.getByDisplayValue("");
    await user.type(newField, "New rule");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(onOverlayChange).toHaveBeenCalledWith({
      screening_criteria: ["Peer-reviewed", "New rule"],
    });
  });

  it("soft-rejects an overlong screening rule without writing the overlay", async () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    const onOverlayChange = vi.fn();
    const user = userEvent.setup();
    renderPlan(onOverlayChange);

    const edits = screen.getAllByRole("button", { name: "Edit" });
    await user.click(edits[3]);

    const field = screen.getByDisplayValue("Peer-reviewed");
    fireEvent.change(field, { target: { value: "x".repeat(1001) } });
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(onOverlayChange).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent("1000");
  });

  it("hides Edit and Start search when the plan is a read-only record", () => {
    mockUsePlan({ data: planOut(fullPlan()) });
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument
          taskId={TASK_ID}
          readOnly
          onClose={vi.fn()}
          overlay={{}}
          onOverlayChange={vi.fn()}
        />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start search" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Research question" })).toBeInTheDocument();
  });
});

describe("PlanDocument — options scoping (task 044)", () => {
  it("renders every scoping section with its Edit action (C18)", () => {
    mockUsePlan({ data: scopingPlanOut() });
    renderPlan();

    expect(screen.getByRole("heading", { name: "Scoping plan" })).toBeInTheDocument();
    const sectionLabels = [
      "Question and intended change",
      "Settings",
      "Constraints and preferences",
      "Your context",
      "Steps and check-ins",
    ];
    for (const label of sectionLabels) {
      expect(screen.getByRole("heading", { name: label })).toBeInTheDocument();
    }
    // Steps and check-ins has no Edit action, matching the ES's own Plan
    // steps section — every other section has one.
    expect(screen.getAllByRole("button", { name: "Edit" })).toHaveLength(sectionLabels.length - 1);
  });

  it("puts text in the Task Agent composer rather than opening an inline editor", async () => {
    mockUsePlan({ data: scopingPlanOut() });
    const user = userEvent.setup();
    const seeded: string[] = [];
    window.addEventListener("policy-atlas:seed-composer", (event) => {
      seeded.push((event as CustomEvent<string>).detail);
    });
    renderPlan();

    await user.click(screen.getAllByRole("button", { name: "Edit" })[0]);
    expect(seeded).toEqual(["Change the question or intended change: "]);
    // No inline form appeared — the section still shows its read view.
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("hides Starts from with no links", () => {
    mockUsePlan({ data: scopingPlanOut() });
    mockUseTask([]);
    renderPlan();
    expect(screen.queryByRole("heading", { name: "Starts from" })).toBeNull();
  });

  it("shows a flagged link", () => {
    mockUsePlan({ data: scopingPlanOut() });
    mockUseTask([
      {
        link_id: "link-1",
        source_task_id: "source-1",
        source_task_name: "Childhood obesity in Tower Hamlets",
        source_capability_run_id: "run-1",
        flagged: true,
      },
    ]);
    renderPlan();
    expect(screen.getByRole("heading", { name: "Starts from" })).toBeInTheDocument();
    const linkItem = screen
      .getAllByRole("listitem")
      .find((item) => item.textContent?.includes("Evidence search:") === true);
    expect(linkItem?.textContent).toContain("Evidence search: Childhood obesity in Tower Hamlets · linked");
    expect(linkItem?.textContent).toContain("no longer shares a project");
  });

  it("names no source the reader cannot open", () => {
    mockUsePlan({ data: scopingPlanOut() });
    mockUseTask([
      {
        link_id: "link-2",
        source_task_id: "source-2",
        source_task_name: null,
        source_capability_run_id: "run-2",
        flagged: true,
      },
    ]);
    renderPlan();
    const linkItem = screen
      .getAllByRole("listitem")
      .find((item) => item.textContent?.includes("Evidence search:") === true);
    expect(linkItem?.textContent).toContain("Evidence search: a task you can't open · linked");
    expect(linkItem?.textContent).not.toContain("null");
  });

  it("shows no depth setting", () => {
    mockUsePlan({ data: scopingPlanOut() });
    renderPlan();
    expect(screen.queryByText("Depth")).toBeNull();
  });

  it("shows the check-ins steering words, never the internal key", () => {
    mockUsePlan({ data: scopingPlanOut({ steering_mode: "unattended" }) });
    renderPlan();
    expect(screen.getByText("Run through without asking")).toBeInTheDocument();
  });

  it("renders origin tags with the ES's provenance words", () => {
    mockUsePlan({
      data: scopingPlanOut({
        target_unit: { text: "16-24 year-olds", origin: "assumed" },
        where: { text: "United Kingdom", origin: "your_call" },
      }),
    });
    renderPlan();
    expect(screen.getByText("(assumed, please check)")).toBeInTheDocument();
    expect(screen.getByText("(your choice)")).toBeInTheDocument();
  });

  it("renders the constraints table with the fixed effect sentence per kind and the right Checked at", () => {
    mockUsePlan({ data: scopingPlanOut() });
    renderPlan();

    expect(screen.getByText("Only options a council can fund directly")).toBeInTheDocument();
    expect(
      screen.getByText("Options that conflict are excluded, with the reason shown. You can include them again."),
    ).toBeInTheDocument();
    expect(screen.getByText("Longlist")).toBeInTheDocument();

    expect(
      screen.getByText(
        "Checked after assessment where costs or effects are comparable. Until then, a labelled guess that sorts and never excludes.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Assessment")).toBeInTheDocument();

    expect(screen.getByText("Retrieval")).toBeInTheDocument();
    expect(screen.getByText("Language: not yet applied at retrieval")).toBeInTheDocument();
  });

  it("renders Your context entries with their type word and test-as-condition flag", () => {
    mockUsePlan({ data: scopingPlanOut() });
    renderPlan();
    expect(screen.getByText(/We already run a careers service/)).toBeInTheDocument();
    expect(screen.getByText("(present fact)")).toBeInTheDocument();
    expect(screen.getByText("(commitment, test as a condition)")).toBeInTheDocument();
  });

  it("hides Your context entirely when there are none", () => {
    mockUsePlan({ data: scopingPlanOut({ your_context: [] }) });
    renderPlan();
    expect(screen.queryByRole("heading", { name: "Your context" })).toBeNull();
  });

  describe("start actions (owner correction 2026-09-09)", () => {
    it("no baseline walk yet: one primary action with the time band under it", () => {
      mockUsePlan({ data: scopingPlanOut() });
      mockUseRuns([]);
      renderPlan();
      expect(screen.getByRole("button", { name: "Confirm and build baseline" })).toBeInTheDocument();
      expect(screen.getByText("10-15 minutes")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Rebuild baseline" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Confirm plan and build longlist" })).toBeNull();
    });

    it("the latest walk is running or paused: no start actions — the gate's card and chat decide", () => {
      mockUsePlan({ data: scopingPlanOut(undefined, 1) });
      mockUseRuns([baselineRun({ status: "paused", plan_version: 1 })]);
      renderPlan();
      expect(screen.queryByRole("button", { name: "Confirm and build baseline" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Rebuild baseline" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Confirm plan and build longlist" })).toBeNull();
      expect(screen.queryByText("Plan confirmed", { exact: false })).toBeNull();
    });

    it("the latest walk finished and the plan has since moved to a later version: two actions", () => {
      mockUsePlan({ data: scopingPlanOut(undefined, 2) });
      mockUseRuns([baselineRun({ plan_version: 1 })]);
      renderPlan();
      expect(screen.getByRole("button", { name: "Rebuild baseline" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Confirm plan and build longlist" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Confirm and build baseline" })).toBeNull();
    });

    it("an aborted walk (Change the plan) at the same version: also two actions", () => {
      mockUsePlan({ data: scopingPlanOut(undefined, 1) });
      mockUseRuns([baselineRun({ status: "aborted", plan_version: 1 })]);
      renderPlan();
      expect(screen.getByRole("button", { name: "Rebuild baseline" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Confirm plan and build longlist" })).toBeInTheDocument();
    });

    it("confirmed for this version but no longlist and nothing running: says so, and Build longlist asks again", async () => {
      mockUsePlan({
        data: scopingPlanOut({ baseline_confirmed: { artefact_id: "artefact-1", plan_version: 1 } }, 1),
      });
      mockUseRuns([baselineRun({ plan_version: 1 })]);
      renderPlan();
      expect(screen.getByText("Plan confirmed · no longlist yet")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Rebuild baseline" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Confirm and build baseline" })).toBeNull();
      await userEvent.click(screen.getByRole("button", { name: "Build longlist" }));
      expect(confirmMutate).toHaveBeenCalledWith(
        { artefact_id: "artefact-1", plan_version: 1 },
        expect.anything(),
      );
    });

    it("the latest walk succeeded and the plan hasn't moved since: confirmed, even with no baseline_confirmed record yet", () => {
      mockUsePlan({ data: scopingPlanOut({ baseline_confirmed: null }, 1) });
      mockUseRuns([baselineRun({ plan_version: 1 })]);
      renderPlan();
      expect(screen.getByText("Plan confirmed · no longlist yet")).toBeInTheDocument();
    });
  });

  describe("the longlist's states (task 045, S13)", () => {
    const confirmedV2 = { baseline_confirmed: { artefact_id: "artefact-1", plan_version: 2 } };
    const longlistWalk = baselineRun({
      capability_run_id: "run-longlist",
      plan_version: 2,
      started_at: "2026-09-02T00:00:00Z",
      artefact_id: null,
    });
    const runningChild = {
      capability_run_id: "run-child",
      task_id: TASK_ID,
      plan_id: "plan-1",
      plan_version: 2,
      status: "running" as const,
      started_at: "2026-09-03T00:00:00Z",
      ended_at: null,
    };

    it("a longlist built from the plan on screen: Longlist built · N options, nothing to click", () => {
      mockUsePlan({ data: scopingPlanOut(confirmedV2, 2) });
      mockUseRuns([longlistWalk, baselineRun({ plan_version: 1 })]);
      mockUseTask([], { has_longlist: true });
      mockUseLonglist({ plan_version: 2, options: 14 });
      renderPlan();
      expect(screen.getByText("Longlist built · 14 options")).toBeInTheDocument();
      expect(screen.queryByText("Plan confirmed · no longlist yet")).toBeNull();
      expect(screen.queryByRole("button", { name: "Build longlist" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Rebuild longlist" })).toBeNull();
      expect(screen.queryByRole("button", { name: "Rebuild baseline" })).toBeNull();
    });

    it("the plan changed after the longlist: built from plan version N, and Rebuild longlist confirms the new version", async () => {
      mockUsePlan({ data: scopingPlanOut(confirmedV2, 3) });
      mockUseRuns([longlistWalk, baselineRun({ plan_version: 1 })]);
      mockUseTask([], { has_longlist: true });
      mockUseLonglist({ plan_version: 2, options: 14, plan_inputs_changed: true });
      renderPlan();
      expect(
        screen.getByText("Longlist built from plan version 2 · the plan has changed"),
      ).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Rebuild baseline" })).toBeNull();
      await userEvent.click(screen.getByRole("button", { name: "Rebuild longlist" }));
      expect(confirmMutate).toHaveBeenCalledWith(
        { artefact_id: "artefact-1", plan_version: 3 },
        expect.anything(),
      );
    });

    it("the longlist walk running after the confirm: Building the longlist, nothing to click", () => {
      mockUsePlan({ data: scopingPlanOut(confirmedV2, 2) });
      mockUseRuns([{ ...longlistWalk, status: "running", ended_at: null }, baselineRun({ plan_version: 1 })]);
      mockUseTask([], { active_run: { ...longlistWalk, status: "running", ended_at: null } });
      renderPlan();
      expect(screen.getByText("Building the longlist")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Build longlist" })).toBeNull();
    });

    it("a running option search (a child walk) disables the start actions, even after a plan change", () => {
      mockUsePlan({ data: scopingPlanOut(confirmedV2, 3) });
      mockUseRuns([runningChild, longlistWalk, baselineRun({ plan_version: 1 })]);
      mockUseTask([], { has_longlist: true, active_run: runningChild });
      mockUseLonglist({ plan_version: 2, options: 14, plan_inputs_changed: true });
      renderPlan();
      expect(screen.getByText("Building the longlist")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Rebuild longlist" })).toBeNull();
    });
  });

  it("a newer plan version that changed only the appetite leaves the longlist built, not rebuilt", () => {
    mockUsePlan({ data: scopingPlanOut({ baseline_confirmed: { artefact_id: "artefact-1", plan_version: 2 } }, 3) });
    mockUseRuns([baselineRun({ plan_version: 1 })]);
    mockUseTask([], { has_longlist: true });
    mockUseLonglist({ plan_version: 2, options: 14, plan_inputs_changed: false });
    renderPlan();
    expect(screen.getByText("Longlist built · 14 options")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Rebuild longlist" })).toBeNull();
  });

  it("shows the risk appetite and patches it directly, with no chat seeding", async () => {
    patchMutate.mockReset();
    mockUsePlan({ data: scopingPlanOut({ risk_appetite: "mostly_tried" }) });
    renderPlan();
    expect(screen.getByText("Risk appetite")).toBeInTheDocument();
    const select = screen.getByRole("combobox", { name: "Risk appetite" });
    expect(select).toHaveTextContent(/^Balanced:/);
    // Round 12: the app's dropdown, not the browser's.
    await userEvent.click(select);
    await userEvent.click(screen.getByRole("option", { name: /^Ambitious:/ }));
    expect(patchMutate).toHaveBeenCalledWith({ scoping: { risk_appetite: "open_to_untested" } });
  });

  it("disables the risk appetite select while its patch is in flight", () => {
    patchState.isPending = true;
    try {
      mockUsePlan({ data: scopingPlanOut({ risk_appetite: "mostly_tried" }) });
      renderPlan();
      expect(screen.getByRole("combobox", { name: "Risk appetite" })).toBeDisabled();
    } finally {
      patchState.isPending = false;
    }
  });

  it("hides Edit and the start area when the plan is a read-only record", () => {
    mockUsePlan({ data: scopingPlanOut() });
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument taskId={TASK_ID} readOnly onClose={vi.fn()} overlay={{}} onOverlayChange={vi.fn()} />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Confirm and build baseline" })).toBeNull();
    expect(screen.getByRole("heading", { name: "Question and intended change" })).toBeInTheDocument();
  });
});

describe("PlanDocument — options scoping, task 045 slots", () => {
  const transferability: ScopingConstraintOut = {
    text: "Transferable to United Kingdom",
    kind: "preference",
    origin: "assumed",
    checked_at: "assessment",
    country_group: null,
    published_after: null,
    published_before: null,
    languages: null,
    setting: false,
    default: "transferability",
    aspect: null,
    hard: false,
  };

  function withSlots(overrides: Partial<ScopingPlanDraft> = {}): PlanOut {
    const base = fullScopingPlan();
    return scopingPlanOut({
      constraints: [...(base.constraints ?? []), transferability],
      your_options: [
        {
          text: "A youth guarantee, like Finland's",
          design: {
            name: "Youth guarantee",
            description: "Every young person out of work is offered a job, training or education.",
            design_features: ["an offer within four months", "delivered through Jobcentre Plus"],
            outcomes_served: ["NEET rate at 6 months"],
            assumed: ["delivered through Jobcentre Plus"],
            version: 1,
          },
          turn_index: 3,
        },
        { text: "wage subsidies", design: null, turn_index: 3 },
      ],
      ...overrides,
    });
  }

  beforeEach(() => {
    patchMutate.mockClear();
  });

  it("shows the user's words and the proposed design, assumed features marked", () => {
    mockUsePlan({ data: withSlots() });
    renderPlan();
    expect(screen.getByRole("heading", { name: "Options you already have in mind" })).toBeInTheDocument();
    const [first, second] = screen.getAllByTestId("your-option");
    expect(first).toHaveTextContent("A youth guarantee, like Finland's");
    expect(first).toHaveTextContent("Proposed design: Youth guarantee");
    const features = Array.from(first.querySelectorAll("li")).map((item) => item.textContent);
    expect(features).toEqual(["an offer within four months", "delivered through Jobcentre Plus(assumed)"]);
    expect(second).toHaveTextContent("wage subsidies");
    expect(second).toHaveTextContent("No design yet");
  });

  it("the options section's Edit seeds the composer", async () => {
    mockUsePlan({ data: withSlots() });
    const user = userEvent.setup();
    const seeded: string[] = [];
    window.addEventListener("policy-atlas:seed-composer", (event) => {
      seeded.push((event as CustomEvent<string>).detail);
    });
    renderPlan();
    const section = screen
      .getByRole("heading", { name: "Options you already have in mind" })
      .closest("section");
    expect(section).not.toBeNull();
    await user.click(within(section as HTMLElement).getByRole("button", { name: "Edit" }));
    expect(seeded).toContain("Change the options I have in mind: ");
  });

  it("an empty list reads None; a slot not yet asked is hidden", () => {
    mockUsePlan({ data: withSlots({ your_options: [] }) });
    const { unmount } = renderPlan();
    expect(screen.getByRole("heading", { name: "Options you already have in mind" })).toBeInTheDocument();
    expect(screen.getByText("None")).toBeInTheDocument();
    unmount();

    mockUsePlan({ data: withSlots({ your_options: null }) });
    renderPlan();
    expect(screen.queryByRole("heading", { name: "Options you already have in mind" })).toBeNull();
  });

  it("shows the default preference as checked at assessment and assumed, with no guess", () => {
    mockUsePlan({ data: withSlots() });
    renderPlan();
    const row = screen.getByText("Transferable to United Kingdom").closest("tr");
    expect(row).not.toBeNull();
    expect(row).toHaveTextContent("checked at assessment · assumed");
    expect(row).toHaveTextContent("No guess before then.");
    expect(row).not.toHaveTextContent("labelled guess");
  });

  it("Remove drops the default preference by a direct plan edit", async () => {
    mockUsePlan({ data: withSlots() });
    const user = userEvent.setup();
    renderPlan();
    await user.click(screen.getByRole("button", { name: "Remove" }));
    expect(patchMutate).toHaveBeenCalledTimes(1);
    const body = patchMutate.mock.calls[0][0] as { scoping: { constraints: ScopingConstraintOut[] } };
    expect(body.scoping.constraints.map((c) => c.default)).toEqual([null, null, null]);
  });

  it("offers no Remove on a read-only plan", () => {
    mockUsePlan({ data: withSlots() });
    render(
      <TooltipProvider delayDuration={0}>
        <PlanDocument taskId={TASK_ID} readOnly onClose={vi.fn()} overlay={{}} onOverlayChange={vi.fn()} />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.getByText("checked at assessment · assumed")).toBeInTheDocument();
  });

  it("shows a boundary with no kind word and a consideration with its line, sentence and stated limit", () => {
    const base = fullScopingPlan();
    const consideration: ScopingConstraintOut = {
      ...transferability,
      text: "Only options a local authority can run",
      kind: "consideration",
      origin: "your_call",
      default: null,
      aspect: "who_decides",
      hard: true,
    };
    mockUsePlan({ data: scopingPlanOut({ constraints: [...(base.constraints ?? []), consideration] }) });
    renderPlan();
    const boundaryRow = screen.getByText("Only options a council can fund directly").closest("tr");
    expect(boundaryRow).not.toHaveTextContent("Requirement");
    expect(boundaryRow).toHaveTextContent("Options that conflict are excluded");
    const row = screen.getByText("Only options a local authority can run").closest("tr");
    expect(row).toHaveTextContent("Consideration · Who decides");
    expect(row).toHaveTextContent("Stated limit");
    expect(row).toHaveTextContent("Each option on the longlist is labelled by who can adopt it. It excludes nothing.");
  });

  it("lists a transferability consideration directly under the default preference", () => {
    const base = fullScopingPlan();
    const consideration: ScopingConstraintOut = {
      ...transferability,
      text: "Evidence should carry to a rural county",
      kind: "consideration",
      default: null,
      aspect: "transferability",
    };
    mockUsePlan({
      data: scopingPlanOut({ constraints: [transferability, ...(base.constraints ?? []), consideration] }),
    });
    renderPlan();
    const rows = screen.getAllByRole("row").map((r) => r.textContent ?? "");
    const at = rows.findIndex((t) => t.includes("Transferable to United Kingdom"));
    expect(rows[at + 1]).toContain("Evidence should carry to a rural county");
    expect(rows[at + 1]).toContain("Kept for the assessment. It excludes nothing.");
  });
});

/** What a 202 job throws when its failure frame carries no message: the error the action's caller gets. */
async function failedJob(code: string): Promise<unknown> {
  let deliver: (frame: SseFrame) => void = () => undefined;
  const watch = watchFrames((listener) => {
    deliver = listener;
    return () => undefined;
  });
  const failed = awaitJob(watch, "j1", "plan.updated", "plan.patch_failed").catch((error: unknown) => error);
  deliver({ type: "plan.patch_failed", job_id: "j1", code, message: null } as unknown as SseFrame);
  watch.stop();
  return failed;
}

describe("PlanDocument — theory of change (task 054)", () => {
  type TocPlanDraft = components["schemas"]["TocPlanDraft"];

  function tocPlanOut(overrides: Partial<TocPlanDraft> = {}): PlanOut {
    return {
      capability: "theory_of_change",
      plan: null,
      scoping: null,
      toc: {
        title: "Healthy weight",
        question: "How would an advertising ban reduce childhood obesity?",
        entry_point: "intervention_first",
        upload_id: null,
        intended_change: "Fewer children living with obesity",
        target_population: "children aged 4 to 11",
        intervention: "a junk-food advertising ban",
        dosage: null,
        existing_theory_text: null,
        where: "London",
        time_horizon: "within 5 years",
        context: null,
        published_after: "2000-01-01",
        published_before: null,
        assumptions: [],
        ready: true,
        ...overrides,
      },
      status: "approved",
      version: 1,
    };
  }

  it("renders the starting point, the change, the intervention and the context", () => {
    mockUsePlan({ data: tocPlanOut() });
    renderPlan();
    for (const label of ["Starting point", "The change", "Intervention", "Context"]) {
      expect(screen.getByText(label, { selector: "h3, h2, span, p, div" })).toBeInTheDocument();
    }
    expect(screen.getByText("From an intervention")).toBeInTheDocument();
    expect(screen.getByText("Fewer children living with obesity")).toBeInTheDocument();
    expect(screen.getByText("children aged 4 to 11")).toBeInTheDocument();
    expect(screen.getByText("a junk-food advertising ban")).toBeInTheDocument();
    expect(screen.getAllByText(COPY.notDecided).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Draft the theory" })).toBeEnabled();
    // No Evidence search sections or start button.
    expect(screen.queryByText("Research question")).not.toBeInTheDocument();
  });

  it("shows the evidence years and saves a changed range through the plan edit", () => {
    mockUsePlan({ data: tocPlanOut() });
    renderPlan();
    // Evidence search's words for the same filter (task 054, § 8).
    expect(screen.getByRole("heading", { name: "Search filters" })).toBeInTheDocument();
    expect(screen.getByText("Publication years")).toBeInTheDocument();
    expect(screen.getByText("From 2000")).toBeInTheDocument();
    const section = screen.getByText("Publication years").closest("section") as HTMLElement;
    fireEvent.click(within(section).getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Published from (year)"), { target: { value: "1995" } });
    fireEvent.change(screen.getByLabelText("Published until (year)"), { target: { value: "2010" } });
    fireEvent.click(within(section).getByRole("button", { name: "Save" }));
    expect(patchMutate).toHaveBeenCalledWith(
      { toc: { published_after: "1995-01-01", published_before: "2010-12-31" } },
      expect.anything(),
    );
  });

  it("says its own sentence when the edit's job failed with no message", async () => {
    const error = await failedJob("model_failed");
    patchMutate.mockImplementationOnce((_body, handlers: { onError: (error: unknown) => void }) => handlers.onError(error));
    mockUsePlan({ data: tocPlanOut() });
    renderPlan();
    const section = screen.getByText("Publication years").closest("section") as HTMLElement;
    fireEvent.click(within(section).getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Published from (year)"), { target: { value: "1995" } });
    fireEvent.click(within(section).getByRole("button", { name: "Save" }));
    expect(within(section).getByText("The edit couldn't be saved. Try again.")).toBeInTheDocument();
  });

  it("shows a pasted theory under the starting point", () => {
    mockUsePlan({
      data: tocPlanOut({ entry_point: "existing_theory", existing_theory_text: "Inputs lead to outputs." }),
    });
    renderPlan();
    expect(screen.getByText("From your own theory of change")).toBeInTheDocument();
    expect(screen.getByText("Inputs lead to outputs.")).toBeInTheDocument();
  });
});
