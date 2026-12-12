import { useState, useSyncExternalStore } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { useNetworkBlocked } from "../api/networkBlocked";
import { useConversations, useTask } from "../api/queries";
import { Figures } from "../lib/figures";
import { useNow } from "../lib/freshness";
import { createInitialRunStreamState } from "../store";
import { LiveMark, StatusMark } from "../ui/brand/Card";
import { cn } from "../ui/brand/cn";
import { ReconnectingContent } from "../ui/feedback/ReconnectingBanner";
import { useMountedTraces, useTaskLive } from "./taskLive";
import {
  isTaskAgentConversation,
  taskAgentConversationId,
  useActiveConversation,
} from "./workspace/chat/conversationState";
import { hasResult, runInProgress } from "../ui/brand/taskStatus";
import {
  STOPPING_LINE,
  WAITING_LINE_AFTER_MS,
  cardRows,
  currentRow,
  elapsedSeconds,
  endedLine,
  formatElapsed,
  rowLink,
  runRead,
  waitingLine,
  walkKind,
} from "./workspace/runProgress";
import { useRunWords } from "./workspace/runWords";
import { useChainStart, waitsForCheck } from "./workspace/tocWalks";

/** A stream with no run, for the shell before the live layer is enabled. */
const NO_STREAM = createInitialRunStreamState();

/** The separator between items. A no-break space binds each "·" to the word
 *  before it, so a separator never starts a line. */
const SEP = " · ";

/** The sidebar shows from `md` up (`ChatSidePanel` is `max-md:hidden`);
 *  below it the Agent tab is the way to the agent. */
const SIDEBAR_QUERY = "(min-width: 48rem)";

function sidebarAvailable(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.(SIDEBAR_QUERY).matches === true;
}

function subscribeSidebar(onChange: () => void): () => void {
  const query = typeof window === "undefined" ? undefined : window.matchMedia?.(SIDEBAR_QUERY);
  query?.addEventListener?.("change", onChange);
  return () => query?.removeEventListener?.("change", onChange);
}

/** Whether the screen is wide enough for the sidebar, kept current. */
function useSidebarAvailable(): boolean {
  return useSyncExternalStore(subscribeSidebar, sidebarAvailable, () => false);
}

type Shown = {
  head: string;
  rest: string;
  /** What joins `head` and `rest`: the separator, or a space between two sentences. */
  sep: string;
  /** The line is whole sentences (waiting, stopping): it wraps rather than cut its reason off. */
  sentences: boolean;
  /** The square holds still: the run waits, nothing runs yet. */
  still: boolean;
  words: string;
  paused: boolean;
  elapsed: string;
  key: string;
  link: { href: string; label: string } | null;
};

/** Whether the reader is already on the view a link opens: the themes are
 *  the Sources tab's index, so only its own path counts; any other view
 *  counts with whatever sits under it. A link that names a Result view
 *  (`?view=baseline`) counts only on that view, or on the Result
 *  tab with no view named: a baseline walk runs only while the task has no
 *  longlist (the plan offers no rebuild after one), so the Result tab is
 *  showing the baseline then. */
export function onLinkedView(pathname: string, href: string, search = ""): boolean {
  const path = pathname.replace(/\/+$/, "");
  const [hrefPath, hrefQuery = ""] = href.split("?");
  const onPath = hrefPath.endsWith("/sources")
    ? path === hrefPath
    : path === hrefPath || path.startsWith(`${hrefPath}/`);
  const wanted = new URLSearchParams(hrefQuery).get("view");
  if (!onPath || wanted === null) return onPath;
  const shown = new URLSearchParams(search).get("view");
  return shown === null || shown === wanted;
}

/** What changed since the last render, so a tab switch can set the status bar at
 *  a cut while a run starting or ending, or the sidebar taking the Task
 *  Agent, still eases it (the animation sweep's entry 9). */
type Cause = { open: boolean; ticking: boolean; agentInSidebar: boolean; reconnecting: boolean; instant: boolean };

