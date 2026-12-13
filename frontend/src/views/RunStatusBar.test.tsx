import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createInitialRunStreamState } from "../store";
import { reduceRunStreamFrame } from "../store/reducer";
import type { PlanDraft, RunStatus, RunStreamState, StageEntry } from "../store";
import { onLinkedView, RunStatusBar } from "./RunStatusBar";
import * as taskLive from "./taskLive";
import type { LifecycleTab } from "./lifecycle";

/** The task's run read (round 14): loaded by default, no latest run. */
const taskRead = vi.hoisted(() => ({
  loaded: true,
  latestRun: null as { capability_run_id: string; status: string; waiting_reason?: string | null; stop_requested?: boolean } | null,
}));

vi.mock("../api/queries", () => ({
  useTask: () => ({
    data: taskRead.loaded ? { task_id: "t1", latest_run: taskRead.latestRun } : undefined,
  }),
  useConversations: () => ({
    isSuccess: true,
    data: { data: [{ id: "ta-1", kind: "task_agent", title: "Task Agent", closed_at: null }] },
  }),
}));

vi.mock("./taskLive", async (importOriginal) => {
  const actual = await importOriginal<typeof taskLive>();
  return { ...actual, useTaskLive: vi.fn(), useMountedTraces: vi.fn(() => 0) };
});

const NOW = Date.parse("2026-11-05T10:10:00Z");
const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString();

function plan(): PlanDraft {
  const step = (stage: string, label: string, row: string) => ({ stage, label, row, blurb: "" }) as never;
  // Searching and screening are two rows (owner, round 8).
  return {
    steps: [
      step("acquire", "Searching", "search"),
      step("screen", "Screening", "screen"),
      step("synthesise", "Writing", "synthesise"),
    ],
  } as unknown as PlanDraft;
}

const WRITING: StageEntry[] = [
  { stage: "acquire", label: "Searching", status: "completed", startedAt: ago(600), seconds: 40, counts: [] },
  { stage: "screen", label: "Screening", status: "completed", startedAt: ago(560), seconds: 24, counts: [] },
  { stage: "synthesise", label: "Writing", status: "started", startedAt: ago(100), counts: [] },
];

function stream(status: RunStatus | null, overrides: Partial<RunStreamState> = {}): RunStreamState {
  return {
    ...createInitialRunStreamState(),
    run: status === null ? null : { id: "r1", status, startedAt: ago(372) },
    stages: WRITING,
    plan: { plan: plan() } as never,
    liveness: {
      synthesise: {
        activity: "Looking for: childcare cost as a barrier to take-up",
        section: "Section 3 of 7 · Costs and funding",
        heartbeat: false,
        occurredAt: ago(1),
      },
    },
    ...overrides,
  };
}

function live(
  tab: LifecycleTab | null,
  runStream: RunStreamState,
  isOwner = true,
  capability = "evidence_search",
  ownerName: string | null = null,
) {
  vi.mocked(taskLive.useTaskLive).mockReturnValue({
    taskId: "t1",
    tab,
    stream: runStream,
    marks: taskLive.NO_MARKS,
    capability,
    isOwner,
    ownerName,
  });
}

/** Where the status bar took the reader: the path and the open conversation. */
function Where() {
  const location = useLocation();
  return <p data-testid="where">{`${location.pathname}${location.search}`}</p>;
}

function renderStrip(ui: ReactElement = <RunStatusBar />) {
  return render(
    <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
      <Routes>
        <Route path="*" element={<>{ui}<Where /></>} />
      </Routes>
    </MemoryRouter>,
  );
}

