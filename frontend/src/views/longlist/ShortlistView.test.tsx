import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { MOCK_OPTION_ID_NO_IN_SCOPE, mockLonglist } from "../../mock/fixtures";
import { ShortlistView } from "./ShortlistView";
import { CARD_FROM_SHORTLIST } from "./OptionCard";
import { assessedLine } from "../../ui/brand/assessment";
import { holdsPlace } from "./longlistPresentation";
import { PublicViewProvider } from "../publicView";
import { RISK_APPETITE_LABELS } from "../workspace/planVocabulary";
import {
  MOCK_OPTION_ID_ADDED_BY_YOU,
  MOCK_OPTION_ID_PACKAGE,
} from "../../mock/fixtures";
import * as queries from "../../api/queries";
import * as mutations from "../../api/mutations";
import * as shortlistNote from "./shortlistNote";

vi.mock("../../api/queries", () => ({
  useTask: vi.fn(),
  usePlan: vi.fn(),
  useRuns: vi.fn(),
  useOptionAssessment: vi.fn(),
}));

const excludeMutate = vi.fn();
const includeMutate = vi.fn();
const addMutate = vi.fn();

const shortlistMutate = vi.fn();
const unshortlistMutate = vi.fn();
const suggestMutate = vi.fn();
const patchMutate = vi.fn();
/** The error Suggest more's mutation reports; null while it has not failed. */
let suggestError: unknown = null;

vi.mock("../../api/mutations", () => ({
  useAddOption: vi.fn(),
  useOptionVerb: vi.fn(),
  useShortlistVerb: vi.fn(),
  useSuggestMore: vi.fn(),
  usePatchPlan: vi.fn(),
  useStartAssessments: vi.fn(),
}));

const assessMutate = vi.fn();
/** The error Assess's mutation reports; null while it has not failed. */
let assessError: unknown = null;

const noteMutate = vi.fn();
let notePending = false;
vi.mock("./shortlistNote", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./shortlistNote")>()),
  useRefreshShortlistNote: vi.fn(),
}));

const TASK_ID = "11111111-1111-1111-1111-111111111111";

function renderShortlist(
  taskOverrides: Partial<{ active_run: unknown }> = {},
  adjust?: (longlist: ReturnType<typeof mockLonglist>) => void,
  runs: { purpose?: string | null; status: string; capability_run_id: string }[] = [],
  where: string | null = null,
) {
  vi.mocked(queries.useTask).mockReturnValue(
    {
      data: { name: "NEET task", capability: "options_scoping", active_run: taskOverrides.active_run ?? null },
    } as unknown as ReturnType<
      typeof queries.useTask
    >,
  );
  // An empty task id is the public link's "never ask" (the plan is owner-only).
  vi.mocked(queries.usePlan).mockImplementation(
    (taskId) =>
      ({
        data:
          taskId === ""
            ? undefined
            : { scoping: { question: "How can we cut the NEET rate?", where: where === null ? null : { text: where } } },
      }) as unknown as ReturnType<typeof queries.usePlan>,
  );
  vi.mocked(mutations.useOptionVerb).mockImplementation(
    (_taskId, verb) =>
      ({ mutate: verb === "exclude" ? excludeMutate : includeMutate, isPending: false }) as unknown as ReturnType<
        typeof mutations.useOptionVerb
      >,
  );
  vi.mocked(mutations.useShortlistVerb).mockImplementation(
    (_taskId, verb) =>
      ({ mutate: verb === "shortlist" ? shortlistMutate : unshortlistMutate, isPending: false }) as unknown as ReturnType<
        typeof mutations.useShortlistVerb
      >,
  );
  vi.mocked(mutations.useSuggestMore).mockReturnValue(
    { mutate: suggestMutate, isPending: false, isError: suggestError !== null, error: suggestError } as unknown as ReturnType<
      typeof mutations.useSuggestMore
    >,
  );
  vi.mocked(mutations.usePatchPlan).mockReturnValue(
    { mutate: patchMutate, isPending: false, isError: false } as unknown as ReturnType<typeof mutations.usePatchPlan>,
  );
  vi.mocked(mutations.useStartAssessments).mockReturnValue(
    { mutate: assessMutate, isPending: false, isError: assessError !== null, error: assessError } as unknown as ReturnType<
      typeof mutations.useStartAssessments
    >,
  );
  vi.mocked(queries.useOptionAssessment).mockReturnValue(
    { data: { basis: { held: 24 } } } as unknown as ReturnType<typeof queries.useOptionAssessment>,
  );
  vi.mocked(queries.useRuns).mockReturnValue({ data: { data: runs } } as unknown as ReturnType<typeof queries.useRuns>);
  vi.mocked(mutations.useAddOption).mockReturnValue(
    { mutate: addMutate, isPending: false } as unknown as ReturnType<typeof mutations.useAddOption>,
  );
  vi.mocked(shortlistNote.useRefreshShortlistNote).mockImplementation(
    () => ({ mutate: noteMutate, isPending: notePending }) as unknown as ReturnType<typeof shortlistNote.useRefreshShortlistNote>,
  );
  const longlist = mockLonglist();
  adjust?.(longlist);
  return render(
    <PublicViewProvider value={publicLink}>
      <MemoryRouter initialEntries={[`/tasks/${TASK_ID}/result`]}>
        <Routes>
          <Route path="/tasks/:taskId/result" element={<ShortlistView taskId={TASK_ID} longlist={longlist} />} />
        </Routes>
      </MemoryRouter>
    </PublicViewProvider>,
  );
}

