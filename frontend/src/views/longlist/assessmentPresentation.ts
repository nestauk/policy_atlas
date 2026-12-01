/**
 * The assessment page and the report, as data: which written section is
 * which, the paragraphs of "What the evidence shows" with the step each
 * belongs to, a placement's weight on the evidence plot, the conditions with
 * their state in the place, the chain in reading order, and the two Markdown
 * files. The views draw these; the words live in `ui/brand/assessment`.
 */
import type { components } from "../../api/gen/types";
import { LAYER_LABEL } from "../../ui/brand/theoryOfChange";
import {
  assessmentBasisLine,
  COMPARISON_COLUMNS,
  CONDITIONS_HEADING,
  CURRENT_POLICY_ROW,
  laneWord,
  PREFERENCE_WORD,
  PREFERENCES_HEADING,
  RATING_KEYS,
  ratingLabel,
  SEARCH_PLAN_WORDS,
  STATE_HERE_WORD,
  TAKES_LABEL,
} from "../../ui/brand/assessment";
import { baselineMarkdown } from "../artefactPresentation";

type AssessmentOut = components["schemas"]["OptionAssessmentOut"];
type BlockOut = components["schemas"]["BlockOut"];
type ChainOut = components["schemas"]["OptionChainOut"];
type ChainBox = components["schemas"]["ChainBoxOut"];
type ChainStep = components["schemas"]["ChainStepOut"];
type PageSection = components["schemas"]["PageSectionOut"];
type ScopingReportOut = components["schemas"]["ScopingReportOut"];
type SectionOut = components["schemas"]["SectionOut"];

/** Each written section's key ("how", "evidence", ...), found by its block, never by its place. */
export function sectionKey(
  section: SectionOut,
  sections: readonly PageSection[],
): PageSection | null {
  const blockIds = new Set(
    (section.blocks ?? []).map((block) => block.block_id),
  );
  return sections.find((entry) => blockIds.has(entry.block_id)) ?? null;
}

/**
 * A block cut at its blank lines into one block per paragraph, each claim
 * kept with its paragraph and its span moved to it. Spans count code points,
 * as the server writes them.
 */
export function paragraphBlocks(block: BlockOut): BlockOut[] {
  const chars = Array.from(block.prose);
  const paragraphs: { from: number; to: number }[] = [];
  const text = chars.join("");
  const breaks = /\n[ \t]*\n\s*/g;
  let from = 0;
  for (const match of text.matchAll(breaks)) {
    // Code-point offsets of the break, from its UTF-16 index.
    const at = Array.from(text.slice(0, match.index)).length;
    paragraphs.push({ from, to: at });
    from = at + Array.from(match[0]).length;
  }
  paragraphs.push({ from, to: chars.length });
  return paragraphs.map(({ from: start, to }, n) => ({
    block_id: `${block.block_id}:${n}`,
    prose: chars.slice(start, to).join(""),
    claims: (block.claims ?? [])
      .filter(
        (claim) =>
          claim.span != null && claim.span[0] >= start && claim.span[1] <= to,
      )
      .map((claim) => ({
        ...claim,
        span: [claim.span![0] - start, claim.span![1] - start] as [
          number,
          number,
        ],
      })),
  }));
}

/** The anchor of a step's paragraph in "What the evidence shows". */
export function stepAnchor(stepKey: string): string {
  return `evidence-step-${stepKey}`;
}

/**
 * A placement's weight on the evidence plot. Theory of change weighs a
 * document by quality times relevance over nine; a placement carries its
 * relevance (0 to 3) and no quality, so its weight is its relevance over three.
 */
export function placementWeight(
  placement: components["schemas"]["PlacementOut"],
): number {
  return Math.max(0, Math.min(3, placement.relevance)) / 3;
}

/**
 * The chain in reading order: the option's box first (the box no step leads
 * to), then each step and the box it leads to, to the final outcome. A chain
 * that does not form one line keeps the steps' own order.
 */
