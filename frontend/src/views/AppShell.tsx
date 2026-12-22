import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { Link, Outlet, useLocation, useParams } from "react-router";
import { useFinishAlerts } from "./finishAlerts";

import { useArchiveTask, useUpdateTask } from "../api/mutations";
import { useCheckIns, useMe, useProject, useTask } from "../api/queries";
import { useAuth } from "../auth";
import { capabilityLabel, isLabsKind } from "../lib/capabilities";
import { feedbackEnabled } from "../lib/feedback";
import { forgetSkipped } from "../lib/profileGate";
import { TitleMarkerProvider } from "../lib/title";
import { scrub } from "../lib/scrub";
import { StatusMark } from "../ui/brand/Card";
import { cn } from "../ui/brand/cn";
import { LifecycleBar, LifecycleBottomBar } from "../ui/brand/LifecycleBar";
import { NAV_ICON_BUTTON_CLASS, NAV_ICON_GLYPH_CLASS, NavBar, NavHomeLink, NavItem } from "../ui/brand/Nav";
import { TASK_LOCK_ROOT_CLASS, TASK_LOCK_SHELL_CLASS } from "./taskLock";
import { SkipLink, useFocusPaneOnNavigate } from "../ui/brand/SkipLink";
import { COPY, PROJECT, TASK, TENANCY_COPY } from "../lib/vocabulary";
import { lifecycleTabs, publicLifecycleTabs, sourcesLanding, tabOfPath, withChat, withSourcesLanding } from "./lifecycle";
import { PlanPanelProvider, usePlanPanel } from "./planPanel";
import { PublicViewProvider } from "./publicView";
import { isScoping, tabRunStatus } from "./scopingActivity";
import { RunStatusBar } from "./RunStatusBar";
import { TaskLiveProvider, useTaskLive, withTabMarks } from "./taskLive";
import { useTabOptions } from "./taskResult";
import { ErrorBoundary } from "../ui/feedback/ErrorBoundary";
import { NotFoundView } from "../ui/feedback/NotFoundView";
import { RunStreamProvider } from "../store";
import { useTaskStreamConnected } from "../store/streamPresence";
import { useUserStream } from "../store/userStream";
import { useReloadForNewRelease } from "../lib/release";
import { Popover, PopoverContent, PopoverTrigger } from "../ui/radix/Popover";
import { MENU_ITEM_CLASS, moveMenuFocus } from "../ui/radix/menu";
import { ICON_HEADER, UserIcon } from "../ui/brand/icons";
import { LINK_CLASS, PROSE_LINK_CLASS } from "../ui/brand/inlineActions";
import { CHAT_LABEL, useTaskHomeChat } from "./labs/agent/homeChats";
import { AppFooter } from "./AppFooter";
import { OnboardingGate } from "./feedback/OnboardingGate";
import { ReportProblem } from "./feedback/ReportProblem";
import { QuotaBanner } from "./QuotaBanner";
import { SensitiveInfoBanner } from "./SensitiveInfoBanner";
import { ChatSidePanel } from "./workspace/chat/ChatSidePanel";
import { LabsChatSidePanel } from "./labs/agent/LabsChatSidePanel";
import { PlanDocument } from "./workspace/PlanDocument";
import { SHEET_SCRIM_CLASS } from "../ui/radix/Sheet";
import { ToastProvider, useToast } from "../ui/radix/Toast";
import { TooltipProvider } from "../ui/radix/Tooltip";
import { NameMenu, useAddToProjectStep } from "./NameMenu";
import { useForgetReportExpandOnLeave } from "./ArtefactOutline";
import { runInProgress } from "../ui/brand/taskStatus";

/**
 * The task header's left side: the name at
 * the Heading size (Lead below `md`) with the owner's menu (Rename, Add to
 * project, Archive; the rows' menu shares the last two)
 * behind the chevron on its baseline, and the capability on its own short
 * line under it in Meta Grey ("Options scoping", "Evidence search": a
 * colleague can tell the two kinds apart without opening the plan). Rename and archive are owner-only,
 * so a colleague sees no
 * chevron at all. Visibility lives on the Share page.
 */
