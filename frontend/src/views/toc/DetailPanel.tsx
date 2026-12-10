import { type ReactNode, useState } from "react";

import { formatCount } from "../../lib/format";
import { scrub } from "../../lib/scrub";
import { OutputRating } from "../feedback/OutputRating";
import { TrackEvent } from "../feedback/TrackEvent";
import { BulletList } from "../../ui/brand/BulletList";
import { CloseButton } from "../../ui/brand/CloseButton";
import { cn } from "../../ui/brand/cn";
import { useExpandForPrint } from "../../ui/brand/Disclosure";
import { DisclosureToggle } from "../../ui/brand/DisclosureToggle";
import { EvidenceBalance } from "../../ui/brand/EvidenceBalance";
import { QUIET_CONTROL_CLASS } from "../../ui/brand/inlineActions";
import { referenceCitation, SOURCE_TITLE_LINK_CLASS } from "../../ui/brand/reference";
import { CRITICAL_NAME, CriticalIcon, LAYER_LABEL } from "../../ui/brand/theoryOfChange";
import { Collapse } from "../../ui/motion/Collapse";
import { Tooltip } from "../../ui/radix/Tooltip";
import { CitationMarker, CitationSheet, citedDocuments, documentCitation, DocumentItem, FigureList, ITEM_QUOTE, ITEM_TITLE, LinkDocuments, sourceLine, VerdictWords } from "./Documents";
import { type Editor, EditedLine } from "./Editing";
import { BoxEditForm, LinkEditForm, NeedsEvidence } from "./EditForms";
import { AddStudy, DocumentActions, EditedEvidenceBlock, FindMore, NewEvidenceBlock, RemovedDocuments } from "./EvidenceEdits";
import { CRITICAL_DEFINITION, ORIGIN_LABEL } from "./tocModel";
import type { PanelWidth } from "../workspace/usePanelWidth";
import type { TocBox, TocDocument, TocEvidence, TocGraph, TocLink } from "./types";
import { ExternalLink } from "../../ui/brand/ExternalLink";

export type Selection = { kind: "box" | "link"; id: string };

/** A section of the panel ("How this works", "Evidence"): a plain head, Body
 *  Bold Navy, with room above it (no uppercase label). */
const HEAD = "mt-6 text-body font-bold text-navy";
/** A part inside a section ("Conditions", "Size of change"): body size, bold, body ink. */
const SUB = "mt-3 text-body font-bold text-ink";
/** The panel's title: the box's or connection's words, Lead Bold Navy. */
const TITLE = "mt-0.5 text-lead font-bold leading-snug text-navy max-md:text-body";
/** The panel's small actions on what it shows ("Edit", "Mark as critical"). */
const ACTION = cn(QUIET_CONTROL_CLASS, "text-meta");

/** One of the panel's closed notes: the shared chevron and quiet words,
 *  folding open below; open in print. */
