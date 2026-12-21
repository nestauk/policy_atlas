import { lazy, Suspense } from "react";
import { createBrowserRouter } from "react-router";

import { AppShell } from "./views/AppShell";
import { ArtefactView } from "./views/ArtefactView";
import { FindingsView } from "./views/FindingsView";
import { HistoryView } from "./views/HistoryView";
import { ChatView } from "./views/labs/agent/ChatView";
import { ByTaskKind, LabsAgentTab, LabsResultTab } from "./views/labs/LabsTask";
import { LandscapeSkeleton } from "./views/LandscapeViewSkeleton";
import { LifecycleRoute, RedirectToPath } from "./views/LifecycleRoute";
import { OptionCard } from "./views/longlist/OptionCard";
import { NewTaskView } from "./views/NewTaskView";
import { ProjectDetailView, ProjectsView } from "./views/ProjectsView";
import { ShareView } from "./views/ShareView";
import { SourcesIndex, SourcesLayout } from "./views/SourcesLayout";
import { SourcesView } from "./views/SourcesView";
import { TasksListView } from "./views/TasksListView";
import { WorkspaceView } from "./views/WorkspaceView";
import { PrivacyView } from "./views/legal/PrivacyView";
import { TermsView } from "./views/legal/TermsView";
import { UnsubscribeView } from "./views/unsubscribe/UnsubscribeView";
import { PublicTaskShell } from "./views/PublicTaskShell";
import { SplashView } from "./views/splash/SplashView";
import { NotFoundView } from "./ui/feedback/NotFoundView";
import { RequireAuth } from "./routes/RequireAuth";
import { StashAndSplashRedirect } from "./routes/StashAndSplashRedirect";

const LandscapeView = lazy(() =>
  import("./views/LandscapeView").then((module) => ({ default: module.LandscapeView })),
);

/** While the Landscape chunk loads: the view's own skeleton in the view's
 *  own frame, so the page does not change shape when the chunk lands. */
function LandscapeFallback() {
  return (
    <main className="py-8">
      <LandscapeSkeleton />
    </main>
  );
}

/** The Sources sub-tree, shared verbatim by the authenticated app and the
 *  public task view — same paths, same components. */
const sourcesChildren = [
  { index: true, element: <SourcesIndex /> },
  {
    path: "landscape",
    element: (
      <Suspense fallback={<LandscapeFallback />}>
        <LandscapeView />
      </Suspense>
    ),
  },
  { path: "all", element: <SourcesView /> },
  { path: "findings", element: <FindingsView /> },
];

/** Logged-out marketing + legal routes (no AppShell), plus the public task
 *  view: the same `/tasks/…` URLs render Result and Sources
 *  for a public Task; anything else under the task redirects to Result,
 *  and a non-public Task falls through to stash-and-splash inside
 *  `PublicTaskShell`. */
export const publicRouter = createBrowserRouter([
  { path: "/", element: <SplashView /> },
  { path: "/privacy", element: <PrivacyView /> },
  { path: "/terms", element: <TermsView /> },
  { path: "/unsubscribe", element: <UnsubscribeView /> },
  {
    path: "/tasks/:taskId",
    element: <PublicTaskShell />,
    children: [
      { index: true, element: <RedirectToPath suffix="/result" /> },
      { path: "result", element: <ArtefactView /> },
      { path: "sources", element: <SourcesLayout />, children: sourcesChildren },
      // A longlist option's card, read-only on the public link.
      { path: "options/:optionId", element: <OptionCard /> },
      // `preserveOriginal`: this can fire on a
      // read that was public when it resolved but is unshared before a
      // stashed refetch settles — carry the original deep link so
      // `StashAndSplashRedirect` never stashes the rewritten `/result`
      // path instead of it.
      { path: "*", element: <RedirectToPath suffix="/result" preserveOriginal /> },
    ],
  },
  { path: "*", element: <StashAndSplashRedirect /> },
]);

/** Authenticated app routes behind RequireAuth + AppShell. The unsubscribe
 *  page sits outside both: an email link opens it, it carries its own
 *  wordmark and it works the same signed in or out. */
export const authenticatedRouter = createBrowserRouter([
  { path: "/unsubscribe", element: <UnsubscribeView /> },
  {
    element: <RequireAuth />,
    children: [
      {
        element: <AppShell />,
        children: [
          { path: "/", element: <TasksListView /> },
          { path: "/new", element: <NewTaskView /> },
          // A Policy Agent chat started on the New page (Labs): no task.
          { path: "/chats/:chatId", element: <ChatView /> },
          { path: "/projects", element: <ProjectsView /> },
          { path: "/projects/:projectId", element: <ProjectDetailView /> },
          { path: "/privacy", element: <PrivacyView /> },
          { path: "/terms", element: <TermsView /> },

          {
            path: "/tasks/:taskId",
            element: (
              // Agent is open at every run state; the wrapper exists for the
              // public-leg gate — a signed-in outsider on a
              // public Task lands on Result, never the Agent tab.
              <LifecycleRoute tab="agent">
                {/* A Labs task's Agent tab is the Policy Agent on it. */}
                <ByTaskKind labs={<LabsAgentTab />}>
                  <WorkspaceView />
                </ByTaskKind>
              </LifecycleRoute>
            ),
          },
          {
            path: "/tasks/:taskId/result",
            element: (
              <LifecycleRoute tab="result">
                {/* A Labs task's Result is its kind's panel. */}
                <ByTaskKind labs={<LabsResultTab />}>
                  <ArtefactView />
                </ByTaskKind>
              </LifecycleRoute>
            ),
          },
          {
            // The option card, one longlist option's
            // full read. Result-tab gated, same as the longlist itself.
            path: "/tasks/:taskId/options/:optionId",
            element: (
              <LifecycleRoute tab="result">
                <OptionCard />
              </LifecycleRoute>
            ),
          },
          {
            path: "/tasks/:taskId/sources",
            element: (
              <LifecycleRoute tab="sources">
                <SourcesLayout />
              </LifecycleRoute>
            ),
            children: sourcesChildren,
          },
          {
            path: "/tasks/:taskId/share",
            element: (
              <LifecycleRoute tab="share">
                <ShareView />
              </LifecycleRoute>
            ),
          },
          {
            path: "/tasks/:taskId/history",
            element: (
              <LifecycleRoute tab="history">
                <HistoryView />
              </LifecycleRoute>
            ),
          },

          { path: "*", element: <NotFoundView /> },
        ],
      },
    ],
  },
]);
