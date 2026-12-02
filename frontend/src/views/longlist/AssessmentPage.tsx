import { Fragment, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router";

import type { components } from "../../api/gen/types";
import { scrub } from "../../lib/scrub";
import {
  assessmentBasisLine,
  COMPARABLE_HEADING,
  CONDITIONS_HEADING,
  EVIDENCE_FOR_STEP,
  laneWord,
  NOT_CURRENT_LINE,
  PREFERENCE_WORD,
  PREFERENCES_HEADING,
  RATING_KEYS,
  ratingLabel,
  schemeCountWords,
  SEARCH_PLAN_WORDS,
  STATE_HERE_WORD,
  TAKES_LABEL,
} from "../../ui/brand/assessment";
import { BulletList } from "../../ui/brand/BulletList";
import { cn } from "../../ui/brand/cn";
import { useExpandForPrint } from "../../ui/brand/Disclosure";
import { DisclosureToggle } from "../../ui/brand/DisclosureToggle";
import { EvidenceBalance } from "../../ui/brand/EvidenceBalance";
import { LINK_CLASS } from "../../ui/brand/inlineActions";
import { CAPTION_LABEL_CLASS } from "../../ui/brand/label";
import { CriticalIcon, TheoryBox } from "../../ui/brand/theoryOfChange";
import {
  REPORT_BODY_CLASS,
  REPORT_SECTION_HEADING_CLASS,
  sectionNavLabel,
} from "../artefactPresentation";
import {
  FullReportExpandAllButton,
  FullReportExpandProvider,
  requestOpenSection,
  SectionDisclosure,
  sectionAnchor,
  type OutlineSection,
  type SidebarEntry,
} from "../ArtefactOutline";
import {
  AnnotatedProse,
  ClaimPanel,
  CITATION_MARKER_CLASS,
  orderSections,
  ReferencesSection,
} from "../ArtefactView";
import { ReportPage } from "../reportPage";
import {
  chainConditions,
  chainInOrder,
  layerWord,
  paragraphBlocks,
  sectionKey,
  stepAnchor,
} from "./assessmentPresentation";

type AssessmentOut = components["schemas"]["OptionAssessmentOut"];
type SectionOut = components["schemas"]["SectionOut"];
type RowCite = components["schemas"]["RowCiteOut"];
type Reference = components["schemas"]["ReferenceOut"];
type Claim = NonNullable<Parameters<typeof ClaimPanel>[0]["claim"]>;

/** A heading inside a section: the report's subheading. */
const SUBHEADING_CLASS = "text-lead font-bold text-navy max-md:text-body";
/** A table's header cell: the label style at caption size. */
const TH_CLASS = cn(CAPTION_LABEL_CLASS, "pb-2 pr-4 text-left align-bottom");
const TD_CLASS = "py-2.5 pr-4 align-top";

/** The anchor of the preferences, under "Here". */
const PREFERENCES_ANCHOR = "your-preferences";

/** A table row's citations: one marker per document, in reference order, each opening its own document. */
function RowCites({
  cites,
  referenceOf,
  onOpen,
}: {
  cites: RowCite[];
  referenceOf: (sourceId: string) => Reference | undefined;
  onOpen: (cite: RowCite) => void;
}) {
  const byNumber = new Map<number, { cite: RowCite; reference: Reference }>();
  for (const cite of cites) {
    const reference = referenceOf(cite.task_source_snapshot_id);
    if (reference !== undefined && !byNumber.has(reference.n)) byNumber.set(reference.n, { cite, reference });
  }
  return [...byNumber.values()]
    .sort((a, b) => a.reference.n - b.reference.n)
    .map(({ cite, reference }) => (
      <button
        key={reference.n}
        type="button"
        aria-label={`Open ${reference.title}`}
        onClick={() => onOpen(cite)}
        className={cn(CITATION_MARKER_CLASS, "ml-1")}
      >
        [{reference.n}]
      </button>
    ));
}

/** The plain line into a box, with its arrowhead; the critical step's triangle sits on it. */
function Connector({ critical }: { critical: boolean }) {
  return (
    <div
      aria-hidden={!critical}
      className="relative flex h-9 w-px flex-col items-center max-md:ml-[15px] md:mx-auto"
    >
      <span className="w-px flex-1 bg-line-2" />
      <svg
        aria-hidden="true"
        width="9"
        height="6"
        viewBox="0 0 9 6"
        className="text-line-2"
      >
        <path d="M0 0 L4.5 6 L9 0 Z" fill="currentColor" />
      </svg>
      {critical && (
        <span className="absolute top-1/2 -translate-y-1/2 bg-paper leading-none">
          <CriticalIcon named />
        </span>
      )}
    </div>
  );
}

/**
 * The chain, stacked top to bottom with the Theory of change boxes and their
 * codes: the option first, then each box a step leads to, to the final
 * outcome. Beside each box its layer and, for the step that leads into it,
 * what is known about that step and the way to its evidence; the critical
 * step's line carries the warning triangle, and its words say why it is the
 * leap. Plain lines, no verdict tones. Read-only. On a phone the words run
 * down beside the line under their box.
 */
function Chain({
  chain,
  withEvidence,
  onEvidence,
}: {
  chain: AssessmentOut["chain"];
  withEvidence: ReadonlySet<string>;
  onEvidence: (stepKey: string) => void;
}) {
  if (chain == null || chain.boxes.length === 0) return null;
  const { first, steps } = chainInOrder(chain);
  const nodes = [
    ...(first === null ? [] : [{ box: first, step: null }]),
    ...steps.map(({ step, target }) => ({
      box: target ?? { key: step.target, layer: "", text: step.target },
      step,
    })),
  ];
  return (
    <ol
      aria-label="How it is meant to work, step by step"
      className="mt-6 list-none"
    >
      {nodes.map(({ box, step }, index) => {
        const last = index === nodes.length - 1;
        return (
          <li
            key={box.key}
            className="break-inside-avoid md:grid md:grid-cols-[13.5rem_minmax(0,1fr)] md:gap-x-7"
          >
            <div className="flex flex-col">
              {index > 0 && <Connector critical={step?.critical === true} />}
              {/* The whole of each box's words: nothing in the chain is cut. */}
              <TheoryBox
                code={box.key}
                text={box.text}
                className="w-full border-line-2 pb-2.5 [&>span:last-child]:line-clamp-none"
              />
              {!last && (
                <span
                  aria-hidden="true"
                  className="w-px flex-1 bg-line-2 max-md:hidden md:mx-auto"
                />
              )}
            </div>
            <div
              className={cn(
                "max-md:ml-[15px] max-md:pl-6 max-md:pt-3",
                index > 0 && "md:pt-9",
                !last && "max-md:border-l max-md:border-line-2 max-md:pb-1",
              )}
            >
              <p className="text-meta font-semibold text-grey">
                {layerWord(box.layer)}
              </p>
              {step !== null && (
                <>
                  {step.known !== "" && (
                    <p
                      className={cn(
                        "mt-2 max-w-prose-measure",
                        REPORT_BODY_CLASS,
                      )}
                    >
                      {scrub(step.known)}
                    </p>
                  )}
                  {step.critical &&
                    chain.leap_why != null &&
                    chain.leap_why !== "" && (
                      <p
                        className={cn(
                          "mt-2 max-w-prose-measure",
                          REPORT_BODY_CLASS,
                        )}
                      >
                        {scrub(chain.leap_why)}
                      </p>
                    )}
                  {withEvidence.has(step.key) && (
                    <a
                      href={`#${stepAnchor(step.key)}`}
                      onClick={(event) => {
                        event.preventDefault();
                        onEvidence(step.key);
                      }}
                      className={cn(LINK_CLASS, "mt-3 inline-block text-body")}
                    >
                      {EVIDENCE_FOR_STEP}
                    </a>
                  )}
                </>
              )}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** The evidence plot under a step's paragraph: the shared balance, the step's verdict and its count by scheme. */
function StepBalance({
  step,
  title,
  onOpen,
}: {
  step: components["schemas"]["ChainStepOut"];
  title: string | null;
  onOpen: (documentId: string) => void;
}) {
  const placed = step.placements.filter((placement) => placement.support !== "not_about");
  if (placed.length === 0) return null;
  const schemes = schemeCountWords(step.by_scheme);
  return (
    <figure className="mb-8 mt-4 grid max-w-prose-measure items-end gap-x-8 gap-y-2 break-inside-avoid sm:grid-cols-[minmax(0,19rem)_1fr]">
      {title !== null && (
        <p className="text-body font-semibold text-navy sm:col-span-2">
          {scrub(title)}
        </p>
      )}
      <EvidenceBalance
        documents={placed}
        detail={(doc) => (
          <>
            <span className="block font-semibold text-navy">
              {scrub(doc.title ?? doc.document)}
            </span>
            {doc.quote != null && doc.quote !== "" && (
              <q className="mt-1 block text-grey">{scrub(doc.quote)}</q>
            )}
          </>
        )}
        onOpen={(doc) => onOpen(doc.document_id)}
      />
      <figcaption className="pb-7 max-sm:pb-0">
        <p className="text-body font-semibold text-navy">
          {scrub(step.verdict.label)}
        </p>
        {schemes !== null && <p className="text-meta text-grey">{schemes}</p>}
      </figcaption>
    </figure>
  );
}

/** "What we searched for": the search plan by lane, shut until opened (open in print). */
function SearchPlan({
  assessment,
  where,
}: {
  assessment: AssessmentOut;
  where: string | null;
}) {
  const [open, setOpen] = useState(false);
  useExpandForPrint(setOpen);
  const lanes = assessment.basis?.lanes ?? [];
  if (lanes.length === 0) return null;
  return (
    <div className="mt-1">
      {/* Its own h2, so the lanes' headings sit under it in the outline, not under the last section. */}
      <h2>
        <DisclosureToggle
          open={open}
          onToggle={() => setOpen((value) => !value)}
          className="print-hide text-meta"
        >
          {SEARCH_PLAN_WORDS}
        </DisclosureToggle>
      </h2>
      {open && (
        <div className="mt-3 space-y-4">
          {lanes.map((lane) => (
            <div key={lane.lane} className="break-inside-avoid">
              <h3 className="text-body font-semibold text-navy">
                {laneWord(lane.lane, where)}
              </h3>
              <ul role="list" className="mt-1 space-y-1 text-body text-ink">
                {lane.searches.map((search, index) => (
                  <li key={index}>{scrub(search.query)}</li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** The ratings under the headline: six entries, the label then its words, no tones. */
function Ratings({
  ratings,
  where,
}: {
  ratings: NonNullable<AssessmentOut["ratings"]>;
  where: string | null;
}) {
  return (
    <dl className="mt-5 grid border-t border-line md:grid-cols-2 md:gap-x-10">
      {RATING_KEYS.map((key) => (
        <div key={key} className="border-b border-line py-2.5">
          <dt className="text-meta text-grey">{ratingLabel(key, where)}</dt>
          <dd className="text-body font-semibold text-navy">
            {scrub(ratings[key])}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** The page's sections in the contents: the written ones, with "Your preferences" after "Would it work". */
export function assessmentEntries(assessment: AssessmentOut): SidebarEntry[] {
  const sections = orderSections(
    (assessment.page?.sections ?? []) as SectionOut[],
  );
  return sections.flatMap((section, index) => {
    const entry = {
      id: sectionAnchor(section.title, index),
      title: sectionNavLabel(section, Infinity),
    };
    const key = sectionKey(section, assessment.sections ?? [])?.key;
    return key === "here" && (assessment.preference_checks ?? []).length > 0
      ? [entry, { id: PREFERENCES_ANCHOR, title: PREFERENCES_HEADING }]
      : [entry];
  });
}

/**
 * An option's assessment, the option card open: under the card's own header
 * (its way back, its controls and the option's name), the headline and the
 * ratings, then the written page through the report's own parts (Key
 * findings first, each later section closed to its summary), with the chain,
 * the evidence plots, the tables and the preferences where the page puts
 * them, the basis and its search plan at the foot, then the references.
 *
 * Args:
 *   taskId: The task.
 *   optionId: The option.
 *   assessment: Its assessment, assessed.
 *   where: The plan's place as it reads after "in" ("the United Kingdom"),
 *     for "In {where} now".
 *   header: The card's header: the way back, the controls, the name.
 */
export function AssessmentPage({
  taskId,
  optionId,
  assessment,
  where,
  header,
}: {
  taskId: string;
  optionId: string;
  assessment: AssessmentOut;
  where: string | null;
  header: ReactNode;
}) {
  const [claim, setClaim] = useState<Claim | null>(null);
  const [, setSearchParams] = useSearchParams();
  const page = assessment.page;
  const keyed = assessment.sections ?? [];
  const sections = orderSections((page?.sections ?? []) as SectionOut[]);
  const steps = new Map(
    (assessment.chain?.steps ?? []).map((step) => [step.key, step]),
  );
  const boxText = new Map(
    (assessment.chain?.boxes ?? []).map((box) => [box.key, box.text]),
  );
  const references = page?.references ?? [];
  const referenceOf = (sourceId: string) =>
    references.find((reference) => reference.source_id === sourceId);
  const openSource = (sourceRef: string, withOption: boolean) =>
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      next.set("source", sourceRef);
      if (withOption) next.set("option", optionId);
      else next.delete("option");
      return next;
    });
  // The steps with a paragraph of their own in "What the evidence shows".
  const withEvidence = new Set(
    keyed.flatMap((entry) =>
      entry.key === "evidence"
        ? (entry.paragraphs ?? []).flatMap((p) =>
            p.step == null ? [] : [p.step],
          )
        : [],
    ),
  );
  const evidenceIndex = sections.findIndex(
    (section) => sectionKey(section, keyed)?.key === "evidence",
  );
  const goToEvidence = (stepKey: string) => {
    if (evidenceIndex === -1) return;
    requestOpenSection(sectionAnchor(sections[evidenceIndex].title, evidenceIndex));
    // The section opens on this frame; the paragraph is there on the next.
    requestAnimationFrame(() => {
      const paragraph = document.getElementById(stepAnchor(stepKey));
      paragraph?.scrollIntoView({ block: "start" });
      paragraph?.focus({ preventScroll: true });
    });
  };
  const cites = (row: { cites: RowCite[] }) => (
    <RowCites
      cites={row.cites}
      referenceOf={referenceOf}
      onOpen={(cite) => openSource(cite.task_source_snapshot_id, true)}
    />
  );

  const proseOf = (section: SectionOut) =>
    (section.blocks ?? []).map((block) => (
      <AnnotatedProse
        key={block.block_id}
        block={block}
        onOpenClaim={setClaim}
      />
    ));

  /** "What the evidence shows": each paragraph, and under the first one about a step, that step's plot. */
  const evidenceProse = (
    section: SectionOut,
    entry: components["schemas"]["PageSectionOut"],
  ) => {
    const anchored = new Set<string>();
    return (section.blocks ?? []).map((block) => {
      const own = block.block_id === entry.block_id;
      return (
        <div key={block.block_id} className="space-y-4">
          {paragraphBlocks(block).map((paragraph, index) => {
            const stepKey = own
              ? (entry.paragraphs ?? []).find((p) => p.index === index)?.step
              : null;
            const step = stepKey != null ? steps.get(stepKey) : undefined;
            const first = stepKey != null && !anchored.has(stepKey);
            if (stepKey != null) anchored.add(stepKey);
            return (
              <div
                key={paragraph.block_id}
                id={first && stepKey != null ? stepAnchor(stepKey) : undefined}
                tabIndex={first ? -1 : undefined}
                className="scroll-mt-6 outline-none"
              >
                <AnnotatedProse block={paragraph} onOpenClaim={setClaim} />
                {first && step !== undefined && (
                  <StepBalance
                    step={step}
                    title={boxText.get(step.target) ?? null}
                    onOpen={(id) => openSource(id, true)}
                  />
                )}
              </div>
            );
          })}
        </div>
      );
    });
  };

  /** The schemes as a ruled list: the name, its place and time, what was done and who evaluated it. */
  const schemeList = (
    rows: NonNullable<AssessmentOut["schemes"]>,
    className: string,
  ) => (
    <ul
      role="list"
      className={cn("divide-y divide-line border-y border-line", className)}
    >
      {rows.map((row, index) => (
        <li key={index} className="break-inside-avoid py-4">
          <p className="text-body font-semibold text-navy">
            {scrub(row.scheme)}
          </p>
          <p className="text-meta text-grey">
            {[row.place, row.period, row.state_now]
              .filter((part) => part.trim() !== "")
              .map(scrub)
              .join("\u00a0· ")}
          </p>
          <p className="mt-1.5 max-w-prose-measure text-body text-ink">
            {scrub(row.what_was_done)}
            {cites(row)}
          </p>
          {row.comparable_because != null && row.comparable_because !== "" && (
            <p className="mt-1 max-w-prose-measure text-body text-ink">
              <span className="text-grey">Comparable because </span>
              {scrub(row.comparable_because)}
            </p>
          )}
          <p className="mt-1 text-meta text-grey">
            Evaluated by{" "}
            <span className="text-navy">{scrub(row.evaluated_by)}</span>
          </p>
        </li>
      ))}
    </ul>
  );

  const tables = (key: string | undefined) => {
    if (key === "how") {
      const conditions =
        assessment.chain == null
          ? []
          : chainConditions(assessment.chain, assessment.conditions ?? []);
      return (
        <>
          <Chain
            chain={assessment.chain}
            withEvidence={withEvidence}
            onEvidence={goToEvidence}
          />
          {conditions.length > 0 && (
            <div className="mt-6 break-inside-avoid">
              <h3 className={SUBHEADING_CLASS}>{CONDITIONS_HEADING}</h3>
              <BulletList
                className={cn("mt-2 max-w-prose-measure", REPORT_BODY_CLASS)}
                items={conditions.map((entry) => (
                  <>
                    {scrub(entry.condition)}
                    {entry.state !== null && (
                      <span className="text-grey">{"\u00a0· "}{entry.state}</span>
                    )}
                  </>
                ))}
              />
            </div>
          )}
        </>
      );
    }
    if (key === "tried" && (assessment.schemes ?? []).length > 0) {
      const schemes = assessment.schemes ?? [];
      const related = (row: (typeof schemes)[number]) =>
        row.comparable_because != null && row.comparable_because !== "";
      const own = schemes.filter((row) => !related(row));
      const comparable = schemes.filter(related);
      // Both kinds: the option's own schemes, then the related ones as a part
      // of this section. One kind: one list under the section's own title.
      return own.length > 0 && comparable.length > 0 ? (
        <>
          {schemeList(own, "mt-5")}
          <h3 className={cn(SUBHEADING_CLASS, "mt-8")}>{COMPARABLE_HEADING}</h3>
          {schemeList(comparable, "mt-3")}
        </>
      ) : (
        schemeList(schemes, "mt-5")
      );
    }
    if (key === "here" && (assessment.conditions ?? []).length > 0) {
      return (
        <table className="mt-5 w-full border-collapse text-body">
          <thead>
            <tr className="border-b border-line max-sm:hidden">
              <th scope="col" className={TH_CLASS}>
                Condition
              </th>
              <th
                scope="col"
                className={TH_CLASS}
              >{`In ${where ?? "the place"}`}</th>
              <th scope="col" className={TH_CLASS}>
                Basis
              </th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line border-b border-line">
            {(assessment.conditions ?? []).map((row, index) => (
              <tr
                key={index}
                className="break-inside-avoid max-sm:block max-sm:py-2.5"
              >
                <th
                  scope="row"
                  className={cn(
                    TD_CLASS,
                    "text-left font-normal text-ink sm:w-[38%] max-sm:block max-sm:p-0",
                  )}
                >
                  {scrub(row.condition)}
                </th>
                <td
                  className={cn(
                    TD_CLASS,
                    "whitespace-nowrap font-semibold text-navy max-sm:block max-sm:p-0",
                  )}
                >
                  {STATE_HERE_WORD[row.state_here]}
                </td>
                <td
                  className={cn(TD_CLASS, "text-grey max-sm:block max-sm:p-0")}
                >
                  {scrub(row.basis)}
                  {cites(row)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    if (key === "takes" && (assessment.takes ?? []).length > 0) {
      return (
        <table className="mt-5 w-full border-collapse text-body">
          <tbody className="divide-y divide-line border-y border-line">
            {(assessment.takes ?? []).map((row) => (
              <tr
                key={row.line}
                className="break-inside-avoid max-sm:block max-sm:py-2.5"
              >
                <th
                  scope="row"
                  className={cn(
                    TD_CLASS,
                    "w-48 text-left font-normal text-grey max-sm:block max-sm:w-auto max-sm:p-0",
                  )}
                >
                  {TAKES_LABEL[row.line] ?? row.line}
                </th>
                <td
                  className={cn(TD_CLASS, "text-ink max-sm:block max-sm:p-0")}
                >
                  {scrub(row.words)}
                  {cites(row)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    return null;
  };

  const preferences = assessment.preference_checks ?? [];
  const basis = assessment.basis ?? null;

  return (
    <ReportPage entries={assessmentEntries(assessment)}>
      <header className="mb-8">
        {header}
        {assessment.headline != null && assessment.headline !== "" && (
          <p className={cn("mt-3 max-w-prose-measure", REPORT_BODY_CLASS)}>
            {scrub(assessment.headline)}
          </p>
        )}
        {!assessment.current && (
          <p className="mt-2 text-body text-grey">{NOT_CURRENT_LINE}</p>
        )}
        {assessment.ratings != null && (
          <Ratings ratings={assessment.ratings} where={where} />
        )}
      </header>

      <FullReportExpandProvider>
        {sections.length > 0 && (
          <div className="mb-6 flex justify-end">
            <FullReportExpandAllButton />
          </div>
        )}

        {sections.map((section, index) => {
          const entry = sectionKey(section, keyed);
          const id = sectionAnchor(section.title, index);
          return (
            <Fragment key={id}>
              <SectionDisclosure
                id={id}
                section={section as OutlineSection}
                collapsible={section.role !== "key_findings"}
                defaultOpen={false}
              >
                {entry?.key === "evidence"
                  ? evidenceProse(section, entry)
                  : proseOf(section)}
                {tables(entry?.key)}
              </SectionDisclosure>
              {entry?.key === "here" && preferences.length > 0 && (
                <section
                  id={PREFERENCES_ANCHOR}
                  className="mb-9 break-inside-avoid"
                >
                  <h2 className={REPORT_SECTION_HEADING_CLASS}>
                    {PREFERENCES_HEADING}
                  </h2>
                  <ul
                    role="list"
                    className="mt-3 max-w-prose-measure space-y-2 text-body text-ink"
                  >
                    {preferences.map((check) => (
                      <li key={check.id}>
                        {scrub(check.preference)}
                        <span aria-hidden="true">{"\u00a0· "}</span>
                        <span className="sr-only">, </span>
                        <span className="font-semibold text-navy">
                          {PREFERENCE_WORD[check.result]}
                        </span>
                        <span aria-hidden="true">{"\u00a0· "}</span>
                        <span className="sr-only">, </span>
                        <span className="text-grey">{scrub(check.reason)}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              )}
            </Fragment>
          );
        })}

        {basis !== null && (
          <div className="mb-9">
            <p className="max-w-prose-measure text-body text-grey">
              {assessmentBasisLine(basis)}
            </p>
            <SearchPlan assessment={assessment} where={where} />
          </div>
        )}

        {references.length > 0 && (
          <ReferencesSection
            references={references}
            onOpenReference={(title) => openSource(title, false)}
          />
        )}
      </FullReportExpandProvider>

      <ClaimPanel
        taskId={taskId}
        claim={claim}
        onClose={() => setClaim(null)}
        onOpenDossier={(sourceRef) => {
          setClaim(null);
          openSource(sourceRef, false);
        }}
      />
    </ReportPage>
  );
}
