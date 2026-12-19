import { NavLink, Navigate, useParams } from "react-router";

import { useDocumentTitle } from "../../lib/title";
import { cn } from "../../ui/brand/cn";
import { LIFECYCLE_PAGE_CLASS } from "../listPageChrome";
import { useTask } from "../../api/queries";
import { LABS_PANELS } from "./panels";

/** The Labs tab: a sub-nav of prototype panels on the left, the open panel on the right. */
export function LabsView() {
  const { taskId = "", panel } = useParams();
  const task = useTask(taskId);
  useDocumentTitle(task.data?.name, "Labs");
  const active = LABS_PANELS.find((entry) => entry.key === panel);
  if (active === undefined) return <Navigate to={`/tasks/${taskId}/labs/${LABS_PANELS[0].key}`} replace />;
  return (
    <main aria-labelledby="labs-heading" className={`${LIFECYCLE_PAGE_CLASS} flex min-h-full gap-8 py-8 max-md:flex-col`}>
      <nav aria-label="Labs" className="w-40 shrink-0">
        <h1 id="labs-heading" className="mb-3 text-meta font-semibold text-navy">
          Labs
        </h1>
        <ul className="flex flex-col gap-1 max-md:flex-row">
          {LABS_PANELS.map((entry) => (
            <li key={entry.key}>
              <NavLink
                to={`/tasks/${taskId}/labs/${entry.key}`}
                className={({ isActive }) =>
                  cn("block px-2 py-1 text-meta", isActive ? "bg-hover-fill font-semibold text-navy" : "text-grey hover:text-navy")
                }
              >
                {entry.label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <section aria-label={active.label} className="min-w-0 flex-1">
        {active.element}
      </section>
    </main>
  );
}