function TaskName({
  taskId,
  name,
  capability,
  isOwner,
  projectIds,
}: {
  taskId: string;
  name: string;
  /** The task's projects, for the menu's "Add to project". */
  projectIds: readonly string[] | null | undefined;
  capability: string | null | undefined;
  isOwner: boolean;
}) {
  const update = useUpdateTask(taskId);
  const archive = useArchiveTask(taskId);
  const toast = useToast();
  // The same "Add to project" as a task row's menu.
  const addToProject = useAddToProjectStep(taskId, projectIds);
  return (
    <NameMenu
      steps={[addToProject]}
      name={name}
      label={COPY.taskSettings}
      fieldLabel={`${TASK.one} name`}
      titleClassName="text-heading font-bold text-navy max-md:text-lead max-md:font-bold"
      below={<TaskKindLine taskId={taskId} capability={capability} projectIds={projectIds} />}
      canEdit={isOwner}
      pending={update.isPending || archive.isPending}
      rename={(next, done) =>
        update.mutate({ name: next }, { onSuccess: done.onSuccess, onError: done.onError })
      }
      renameError={`The ${TASK.lower} couldn't be renamed. Try again.`}
      archive={(_, done) =>
        archive.mutate(undefined, {
          onSuccess: done.onSuccess,
          onError: () => {
            done.onError();
            toast.toast({
              title: "Archive failed",
              description: `The ${TASK.lower} couldn't be archived. Try again.`,
              tone: "error",
            });
          },
        })
      }
      archiveSentence={`Archiving removes this ${TASK.lower} from your active ${TASK.lowerMany}.`}
      archiveError={`The ${TASK.lower} couldn't be archived. Try again.`}
    />
  );
}

/**
 * The short line under the task's name: the capability,
 * then "· in <project>" when the task belongs to one, the name linking to
 * the project; with several, the first and "and N more". A project the
 * reader cannot read (or still loading) is left out rather than guessed.
 */
function TaskKindLine({
  taskId,
  capability,
  projectIds,
}: {
  taskId: string;
  capability: string | null | undefined;
  projectIds: readonly string[] | null | undefined;
}) {
  const ids = projectIds ?? [];
  const first = ids[0] ?? "";
  const project = useProject(first);
  const labs = useMe().data?.labs === true;
  const more = ids.length - 1;
  return (
    // One line: the words truncate, never the way to the chat.
    <span className="flex min-w-0 items-baseline text-meta leading-tight text-grey">
      <span className="min-w-0 truncate">
        {capabilityLabel(capability)}
        {project.data !== undefined && (
          <>
            {" · in "}
            <Link to={`/projects/${first}`} className={PROSE_LINK_CLASS}>
              {scrub(project.data.name)}
            </Link>
            {more > 0 && ` and ${more} more`}
          </>
        )}
      </span>
      {labs && <TaskChatSignpost taskId={taskId} />}
    </span>
  );
}

/** A task started in a Policy Agent chat says so, with the way back to the chat. */
function TaskChatSignpost({ taskId }: { taskId: string }) {
  const chatId = useTaskHomeChat(taskId);
  if (!chatId) return null;
  return (
    <>
      <span aria-hidden="true" className="shrink-0 whitespace-pre">
        {" · "}
      </span>
      <span className="min-w-0 truncate">{`Started in a ${CHAT_LABEL}`}</span>
      <span aria-hidden="true" className="shrink-0 whitespace-pre">
        {" · "}
      </span>
      <Link to={`/chats/${chatId}`} className={`${LINK_CLASS} shrink-0 whitespace-nowrap`}>
        Open the chat
      </Link>
    </>
  );
}

/**
 * Account menu: a user icon in the global bar, identity above Sign out
 * inside the popover.
 *
 * Renders exactly what `/me` returns: `display_name` (ops already falls it
 * back to the `sub` rendering for an unenrolled caller — nothing here
 * duplicates that), `email` only when non-null, the organisation name or
 * `TENANCY_COPY.noOrganisation`, and `Administrator` only when `is_admin`.
 * The email line truncates with CSS (`truncate`) rather than being clipped
 * in script — a long address must not break the popover's fixed width.
 */