/**
 * The run status bar: under the lifecycle tabs
 * on every tab but Agent, while a run is live or paused, and nowhere else.
 * It starts after the rail, so it belongs to the page beside the sidebar
 * (the shell places it at the top of the page's column). One line on paper
 * over a hairline: the turning fold mark (the orange square while a
 * check-in waits) on the first line, the step's label in navy semibold and
 * what it is doing in grey, and the run's elapsed time at the right in grey
 * tabular figures.
 *
 * The status bar is a bar of two controls. Its words are the way
 * to the agent: they
 * open the Task Agent in the sidebar, or the Agent tab below `md`, where the
 * sidebar does not show. After the time, the step in progress's view
 * ("Sources →", "Landscape →", "Themes →", "Report →") while the reader is
 * not on it.
 *
 * It opens and closes over 200 ms on the strong ease-out when the run starts
 * or ends or the sidebar takes the Task Agent, so the page eases rather than
 * jumps; on a tab switch it is set at a cut. Its words rise in when the step
 * changes. Both hold still under reduced motion. Its live region is quiet while a run trace is
 * mounted (the sidebar's), so one change is announced once.
 */
export function RunStatusBar() {
  const live = useTaskLive();
  const stream = live?.stream ?? NO_STREAM;
  const run = stream.run;
  const taskId = live?.taskId ?? "";
  // The bar waits for the task's run read, so it does not flash in and
  // out on a finished task while the stream replays the run. It shows once that read has loaded, and never for the run the
  // read says has ended; a run newer than the read (just started) shows.
  const task = useTask(taskId);
  const latestRun = task.data?.latest_run ?? null;
  const readSaysEnded =
    latestRun !== null && latestRun.capability_run_id === run?.id && !runInProgress(latestRun.status);
  // A theory of change's automatic chain reads as one run:
  // the bar keeps its words between the draft and the check, and its timer
  // runs from the draft's start. Read from the stream alone: the bar has no
  // runs read.
  const tocTask = live?.capability === "theory_of_change";
  const clock = useNow(tocTask && run !== null && hasResult(run.status));
  const holding = tocTask && waitsForCheck(run, stream.stages, null, false, clock);
  const chainStart = useChainStart(tocTask ? run : null, stream.stages);
  // A run that waits to start shows once it has waited a moment, with no
  // clock: nothing runs yet. The moment applies only to a run the bar has
  // not shown yet: a bar already open stays open when a paused run goes
  // back to waiting.
  const waiting = run?.status === "queued";
  const waitedMs = useNow(waiting) - Date.parse(run?.queuedAt ?? run?.startedAt ?? "");
  const [shownRunId, setShownRunId] = useState<string | null>(null);
  const ticking =
    (runInProgress(run?.status) &&
      task.data !== undefined &&
      !readSaysEnded &&
      (!waiting || waitedMs >= WAITING_LINE_AFTER_MS || shownRunId === run?.id)) ||
    holding;
  if (ticking && run !== null && shownRunId !== run.id) setShownRunId(run.id);
  const conversations = useConversations(taskId, { status: "active" });
  const { activeConversationId, setActiveConversation } = useActiveConversation();
  const wide = useSidebarAvailable();
  // While the Task Agent is open in the sidebar its trace says the same
  // words, so the status bar steps aside; it returns when the sidebar shuts or
  // shows another conversation.
  // Closed Task Agent conversations count too: the one the sidebar shows
  // closes when a walk ends.
  const taskAgentRows = useConversations(taskId, { kind: "task_agent" }).data?.data ?? [];
  const agentInSidebar =
    wide && isTaskAgentConversation(activeConversationId, [...(conversations.data?.data ?? []), ...taskAgentRows]);
  const onPage = live !== null && live.tab !== null && live.tab !== "agent";
  // A lapsed stream takes the bar's frame on every tab but Agent:
  // the reconnecting line replaces the bar's words, after the
  // rail, and the words come back when the stream returns. The Agent tab
  // shows it at the top of the Task Agent's column instead.
  const blocked = useNetworkBlocked();
  const reconnecting = onPage && (stream.connectionStatus === "reconnecting" || blocked);
  const open = (onPage && ticking && !agentInSidebar) || reconnecting;
  const nowMs = useNow(open);
  const { words, row, paused } = useRunWords(stream, live?.isOwner ?? false, live?.ownerName ?? null);
  const traces = useMountedTraces();
  const navigate = useNavigate();
  const { pathname, search } = useLocation();

  // The run's end, for a screen reader: the bar folds away, so the finish
  // words go to the same region. Only when the run ends on the page the
  // reader is on: a finish that was already there when the page opened says
  // nothing, and the words leave when the reader moves on or a run starts.
  const [seen, setSeen] = useState({ ticking, pathname });
  const [finishWords, setFinishWords] = useState("");
  if (seen.ticking !== ticking || seen.pathname !== pathname) {
    setSeen({ ticking, pathname });
    const endedHere = seen.ticking && !ticking && seen.pathname === pathname && onPage;
    setFinishWords(endedHere ? (endedLine(run?.status, walkKind(live?.capability, stream.stages))?.words ?? "") : "");
  }

  // A tab switch is navigation, seen tens of times a day: the status bar opens or
  // closes at a cut then. It eases when the run starts or ends or the
  // sidebar takes the Task Agent (sweep entry 9).
  const [cause, setCause] = useState<Cause>({ open, ticking, agentInSidebar, reconnecting, instant: true });
  if (cause.open !== open) {
    setCause({
      open,
      ticking,
      agentInSidebar,
      reconnecting,
      instant:
        cause.ticking === ticking && cause.agentInSidebar === agentInSidebar && cause.reconnecting === reconnecting,
    });
  } else if (
    cause.ticking !== ticking ||
    cause.agentInSidebar !== agentInSidebar ||
    cause.reconnecting !== reconnecting
  ) {
    setCause({ ...cause, ticking, agentInSidebar, reconnecting });
  }

  // The step in progress's own view: "Sources →",
  // "Landscape →", "Themes →", "Report →" at the status bar's right end, the same
  // link the trace's running row carries, hidden while the reader is there.
  const rows = cardRows(stream.stages, stream.plan?.plan, run?.status);
  const progress = currentRow(rows);
  const target =
    progress !== null && progress.state === "progress" && !paused
      ? rowLink(progress, rows, taskId, walkKind(live?.capability, stream.stages), false)
      : null;
  const here =
    target !== null &&
    (onLinkedView(pathname, target.href, search) || (target.href.endsWith("/result") && live?.tab === "result"));
  const link = target !== null && !here ? target : null;

  const shownRun = runRead(task.data, run?.id);
  const waitWords = waiting ? waitingLine(shownRun?.waiting_reason) : null;
  // A stop asked of a running run, in any tab: it finishes its step first.
  const stopping = run?.status === "running" && shownRun?.stop_requested === true;
  const lineWords = waitWords ?? (stopping ? STOPPING_LINE : null);
  const barWords = lineWords ?? words;
  const [head = "", ...restParts] = lineWords !== null ? lineWords.split(/(?<=\.) /) : words.split(" · ");
  const now: Shown | null =
    open && run !== null
      ? {
          head,
          rest: restParts.join(lineWords !== null ? " " : " · "),
          sep: lineWords !== null ? " " : SEP,
          sentences: lineWords !== null,
          still: waiting,
          words: barWords,
          paused,
          elapsed: waiting ? "" : formatElapsed(elapsedSeconds(chainStart ?? run.startedAt, run.pausedAt, nowMs, run.pausedMs)),
          key: lineWords !== null ? lineWords : paused ? "paused" : (row?.key ?? "start"),
          link: lineWords !== null ? null : link,
        }
      : null;
  // Kept as the status bar closes, so it folds away with its last words.
  const [last, setLast] = useState<Shown | null>(now);
  if (
    now !== null &&
    (last === null ||
      now.words !== last.words ||
      now.elapsed !== last.elapsed ||
      now.key !== last.key ||
      now.link?.href !== last.link?.href)
  ) {
    setLast(now);
  }
  const shown = now ?? last;
  // What the frame last said, so it folds away with that line: the
  // reconnecting line or the bar's words.
  const [lastReconnecting, setLastReconnecting] = useState(reconnecting);
  if (open && lastReconnecting !== reconnecting) setLastReconnecting(reconnecting);
  const showReconnecting = open ? reconnecting : lastReconnecting;

  const openTaskAgent = () => {
    if (sidebarAvailable()) {
      setActiveConversation(taskAgentConversationId(conversations.data?.data ?? []));
    } else {
      void navigate(`/tasks/${taskId}`);
    }
  };

  return (
    <>
      {/* A named region: the bar is outside <main>, and all content sits in
          a landmark (DESIGN.md, The Page Structure Rule). */}
      <section
        aria-label="Run status"
        data-testid="run-status-bar"
        data-open={open}
        aria-hidden={open ? undefined : true}
        className={cn(
          // Its own View Transition layer, held still.
          "grid shrink-0 [view-transition-name:run-status] [view-transition-class:shell-chrome]",
          "transition-[grid-template-rows,opacity] duration-200 ease-[var(--ease-out-strong)] motion-reduce:transition-none",
          open ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0",
          cause.instant && "transition-none",
        )}
      >
        <div className="min-h-0 overflow-hidden">
          {showReconnecting ? (
            <ReconnectingContent />
          ) : shown !== null && (
            // Two controls on one bar: the words open the
            // Task Agent; the link after the time opens the step's view.
            <div className="flex items-stretch border-b border-line bg-paper text-meta leading-[1.55rem]">
            <button
              type="button"
              tabIndex={open ? undefined : -1}
              aria-label={`Open the Task Agent: ${shown.words}`}
              onClick={openTaskAgent}
              className={cn(
                "flex min-w-0 flex-1 cursor-pointer items-start gap-2 py-2.5 pl-6 text-left transition-colors duration-150 hover:bg-paper-2 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-blue max-md:pl-4",
                shown.link === null ? "pr-6 max-md:pr-4" : "pr-3",
              )}
            >
              {/* The mark sits on the first line of the words. */}
              <span aria-hidden="true" className="flex h-[1lh] w-3.5 shrink-0 items-center justify-center">
                {shown.paused ? (
                  <StatusMark tone="paused" />
                ) : shown.still ? (
                  <StatusMark tone="running" />
                ) : (
                  <LiveMark still={stream.connectionStatus !== "connected"} />
                )}
              </span>
              <span key={shown.key} className={cn("anim-rise min-w-0 flex-1", !shown.sentences && "truncate")}>
                <span className="font-semibold text-navy">
                  <Figures text={shown.head} />
                </span>
                {shown.rest !== "" && (
                  <span className="text-grey">
                    {shown.sep}
                    <Figures text={shown.rest.replaceAll(" · ", SEP)} />
                  </span>
                )}
              </span>
              <span className="shrink-0 whitespace-nowrap text-right text-grey">
                <Figures text={shown.elapsed} />
              </span>
            </button>
            {shown.link !== null && (
              <Link
                to={shown.link.href}
                tabIndex={open ? undefined : -1}
                className="flex shrink-0 items-start whitespace-nowrap py-2.5 pr-6 pl-3 font-semibold text-blue no-underline transition-colors duration-150 hover:bg-paper-2 hover:underline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-blue max-md:pr-4"
              >
                {shown.link.label} →
              </Link>
            )}
            </div>
          )}
        </div>
      </section>
      {/* The words for a screen reader, without the ticking clock; quiet
          while a run trace (the sidebar's) announces the same words. */}
      {traces === 0 && (
        <p role="status" aria-live="polite" className="sr-only">
          {open ? barWords : finishWords}
        </p>
      )}
    </>
  );
}