/** The sidebar shows from md up; below it the Agent tab is the way in. */
function stubWide(wide: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: wide && query.includes("min-width"),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

const statusBar = () => screen.getByTestId("run-status-bar");
const flat = (text: string | null | undefined) => (text ?? "").replace(/\u00A0/g, " ");

describe("RunStatusBar (task 058, owner rounds 7 and 8: the status bar returns, as the way to the Task Agent)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], now: NOW });
    vi.mocked(taskLive.useMountedTraces).mockReturnValue(0);
    taskRead.loaded = true;
    taskRead.latestRun = null;
  });

  // Owner, round 14: entering a finished task the bar flashed in and out
  // while the stream replayed the run; it waits for the run read.
  it("stays shut until the task's run read has loaded", () => {
    taskRead.loaded = false;
    live("sources", stream("running"));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "false");
  });

  it("stays shut for a run the read says has ended, and opens for a run newer than the read", () => {
    taskRead.latestRun = { capability_run_id: "r1", status: "succeeded" };
    live("sources", stream("running"));
    const view = renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "false");
    view.unmount();
    taskRead.latestRun = { capability_run_id: "r0", status: "succeeded" };
    live("sources", stream("running"));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "true");
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it.each(["sources", "result", "history", "share"] as const)("shows on %s while a run is live", (tab) => {
    live(tab, stream("running"));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "true");
    expect(statusBar()).not.toHaveAttribute("aria-hidden");
  });

  it("is not shown on the Agent tab", () => {
    live("agent", stream("running"));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "false");
    expect(statusBar()).toHaveAttribute("aria-hidden", "true");
    expect(statusBar()).toHaveTextContent("");
  });

  it.each([null, "succeeded", "failed"] as const)("is not shown with no live run (%s)", (status) => {
    live("sources", stream(status));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "false");
    expect(screen.getByRole("status")).toHaveTextContent(/^$/);
  });

  it("reads the step, what it does, the turning mark and the time", () => {
    live("result", stream("running"));
    renderStrip();
    const line = within(statusBar()).getByRole("button");
    expect(line.firstElementChild?.querySelector("[data-live-mark]")).not.toBeNull();
    const words = line.children[1] as HTMLElement;
    expect(flat(words.textContent)).toBe("Writing · Section 3 of 7 · Costs and funding");
    expect(line.lastElementChild).toHaveTextContent(/^6 min 12 s$/);
    expect(screen.queryByRole("link")).toBeNull();
  });

  // Owner, round 8 (reversing contract D8's "status only"): the whole statusBar
  // opens the Task Agent, in the sidebar from md up and on the Agent tab
  // below it.
  it("is one button named for what it opens", () => {
    live("result", stream("running"));
    renderStrip();
    expect(
      screen.getByRole("button", { name: "Open the Task Agent: Writing · Section 3 of 7 · Costs and funding" }),
    ).toBeInTheDocument();
  });

  // Owner, round 9: the bar's second control, after the time, is the running
  // step's view while the reader is not on it.
  it("links to the running step's view after the time, words first in the tab order", () => {
    live("sources", stream("running"));
    renderStrip();
    const link = within(statusBar()).getByRole("link", { name: "Report →" });
    expect(link).toHaveAttribute("href", "/tasks/t1/result");
    const button = within(statusBar()).getByRole("button");
    expect(button.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(button.lastElementChild).toHaveTextContent(/^6 min 12 s$/);
  });

  it("hides the link on the step's own view and while paused", () => {
    live("result", stream("running"));
    const first = renderStrip();
    expect(within(statusBar()).queryByRole("link")).toBeNull();
    first.unmount();
    live("sources", stream("paused"));
    renderStrip();
    expect(within(statusBar()).queryByRole("link")).toBeNull();
  });

  it("knows which view a link opens", () => {
    expect(onLinkedView("/tasks/t1/sources", "/tasks/t1/sources")).toBe(true);
    expect(onLinkedView("/tasks/t1/sources/all", "/tasks/t1/sources")).toBe(false);
    expect(onLinkedView("/tasks/t1/sources/all", "/tasks/t1/sources/all")).toBe(true);
    expect(onLinkedView("/tasks/t1/result/", "/tasks/t1/result")).toBe(true);
    expect(onLinkedView("/tasks/t1/sources/landscape", "/tasks/t1/sources/all")).toBe(false);
    // A link that names a Result view counts only there (round 10).
    expect(onLinkedView("/tasks/t1/result", "/tasks/t1/result?view=baseline", "?view=baseline")).toBe(true);
    expect(onLinkedView("/tasks/t1/result", "/tasks/t1/result?view=baseline", "")).toBe(true);
    expect(onLinkedView("/tasks/t1/result", "/tasks/t1/result?view=baseline", "?view=shortlist")).toBe(false);
    expect(onLinkedView("/tasks/t1/sources/all", "/tasks/t1/result?view=baseline", "")).toBe(false);
  });

  it("opens the Task Agent in the sidebar from md up", async () => {
    stubWide(true);
    live("sources", stream("running"));
    renderStrip();
    await userEvent.setup({ advanceTimers: () => undefined }).click(within(statusBar()).getByRole("button"));
    expect(screen.getByTestId("where")).toHaveTextContent("/tasks/t1/sources?chat=ta-1");
  });

  it("goes to the Agent tab below md, where the sidebar does not show", async () => {
    stubWide(false);
    live("sources", stream("running"));
    renderStrip();
    await userEvent.setup({ advanceTimers: () => undefined }).click(within(statusBar()).getByRole("button"));
    expect(screen.getByTestId("where")).toHaveTextContent(/^\/tasks\/t1$/);
  });

  // Lead, round 8: while the Task Agent is open in the sidebar its trace
  // says the same words, so the status bar steps aside; it returns when the
  // sidebar shuts or shows another chat. Below md the sidebar does not show,
  // so the status bar stays.
  it("steps aside while the Task Agent is open in the sidebar, and returns when it shuts", () => {
    stubWide(true);
    live("sources", stream("running"));
    const at = (search: string) =>
      render(
        <MemoryRouter initialEntries={[`/tasks/t1/sources${search}`]}>
          <RunStatusBar />
        </MemoryRouter>,
      );
    const open = at("?chat=ta-1");
    expect(statusBar()).toHaveAttribute("data-open", "false");
    open.unmount();
    const other = at("?chat=c-9");
    expect(statusBar()).toHaveAttribute("data-open", "true");
    other.unmount();
    at("");
    expect(statusBar()).toHaveAttribute("data-open", "true");
  });

  it("steps aside once it has opened the Task Agent in the sidebar", async () => {
    stubWide(true);
    live("sources", stream("running"));
    renderStrip();
    await userEvent.setup().click(within(statusBar()).getByRole("button"));
    expect(screen.getByTestId("where")).toHaveTextContent("?chat=ta-1");
    expect(statusBar()).toHaveAttribute("data-open", "false");
  });

  it("stays below md, where the sidebar does not show", () => {
    stubWide(false);
    live("sources", stream("running"));
    render(
      <MemoryRouter initialEntries={["/tasks/t1/sources?chat=ta-1"]}>
        <RunStatusBar />
      </MemoryRouter>,
    );
    expect(statusBar()).toHaveAttribute("data-open", "true");
  });

  it("is out of the tab order while closed", () => {
    live("agent", stream("running"));
    renderStrip();
    expect(statusBar().querySelector("button")).toBeNull();
  });

  it("says the run waits on the owner, with the orange square; on the owner by name to a colleague", () => {
    live("sources", stream("paused"));
    const { unmount } = renderStrip();
    expect(statusBar().querySelector("[data-tone='paused']")).not.toBeNull();
    expect(statusBar().querySelector("[data-live-mark]")).toBeNull();
    expect(flat(statusBar().querySelector(".anim-rise")?.textContent)).toBe("Paused · waiting on you");
    unmount();
    live("sources", stream("paused"), false, "evidence_search", "Grace Hopper");
    renderStrip();
    expect(flat(statusBar().querySelector(".anim-rise")?.textContent)).toBe("Paused · waiting on Grace");
  });

  it("holds still under reduced motion", () => {
    live("sources", stream("running"));
    renderStrip();
    expect(statusBar()).toHaveClass("motion-reduce:transition-none");
  });

  it("opens when the run starts, and closes on a switch to the Agent tab", () => {
    live("sources", stream(null));
    const view = renderStrip();
    live("sources", stream("running"));
    view.rerender(
      <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
        <Routes>
          <Route path="*" element={<RunStatusBar />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(statusBar()).toHaveAttribute("data-open", "true");
    live("agent", stream("running"));
    view.rerender(
      <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
        <Routes>
          <Route path="*" element={<RunStatusBar />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(statusBar()).toHaveAttribute("data-open", "false");
  });

  it("announces through one live region, quiet while a run trace is mounted", () => {
    live("sources", stream("running"));
    const { unmount } = renderStrip();
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(flat(status.textContent)).toBe("Writing · Section 3 of 7 · Costs and funding");
    unmount();
    vi.mocked(taskLive.useMountedTraces).mockReturnValue(1);
    renderStrip();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("says the run has finished, in the same region, when a run it showed ends", () => {
    live("sources", stream("running"));
    const view = renderStrip();
    live("sources", stream("succeeded"));
    view.rerender(
      <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
        <Routes>
          <Route path="*" element={<RunStatusBar />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(statusBar()).toHaveAttribute("data-open", "false");
    expect(screen.getByRole("status")).toHaveTextContent("Report ready");
  });

  it("says nothing for a run that had already finished when the page opened", () => {
    live("sources", stream("succeeded"));
    renderStrip();
    expect(screen.getByRole("status")).toHaveTextContent(/^$/);
  });

  // Owner, round 11: on a scoping walk the bar says the longlist walk's step,
  // never one of its option searches' (child walks on the same stream).
  it("says the longlist walk's step and links to the longlist, never a child search's step", () => {
    let sequence = 0;
    const frame = (body: Record<string, unknown>) =>
      ({ occurred_at: ago(30), sequence: (sequence += 1), ...body }) as never;
    const frames = [
      frame({ type: "run.status", capability_run_id: "walk", status: "running" }),
      frame({ type: "stage.started", capability_run_id: "walk", stage: "suggest", label: "Suggesting options", blurb: "" }),
      frame({ type: "stage.completed", capability_run_id: "walk", stage: "suggest", label: "Suggesting options", summary: {}, seconds: 4, counts: [] }),
      frame({ type: "stage.started", capability_run_id: "walk", stage: "option_searches", label: "Searching for each option", blurb: "" }),
      // A child option search opens and starts its own step.
      frame({ type: "run.status", capability_run_id: "child-1", status: "running" }),
      frame({ type: "stage.started", capability_run_id: "child-1", stage: "acquire", label: "Searching", blurb: "" }),
    ];
    const walk = frames.reduce(reduceRunStreamFrame, { ...createInitialRunStreamState(), plan: null } as RunStreamState);
    expect(walk.run?.id).toBe("walk");
    live("sources", walk, true, "options_scoping");
    renderStrip();
    const words = within(statusBar()).getByRole("button", { name: /^Open the Task Agent/ });
    expect(flat(words.textContent)).toMatch(/^Searching for each option/);
    expect(flat(words.textContent)).not.toMatch(/^Searching(?! for each option)/);
    expect(within(statusBar()).getByRole("link", { name: "Longlist →" })).toHaveAttribute("href", "/tasks/t1/result?view=longlist");
  });

  // Owner, round 11: the reconnecting line takes the bar's frame (after the
  // rail), in place of its words, and the words come back with the stream.
  it("carries the reconnecting line in its frame, in place of its words, on every tab but Agent", () => {
    live("sources", stream(null, { connectionStatus: "reconnecting" }));
    const view = renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "true");
    expect(within(statusBar()).getByRole("status")).toHaveTextContent("Reconnecting to live updates…");

    live("sources", stream("running", { connectionStatus: "reconnecting" }));
    view.rerender(
      <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
        <RunStatusBar />
      </MemoryRouter>,
    );
    expect(within(statusBar()).queryByRole("button", { name: /^Open the Task Agent/ })).toBeNull();
    expect(within(statusBar()).getByText(/Reconnecting to live updates/)).toBeInTheDocument();

    live("sources", stream("running", { connectionStatus: "connected" }));
    view.rerender(
      <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
        <RunStatusBar />
      </MemoryRouter>,
    );
    expect(within(statusBar()).queryByText(/Reconnecting/)).toBeNull();
    expect(within(statusBar()).getByRole("button", { name: /^Open the Task Agent: Writing/ })).toBeInTheDocument();
  });

  it("leaves the reconnecting line to the Task Agent's column on the Agent tab", () => {
    live("agent", stream("running", { connectionStatus: "reconnecting" }));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "false");
    expect(within(statusBar()).queryByText(/Reconnecting/)).toBeNull();
  });
});

describe("RunStatusBar while a run waits to start", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], now: NOW });
    vi.mocked(taskLive.useMountedTraces).mockReturnValue(0);
    taskRead.loaded = true;
    taskRead.latestRun = null;
    stubWide(false);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const waiting = (seconds: number) =>
    stream("queued", { run: { id: "r1", status: "queued", startedAt: ago(seconds), queuedAt: ago(seconds) }, stages: [] });

  it("stays shut for the first 5 seconds, then says the run waits, with no clock", () => {
    taskRead.latestRun = { capability_run_id: "r1", status: "queued", waiting_reason: null };
    live("sources", waiting(2));
    const view = renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "false");
    view.unmount();
    live("sources", waiting(6));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "true");
    const line = within(statusBar()).getByRole("button");
    // No reason from the server: the state word alone, nothing after it.
    expect(flat(line.children[1]?.textContent)).toBe("Waiting to start");
    expect(line.lastElementChild).toHaveTextContent(/^$/);
  });

  it.each([
    ["deploy", "Waiting to start. Policy Atlas is being updated."],
    [
      "token_limit",
      "Waiting to start. Policy Atlas has reached today's usage limit; the run starts when capacity returns.",
    ],
    ["ceiling", "Waiting to start. Other runs are in progress."],
    ["no_worker", "Waiting to start"],
  ])("names the reason the server gives (%s)", (reason, words) => {
    taskRead.latestRun = { capability_run_id: "r1", status: "queued", waiting_reason: reason };
    live("sources", waiting(30));
    renderStrip();
    expect(flat(within(statusBar()).getByRole("button").children[1]?.textContent)).toBe(words);
  });

  it("measures the wait from when a paused run went back to waiting, not from its start", () => {
    taskRead.latestRun = { capability_run_id: "r1", status: "queued", waiting_reason: null };
    live("sources", stream("queued", { run: { id: "r1", status: "queued", startedAt: ago(600), queuedAt: ago(1) }, stages: [] }));
    renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "false");
  });

  it("stays open when a paused run it showed goes back to waiting and then runs", () => {
    taskRead.latestRun = { capability_run_id: "r1", status: "paused", waiting_reason: null };
    live("sources", stream("paused"));
    const view = renderStrip();
    expect(statusBar()).toHaveAttribute("data-open", "true");
    taskRead.latestRun = { capability_run_id: "r1", status: "queued", waiting_reason: null };
    live("sources", stream("queued", { run: { id: "r1", status: "queued", startedAt: ago(600), queuedAt: ago(0) } }));
    view.rerender(
      <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
        <Routes>
          <Route path="*" element={<><RunStatusBar /><Where /></>} />
        </Routes>
      </MemoryRouter>,
    );
    expect(statusBar()).toHaveAttribute("data-open", "true");
    taskRead.latestRun = { capability_run_id: "r1", status: "running", waiting_reason: null };
    live("sources", stream("running"));
    view.rerender(
      <MemoryRouter initialEntries={["/tasks/t1/sources"]}>
        <Routes>
          <Route path="*" element={<><RunStatusBar /><Where /></>} />
        </Routes>
      </MemoryRouter>,
    );
    expect(statusBar()).toHaveAttribute("data-open", "true");
  });
});

describe("RunStatusBar after a stop was asked", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"], now: NOW });
    vi.mocked(taskLive.useMountedTraces).mockReturnValue(0);
    taskRead.loaded = true;
    taskRead.latestRun = null;
    stubWide(false);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("says the run stops after this step while it finishes the step, from the run's read alone", () => {
    taskRead.latestRun = { capability_run_id: "r1", status: "running", stop_requested: true };
    live("sources", stream("running"));
    renderStrip();
    expect(flat(within(statusBar()).getByRole("button").children[1]?.textContent)).toBe("Stopping after this step.");
  });
});