function AccountMenu({ signOut }: { signOut: () => void }) {
  const me = useMe();
  const menuRef = useRef<HTMLDivElement>(null);
  // Controlled, so that the "Your profile" link can close the menu.
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        {/* The open state shows on the trigger (the full rule, as under the
            current nav link) while the menu is open; Radix sets `aria-expanded`. */}
        <button
          type="button"
          aria-label="Account"
          aria-haspopup="menu"
          title="Account"
          className={cn(NAV_ICON_BUTTON_CLASS, "data-[state=open]:after:scale-x-100")}
        >
          <UserIcon size={ICON_HEADER} className={NAV_ICON_GLYPH_CLASS} />
        </button>
      </PopoverTrigger>
      {/* The account menu: the
          popover's tokens (Paper, Line 2 hairline, the overlay lift), as wide
          as its content and at least 240 px, right-aligned under the button.
          Who you are first, a hairline, then the items as 40 px Meta rows
          with the menu-item wash; Sign out, the one destructive item, last.
          Focus goes to the first item on open and back to the button on
          close; Escape and an outside press close it; the arrow keys move
          between items. */}
      <PopoverContent
        align="end"
        className="anim-menu w-auto min-w-60 p-0 transition-none"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
        }}
      >
        {me.data !== undefined && (
          <div className="min-w-0 max-w-80 p-4 pb-3">
            <p className="truncate text-meta font-bold text-navy">{scrub(me.data.display_name)}</p>
            {me.data.email != null && (
              <p className="truncate text-caption text-grey">{scrub(me.data.email)}</p>
            )}
            <p className="truncate text-caption text-grey">
              {me.data.organisation != null
                ? scrub(me.data.organisation.name)
                : TENANCY_COPY.noOrganisation}
            </p>
            {me.data.is_admin && (
              <p className="text-caption font-bold text-grey">{TENANCY_COPY.administrator}</p>
            )}
          </div>
        )}
        <div
          ref={menuRef}
          role="menu"
          tabIndex={-1}
          aria-label="Account"
          aria-orientation="vertical"
          className="border-t border-line py-1"
          onKeyDown={(event) => moveMenuFocus(event, menuRef.current)}
        >
          {/* The reader's name and, where onboarding is on, its answers. */}
          <Link
            to="/profile"
            role="menuitem"
            onClick={() => setOpen(false)}
            className={MENU_ITEM_CLASS}
          >
            Your profile
          </Link>
          <button
            type="button"
            role="menuitem"
            onClick={() => signOut()}
            className={MENU_ITEM_CLASS}
          >
            Sign out
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
}

type LifecycleItems = Parameters<typeof LifecycleBar>[0]["items"];

/** The lifecycle tabs with the live layer's new-content dots,
 *  in either placement. */
function TaskTabs({
  items,
  placement,
  lead,
  evidenceSearch,
}: {
  items: LifecycleItems;
  placement: "nav" | "bottom";
  lead?: ReactNode;
  /** The Sources tab opens on the step that has landed during an Evidence
   *  search run. */
  evidenceSearch: boolean;
}) {
  const live = useTaskLive();
  const landing = sourcesLanding(live?.stream.run?.status, live?.stream.stages ?? [], evidenceSearch);
  const marked = withTabMarks(withSourcesLanding([...items], landing), live?.marks ?? null);
  return placement === "nav" ? (
    <LifecycleBar hint={COPY.lockedHint} items={marked} lead={lead} />
  ) : (
    <LifecycleBottomBar hint={COPY.lockedHint} items={marked} lead={lead} />
  );
}

/** The plan document over a non-Agent tab (the Agent tab mounts its own,
 *  with the plan's edits). Read-only here: edits and starts belong to the
 *  Agent tab. It lies over the right of the page with the overlay lift, the
 *  full height of the viewport as the sheets are, so the report under it
 *  keeps its width;
 *  below `md` it covers the page. */