function PanelDisclosure({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  useExpandForPrint(setOpen);
  return (
    <div className="mt-3 text-body">
      <DisclosureToggle open={open} onToggle={() => setOpen((value) => !value)} className="print-hide">
        {label}
      </DisclosureToggle>
      <Collapse show={open} durationMs={200}>
        {children}
      </Collapse>
    </div>
  );
}

function Origin({ origin, rules }: { origin: TocBox["origin"]; rules?: TocGraph["grade_rules"] }) {
  return (
    <>
      {rules !== undefined && (
        <PanelDisclosure label="How the verdict is given">
          <dl className="mt-1 space-y-1 text-grey">
            {rules.map((row) => (
              <div key={row.label}>
                <dt className="inline font-semibold">{row.label}: </dt>
                <dd className="inline">{row.rule}</dd>
              </div>
            ))}
          </dl>
        </PanelDisclosure>
      )}
      <PanelDisclosure label="Where this came from">
        <p className="mt-1 text-grey">{ORIGIN_LABEL[origin]}</p>
      </PanelDisclosure>
    </>
  );
}

/** A case study's or figure's citation, numbered in the panel: its own quote is the passage. */
function ownCitation(n: number, item: { evidence_id: string; url: string | null; quote: string }, title: string) {
  return { n, evidenceId: item.evidence_id, title, url: item.url, quote: item.quote, fallbackQuote: item.quote };
}

/** "Definition", "Indicator", "Timing": how we'd know a box's change happened. */
function Criteria({ criteria }: { criteria: TocBox["result_criteria"] }) {
  const rows = [
    ["Definition", criteria.definition],
    ["Indicator", criteria.indicator],
    ["Timing", criteria.timing],
  ].filter((row): row is [string, string] => row[1] != null);
  if (rows.length === 0) return null;
  return (
    <>
      <h4 className={HEAD}>How we'd know it happened</h4>
      <dl className="mt-1 grid grid-cols-[5.5rem_1fr] gap-x-3 gap-y-1 text-body">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-grey">{label}</dt>
            <dd>{scrub(value)}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

function BoxDetail({
  taskId,
  box,
  graph,
  evidence,
  editor,
}: {
  taskId: string;
  box: TocBox;
  graph: TocGraph;
  evidence: TocEvidence | null | undefined;
  editor: Editor | null;
}) {
  const [editing, setEditing] = useState(false);
  const found = evidence?.boxes.find((entry) => entry.box_id === box.box_id);
  const studies = found?.case_studies ?? [];
  const figures = found?.figures ?? [];
  // One numbering for the panel: the case studies' documents, then the figures'.
  const order = [...new Set([...studies.map((study) => study.task_source_snapshot_id), ...figures.map((figure) => figure.task_source_snapshot_id)])];
  const numberOf = (tss: string) => order.indexOf(tss) + 1;
  const seenIn = studies
    .filter((study) => box.seen_in_cites.includes(study.task_source_snapshot_id))
    .filter((study, index, all) => all.findIndex((other) => other.task_source_snapshot_id === study.task_source_snapshot_id) === index)
    .map((study) => ownCitation(numberOf(study.task_source_snapshot_id), study, study.title));
  if (editing && editor !== null) return <BoxEditForm box={box} graph={graph} editor={editor} onDone={() => setEditing(false)} />;
  const ownLinks = graph.links.filter((link) => link.source_box_id === box.box_id || link.target_box_id === box.box_id);
  return (
    <>
      <p className="text-meta text-grey">
        {LAYER_LABEL[box.layer]}
        {box.code !== null && <> <span className="font-semibold">{box.code}</span></>}
        {editor !== null && (
          <>
            {" · "}
            <button type="button" onClick={() => setEditing(true)} className={ACTION}>
              Edit
            </button>
          </>
        )}
      </p>
      <h3 className={TITLE}>{scrub(box.text)}</h3>
      <EditedLine by={box.edited_by} at={box.edited_at} />
      {box.description !== null && <p className="mt-2 text-body">{scrub(box.description)}</p>}
      {box.origin === "user" && ownLinks.length === 0 && graph.check_status !== "none" && (
        <p className="mt-3 border-l-2 border-blue bg-blue-tint-2 px-3 py-2.5 text-body">Connect it to another box (Connect, in the toolbar) to find evidence for it.</p>
      )}
      {box.origin === "user" && <NeedsEvidence links={ownLinks} graph={graph} editor={editor} />}
      <Criteria criteria={box.result_criteria} />
      {(figures.length > 0 || studies.length > 0) && <h4 className={HEAD}>Evidence</h4>}
      {box.seen_in !== null && (
        <p className="mt-1 text-body">
          {scrub(box.seen_in)}
          <CitationMarker taskId={taskId} claim={box.seen_in} citations={seenIn} />
        </p>
      )}
      {figures.length > 0 && (
        <>
          <p className={SUB}>Size of change</p>
          <FigureList
            taskId={taskId}
            figures={figures}
            citationOf={(figure) => ownCitation(numberOf(figure.task_source_snapshot_id), figure, figure.source_title)}
          />
        </>
      )}
      {studies.length > 0 && (
        <>
          <p className={SUB}>Case studies ({formatCount(studies.length)})</p>
          <ul className="mt-1">
            {studies.map((study) => (
              <li key={`${study.task_source_snapshot_id}-${study.programme}`} className="border-t border-line py-2.5 text-body">
                <p className={ITEM_TITLE}>
                  <span className="mr-1 font-normal tabular-nums text-grey">[{numberOf(study.task_source_snapshot_id)}]</span>
                  {scrub(study.programme)}
                  {study.place !== null ? `, ${scrub(study.place)}` : ""}
                </p>
                <p className="mt-0.5">{scrub(study.note)}</p>
                <p className="mt-0.5">
                  {scrub(sourceLine(study.source_type, study.authors, study.year))}
                  {" · "}
                  {study.url !== null ? (
                    <ExternalLink href={study.url} className={SOURCE_TITLE_LINK_CLASS}>
                      {scrub(study.title)}
                    </ExternalLink>
                  ) : (
                    scrub(study.title)
                  )}
                </p>
                <q className={ITEM_QUOTE}>{scrub(study.quote)}</q>
              </li>
            ))}
          </ul>
        </>
      )}
      {editor !== null && <FindMore links={ownLinks} graph={graph} editor={editor} />}
      <Origin origin={box.origin} />
    </>
  );
}

function LinkDetail({
  taskId,
  link,
  graph,
  evidence,
  editor,
}: {
  taskId: string;
  link: TocLink;
  graph: TocGraph;
  evidence: TocEvidence | null | undefined;
  editor: Editor | null;
}) {
  const [editing, setEditing] = useState(false);
  const [opened, setOpened] = useState<TocDocument | null>(null);
  const linkEvidence = evidence?.links.find((entry) => entry.link_id === link.link_id);
  const documents = linkEvidence?.documents ?? [];
  const figures = linkEvidence?.figures ?? [];
  // The citation list's order numbers every marker in this panel.
  const cited = citedDocuments(documents);
  const numberOf = (tss: string) => cited.findIndex((doc) => doc.task_source_snapshot_id === tss) + 1;
  const sentenceCitations = link.evidence_cites
    .map((tss) => cited.find((doc) => doc.task_source_snapshot_id === tss))
    .filter((doc): doc is TocDocument => doc !== undefined)
    .map((doc) => documentCitation(doc, numberOf(doc.task_source_snapshot_id)))
    .sort((a, b) => a.n - b.n);
  const pending = link.state === "checking" || link.state === "unchecked";
  if (editing && editor !== null) return <LinkEditForm link={link} editor={editor} onDone={() => setEditing(false)} />;
  const codeOf = (boxId: string) => graph.boxes.find((box) => box.box_id === boxId)?.code ?? null;
  const [source, target] = [codeOf(link.source_box_id), codeOf(link.target_box_id)];
  // "Connection #5 · S3 → L1"; rows written before codes have none.
  const codes = link.code !== null && source !== null && target !== null ? `${link.code} · ${source} → ${target}` : null;
  return (
    <>
      <TrackEvent event="toc_link_opened" taskId={taskId} />
      <p className="text-meta text-grey">
        {link.critical && (
          <span className="mr-1">
            <CriticalIcon />
          </span>
        )}
        {link.critical ? (
          <Tooltip content={CRITICAL_DEFINITION} className="max-w-sm text-body text-ink">
            {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- focusable so its tooltip, the definition, opens from the keyboard */}
            <span tabIndex={0} className="cursor-help underline decoration-dotted underline-offset-2">
              {CRITICAL_NAME}
            </span>
          </Tooltip>
        ) : (
          "Connection"
        )}
        {codes !== null && <> <span className="font-semibold">{codes}</span></>}
        {editor !== null && (
          <>
            {" · "}
            <button type="button" onClick={() => setEditing(true)} className={ACTION}>
              Edit
            </button>
          </>
        )}
        {editor !== null && !link.critical && (
          <>
            {" · "}
            <button
              type="button"
              disabled={editor.busy}
              onClick={() => editor.run({ kind: "patchLink", linkId: link.link_id, body: { expected_revision: link.revision, critical: true } }, `Marked ${link.code ?? "it"} as critical`)}
              className={ACTION}
            >
              Mark as critical
            </button>
          </>
        )}
      </p>
      <h3 className={TITLE}>{scrub(link.title ?? link.sentence)}</h3>
      <EditedLine by={link.edited_by} at={link.edited_at} />
      <EditedEvidenceBlock link={link} graph={graph} editor={editor} />
      <NewEvidenceBlock link={link} documents={documents} editor={editor} />
      {link.state === "unchecked" ? (
        <NeedsEvidence links={[link]} graph={graph} editor={editor} />
      ) : pending ? (
        <p className="mt-1 text-body text-grey">Checking the evidence…</p>
      ) : (
        <p data-testid="link-verdict" className="mt-1.5 text-body">
          <VerdictWords verdict={link.verdict} />
        </p>
      )}

      <h4 className={HEAD}>How this works</h4>
      <p className="mt-1 text-body">
        {(
          [
            ["If", link.if_text],
            ["for", link.for_text],
            ["then", link.then_text],
            ["because", link.because_text],
          ] as const
        ).map(([word, text], index) => (
          <span key={word}>
            {index > 0 && ", "}
            <b>{word}</b> {scrub(text.replace(/[.,;\s]+$/, ""))}
          </span>
        ))}
        .
      </p>
      {link.conditions.length > 0 && (
        <>
          <p className={SUB}>Conditions</p>
          <BulletList items={link.conditions.map((condition) => scrub(condition))} className="mt-1 space-y-1 text-body" />
        </>
      )}

      <h4 className={HEAD}>Evidence</h4>
      {!pending && (
        <>
          <p className={SUB}>
            Evidence balance: <VerdictWords verdict={link.verdict} />
          </p>
          <EvidenceBalance
            documents={cited}
            onOpen={(doc) => setOpened(doc)}
            detail={(doc) => (
              <ul className="[&>li]:border-0 [&>li]:py-0">
                <DocumentItem doc={doc} n={numberOf(doc.task_source_snapshot_id)} url={null} />
              </ul>
            )}
          />
          {link.evidence_sentence !== null && (
            <p className="mt-2 text-body">
              {scrub(link.evidence_sentence)}
              <CitationMarker taskId={taskId} claim={link.evidence_sentence} citations={sentenceCitations} />
            </p>
          )}
          {figures.length > 0 && (
            <>
              <p className={SUB}>Size of change</p>
              <FigureList
                taskId={taskId}
                figures={figures}
                citationOf={(figure) => {
                  const doc = cited.find((item) => item.task_source_snapshot_id === figure.task_source_snapshot_id);
                  return doc === undefined ? null : { ...documentCitation(doc, numberOf(figure.task_source_snapshot_id), figure.quote), evidenceId: figure.evidence_id };
                }}
              />
            </>
          )}
          {/* In-app feedback: the thumbs are about the evidence above. A link
              takes a rating only after a check has given it evidence. */}
          {link.evidence_sentence !== null && (
            <OutputRating
              taskId={taskId}
              type="toc_link"
              id={link.link_id}
              storedId={`${link.link_id}:${link.evidence_version}`}
              copyText={scrub(
                [
                  link.sentence,
                  link.evidence_sentence,
                  ...(sentenceCitations.length > 0
                    ? [
                        // Each source as the References list it: the names, the year, the title, the address.
                        `${sentenceCitations.length === 1 ? "Source:" : "Sources:"}\n${sentenceCitations
                          .map((citation) => cited[citation.n - 1])
                          .map((doc) => referenceCitation({ ...doc, authorships: doc.authors.map((name) => ({ name })) }))
                          .join("\n")}`,
                      ]
                    : []),
                ].join("\n\n"),
              )}
              className="mt-2"
            />
          )}
        </>
      )}
      {opened !== null && (
        <CitationSheet
          taskId={taskId}
          claim={null}
          citations={[documentCitation(opened, numberOf(opened.task_source_snapshot_id))]}
          numbered={false}
          onClose={() => setOpened(null)}
        />
      )}
      <p className={SUB}>Documents ({formatCount(cited.length)})</p>
      <LinkDocuments cited={cited} onOpen={setOpened} actions={editor !== null ? (doc) => <DocumentActions doc={doc} editor={editor} /> : undefined} />
      <RemovedDocuments documents={documents} editor={editor} />
      {editor !== null && <AddStudy link={link} editor={editor} />}
      {editor !== null && <FindMore links={[link]} graph={graph} editor={editor} />}
      <Origin origin={link.origin} rules={graph.grade_rules} />
    </>
  );
}

/** The right-hand panel: one box or one connection, read-only. */
export function DetailPanel({
  taskId,
  graph,
  evidence,
  selection,
  onClose,
  editor,
  panel,
}: {
  taskId: string;
  graph: TocGraph;
  evidence: TocEvidence | null | undefined;
  selection: Selection;
  onClose: () => void;
  /** Editing controls for an editor; null keeps the panel read-only. */
  editor: Editor | null;
  /** The width the user dragged it to, kept by the page while it is open. */
  panel: PanelWidth;
}) {
  const box = selection.kind === "box" ? graph.boxes.find((b) => b.box_id === selection.id) : undefined;
  const link = selection.kind === "link" ? graph.links.find((l) => l.link_id === selection.id) : undefined;
  if (box === undefined && link === undefined) return null;
  return (
    <SidePanel label="Details" panel={panel} onClose={onClose}>
      {box !== undefined && <BoxDetail key={box.box_id} taskId={taskId} box={box} graph={graph} evidence={evidence} editor={editor} />}
      {link !== undefined && <LinkDetail key={link.link_id} taskId={taskId} link={link} graph={graph} evidence={evidence} editor={editor} />}
    </SidePanel>
  );
}

/** The canvas's right-hand panel: resizable from its left edge, with a close button. */
export function SidePanel({ label, panel, onClose, children }: { label: string; panel: PanelWidth; onClose: () => void; children: React.ReactNode }) {
  return (
    <div style={{ "--panel-w": panel.width } as React.CSSProperties} className="relative w-[var(--panel-w)] shrink-0 lg:h-full max-lg:w-full">
      <div {...panel.separatorProps} className="absolute inset-y-0 -left-1 z-10 hidden w-2 cursor-col-resize hover:bg-blue-tint focus-visible:bg-blue-tint focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue lg:block" />
      <aside aria-label={label} className="h-full overflow-y-auto border-l border-line bg-paper px-5 py-4 max-lg:border-l-0 max-lg:border-t">
        <CloseButton onClick={onClose} aria-label="Close" className="float-right -mt-1.5 -mr-2 ml-2" />
        {children}
      </aside>
    </div>
  );
}