export function chainInOrder(chain: ChainOut): {
  first: ChainBox | null;
  steps: { step: ChainStep; target: ChainBox | null }[];
} {
  const boxOf = new Map(chain.boxes.map((box) => [box.key, box]));
  const targets = new Set(chain.steps.map((step) => step.target));
  const first =
    chain.boxes.find((box) => !targets.has(box.key)) ?? chain.boxes[0] ?? null;
  const ordered: ChainStep[] = [];
  let at = first?.key;
  const left = [...chain.steps];
  while (at !== undefined) {
    const next = left.findIndex((step) => step.source === at);
    if (next === -1) break;
    ordered.push(left[next]);
    at = left[next].target;
    left.splice(next, 1);
  }
  const steps = left.length === 0 ? ordered : chain.steps;
  return {
    first,
    steps: steps.map((step) => ({
      step,
      target: boxOf.get(step.target) ?? null,
    })),
  };
}

/** The conditions of every step, once each, with their state in the place when a row names them. */
export function chainConditions(
  chain: ChainOut,
  rows: readonly components["schemas"]["ConditionRowOut"][],
): { condition: string; state: string | null }[] {
  const seen = new Set<string>();
  const out: { condition: string; state: string | null }[] = [];
  const norm = (text: string) =>
    text
      .trim()
      .toLowerCase()
      .replace(/[.\s]+$/, "");
  for (const step of chain.steps) {
    for (const condition of step.conditions ?? []) {
      if (seen.has(norm(condition))) continue;
      seen.add(norm(condition));
      const row = rows.find(
        (entry) => norm(entry.condition) === norm(condition),
      );
      out.push({
        condition,
        state: row === undefined ? null : STATE_HERE_WORD[row.state_here],
      });
    }
  }
  return out;
}

function cell(text: string): string {
  return text.replace(/\|/g, "\\|").replace(/\n+/g, " ").trim();
}

function table(head: string[], rows: string[][]): string[] {
  return [
    `| ${head.map(cell).join(" | ")} |`,
    `| ${head.map(() => "---").join(" | ")} |`,
    ...rows.map((row) => `| ${row.map(cell).join(" | ")} |`),
    "",
  ];
}

/**
 * The assessment page as a Markdown file, in the page's order: the name, the
 * headline and the ratings, each section with its citations and what the
 * page adds to it (the chain as an ordered list with each step's known
 * sentence and the critical one said in words, the conditions, the three
 * tables, the preferences), the basis line and the search plan by lane, the
 * references.
 */