function ShellPlanPanel({ taskId }: { taskId: string }) {
  const plan = usePlanPanel();
  const live = useTaskLive();
  const status = live?.stream.run?.status;
  if (!plan.open) return null;
  return (
    <>
    {/* Over a tab the plan dims the page with the sheets' scrim;
        a press on it is a press outside the plan, which closes
        it, and the scrim fades out with the plan as a sheet's does. The
        Agent tab's plan sits beside the thread with no scrim. */}
    <div
      aria-hidden="true"
      data-testid="plan-scrim"
      data-state={plan.closing ? "closed" : "open"}
      className={SHEET_SCRIM_CLASS}
    />
    <div className="fixed inset-y-0 right-0 z-50 flex min-h-0 w-[min(46rem,55%)] shadow-overlay max-md:left-0 max-md:w-auto">
      <PlanDocument
        taskId={taskId}
        placement="side"
        readOnly
        closing={plan.closing}
        runActive={runInProgress(status)}
        onClose={plan.closePlan}
        overlay={{}}
        onOverlayChange={() => undefined}
      />
    </div>
    </>
  );
}

/** App chrome: global controls always; task stages on a second bar. */
export function AppShell() {
  const { taskId, chatId } = useParams();
  // A reader who leaves the task and comes back gets a fresh collapsed
  // report; moving between its tabs keeps what they opened.
  useForgetReportExpandOnLeave(taskId);
  const location = useLocation();
  const auth = useAuth();
  // Belt-and-braces while a run is active: the shell-owned run stream
  // already invalidates this query on `stage.completed` / `run.status`, but
  // polling covers a reconnect gap so lifecycle locking stays honest.
  const task = useTask(taskId ?? "", { pollWhileRunning: true });
  // The task's read answers 404 (it is gone, or access ended while the tab
  // was open): the page is the unavailable view with no task name or tabs.
  const taskGone = task.isError && (task.error as { status?: number } | null)?.status === 404;
  const base = taskId === undefined || taskGone ? null : `/tasks/${taskId}`;
  // Public-leg access: a signed-in outsider reading a public Task
  // gets the same two-tab view as an anonymous visitor — no chat, no SSE,
  // no Plan/Share/History (their URLs redirect in LifecycleRoute).
  const publicAccess = task.data?.access === "public";
  // Review fix: `publicAccess` reads false while the task
  // query is still pending — same as a graded reader — so a cold visit to
  // a public Task briefly opened the run stream and mounted the chat panel
  // before access was known. Both gate on the query having resolved.
  const taskResolved = task.data !== undefined;
  // A Labs task runs Labs operations, not capability runs: no run stream, no
  // Task Agent, no check-ins, no Agent overlay (their reads do not exist for it).
  const labsTask = isLabsKind(task.data?.capability);
  // A tab left open reloads for a newer release at a moment that loses nothing.
  useReloadForNewRelease(location.pathname);
  // The user's own stream keeps the task lists and the finish alerts current.
  useUserStream(auth.status === "authenticated");
  // Browser alerts when a task's work finishes, on any page.
  useFinishAlerts();
  // A Labs task's Agent tab is a page like any other, scrolling in the pane.
  const inWorkspace = base !== null && location.pathname === base && !labsTask;
  // Every task tab but Agent: the Agent
  // tab lists the same conversations in its own sidebar and shows the
  // selected one in its main column, so the overlay would be a second copy.
  const showChatPanel = base !== null && !inWorkspace && taskResolved && !publicAccess && !labsTask;
  // A Labs task's Policy Agent, in the same place on every tab but its Agent tab.
  const showLabsChatPanel = base !== null && location.pathname !== base && taskResolved && !publicAccess && labsTask;
  // With a chat open beside the view, the two columns scroll independently —
  // the workspace's own two-pane behaviour (fixed viewport height, each
  // column owns its scroll). Closed, the page keeps its normal scroll.
  // `.get`, not `.has`: `?chat=` (present but empty) must read as closed,
  // matching `useActiveConversation`'s own non-empty check — otherwise a
  // bare `?chat=` opens a panel bound to conversation id "".
  const chatParam = new URLSearchParams(location.search).get("chat") || null;
  const chatOpen = (showChatPanel || showLabsChatPanel) && chatParam !== null;
  // Non-Plan task tabs: footer rides the shell scroll pane. Plan keeps its
  // own inner chat scroll, so the footer mounts there (TaskAgentPane) instead
  // of sticking under the composer.
  // A Policy Agent chat (no task) is laid out as a Labs task's Agent tab:
  // locked to the viewport, its page filling the scrolling pane.
  const chatPage = chatId !== undefined;
  const footerInScrollPane = (base !== null && !inWorkspace) || chatPage;

  // Pending check-in visibility outside the workspace (contract strand 14):
  // poll cheaply for a pending check-in only while the user isn't already on
  // the workspace view (where the check-in card itself is the live source of
  // truth) — the nav badge and title marker exist precisely to be seen from
  // everywhere else.
  //
  // Owner-scoped: steering
  // is owner-only, so a colleague reading an org-shared Task must never be
  // told a check-in is "waiting on you" — this used to poll and show for
  // every viewer. `task.data?.is_owner` gates both the poll (cheapest
  // honest rule: don't even ask) and, transitively through `hasPendingCheckIn`
  // below, the nav badge, the lifecycle-tab marker and the cross-tab banner.
  const isOwner = task.data?.is_owner === true;
  // A scoping task's Result tab unlocks on its baseline, not
  // on the walk's ending (`ArtefactView` shares the read's cache entry).
  const tabOptions = useTabOptions(taskId ?? "");
  // The task's stream says when a check-in opens or closes; the timer runs
  // only while it is not connected.
  const streamConnected = useTaskStreamConnected(taskId ?? "");
  const pendingCheckIns = useCheckIns(taskId ?? "", "pending", {
    enabled: base !== null && !inWorkspace && isOwner && !labsTask,
    refetchInterval: streamConnected ? false : 15_000,
  });
  const hasPendingCheckIn =
    base !== null && !inWorkspace && isOwner && (pendingCheckIns.data?.data.length ?? 0) > 0;
  // The live layer (tab dots, the title's finish, the reconnecting banner)
  // belongs to the signed-in shell only; the public task shell has no stream.
  const liveShell = base !== null && taskResolved && !publicAccess && !labsTask;

  // A lifecycle tab opens at its top (`lib/openAtTop`'s
  // rule): the tabs share one scrolling pane, which would otherwise keep the
  // last tab's offset. Only when the tab changes (a Sources subtab or the
  // Result tab's view keeps its place) and never over a link's own `#hash`.
  const scrollPane = useRef<HTMLDivElement>(null);
  const tab = base === null ? null : tabOfPath(location.pathname, base);
  const lastTab = useRef(tab);
  useLayoutEffect(() => {
    if (lastTab.current === tab) return;
    lastTab.current = tab;
    if (tab === null || location.hash !== "" || scrollPane.current === null) return;
    scrollPane.current.scrollTop = 0;
  }, [tab, location.hash]);
  useFocusPaneOnNavigate(scrollPane);

  // Task views lock to the viewport so the app/lifecycle chrome stays put
  // and only the panes below scroll. List pages keep normal document scroll.
  // So does a task view in a short viewport (`TASK_LOCK`).
  useLayoutEffect(() => {
    if (base === null && !chatPage) return undefined;
    document.documentElement.classList.add(TASK_LOCK_ROOT_CLASS);
    return () => document.documentElement.classList.remove(TASK_LOCK_ROOT_CLASS);
  }, [base, chatPage]);

  // One tab list, two placements: in the task NavBar from `md` up,
  // in a bottom bar below it — computed once so the marker logic stays single.
  const lifecycleItems: LifecycleItems | null =
    base === null
      ? null
      : [
        ...withChat(
          publicAccess
            ? publicLifecycleTabs(base)
            : lifecycleTabs(base, tabRunStatus(task.data), tabOptions.options),
          chatParam,
        ).map((item) =>
          item.tab === "agent" && hasPendingCheckIn
            ? {
                ...item,
                marker: (
                  <>
                    <StatusMark tone="paused" />
                    <span className="sr-only">Check-in pending</span>
                  </>
                ),
              }
            : item,
        ),
      ];

  const shellChrome = (
    <div
      className={cn(
        "flex w-full min-w-0 max-w-full flex-col",
        base === null && !chatPage ? "min-h-svh" : TASK_LOCK_SHELL_CLASS,
      )}
    >
      {/* The banner landmark: what stands above the page on every page
          (DESIGN.md, The Page Structure Rule). */}
      <header className="shrink-0">
        <SkipLink pane={scrollPane} />
        {/* Its own View Transition layer, held still above the page, so a
            longlist regroup never draws over it. */}
        <NavBar aria-label="App" className="shrink-0 [view-transition-name:app-nav] [view-transition-class:shell-chrome]">
          <NavHomeLink />
          {/* Below md the link group wraps to its own second row (order-last +
              w-full), left-justified, while the account icon stays on the logo
              row; from md up the DOM order and right grouping are unchanged
              (ml-auto pins the links against the icon buttons). One 20 px rhythm
              runs along the row: between two links (gap-5), from the last link to
              the first glyph (mr-3.5 plus the 6 px a glyph stands inside its
              button), and between the two glyphs. */}
          <div
            className={cn(
              "flex items-center gap-5 md:ml-auto max-md:order-last max-md:w-full",
              auth.user !== null && "md:mr-3.5",
            )}
          >
            {/* A Policy Agent chat starts on New, so New stays current on it. */}
            <NavItem to="/new" match={(path) => path === "/new" || path.startsWith("/chats/")}>
              {COPY.navNew}
            </NavItem>
            <NavItem
              to="/"
              match={(path) => path === "/" || path.startsWith("/tasks/")}
            >
              {TASK.many}
            </NavItem>
            <NavItem to="/projects">{PROJECT.many}</NavItem>
          </div>
          {/* 026 live-check gap: the AuthApi always had signOut; nothing
              rendered it — Cognito users had no way out of a session. */}
          {auth.user !== null && (
            // One group, so the two buttons stay together at every width. The
            // negative margin puts the last glyph, not its button, on the bar's
            // right padding, as the logo is on the left.
            <div className="-mr-1.5 flex items-center gap-2">
              {/* In-app feedback, element E: beside the account button on every signed-in page. */}
              {feedbackEnabled("problem_report") && <ReportProblem task={task.data} />}
              <AccountMenu
                signOut={() => {
                  // The next login shows the onboarding form again after a skip.
                  forgetSkipped();
                  return auth.signOut();
                }}
              />
            </div>
          )}
        </NavBar>
        {base !== null && (
          <NavBar
            aria-label={TASK.one}
            className="shrink-0 bg-ground [view-transition-name:task-nav] [view-transition-class:shell-chrome]"
          >
            <div className="flex min-w-0 flex-1 items-center gap-2">
              {task.data !== undefined && (
                <>
                  <TaskName
                    taskId={task.data.task_id}
                    name={task.data.name}
                    capability={task.data.capability}
                    isOwner={task.data.is_owner}
                    projectIds={task.data.project_ids}
                  />
                </>
              )}
            </div>
            {/* Never shrinks: a long task name truncates instead, and keeps a
                gutter's width from the Plan control. */}
            <div className="shrink-0 pl-6 max-md:hidden">
              <TaskTabs
                placement="nav"
                items={lifecycleItems ?? []}
                evidenceSearch={!isScoping(task.data)}
                lead={undefined}
              />
            </div>
          </NavBar>
        )}
        <SensitiveInfoBanner />
        <QuotaBanner />
      </header>
      {/* The Agent overlay beside every task view outside the Agent tab:
          the Agent tab hosts the conversation list
          and the conversation itself, so the panel mounts everywhere else. */}
      <div
        className={cn(
          "relative flex min-w-0 flex-1",
          (base !== null || chatPage) && "min-h-0 overflow-hidden",
          chatOpen && "lg:min-h-0",
        )}
      >
        {/* Chat on the LEFT — parity with the workspace rail. Its own
            boundary: a render error in the chat subtree must not take
            out the rest of the shell (nav, the routed view). */}
        {showChatPanel && (
          <ErrorBoundary key={taskId} as="aside">
            {/* The Agent tab has no overlay. */}
            <ChatSidePanel taskId={taskId ?? ""} isOwner={isOwner} />
          </ErrorBoundary>
        )}
        {showLabsChatPanel && (
          <ErrorBoundary key={taskId} as="aside">
            <LabsChatSidePanel taskId={taskId ?? ""} />
          </ErrorBoundary>
        )}
        {/* The page's column: the run status bar on top, then the routed view.
            The status bar starts after the rail (it does not
            run under the sidebar to the window's left edge); below md the
            rail hides and the column is the full width. */}
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          {/* The run status bar under the tabs on every tab but Agent:
              it opens the Task Agent. While the live
              stream reconnects its frame carries the reconnecting line,
              so the line never runs under the rail. */}
          {liveShell && <RunStatusBar />}
          <div
            ref={scrollPane}
            // The skip link's target, and where focus goes after a route change.
            tabIndex={-1}
            data-testid={footerInScrollPane ? "task-scroll-pane" : undefined}
            className={cn(
              "min-h-0 min-w-0 flex-1 outline-hidden",
              // Outside a task the document scrolls, not this pane: a scroll
              // container here that never scrolls would hold a page's sticky
              // contents list and take its scroll-to-section calls.
              inWorkspace ? "overflow-hidden" : (base !== null || chatPage) && "overflow-y-auto [scrollbar-gutter:stable]",
              // The pane is a flex column only to pin the footer with
              // `mt-auto`; children must never flex-shrink, or a view
              // root with an explicit min-height (Sources' `min-h-full`)
              // gets squashed to one viewport and the footer lands
              // mid-content.
              footerInScrollPane && "flex flex-col [&>*]:shrink-0",
            )}
          >
            <ErrorBoundary key={location.pathname}>
              {taskGone ? <NotFoundView /> : <Outlet />}
            </ErrorBoundary>
            {footerInScrollPane && <AppFooter />}
          </div>
        </div>
        {liveShell && !inWorkspace && <ShellPlanPanel taskId={taskId ?? ""} />}
      </div>
      {lifecycleItems !== null && (
        <TaskTabs
          placement="bottom"
          items={lifecycleItems}
          evidenceSearch={!isScoping(task.data)}
          lead={undefined}
        />
      )}
    </div>
  );

  return (
    <OnboardingGate>
    <ToastProvider>
      <TooltipProvider delayDuration={200}>
        <TitleMarkerProvider active={hasPendingCheckIn}>
          <PublicViewProvider value={publicAccess}>
            {taskId !== undefined ? (
              // `connect` stays false until the task query resolves, then
              // flips false permanently once a public-leg read identifies the
              // Task (the events route is not on the public surface) — for
              // entitled readers it flips true and stays there. Before that
              // resolution, access is unknown, so this must not connect
              // either.
              <RunStreamProvider taskId={taskId} connect={taskResolved && !publicAccess && !labsTask}>
                <TaskLiveProvider
                  taskId={taskId}
                  enabled={liveShell}
                  capability={task.data?.capability}
                  isOwner={isOwner}
                  ownerName={task.data?.owner_display ?? null}
                >
                  <PlanPanelProvider key={taskId} openAtStart={(location.state as { openPlan?: boolean } | null)?.openPlan === true}>
                    {shellChrome}
                  </PlanPanelProvider>
                </TaskLiveProvider>
              </RunStreamProvider>
            ) : (
              // List pages only — Plan hosts its own footer in the chat
              // scroll. The footer comes after the shell's full-height box,
              // not in it: a short page fills the first screen and the footer
              // starts below it, reached by scrolling.
              <>
                {shellChrome}
                {/* A chat's footer rides its scrolling pane, as a task tab's does. */}
                {!chatPage && <AppFooter />}
              </>
            )}
          </PublicViewProvider>
        </TitleMarkerProvider>
      </TooltipProvider>
    </ToastProvider>
    </OnboardingGate>
  );
}