/** Whether the next render sits in the public link's view (round 12). */
let publicLink = false;

beforeEach(() => {
  publicLink = false;
  shortlistMutate.mockClear();
  unshortlistMutate.mockClear();
  suggestMutate.mockClear();
  patchMutate.mockClear();
  suggestError = null;
  assessMutate.mockClear();
  assessError = null;
  excludeMutate.mockClear();
  includeMutate.mockClear();
  addMutate.mockClear();
  noteMutate.mockClear();
  notePending = false;
});

describe("ShortlistView — the Shortlist result view (task 055)", () => {
  async function openShortlist(
    taskOverrides: Parameters<typeof renderShortlist>[0] = {},
    adjust?: Parameters<typeof renderShortlist>[1],
    runs?: Parameters<typeof renderShortlist>[2],
  ) {
    const user = userEvent.setup();
    renderShortlist(taskOverrides, adjust, runs);
    return user;
  }

  const open = (longlist: ReturnType<typeof mockLonglist>, id: string, state: "proposed" | "added_by_you" | "set_aside" | null) => {
    const option = longlist.options?.find((entry) => entry.option_id === id);
    if (option === undefined) throw new Error("fixture option missing");
    option.shortlist = state === null ? null : { state, reason: state === "proposed" ? "Because." : null };
  };

  it("renders the title, the appetite select, both groups and the rows", async () => {
    await openShortlist();
    // The longlist's header (round 10): "Shortlist", the question under it.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Shortlist$/);
    expect(screen.getByText("How can we cut the NEET rate?")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Risk appetite" })).toHaveTextContent(RISK_APPETITE_LABELS.mostly_tried);
    // No baseline line and no facts strip (owner, 2026-10-27).
    expect(screen.queryByText(/situation today/)).not.toBeInTheDocument();
    const headings = screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent);
    expect(headings.slice(0, 2)).toEqual(["Added by you", "Policy Atlas's picks"]);
    // The pick: name, the option's description, the lever and the footing in
    // plain words, then Policy Atlas's reason under its label, and Remove.
    expect(screen.getByRole("link", { name: "Universal youth offer bundle" })).toBeInTheDocument();
    // Round 10 (C4): a bold "Why:" lead-in on the line, no uppercase label over it.
    const reason = screen.getByText(/Mock reason: names a fact on the card\./);
    expect(reason).toHaveTextContent(/^Why: Mock reason: names a fact on the card\.$/);
    expect(within(reason).getByText("Why:").tagName).toBe("STRONG");
    expect(screen.queryByText("Policy Atlas's reason")).not.toBeInTheDocument();
    expect(screen.queryByText(/^Shortlist$/i, { selector: "p" })).not.toBeInTheDocument();
    expect(screen.getAllByText(/Evaluated, including a review/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/4 observational/)).not.toBeInTheDocument();
    expect(screen.getByText(/Proposed, not yet implemented/)).toBeInTheDocument();
    // Round 10 (finding 6): each place's toggle says Shortlisted, pressed.
    const toggles = screen.getAllByRole("button", { name: "Remove from shortlist" });
    expect(toggles).toHaveLength(2);
    for (const toggle of toggles) expect(toggle).toHaveAttribute("aria-pressed", "true");
  });

  it("puts a user place's row reason as 'Added by you' and lists places alphabetically within a group", async () => {
    await openShortlist({}, (longlist) => {
      open(longlist, MOCK_OPTION_ID_NO_IN_SCOPE, "added_by_you");
    });
    const addedGroup = screen.getByRole("heading", { name: "Added by you" }).closest("section") as HTMLElement;
    const names = within(addedGroup).getAllByRole("link").map((link) => link.textContent);
    expect(names).toEqual(["School-based mentoring", "Youth guarantee"]);
    expect(within(addedGroup).getAllByText("Added by you").length).toBeGreaterThan(0);
  });

  it("shows a place's status, home government and what would be new, and nothing for an option without them", async () => {
    await openShortlist({}, (longlist) => {
      for (const option of longlist.options!) {
        const marked = option.option_id === MOCK_OPTION_ID_PACKAGE;
        option.status = marked ? "in_place" : null;
        option.status_basis = marked ? { where: null, date: null, phrase: null, home_government: "UK Government", measures: [] } : null;
        option.status_also_in = [];
        option.would_be_new = marked ? "A named adviser in every school" : null;
      }
    });
    const marked = screen.getByRole("link", { name: "Universal youth offer bundle" }).closest("li") as HTMLElement;
    expect(within(marked).getByText("In place in UK Government.")).toBeInTheDocument();
    expect(within(marked).getByText(/A named adviser in every school\./)).toHaveTextContent("Would be new: A named adviser in every school.");
    const unmarked = screen.getByRole("heading", { name: "Added by you" }).closest("section") as HTMLElement;
    expect(within(unmarked).queryByText(/In place|Would be new|No existing measure/)).not.toBeInTheDocument();
  });

  it("calls Remove from shortlist for a place", async () => {
    const user = await openShortlist();
    const row = screen.getByRole("link", { name: "Universal youth offer bundle" }).closest("li") as HTMLElement;
    await user.click(within(row).getByRole("button", { name: "Remove from shortlist" }));
    expect(unshortlistMutate).toHaveBeenCalledWith({ optionId: MOCK_OPTION_ID_PACKAGE }, expect.anything());
  });

  // Round 12 (owner): the public link reads the shortlist and changes nothing.
  it("is read-only on the public link: the appetite as words, no toggle, Suggest more, Add more or Assess", async () => {
    publicLink = true;
    await openShortlist();
    expect(screen.queryByRole("combobox", { name: "Risk appetite" })).not.toBeInTheDocument();
    expect(screen.getByText(RISK_APPETITE_LABELS.mostly_tried)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^(Add to|Remove from) shortlist$/ })).not.toBeInTheDocument();
    expect(screen.getAllByText("Shortlisted").length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Suggest more" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Add more from the longlist" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Assess/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Suggest more asks/)).not.toBeInTheDocument();
  });

  it("patches the plan with the appetite only when the select changes", async () => {
    const user = await openShortlist();
    await user.click(screen.getByRole("combobox", { name: "Risk appetite" }));
    await user.click(screen.getByRole("option", { name: RISK_APPETITE_LABELS.tried_only }));
    expect(patchMutate).toHaveBeenCalledWith({ scoping: { risk_appetite: "tried_only" } });
  });

  it("disables the appetite control while a walk runs and says Shortlisting", async () => {
    await openShortlist({ active_run: { capability_run_id: "x", status: "running", started_at: "2026-10-27T00:00:00Z" } });
    expect(screen.getByRole("combobox", { name: "Risk appetite" })).toBeDisabled();
    expect(screen.getByText("Shortlisting…")).toBeInTheDocument();
  });

  it("Suggest more is disabled with its reason when nothing is left to propose and the shortlist is current", async () => {
    await openShortlist({}, (longlist) => {
      longlist.shortlist.stale = false;
    });
    // Round 10 (finding 4): the reason is words under it, not a tooltip.
    const button = screen.getByRole("button", { name: "Suggest more" });
    expect(button).toBeDisabled();
    expect(button).not.toHaveAttribute("title");
    expect(screen.getByText("Nothing left to propose.")).toBeVisible();
    expect(button).toHaveAccessibleDescription("Nothing left to propose.");
  });

  it("Suggest more and Assess are disabled while a run is active, with no line of their own", async () => {
    await openShortlist(
      { active_run: { capability_run_id: "x", status: "running", started_at: "2026-10-27T00:00:00Z" } },
      (longlist) => open(longlist, MOCK_OPTION_ID_NO_IN_SCOPE, null),
    );
    // The page's run status says why; the controls carry no reason of their own.
    for (const button of [
      screen.getByRole("button", { name: "Suggest more" }),
      screen.getByRole("button", { name: /^Assess/ }),
    ]) {
      expect(button).toBeDisabled();
      expect(button).toHaveAccessibleDescription("");
    }
    expect(screen.queryByText("A walk is running.")).not.toBeInTheDocument();
  });

  it("Suggest more posts once when an included option is left", async () => {
    const user = await openShortlist({}, (longlist) => open(longlist, MOCK_OPTION_ID_NO_IN_SCOPE, null));
    await user.click(screen.getByRole("button", { name: "Suggest more" }));
    expect(suggestMutate).toHaveBeenCalledTimes(1);
  });

  it("shows the stale line and enables Suggest more to re-propose when the proposal is stale", async () => {
    // Nothing is open, but a stale shortlist re-proposes.
    const user = await openShortlist({}, (longlist) => {
      longlist.shortlist.stale = true;
    });
    expect(screen.getByText("The plan has changed. Suggest more to update the picks.")).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Suggest more" });
    expect(button).toBeEnabled();
    expect(button).not.toHaveAttribute("aria-describedby");
    await user.click(button);
    expect(suggestMutate).toHaveBeenCalledTimes(1);
  });

  it("on the public link, reads the question, Where and appetite from the longlist, never the plan", async () => {
    publicLink = true;
    renderShortlist({}, (longlist) => {
      open(longlist, MOCK_OPTION_ID_NO_IN_SCOPE, "added_by_you");
      Object.assign(longlist, { question: "Public question", where: "Wales", risk_appetite: "tried_only" });
    });
    expect(queries.usePlan).toHaveBeenCalledWith("");
    expect(screen.getByText("Public question")).toBeInTheDocument();
    expect(screen.getByText(/Evaluated, not in Wales, last before/)).toBeInTheDocument();
    expect(screen.getByText(RISK_APPETITE_LABELS.tried_only)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Added by the owner" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Added by you" })).not.toBeInTheDocument();
  });

  it("names the plan's Where in the setting words while the longlist matches the plan", async () => {
    renderShortlist({}, (longlist) => open(longlist, MOCK_OPTION_ID_NO_IN_SCOPE, "added_by_you"), [], "England");
    expect(screen.getByText(/Evaluated, not in England, last before/)).toBeInTheDocument();
  });

  it("falls back to 'not in your setting' after a plan change, before the Rebuild", async () => {
    renderShortlist(
      {},
      (longlist) => {
        open(longlist, MOCK_OPTION_ID_NO_IN_SCOPE, "added_by_you");
        longlist.plan_inputs_changed = true;
      },
      [],
      "France",
    );
    expect(screen.getByText(/Evaluated, not in your setting, last before/)).toBeInTheDocument();
    expect(screen.queryByText(/not in France/)).not.toBeInTheDocument();
  });

  it("words a plan_stale refusal of Suggest more as a Rebuild, not a Task Agent message", async () => {
    suggestError = { code: "plan_stale" };
    await openShortlist();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The plan has changed since the longlist was built. Rebuild the longlist first.",
    );
  });

  it("omits the stale line when the proposal is current", async () => {
    await openShortlist({}, (longlist) => {
      longlist.shortlist.stale = false;
    });
    expect(screen.queryByText("The plan has changed. Suggest more to update the picks.")).not.toBeInTheDocument();
  });

  it("shows the not-covered note after its bold lead-in (round 10, C4)", async () => {
    await openShortlist({}, (longlist) => {
      longlist.shortlist.note = "Nothing here tackles the wider labour market.";
    });
    expect(screen.getByText(/Nothing here tackles the wider labour market\./)).toHaveTextContent(
      /^Not covered: Nothing here tackles the wider labour market\.$/,
    );
    expect(screen.queryByText("What this shortlist leaves out")).not.toBeInTheDocument();
  });

  it("hides the note when the note is null", async () => {
    await openShortlist({}, (longlist) => {
      longlist.shortlist.note = null;
    });
    expect(screen.queryByText("Not covered:")).not.toBeInTheDocument();
  });

  it("adds the provenance footer only when it carries a total", async () => {
    await openShortlist({}, (longlist) => {
      longlist.shortlist.note = "A note.";
      longlist.shortlist.provenance = { document_lines_cut: 12, document_lines_total: 100 };
    });
    expect(screen.getByText("Policy Atlas read 88 of 100 document lines")).toBeInTheDocument();
  });

  it("leaves the document-lines footer out when the provenance has no total", async () => {
    await openShortlist({}, (longlist) => {
      longlist.shortlist.note = "A note.";
      longlist.shortlist.provenance = { document_lines_cut: 12 };
    });
    expect(screen.queryByText(/document lines/)).not.toBeInTheDocument();
  });

  it("starts an assessment of the whole shortlist with Assess these {n}", async () => {
    const user = userEvent.setup();
    renderShortlist();
    await user.click(screen.getByRole("button", { name: "Assess these 2" }));
    expect(assessMutate).toHaveBeenCalledTimes(1);
  });

  it("offers no Assess while the shortlist is empty", () => {
    renderShortlist({}, (longlist) => {
      for (const option of longlist.options!) option.shortlist = null;
    });
    expect(screen.queryByRole("button", { name: /^Assess/ })).not.toBeInTheDocument();
  });

  it("the progress card lists the run's options in the page's order, Added by you first", () => {
    renderShortlist(
      { active_run: { capability_run_id: "walk", status: "running", started_at: "2026-01-01T00:00:00Z" } },
      (longlist) => {
        longlist.options!.reverse();
        for (const option of longlist.options!) {
          if (holdsPlace(option)) option.assessment = { state: "searching", current: true, failure_reason: null, capability_run_id: "walk" };
        }
      },
      [{ purpose: "assessment", status: "running", capability_run_id: "walk" }],
    );
    const card = screen.getByRole("heading", { name: "Assessing 2 options" }).parentElement!;
    const lines = within(card).getAllByRole("listitem").map((line) => line.textContent ?? "");
    const pageOrder = screen.getAllByRole("listitem").filter((row) => !card.contains(row));
    const names = pageOrder.map((row) => within(row).getAllByRole("link")[0].textContent ?? "");
    expect(lines[0]).toContain(names[0]);
    expect(lines[1]).toContain(names[1]);
  });

  it("shows a refused start in plain words", () => {
    assessError = { code: "too_many_options" };
    renderShortlist();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "You can assess up to 10 options. Take some off the shortlist.",
    );
  });

  it("turns Assess off above ten options with how many to take off", () => {
    renderShortlist({}, (longlist) => {
      const template = longlist.options![0];
      for (let n = 0; n < 9; n += 1) {
        longlist.options!.push({ ...template, option_id: `extra-${n}`, name: `Extra ${n}`, state: "included", shortlist: { state: "added_by_you", reason: null } });
      }
    });
    const assess = screen.getByRole("button", { name: "Assess these 11" });
    expect(assess).toBeDisabled();
    expect(assess).toHaveAccessibleDescription("You can assess up to 10 options. Take 1 off the shortlist.");
  });

  it("during a run: Assessing, off, and the progress card with each option's state in words", () => {
    renderShortlist(
      { active_run: { capability_run_id: "walk", status: "running", started_at: "2026-01-01T00:00:00Z" } },
      (longlist) => {
        for (const option of longlist.options!) {
          if (option.option_id === MOCK_OPTION_ID_ADDED_BY_YOU) option.assessment = { state: "reading", current: true, failure_reason: null, capability_run_id: "walk" };
          if (option.option_id === MOCK_OPTION_ID_PACKAGE) option.assessment = { state: "assessed", current: true, failure_reason: null, capability_run_id: "walk" };
        }
      },
      [{ purpose: "assessment", status: "running", capability_run_id: "walk" }],
    );
    expect(screen.getByRole("button", { name: "Assessing" })).toBeDisabled();
    const card = screen.getByRole("heading", { name: "Assessing 2 options" }).parentElement!;
    expect(within(card).getByText("Reading 24 documents")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "Ready" })).toHaveAttribute("href", `/tasks/${TASK_ID}/options/${MOCK_OPTION_ID_PACKAGE}`);
    expect(within(card).getByText("Report")).toBeInTheDocument();
    expect(within(card).getByText("Waiting for the options")).toBeInTheDocument();
    expect(card.textContent).not.toMatch(/%|minute|second|Pause/i);
  });

  it("after a run with nothing new: no Assess, each option Assessed, and the card says the report is ready", () => {
    renderShortlist(
      {},
      (longlist) => {
        for (const option of longlist.options!) {
          if (holdsPlace(option)) option.assessment = { state: "assessed", current: true, failure_reason: null, capability_run_id: "walk" };
        }
      },
      [{ purpose: "assessment", status: "succeeded", capability_run_id: "walk" }],
    );
    expect(screen.queryByRole("button", { name: /^Assess/ })).not.toBeInTheDocument();
    expect(screen.getAllByText("Assessed")).toHaveLength(2);
    expect(screen.getAllByRole("link", { name: "Read the assessment" })).toHaveLength(2);
    expect(screen.getByText("2 options assessed. The report is ready.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the report" })).toHaveAttribute("href", `/tasks/${TASK_ID}/result?view=report`);
  });

  it("a failed option shows its reason, counts in Assess {m} more, and the card says one did not finish", () => {
    renderShortlist(
      {},
      (longlist) => {
        for (const option of longlist.options!) {
          if (option.option_id === MOCK_OPTION_ID_ADDED_BY_YOU) {
            option.assessment = { state: "failed", current: true, failure_reason: "the page was too long to write in one go", capability_run_id: "walk" };
          }
          if (option.option_id === MOCK_OPTION_ID_PACKAGE) option.assessment = { state: "assessed", current: true, failure_reason: null, capability_run_id: "walk" };
        }
      },
      [{ purpose: "assessment", status: "degraded", capability_run_id: "walk" }],
    );
    expect(screen.getByText("The assessment did not finish: the page was too long to write in one go.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Assess 1 more" })).toBeEnabled();
    expect(screen.getByText("1 of 2 options assessed. One did not finish.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open the report" })).not.toBeInTheDocument();
  });

  it("the done card counts every shortlisted option assessed now, not only the newest run's", () => {
    renderShortlist(
      {},
      (longlist) => {
        for (const option of longlist.options!) {
          if (option.option_id === MOCK_OPTION_ID_ADDED_BY_YOU) option.assessment = { state: "assessed", current: true, failure_reason: null, capability_run_id: "earlier" };
          if (option.option_id === MOCK_OPTION_ID_PACKAGE) option.assessment = { state: "failed", current: true, failure_reason: null, capability_run_id: "walk" };
        }
      },
      [{ purpose: "assessment", status: "degraded", capability_run_id: "walk" }],
    );
    expect(screen.getByText("1 of 2 options assessed. One did not finish.")).toBeInTheDocument();
  });

  it("says how many did not finish in a word", () => {
    expect(assessedLine(7, 10, 3, true)).toBe("7 of 10 options assessed. Three did not finish.");
  });

  it("says the report is ready only when there is one to open", () => {
    expect(assessedLine(1, 1, 0, false)).toBe("1 option assessed.");
    expect(assessedLine(2, 2, 0, true)).toBe("2 options assessed. The report is ready.");
  });

  it("links back to the longlist instead of repeating it", async () => {
    await openShortlist();
    expect(screen.queryByRole("heading", { name: "Other options" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Add more from the longlist" })).toHaveAttribute(
      "href",
      `/tasks/${TASK_ID}/result?view=longlist`,
    );
    expect(screen.getByRole("button", { name: "Suggest more" })).toBeInTheDocument();
  });

  it("says Policy Atlas is proposing while a walk runs and nothing is placed yet", async () => {
    await openShortlist(
      { active_run: { capability_run_id: "x", status: "running", started_at: "2026-10-27T00:00:00Z" } },
      (longlist) => {
        for (const option of longlist.options ?? []) option.shortlist = null;
      },
    );
    expect(screen.getByText("Policy Atlas is proposing a shortlist…")).toBeInTheDocument();
  });

  it("shows the could-not-propose notice only when the newest walk is a failed shortlist walk", async () => {
    await openShortlist({}, undefined, [{ capability_run_id: "r1", purpose: "shortlist", status: "degraded" }]);
    expect(screen.getByText("Policy Atlas could not propose. Your places are unchanged.")).toBeInTheDocument();
  });

  it("shows no notice for an unrelated degraded walk or a succeeded shortlist walk", async () => {
    await openShortlist({}, undefined, [{ capability_run_id: "r1", purpose: "longlist", status: "degraded" }]);
    expect(screen.queryByText(/could not propose/)).not.toBeInTheDocument();
  });

  it("shows a breach notice on a user place that a constraint now excludes", async () => {
    await openShortlist({}, (longlist) => {
      const option = longlist.options?.find((entry) => entry.option_id === MOCK_OPTION_ID_ADDED_BY_YOU);
      if (option === undefined) throw new Error("fixture option missing");
      option.state = "excluded";
      option.exclusion = { by: "constrain", constraint: "Only include options a local authority can fund directly", reason: "It needs national funding." };
    });
    const notice = screen.getByText(/It needs national funding\./);
    expect(within(notice).getByText("Excluded:")).toBeInTheDocument();
  });

});