export function assessmentMarkdown(
  assessment: AssessmentOut,
  name: string,
  where: string | null,
): string {
  const page = assessment.page;
  if (page == null) return `# ${name}\n`;
  const lead: string[] = [];
  if (assessment.headline != null) lead.push(assessment.headline);
  if (assessment.ratings != null) {
    const ratings = assessment.ratings;
    lead.push(
      RATING_KEYS.map(
        (key) => `- **${ratingLabel(key, where)}:** ${ratings[key]}`,
      ).join("\n"),
    );
  }
  const sections = assessment.sections ?? [];
  const after = (title: string): string[] => {
    const key = sections.find((entry) => entry.heading === title)?.key;
    const lines: string[] = [];
    if (key === "how" && assessment.chain != null) {
      const { first, steps } = chainInOrder(assessment.chain);
      if (first !== null)
        lines.push(`${first.text} (${layerWord(first.layer)})`, "");
      steps.forEach(({ step, target }, index) => {
        const critical = step.critical
          ? ` Critical connection: ${assessment.chain?.leap_why ?? ""}`.trimEnd()
          : "";
        lines.push(
          `${index + 1}. ${target?.text ?? step.target} (${layerWord(target?.layer ?? "")}). ${step.known}${critical}`,
        );
      });
      lines.push("");
      const conditions = chainConditions(
        assessment.chain,
        assessment.conditions ?? [],
      );
      if (conditions.length > 0) {
        lines.push(
          `### ${CONDITIONS_HEADING}`,
          "",
          ...conditions.map(
            (entry) =>
              `- ${entry.condition}${entry.state === null ? "" : `: ${entry.state}`}`,
          ),
          "",
        );
      }
    }
    if (key === "tried" && (assessment.schemes ?? []).length > 0) {
      const relatives = (assessment.schemes ?? []).some(
        (row) => row.comparable_because != null,
      );
      lines.push(
        ...table(
          [
            "Scheme",
            "Place",
            "Period",
            "What was done",
            "State now",
            "Evaluated by",
            ...(relatives ? ["Comparable because"] : []),
          ],
          (assessment.schemes ?? []).map((row) => [
            row.scheme,
            row.place,
            row.period,
            row.what_was_done,
            row.state_now,
            row.evaluated_by,
            ...(relatives ? [row.comparable_because ?? ""] : []),
          ]),
        ),
      );
    }
    if (key === "here") {
      if ((assessment.conditions ?? []).length > 0) {
        lines.push(
          ...table(
            ["Condition", `In ${where ?? "the place"}`, "Basis"],
            (assessment.conditions ?? []).map((row) => [
              row.condition,
              STATE_HERE_WORD[row.state_here],
              row.basis,
            ]),
          ),
        );
      }
      if ((assessment.preference_checks ?? []).length > 0) {
        lines.push(
          `## ${PREFERENCES_HEADING}`,
          "",
          ...(assessment.preference_checks ?? []).map(
            (check) =>
              `- ${check.preference}: ${PREFERENCE_WORD[check.result]}. ${check.reason}`,
          ),
          "",
        );
      }
    }
    if (key === "takes" && (assessment.takes ?? []).length > 0) {
      lines.push(
        ...table(
          ["", ""],
          (assessment.takes ?? []).map((row) => [
            TAKES_LABEL[row.line] ?? row.line,
            row.words,
          ]),
        ),
      );
    }
    return lines;
  };
  const basis = assessment.basis;
  const foot =
    basis == null
      ? null
      : [
          assessmentBasisLine(basis),
          "",
          `### ${SEARCH_PLAN_WORDS}`,
          "",
          ...(basis.lanes ?? []).flatMap((lane) => [
            `**${laneWord(lane.lane, where)}**`,
            "",
            ...lane.searches.map((search) => `- ${search.query}`),
            "",
          ]),
        ].join("\n");
  return baselineMarkdown(
    page,
    name,
    lead.length === 0 ? null : lead.join("\n\n"),
    after,
    foot,
  );
}

function layerWord(layer: string): string {
  return (LAYER_LABEL as Record<string, string>)[layer] ?? layer;
}

/** The report's comparison as rows, "Current policy continues" first, in the data's order after it. */
export function comparisonRows(
  report: ScopingReportOut,
): ScopingReportOut["comparison"] {
  return [
    ...report.comparison.filter((row) => row.current_policy),
    ...report.comparison.filter((row) => !row.current_policy),
  ];
}

/** A comparison row's name: the frontend's words for current policy, else the option's. */
export function comparisonName(
  row: ScopingReportOut["comparison"][number],
): string {
  return row.current_policy ? CURRENT_POLICY_ROW : (row.name ?? "");
}

/** The report as a Markdown file: the title, the scope line, the sections with their citations, the comparison as a table, the references. */
export function reportMarkdown(
  report: ScopingReportOut,
  title: string,
): string {
  const page = report.page;
  if (page == null) return `# ${title}\n`;
  const sections = report.sections ?? [];
  const after = (heading: string): string[] =>
    sections.find((entry) => entry.heading === heading)?.key === "comparison"
      ? table(
          ["", ...COMPARISON_COLUMNS.map(([, label]) => label)],
          comparisonRows(report).map((row) => [
            comparisonName(row),
            ...COMPARISON_COLUMNS.map(([key]) => row[key]),
          ]),
        )
      : [];
  return baselineMarkdown(page, title, report.scope_line ?? null, after, null);
}
