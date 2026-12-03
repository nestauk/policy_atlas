import { useState } from "react";

import { scrub } from "../lib/scrub";
import { SEARCH_PLAN_WORDS } from "../ui/brand/assessment";
import { useExpandForPrint } from "../ui/brand/Disclosure";
import { DisclosureToggle } from "../ui/brand/DisclosureToggle";

/** One group of a search plan: its heading and its queries. */
export type SearchPlanGroup = { heading: string; queries: readonly string[] };

/**
 * "What we searched for": a page's search plan, group by group, shut until
 * opened (open in print). Renders nothing without a group.
 *
 * Args:
 *   groups: The groups in order, each a heading over its queries.
 */
export function SearchPlan({ groups }: { groups: readonly SearchPlanGroup[] }) {
  const [open, setOpen] = useState(false);
  useExpandForPrint(setOpen);
  if (groups.length === 0) return null;
  return (
    <div className="mt-1">
      {/* Its own h2, so the groups' headings sit under it in the outline, not under the last section. */}
      <h2>
        <DisclosureToggle open={open} onToggle={() => setOpen((value) => !value)} className="print-hide text-meta">
          {SEARCH_PLAN_WORDS}
        </DisclosureToggle>
      </h2>
      {open && (
        <div className="mt-3 space-y-4">
          {groups.map((group, index) => (
            <div key={index} className="break-inside-avoid">
              <h3 className="text-body font-semibold text-navy">{scrub(group.heading)}</h3>
              <ul role="list" className="mt-1 space-y-1 text-body text-ink">
                {group.queries.map((query, at) => (
                  <li key={at}>{scrub(query)}</li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