// Owner, 2026-11-08: the "Not covered" note kept current without a call per
// change: once on opening when stale; after changes, one call 3 s after the
// last; none when fresh; never on the public link.
describe("ShortlistView, the note kept current", () => {
  type Longlist = ReturnType<typeof mockLonglist>;
  const staleNote = (stale: boolean) => (longlist: Longlist) => {
    longlist.shortlist = { ...longlist.shortlist, note: "Nothing on housing.", note_stale: stale } as Longlist["shortlist"];
  };
  const tree = (longlist: Longlist) => (
    <PublicViewProvider value={false}>
      <MemoryRouter initialEntries={[`/tasks/${TASK_ID}/result`]}>
        <Routes>
          <Route path="/tasks/:taskId/result" element={<ShortlistView taskId={TASK_ID} longlist={longlist} />} />
        </Routes>
      </MemoryRouter>
    </PublicViewProvider>
  );

  it("rewrites a stale note once on opening, and says it is behind until then", () => {
    renderShortlist({}, staleNote(true));
    expect(noteMutate).toHaveBeenCalledTimes(1);
    expect(screen.getByText("Written before your latest changes.")).toBeInTheDocument();
  });

  it("asks nothing when the note is fresh, then or later", () => {
    vi.useFakeTimers();
    try {
      renderShortlist({}, staleNote(false));
      vi.advanceTimersByTime(10_000);
      expect(noteMutate).not.toHaveBeenCalled();
      expect(screen.queryByText("Written before your latest changes.")).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("waits 3 s after the last change, one timer reset by each change, then rewrites once", () => {
    vi.useFakeTimers();
    try {
      const { rerender, unmount } = renderShortlist({}, staleNote(false));
      const changed = (held: string[]) => {
        const next = mockLonglist();
        staleNote(true)(next);
        for (const option of next.options ?? []) {
          if (held.includes(option.option_id)) option.shortlist = { state: "added_by_you", reason: null };
        }
        return next;
      };
      rerender(tree(changed([MOCK_OPTION_ID_NO_IN_SCOPE])));
      vi.advanceTimersByTime(2000);
      rerender(tree(changed([MOCK_OPTION_ID_NO_IN_SCOPE, MOCK_OPTION_ID_PACKAGE])));
      vi.advanceTimersByTime(2900);
      expect(noteMutate).not.toHaveBeenCalled();
      vi.advanceTimersByTime(100);
      expect(noteMutate).toHaveBeenCalledTimes(1);
      // A later change, then leaving the page: the timer is cancelled.
      rerender(tree(changed([MOCK_OPTION_ID_PACKAGE])));
      unmount();
      vi.advanceTimersByTime(5000);
      expect(noteMutate).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  // The Task Agent's working line in the note's place, then the new note.
  it("shows the turning mark and Reviewing the shortlist for gaps in the note's place while it is rewritten", () => {
    notePending = true;
    const { rerender } = renderShortlist({}, staleNote(true));
    const line = screen.getByRole("status");
    expect(line).toHaveTextContent(/^Reviewing the shortlist for gaps$/);
    expect(line.querySelector("svg")).not.toBeNull();
    expect(screen.queryByText(/Nothing on housing\./)).not.toBeInTheDocument();
    expect(screen.queryByText("Written before your latest changes.")).not.toBeInTheDocument();
    // The new note lands and replaces the line.
    notePending = false;
    const next = mockLonglist();
    next.shortlist = { ...next.shortlist, note: "Nothing on transport.", note_stale: false } as Longlist["shortlist"];
    rerender(tree(next));
    expect(screen.queryByText("Reviewing the shortlist for gaps")).not.toBeInTheDocument();
    expect(screen.getByText(/Nothing on transport\./)).toBeInTheDocument();
  });

  it("asks nothing on the public link", () => {
    publicLink = true;
    renderShortlist({}, staleNote(true));
    expect(noteMutate).not.toHaveBeenCalled();
    expect(screen.queryByText("Written before your latest changes.")).not.toBeInTheDocument();
  });
});

// Round 15 (owner): the Shortlist page's option links tell the card where
// it was opened from, so its breadcrumb (and Back) lead here.
describe("ShortlistView, the way to an option card", () => {
  it("carries the shortlist as the card's origin on its option links", async () => {
    const user = userEvent.setup();
    renderShortlist();
    const link = screen.getAllByRole("link").find((anchor) => anchor.getAttribute("href")?.includes("/options/")) as HTMLElement;
    cleanup();
    function Probe() {
      return <p data-testid="probe">{JSON.stringify(useLocation().state)}</p>;
    }
    const href = link.getAttribute("href") ?? "";
    render(
      <PublicViewProvider value={false}>
        <MemoryRouter initialEntries={[`/tasks/${TASK_ID}/result`]}>
          <Routes>
            <Route path="/tasks/:taskId/result" element={<ShortlistView taskId={TASK_ID} longlist={mockLonglist()} />} />
            <Route path="/tasks/:taskId/options/:optionId" element={<Probe />} />
          </Routes>
        </MemoryRouter>
      </PublicViewProvider>,
    );
    await user.click(screen.getAllByRole("link").find((anchor) => anchor.getAttribute("href") === href) as HTMLElement);
    expect(screen.getByTestId("probe")).toHaveTextContent(JSON.stringify(CARD_FROM_SHORTLIST));
  });
});
