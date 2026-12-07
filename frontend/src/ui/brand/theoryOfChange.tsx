import type { CSSProperties, ReactNode } from "react";

import type { components } from "../../api/gen/types";
import { scrub } from "../../lib/scrub";
import { VERDICT_VAR } from "./verdictTones";

type BoxLayer = components["schemas"]["TocBoxOut"]["layer"];

/** One box's layer, as Theory of change names it. */
export const LAYER_LABEL: Record<BoxLayer, string> = {
  input: "Input or activity",
  output: "Output",
  outcome_short: "Short-term outcome",
  outcome_long: "Long-term outcome",
  impact: "Impact",
  failure_outcome: "Outcome if it goes wrong",
};

/** The critical connection's name: the mark's accessible name and its words in a key. */
export const CRITICAL_NAME = "Critical connection";

/** The critical connection's mark: a warning triangle with an exclamation point, drawn centred on (x, y). */
export function CriticalMark({ x = 0, y = 0 }: { x?: number; y?: number }) {
  return (
    <g transform={`translate(${x},${y})`} aria-hidden="true">
      <path d="M0,-9 L9,7 L-9,7 Z" fill="var(--color-paper)" stroke={VERDICT_VAR.against} strokeWidth={2} strokeLinejoin="round" />
      <path d="M0,-3 L0,2" stroke={VERDICT_VAR.against} strokeWidth={2} strokeLinecap="round" />
      <circle cx="0" cy="4.6" r="1.1" fill={VERDICT_VAR.against} />
    </g>
  );
}

/**
 * The critical mark at text size. Beside its words it stays hidden from screen
 * readers; alone, `named` gives it the name `CRITICAL_NAME`.
 */
export function CriticalIcon({ named = false }: { named?: boolean }) {
  return (
    <svg
      width="20"
      height="18"
      viewBox="-10 -10 20 18"
      {...(named ? { role: "img", "aria-label": CRITICAL_NAME } : { "aria-hidden": true })}
      className="inline-block shrink-0 align-[-3px]"
    >
      <CriticalMark />
    </svg>
  );
}

/**
 * A Theory of change box: its code above its words, on paper with the cards'
 * weight. Plain: the caller sets its size and state (`className`, default the
 * Line 2 hairline) and adds what sits on it (`children`).
 */
export function TheoryBox({
  code,
  text,
  title,
  className = "border-line-2",
  codeClassName,
  style,
  children,
}: {
  code: string | null;
  text: string;
  title?: string;
  className?: string;
  codeClassName?: string;
  style?: CSSProperties;
  children?: ReactNode;
}) {
  return (
    <div
      title={title}
      className={[
        // Rounded corners stay; the paper weight and the
        // Line 2 hairline are the cards' (DESIGN.md § Elevation).
        "relative flex items-center rounded-lg border bg-paper px-3.5 text-meta font-semibold leading-snug text-navy shadow-paper",
        code !== null ? "pt-3.5" : "",
        className,
      ].join(" ")}
      style={style}
    >
      {code !== null && <span className={["absolute left-3.5 top-0.5 text-caption leading-none text-grey", codeClassName ?? ""].join(" ").trim()}>{code}</span>}
      <span className="line-clamp-3">{scrub(text)}</span>
      {children}
    </div>
  );
}
