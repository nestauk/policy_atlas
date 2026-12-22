import { useDeferredValue, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useParams } from "react-router";

import { useTask } from "../../../api/queries";
import { BulletList } from "../../../ui/brand/BulletList";
import { Button } from "../../../ui/brand/Button";
import { Checkbox } from "../../../ui/brand/Checkbox";
import { Chip } from "../../../ui/brand/Chip";
import { CloseButton } from "../../../ui/brand/CloseButton";
import { cn } from "../../../ui/brand/cn";
import { ToneSquare } from "../../../ui/brand/EvidenceMarks";
import { ExternalLink } from "../../../ui/brand/ExternalLink";
import { LINK_CLASS, PROSE_LINK_CLASS } from "../../../ui/brand/inlineActions";
import { CAPTION_LABEL_CLASS } from "../../../ui/brand/label";
import { ListError } from "../../../ui/brand/list/ListStates";
import { SOURCE_TITLE_LINK_CLASS } from "../../../ui/brand/reference";
import { Collapse } from "../../../ui/motion/Collapse";
import { REPORT_SECTION_HEADING_CLASS } from "../../artefactPresentation";
import { REPORT_TITLE_CLASS, ReportKindRow } from "../../reportPage";
import { FIELD_LABEL_CLASS } from "../../toc/Editing";
import { ActionLine } from "../../workspace/ActionLine";
import { useLabsObjects, useLabsOp, useLabsProgress, type LabsObject } from "../labsApi";
import { appraise, evaluate, packageModels, report, type Appraisal, type Model, type Parameter, type Values } from "./engine";

/** The kind row's word over a cost-benefit model. */
const KIND_WORD = "Cost-benefit model";

/** Wait this long after the last keystroke before saving. */
const SAVE_DELAY_MS = 600;

// ------------------------------------------------------------------ formatting

function num(x: number): string {
  const a = Math.abs(x);
  if (a >= 100) return Math.round(x).toLocaleString("en-GB");
  if (a >= 1) return x.toLocaleString("en-GB", { maximumSignificantDigits: 3 });
  return x.toLocaleString("en-GB", { maximumFractionDigits: 3 });
}

export function money(x: number): string {
  const a = Math.abs(x);
  const s = x < 0 ? "−" : "";
  if (a >= 1e9) return `${s}£${(a / 1e9).toFixed(2)}bn`;
  if (a >= 1e6) return `${s}£${(a / 1e6).toFixed(1)}m`;
  return `${s}£${Math.round(a).toLocaleString("en-GB")}`;
}

/** A number in its unit, as the model shows it ("£1.2m", "40%", "0.12 SD"). */
export function fmt(x: number | null | undefined, unit = ""): string {
  if (x === null || x === undefined) return "–";
  if (unit.startsWith("£")) return money(x) + unit.slice(1);
  if (unit.startsWith("share")) return `${(x * 100).toLocaleString("en-GB", { maximumFractionDigits: x * 100 < 10 ? 1 : 0 })}%${unit.slice(5)}`;
  if (unit === "SD") return `${x.toFixed(2)} SD`;
  return `${num(x)} ${unit}`.trim();
}

const bcrText = (bcr: number | null) => (bcr === null ? "–" : bcr.toFixed(2));

/** The model of a stored object; the payload is the engine's model JSON. */
const modelOf = (row: LabsObject) => row.payload as unknown as Model;

/** Appraise a model at central values, or the engine's error message. */
function safeAppraise(model: Model): Appraisal | string {
  try {
    return appraise(model, evaluate(model));
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
}

// ------------------------------------------------------------------ panel

/**
 * Cost-benefit models on the task, on the Result tab's paper: the newest open at
 * once. With more than one, a list under the title switches between them
 * and picks two or more to compare. A draft runs from the New page or the
 * Policy Agent; its latest words show here until the model lands.
 */
export function ValueModelsPanel() {
  const taskId = useParams().taskId ?? "";
  const task = useTask(taskId).data;
  // A model drafted from a theory of change can go out of date with it.
  const isToc = task?.capability === "theory_of_change" || task?.capability === "value_for_money";
  const models = useLabsObjects(taskId, "value_model");
  const progress = useLabsProgress(taskId);
  const staleCheck = useLabsOp(taskId, "vfm.check_stale");
  const checkStale = staleCheck.mutate;
  const [openId, setOpenId] = useState<string | null>(null);
  const [compare, setCompare] = useState<string[]>([]);

  useEffect(() => {
    if (isToc) checkStale({});
  }, [isToc, checkStale]);

  // The check only reports; a model drafted from an older theory shows as out of date.
  const staleIds = new Set(
    ((staleCheck.data?.models ?? []) as { id: string; stale: boolean }[])
      .filter((model) => model.stale)
      .map((model) => model.id),
  );
  const rows = (models.data ?? []).map((row) => (staleIds.has(row.id) ? { ...row, stale: true } : row));
  // Newest first: the reader's pick, else the newest.
  const open = rows.find((row) => row.id === openId) ?? rows[0];
  const working = progress.running ? (progress.latest ?? "Drafting a cost-benefit model…") : null;

  if (open === undefined) {
    return (
      <header>
        <ReportKindRow kind={KIND_WORD} />
        <h1 className={REPORT_TITLE_CLASS}>{task?.name ?? ""}</h1>
        <div className="mt-6">
          {models.isPending ? (
            <p className="text-body text-grey">Loading…</p>
          ) : models.isError ? (
            <ListError actionLabel="Try again" onRetry={() => void models.refetch()}>
              Cost-benefit models couldn't be loaded.
            </ListError>
          ) : working !== null ? (
            <ActionLine label={working} live arrivalId="vfm:draft" />
          ) : (
            <p role="status" className="text-body text-grey">
              {progress.failed ? "The draft failed." : "No cost-benefit model yet."} Ask the{" "}
              <Link to={`/tasks/${taskId}`} className={PROSE_LINK_CLASS}>
                Policy Agent
              </Link>{" "}
              {progress.failed ? "to try again." : "to draft one."}
            </p>
          )}
        </div>
      </header>
    );
  }

  const chosen = rows.filter((row) => compare.includes(row.id));
  return (
    <ModelDetail
      key={open.id}
      taskId={taskId}
      row={open}
      onOpen={setOpenId}
      working={working}
      list={
        rows.length > 1 && (
          <div className="flex flex-col gap-8">
            <ModelList rows={rows} openId={open.id} onOpen={setOpenId} compare={compare} onCompare={setCompare} />
            {chosen.length >= 2 && <Compare rows={chosen} />}
          </div>
        )
      }
    />
  );
}

/** The task's models in one ruled table: the open one in Navy, the rest
 *  open on a press; each with its headline figures and its compare box. */
function ModelList(props: {
  rows: LabsObject[];
  openId: string;
  onOpen: (id: string) => void;
  compare: string[];
  onCompare: (ids: string[]) => void;
}) {
  const { rows, compare, onCompare } = props;
  const head = (label: ReactNode, right = false) => (
    <th scope="col" className={cn(CAPTION_LABEL_CLASS, "px-3 py-2 align-bottom font-bold", right ? "text-right" : "text-left")}>
      {label}
    </th>
  );
  return (
    // A narrow screen scrolls the table, never the page.
    <div className="overflow-x-auto">
      <table className="w-full border-y border-line text-meta">
        <thead>
          <tr className="border-b border-line">
            {head("Cost-benefit model")}
            {head(<abbr title="Net present social value: benefits minus costs, in today's money">NPSV</abbr>, true)}
            {head(<abbr title="Benefit-cost ratio: benefits per £1 of cost">BCR</abbr>, true)}
            {head("Compare")}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const result = safeAppraise(modelOf(row));
            const title = row.title ?? row.id;
            const isOpen = row.id === props.openId;
            return (
              <tr key={row.id} className="border-b border-line last:border-b-0">
                <td className="px-3 py-2">
                  {isOpen ? (
                    <span aria-current="true" className="font-semibold text-navy">
                      {title}
                    </span>
                  ) : (
                    <button type="button" onClick={() => props.onOpen(row.id)} className={cn(LINK_CLASS, "text-left")}>
                      {title}
                    </button>
                  )}
                  {row.stale && (
                    <span className="ml-3 inline-flex items-center gap-1.5 whitespace-nowrap text-grey">
                      <ToneSquare colour="yellow" />
                      Out of date
                    </span>
                  )}
                </td>
                <td className="px-3 py-2 text-right whitespace-nowrap tabular-nums">{typeof result === "string" ? "–" : money(result.npsv)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{typeof result === "string" ? "–" : bcrText(result.bcr)}</td>
                <td className="w-24 px-3 py-0">
                  <Checkbox
                    checked={compare.includes(row.id)}
                    onChange={(on) => onCompare(on ? [...compare, row.id] : compare.filter((id) => id !== row.id))}
                    label={<span className="sr-only">Compare {title}</span>}
                  />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Headlines side by side, then all of them run together as a package. */
function Compare({ rows }: { rows: LabsObject[] }) {
  const models = rows.map(modelOf);
  // Ids prefix every name inside a package, so two copies of one model must differ.
  const pkg = safeAppraise(packageModels(models.map((m, i) => ({ ...m, id: `o${i}` }))));
  const line = (label: string, a: Appraisal | string, strong = false) => (
    <tr key={label} className={strong ? "border-t-2 border-navy font-semibold" : "border-b border-line"}>
      <td className="px-3 py-2 text-navy">{label}</td>
      {typeof a === "string" ? (
        <td colSpan={4} className="px-3 py-2 text-red-deep">
          {a}
        </td>
      ) : (
        [a.pv_costs, a.pv_benefits, a.npsv].map((x, i) => (
          <td key={i} className="px-3 py-2 text-right tabular-nums">
            {money(x)}
          </td>
        ))
      )}
      {typeof a !== "string" && <td className="px-3 py-2 text-right tabular-nums">{bcrText(a.bcr)}</td>}
    </tr>
  );
  return (
    <section aria-labelledby="vfm-compare" className="flex flex-col gap-3">
      <h2 id="vfm-compare" className={REPORT_SECTION_HEADING_CLASS}>
        Compare
      </h2>
      <div className="overflow-x-auto">
      <table className="w-full border-y border-line text-meta">
        <thead>
          <tr className="border-b border-line">
            {["Option", "Costs (present value)", "Benefits (present value)", "NPSV", "BCR"].map((h, i) => (
              <th key={h} scope="col" className={cn(CAPTION_LABEL_CLASS, "px-3 py-2 align-bottom", i === 0 ? "text-left" : "text-right")}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => line(row.title ?? row.id, safeAppraise(models[i])))}
          {line("All together (overlap counted once)", pkg, true)}
        </tbody>
      </table>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ one model

type Patch = Record<string, { value?: number; low?: number; high?: number }>;
type Report = ReturnType<typeof report>;

/** What each kind of number is, as the number editor names it. */
const KIND: Record<string, string> = {
  effect: "Effect: how much the programme changes things when it is delivered",
  delivery: "Delivery: how well it is run in real life",
  additionality: "What would have happened anyway, or moved from elsewhere",
  cost: "Cost",
  value: "Money value",
  scale: "Scale: how many people",
  choice: "Design choice: a decision, not an uncertainty",
};

/** Who pays and who gains, by the streams' `who`. */
const WHO: Record<string, string> = { public: "Paid by government", individuals: "Gained by children and families" };

/** The theory of change's layers, left to right. */
const LAYERS: [string, string][] = [
  ["input", "Inputs"],
  ["output", "Outputs"],
  ["outcome_short", "Short-term outcomes"],
  ["outcome_long", "Long-term outcomes"],
  ["impact", "Impact"],
];

/** A box's top rule: inputs violet, impact green, the rest navy. */
const LAYER_RULE: Record<string, string> = { input: "var(--color-violet)", impact: "var(--color-green)" };

const RANGE_NOTE = "8 in 10 simulated results fall in this range";

const lc = (s: string) => s.charAt(0).toLowerCase() + s.slice(1);

/** A step's formula in words: each name becomes its label and current value. */
export function inWords(model: Model, values: Values, stepId: string): string {
  const step = model.steps.find((x) => x.id === stepId);
  if (step === undefined) return "";
  const named = new Map<string, { label: string; unit: string }>([...model.parameters, ...model.steps].map((x) => [x.id, x]));
  return step.formula
    .replace(/[A-Za-z_]\w*/g, (id) => {
      const x = named.get(id);
      return x ? `${lc(x.label)} (${fmt(values[id], x.unit)})` : id;
    })
    .replace(/\*/g, "×")
    .replace(/ - /g, " − ")
    .replace(/\//g, "÷");
}

/** A break-even point in words, as the explorer says it. */
export function breakEven(p: Parameter, at: number | null, positive: boolean): string {
  const name = lc(p.label);
  if (at === null) return `No value of ${name} on its own brings benefits and costs level.`;
  const dir = at < p.value ? "falls below" : "rises above";
  return `${positive ? "Benefits stop exceeding costs if" : "Benefits would only exceed costs if"} ${name} ${dir} ${fmt(at, p.unit)}.`;
}

// The number editor shows shares as percentages, other units as they are.
const scaleOf = (p: Parameter) => (p.unit.startsWith("share") ? 100 : 1);
const unitOf = (p: Parameter) => (p.unit.startsWith("share") ? "%" + p.unit.slice(5) : p.unit);
const shown = (p: Parameter, v: number) => String(Number((v * scaleOf(p)).toFixed(Math.abs(v * scaleOf(p)) >= 100 ? 0 : 2)));
/** The plausible range from the evidence: before any value past it widened low and high. */
const plausible = (p: Parameter) => p.evidence_range ?? { low: p.low, high: p.high };
const outside = (p: Parameter, v: number) => {
  const { low, high } = plausible(p);
  return v < low - 1e-9 * Math.max(1, Math.abs(low)) || v > high + 1e-9 * Math.max(1, Math.abs(high));
};

/** The slider runs past the plausible range on both sides; shares stop at 100%. */
function bounds(p: Parameter) {
  const { low, high } = plausible(p);
  const span = high - low || Math.abs(p.value) || 1;
  const cap = p.unit.startsWith("share") ? 1 : Infinity;
  return { min: Math.max(0, low - span), max: Math.min(cap, high + span), cap };
}

/**
 * One model on the paper: its title block, the task's other models when
 * there are any (`list`), then the headline, the diagram with its numbers,
 * and the sensitivity sections. `working` is a draft's latest words while
 * one runs.
 */
function ModelDetail({
  taskId,
  row,
  onOpen,
  working,
  list,
}: {
  taskId: string;
  row: LabsObject;
  onOpen: (id: string) => void;
  working: string | null;
  list: ReactNode;
}) {
  const save = useLabsOp(taskId, "vfm.update").mutate;
  const duplicate = useLabsOp(taskId, "vfm.duplicate");
  const [model, setModel] = useState<Model>(() => modelOf(row));
  // The numbers as the model was opened: what Reset goes back to.
  const [start, setStart] = useState<Model>(() => modelOf(row));
  const [revision, setRevision] = useState(row.revision);
  const [pending, setPending] = useState<Patch>({});
  const [saveState, setSaveState] = useState<"saved" | "saving" | "conflict" | string>("saved");
  const [editing, setEditing] = useState<string | null>(null);
  // Drag the slider and the numbers follow a beat behind, never the slider.
  const shownModel = useDeferredValue(model);

  const out = useMemo(() => {
    try {
      return report(shownModel);
    } catch (error) {
      return error instanceof Error ? error.message : String(error);
    }
  }, [shownModel]);

  useEffect(() => {
    if (Object.keys(pending).length === 0 || saveState === "conflict" || saveState === "saving")
      return;
    const timer = setTimeout(() => {
      setSaveState("saving");
      const sent = pending;
      save(
        { id: row.id, expected_revision: revision, patch: Object.entries(sent).map(([id, change]) => ({ id, ...change })) },
        {
          onSuccess: (result) => {
            setRevision((result.object as { revision: number }).revision);
            setPending((now) => Object.fromEntries(Object.entries(now).filter(([id]) => now[id] !== sent[id])));
            setSaveState("saved");
          },
          onError: (error) => setSaveState((error as { code?: string }).code === "labs_stale_revision" ? "conflict" : error.message),
        },
      );
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [pending, saveState, revision, row.id, save]);

  // The stored model moved on without the reader (an accepted proposal, a
  // colleague): with nothing of theirs unsaved, show it at once, as the new
  // starting point. With unsaved numbers, their save meets the conflict line.
  const unsaved = Object.keys(pending).length > 0 || saveState !== "saved";
  if (row.revision > revision && !unsaved) {
    setModel(modelOf(row));
    setStart(modelOf(row));
    setRevision(row.revision);
  }

  function setValue(id: string, value: number) {
    // As the backend does: a value past the range widens it, and the evidence's range is kept.
    const widen = (q: Parameter): Parameter =>
      q.low <= value && value <= q.high
        ? { ...q, value }
        : { ...q, value, low: Math.min(q.low, value), high: Math.max(q.high, value), evidence_range: plausible(q) };
    setModel((m) => ({ ...m, parameters: m.parameters.map((q) => (q.id === id ? widen(q) : q)) }));
    setPending((now) => ({ ...now, [id]: { ...now[id], value } }));
  }

  function reload() {
    setModel(modelOf(row));
    setRevision(row.revision);
    setPending({});
    setSaveState("saved");
  }

  const startValue = (id: string) => start.parameters.find((p) => p.id === id)?.value;
  const open = model.parameters.find((p) => p.id === editing);

  return (
    <section aria-labelledby="vfm-detail" className="flex flex-col gap-10">
      <header>
        <ReportKindRow kind={KIND_WORD}>
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-x-4 gap-y-1">
            <p role="status" className="text-meta text-grey">
              {saveState === "saved" && Object.keys(pending).length === 0 && "All changes saved."}
              {saveState === "saving" && "Saving…"}
              {saveState === "conflict" && (
                <>
                  Not saved: someone changed this model since you opened it.{" "}
                  <Button size="sm" variant="ghost" onClick={reload}>
                    Load the latest
                  </Button>
                </>
              )}
              {!["saved", "saving", "conflict"].includes(saveState) && `Not saved: ${saveState}`}
            </p>
            <Button
              size="sm"
              variant="outline"
              disabled={duplicate.isPending}
              onClick={() => duplicate.mutate({ id: row.id }, { onSuccess: (r) => onOpen(String((r.object as { id: string }).id)) })}
            >
              Try a variant
            </Button>
          </div>
        </ReportKindRow>
        <h1 id="vfm-detail" className={REPORT_TITLE_CLASS}>
          {model.title}
        </h1>
        {row.stale && (
          <p role="note" className="mt-1 flex items-baseline gap-2 text-meta text-grey">
            <ToneSquare colour="yellow" className="shrink-0 self-center" />
            The theory of change has changed since this model was drafted. Check the chain still fits, or ask the Policy Agent to draft it again.
          </p>
        )}
        {working !== null && (
          <div className="mt-4">
            <ActionLine label={working} live arrivalId="vfm:draft" />
          </div>
        )}
      </header>
      {list}
      {typeof out === "string" ? (
        <p role="alert" className="text-body text-red-deep">
          These numbers cannot be worked out: {out}
        </p>
      ) : (
        <>
          <Headline model={shownModel} r={out} />
          {/* The number editor opens under the diagram, as part of it. */}
          <div>
          <Diagram model={model} values={out.evaluate} start={start} editing={editing} onEdit={setEditing} />
          <Collapse show={open !== undefined} durationMs={200}>
            {open !== undefined && (
              <div className="pt-4">
              <NumberEditor
                key={open.id}
                p={open}
                start={startValue(open.id) ?? open.value}
                kind={KIND[open.kind] ?? open.kind}
                effect={<EffectLine model={shownModel} r={out} />}
                onChange={(value) => setValue(open.id, value)}
                onClose={() => {
                  const id = open.id;
                  setEditing(null);
                  document.querySelector<HTMLElement>(`[data-param="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });
                }}
              />
              </div>
            )}
          </Collapse>
          </div>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,420px),1fr))] gap-x-10 gap-y-10">
            <Waterfall model={shownModel} r={out} />
            <Tornado model={shownModel} r={out} />
          </div>
          <Block title="Break-even points for the key assumptions">
            <BulletList
              className="text-body"
              items={out.switching.map((sw) => {
                const p = shownModel.parameters.find((q) => q.id === sw.id)!;
                return (
                  <>
                    {breakEven(p, sw.value, out.appraise.npsv > 0)}{" "}
                    <span className="text-grey">
                      Now {fmt(p.value, p.unit)}; plausible range {fmt(p.low, p.unit)} to {fmt(p.high, p.unit)}.
                      {sw.value !== null && (sw.value < p.low || sw.value > p.high) && " That is outside its plausible range."}
                    </span>
                  </>
                );
              })}
            />
          </Block>
        </>
      )}
    </section>
  );
}

/** One titled section of the model, under a report section heading. */
function Block({ title, intro, children }: { title: string; intro?: string; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-3">
      <h2 className={REPORT_SECTION_HEADING_CLASS}>{title}</h2>
      {intro && <p className="max-w-[44em] text-body text-grey">{intro}</p>}
      {children}
    </section>
  );
}

/** The formula behind a number, in words, on its own grey line after "=". */
function How({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p className={cn("bg-ground px-2 py-1 text-meta text-grey", className)}>
      <b className="font-bold text-navy">= </b>
      {children}
    </p>
  );
}

/** A key's swatch and its words. */
function Swatch({ className, children }: { className: string; children: string }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span aria-hidden="true" className={cn("inline-block size-3 shrink-0", className)} />
      {children}
    </span>
  );
}

/** The five headline results in one box, each with its formula in words. */
function Headline({ model, r }: { model: Model; r: Report }) {
  const a = r.appraise;
  const s = r.simulate;
  const years = model.settings.appraisal_years;
  const rate = (model.settings.discount.schedule[0]?.rate ?? 0) * 100;
  const head = model.steps.find((x) => x.id === model.headline);
  // What one of the headline's units is: the draft's outcome unit, or the step's own unit.
  const unit = model.outcome_unit ?? head?.unit?.replace(/^×\s*/, "").replace(/[“”]/g, "");
  const range = (spread: { p10: number; p90: number } | undefined, f: (x: number) => string) =>
    spread === undefined ? null : <p className="text-meta text-grey">Range {f(spread.p10)} to {f(spread.p90)}</p>;
  const runs = (x: number) => x.toLocaleString("en-GB");
  const columns: { label: string; body: ReactNode }[] = [
    {
      label: `${head?.label ?? "Outcome"} a year`,
      body: (
        <>
          <Big>{num(r.evaluate[model.headline])}</Big>
          {unit && <p className="text-meta text-ink">Counted in: {unit}</p>}
          <How>{inWords(model, r.evaluate, model.headline)}</How>
          {range(s.headline, num)}
        </>
      ),
    },
    {
      label: "Net present social value (NPSV)",
      body: (
        <>
          <Big negative={a.npsv < 0}>{money(a.npsv)}</Big>
          <How>
            benefits ({money(a.pv_benefits)}) − costs ({money(a.pv_costs)})
          </How>
          {range(s.npsv, money)}
          <p className="text-body text-grey">
            Benefits minus costs over {years} years, in today's money. Future money counts for a little less than money now.
          </p>
        </>
      ),
    },
    {
      label: "Benefit-cost ratio (BCR)",
      body: (
        <>
          <Big>{bcrText(a.bcr)}</Big>
          <How>
            benefits ({money(a.pv_benefits)}) ÷ costs ({money(a.pv_costs)})
          </How>
          {range(s.bcr, (x) => x.toFixed(2))}
          <p className="text-body text-grey">Pounds of benefit for each £1 of cost. Above 1 means benefits exceed costs.</p>
        </>
      ),
    },
    {
      label: "Who pays and who gains",
      body: (
        <>
          {Object.entries(a.by_who).map(([who, v]) => (
            <div key={who}>
              <p className="text-meta text-grey">{WHO[who] ?? who}:</p>
              <p className={cn("text-lead font-extrabold tabular-nums", v.cost ? "text-red-deep" : "text-green-deep")}>{money(v.cost + v.benefit)}</p>
            </div>
          ))}
          <How>
            each year's costs and benefits added up over {years} years, with each later year counting {rate}% less than the year before
          </How>
        </>
      ),
    },
    {
      label: "Chance that benefits exceed costs",
      body: (
        <>
          <Big>{Math.round(s.share_positive * 100)}%</Big>
          <How>
            runs where benefits exceeded costs ({runs(Math.round(s.share_positive * s.draws))}) ÷ all runs ({runs(s.draws)})
          </How>
          <p className="text-body text-grey">
            We ran the model {runs(s.draws)} times, each time picking every uncertain number at random from its range.
          </p>
        </>
      ),
    },
  ];
  return (
    <section className="flex flex-col gap-3">
      <h2 className={REPORT_SECTION_HEADING_CLASS}>Overview</h2>
      {/* The paper's width, not the window's, sets the columns: the chat sidebar narrows the paper. */}
      <dl className="grid border border-line bg-paper py-4 @min-[52rem]:grid-cols-5 @max-[52rem]:py-0">
        {columns.map(({ label, body }) => (
          <div
            key={label}
            className="flex min-w-0 flex-col gap-1.5 px-4 not-first:border-l not-first:border-line @max-[52rem]:py-3.5 @max-[52rem]:not-first:border-t @max-[52rem]:not-first:border-l-0"
          >
            <dt className="text-meta font-bold text-navy">{label}</dt>
            <dd className="flex flex-col gap-1.5">{body}</dd>
          </div>
        ))}
      </dl>
      <p className="text-meta text-grey">"Range" means {RANGE_NOTE}.</p>
    </section>
  );
}

function Big({ negative = false, children }: { negative?: boolean; children: ReactNode }) {
  return <p className={cn("text-title leading-tight font-extrabold tabular-nums", negative ? "text-red-deep" : "text-navy")}>{children}</p>;
}

/** The model as a theory of change, left to right: each box with its
 *  computed steps and the numbers behind them, joined by its connections. */
function Diagram({
  model,
  values,
  start,
  editing,
  onEdit,
}: {
  model: Model;
  values: Values;
  start: Model;
  editing: string | null;
  onEdit: (id: string | null) => void;
}) {
  const canvas = useRef<HTMLDivElement>(null);
  const wires = useRef<SVGSVGElement>(null);
  // While a number is open, the tallest the canvas has been: it holds that
  // height, so the editor under it stays put as the boxes' words reflow.
  const held = useRef(0);
  const at = (ref: Parameter["toc"], kind: "box" | "link", id: string) => ref?.[kind] === id;

  // The connections are drawn from where the boxes landed, after every
  // render and whenever the canvas changes size. The drawing fills the
  // canvas and never sizes itself, so it cannot grow the canvas it measures.
  useLayoutEffect(() => {
    const root = canvas.current;
    const svg = wires.current;
    if (root === null || svg === null) return;
    held.current = editing === null ? 0 : Math.max(held.current, root.offsetHeight);
    root.style.minHeight = editing === null ? "" : `${held.current}px`;
    const draw = () => {
      const frame = root.getBoundingClientRect();
      const box = (id: string) => root.querySelector<HTMLElement>(`[data-box="${CSS.escape(id)}"]`)?.getBoundingClientRect();
      svg.innerHTML = model.toc.links
        .map((k) => {
          const a = box(k.from);
          const b = box(k.to);
          if (a === undefined || b === undefined) return "";
          const x1 = a.right - frame.left;
          const y1 = a.top - frame.top + Math.min(a.height / 2, 40);
          const x2 = b.left - frame.left;
          const y2 = b.top - frame.top + Math.min(b.height / 2, 40);
          const d =
            x2 <= x1
              ? `M${x1},${y1} C${x1 + 30},${y1} ${b.right - frame.left + 30},${y2} ${b.right - frame.left},${y2}`
              : `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`;
          return `<path d="${d}" fill="none" stroke="var(--color-line-2)" stroke-width="2"/>`;
        })
        .join("");
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(root);
    return () => observer.disconnect();
  });

  const tag = (p: Parameter) => {
    const sourced = p.evidence === "sourced";
    const edited = Math.abs(p.value - (start.parameters.find((q) => q.id === p.id)?.value ?? p.value)) > 1e-12;
    const value = fmt(values[p.id], p.unit);
    return (
      <button
        key={p.id}
        type="button"
        data-param={p.id}
        aria-expanded={editing === p.id}
        aria-label={`${p.label}: ${value}, ${sourced ? (p.strength === "weak" ? "from a publication, weak evidence" : "from a publication") : "our assumption"}. Open to change`}
        onClick={() => onEdit(editing === p.id ? null : p.id)}
        className={cn(
          "pressable max-w-full cursor-pointer border px-1.5 py-0.5 text-left text-meta leading-snug text-ink transition-colors duration-150",
          sourced ? "border-green-tint-edge bg-green-tint hover:border-green" : "border-blue-tint-edge bg-blue-tint hover:border-blue",
          sourced && p.strength === "weak" && "border-dashed border-green",
          editing === p.id && "outline-2 outline-offset-1 outline-blue",
        )}
      >
        {p.label} <b className={cn("font-bold", edited && "text-blue")}>{value}</b>
      </button>
    );
  };

  // A number whose box or link is not in the diagram still needs a tag to open.
  const drawn = new Set([...model.toc.boxes.map((b) => b.id), ...model.toc.links.map((k) => k.id)]);
  const unplaced = model.parameters.filter((p) => !drawn.has(p.toc?.box ?? p.toc?.link ?? ""));

  return (
    <Block title="Model">
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-meta text-grey">
        <Swatch className="border border-green bg-green-tint">from a publication</Swatch>
        <Swatch className="border border-dashed border-green bg-green-tint">from a publication, weak evidence</Swatch>
        <Swatch className="border border-blue-tint-edge bg-blue-tint">our assumption</Swatch>
      </p>
      <div className="overflow-x-auto [scrollbar-width:thin]">
        <div ref={canvas} className="relative grid min-w-[980px] grid-cols-5 gap-8 p-1">
          <svg ref={wires} aria-hidden="true" className="pointer-events-none absolute inset-0 size-full overflow-visible" />
          {LAYERS.map(([layer, title]) => (
            <div key={layer} className="relative z-10 flex min-w-0 flex-col gap-3.5">
              <h3 className={CAPTION_LABEL_CLASS}>{title}</h3>
              {model.toc.boxes
                .filter((b) => b.layer === layer)
                .map((b) => {
                  const steps = model.steps.filter((s) => at(s.toc, "box", b.id));
                  const params = model.parameters.filter((p) => at(p.toc, "box", b.id));
                  const vias = model.toc.links.filter((k) => k.to === b.id);
                  return (
                    <div
                      key={b.id}
                      data-box={b.id}
                      className="border border-t-[3px] border-line-2 bg-paper p-2.5 text-meta"
                      style={{ borderTopColor: LAYER_RULE[b.layer] ?? "var(--color-navy)" }}
                    >
                      <p className="mb-1.5 font-semibold leading-snug text-navy">{b.text}</p>
                      {steps.map((s) => (
                        <div key={s.id} className="mb-1.5 border-t border-dashed border-line-2 pt-1">
                          <p className="flex justify-between gap-2">
                            <span className="text-grey">{s.label}</span>
                            <b className="text-right font-bold text-ink">{fmt(values[s.id], s.unit)}</b>
                          </p>
                          {!/^[A-Za-z_]\w*$/.test(s.formula.trim()) && <How className="mt-1">{inWords(model, values, s.id)}</How>}
                        </div>
                      ))}
                      {params.length > 0 && <div className="mt-1 flex flex-wrap gap-1">{params.map(tag)}</div>}
                      {vias.map((k) => {
                        const linked = model.parameters.filter((p) => at(p.toc, "link", k.id));
                        return (
                          <div key={k.id} className="mt-1.5 text-grey">
                            How we get here: <b className="font-semibold text-ink">{k.text}</b>
                            {linked.length > 0 && <div className="mt-1 flex flex-wrap gap-1">{linked.map(tag)}</div>}
                          </div>
                        );
                      })}
                    </div>
                  );
                })}
            </div>
          ))}
        </div>
      </div>
      {unplaced.length > 0 && (
        <div className="text-meta text-grey">
          Other numbers in the model:
          <div className="mt-1 flex flex-wrap gap-1">{unplaced.map(tag)}</div>
        </div>
      )}
    </Block>
  );
}

/** "Now: net present social value £1.2m · benefit-cost ratio 1.40 · … a year". */
function EffectLine({ model, r }: { model: Model; r: Report }) {
  const head = model.steps.find((x) => x.id === model.headline);
  return (
    <>
      Now: net present social value <b className="tabular-nums">{money(r.appraise.npsv)}</b> · benefit-cost ratio{" "}
      <b className="tabular-nums">{bcrText(r.appraise.bcr)}</b> · {lc(head?.label ?? "outcome")}{" "}
      <b className="tabular-nums">{num(r.evaluate[model.headline])}</b> a year
    </>
  );
}

/** One number open below the diagram: where it comes from, a box and a
 *  slider to try another value, and the results as they change. */
function NumberEditor({
  p,
  start,
  kind,
  effect,
  onChange,
  onClose,
}: {
  p: Parameter;
  start: number;
  kind: string;
  effect: ReactNode;
  onChange: (value: number) => void;
  onClose: () => void;
}) {
  const title = useRef<HTMLHeadingElement>(null);
  // What the reader is typing ("0." on its way to "0.4"); the value otherwise.
  const [typed, setTyped] = useState<string | null>(null);
  const { min, max, cap } = bounds(p);
  const span = max - min || 1;
  const frac = (v: number) => Math.max(0, Math.min(1, (v - min) / span));
  const set = (v: number) => onChange(Math.max(0, Math.min(cap, v)));
  const root = useRef<HTMLElement>(null);
  useEffect(() => {
    title.current?.scrollIntoView?.({ block: "nearest" });
    title.current?.focus({ preventScroll: true });
  }, []);
  // Escape inside the editor closes it, as the explorer does.
  useEffect(() => {
    const node = root.current;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    node?.addEventListener("keydown", onKey);
    return () => node?.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <section
      ref={root}
      aria-labelledby="vfm-editor-title"
      className="flex flex-col gap-4 border border-navy bg-paper p-5 max-md:p-4"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-meta text-grey">{kind}</p>
          <h3 id="vfm-editor-title" ref={title} tabIndex={-1} className="text-lead font-bold text-navy outline-hidden">
            {p.label}
          </h3>
        </div>
        <CloseButton aria-label="Close" onClick={onClose} className="-mt-1 -mr-1.5" />
      </div>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,320px),1fr))] gap-x-6 gap-y-4">
        {p.evidence === "sourced" && p.source ? (
          <div className="self-start bg-green-tint px-3 py-2.5 text-body">
            <p className="font-bold text-navy">From a publication</p>
            {p.strength === "weak" && (
              <p className="text-meta text-ink">
                Weak evidence: the study measures something close to this number, or the value was adjusted by judgement.
              </p>
            )}
            <blockquote className="my-1.5 italic text-ink">“{p.source.quote}”</blockquote>
            {p.source.url ? (
              <ExternalLink href={p.source.url} className={SOURCE_TITLE_LINK_CLASS}>
                {p.source.title || p.source.url}
              </ExternalLink>
            ) : (
              <span className="text-navy">{p.source.title}</span>
            )}
            {p.source.origin === "overton" && (
              <p className="mt-1.5 text-meta text-ink">Policy document. The quote is from Overton's summary of it, not from the document itself.</p>
            )}
            {p.source.reason && <p className="mt-1.5 text-meta text-ink">{p.source.reason}</p>}
            {p.assumption && <p className="mt-1.5 text-meta text-grey">{p.assumption}</p>}
          </div>
        ) : (
          <p className="self-start bg-blue-tint-2 px-3 py-2.5 text-body text-ink">
            <b className="font-bold text-navy">Our assumption.</b> {p.assumption}
          </p>
        )}
        <div className="flex flex-col gap-2">
          <label htmlFor={`vfm-value-${p.id}`} className={FIELD_LABEL_CLASS}>
            Try a value
          </label>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
            <input
              id={`vfm-value-${p.id}`}
              type="number"
              inputMode="decimal"
              step="any"
              min={0}
              max={Number.isFinite(cap) ? cap * scaleOf(p) : undefined}
              value={typed ?? shown(p, p.value)}
              onChange={(event) => {
                setTyped(event.target.value);
                const v = Number.parseFloat(event.target.value);
                if (Number.isFinite(v)) set(v / scaleOf(p));
              }}
              onBlur={() => setTyped(null)}
              className={cn(
                "w-[9ch] border bg-paper px-2 py-1 text-right text-lead font-bold tabular-nums",
                Math.abs(p.value - start) > 1e-12 ? "border-blue text-blue" : "border-navy text-navy",
              )}
            />
            <span className="text-meta text-grey">{unitOf(p)}</span>
            {/* Its place is kept while hidden, so the slider under it never moves mid-drag. */}
            <Chip tone="yellow" aria-hidden={!outside(p, p.value) || undefined} className={cn(!outside(p, p.value) && "invisible")}>
              Outside the plausible range
            </Chip>
          </div>
          <div className="relative my-1 h-5">
            <span aria-hidden="true" className="absolute inset-x-2 top-1/2 h-1.5 -translate-y-1/2 bg-line" />
            <span
              aria-hidden="true"
              className="absolute top-1/2 h-1.5 -translate-y-1/2 bg-blue-tint-edge"
              style={{ left: `calc(8px + (100% - 16px) * ${frac(plausible(p).low)})`, width: `calc((100% - 16px) * ${frac(plausible(p).high) - frac(plausible(p).low)})` }}
            />
            <input
              type="range"
              aria-label={p.label}
              min={min}
              max={max}
              step={span / 200}
              value={Math.min(max, Math.max(min, p.value))}
              onChange={(event) => {
                setTyped(null);
                set(Number(event.target.value));
              }}
              className="relative block h-5 w-full cursor-pointer appearance-none bg-transparent [&::-moz-range-thumb]:size-4 [&::-moz-range-thumb]:rounded-none [&::-moz-range-thumb]:border-2 [&::-moz-range-thumb]:border-paper [&::-moz-range-thumb]:bg-blue [&::-webkit-slider-thumb]:size-4 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:border-2 [&::-webkit-slider-thumb]:border-paper [&::-webkit-slider-thumb]:bg-blue [&::-webkit-slider-thumb]:shadow-[0_0_0_1px_var(--color-blue)]"
            />
          </div>
          <p className="flex items-center gap-2 text-meta text-grey">
            <span aria-hidden="true" className="inline-block h-1.5 w-4.5 shrink-0 bg-blue-tint-edge" />
            Plausible range: {fmt(plausible(p).low, p.unit)} to {fmt(plausible(p).high, p.unit)}. Starting value {fmt(start, p.unit)}.
          </p>
          <div>
            <Button
              size="sm"
              variant="outline"
              disabled={Math.abs(p.value - start) <= 1e-12}
              onClick={() => {
                setTyped(null);
                onChange(start);
              }}
            >
              Reset
            </Button>
          </div>
          <p role="status" className="bg-ground px-3 py-2 text-body text-ink">
            {effect}
          </p>
        </div>
      </div>
    </section>
  );
}

/** The headline from "in full" to "likely", one real-world factor at a time. */
function Waterfall({ model, r }: { model: Model; r: Report }) {
  const w = r.waterfall;
  const max = Math.max(...w.map((x) => x.value), 1e-9);
  const head = model.steps.find((x) => x.id === model.headline);
  const last = w[w.length - 1].value;
  return (
    <Block title="Applying realistic delivery assumptions" intro={`${head?.label ?? "Outcome"} a year, as each real-world factor is switched on in turn.`}>
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-meta text-grey">
        <Swatch className="bg-navy">still counted</Swatch>
        <Swatch className="border border-red bg-red-tint">lost at this step</Swatch>
      </p>
      <ul className="flex flex-col gap-2.5">
        {w.map((x, i) => {
          const prev = i ? w[i - 1].value : x.value;
          const keep = (100 * x.value) / max;
          const lost = (100 * (prev - x.value)) / max;
          const p = model.parameters.find((q) => q.id === x.id);
          const label =
            i === 0 || p === undefined
              ? "In full: everyone reached, delivered as designed, nothing would have happened anyway"
              : `after ${lc(p.label)} (${fmt(r.evaluate[p.id], "share")})`;
          return (
            <li key={x.id ?? "full"}>
              <p className="text-meta text-ink [overflow-wrap:anywhere]">{label}</p>
              <Bar value={num(x.value)}>
                <span className="absolute inset-y-0 left-0 bg-navy" style={{ width: `${keep}%` }} />
                {lost > 0 && <span className="absolute inset-y-0 border border-red bg-red-tint" style={{ left: `${keep}%`, width: `${lost}%` }} />}
              </Bar>
            </li>
          );
        })}
      </ul>
      <p className="text-body text-grey">
        Likely: <b className="font-bold text-ink tabular-nums">{num(last)}</b> a year, {Math.round((100 * last) / max)}% of the in-full figure.
      </p>
    </Block>
  );
}

/** Net present social value with each number at its low and its high end. */
function Tornado({ model, r }: { model: Model; r: Report }) {
  const rows = r.tornado.filter((t) => t.swing > 0).slice(0, 8);
  const mid = r.appraise.npsv;
  const lo = Math.min(mid, 0, ...rows.map((t) => Math.min(t.low, t.high)));
  const hi = Math.max(mid, 0, ...rows.map((t) => Math.max(t.low, t.high)));
  const x = (v: number) => (100 * (v - lo)) / (hi - lo || 1);
  const seg = (a: number, b: number, className: string) => (
    <span className={cn("absolute inset-y-0", className)} style={{ left: `${Math.min(x(a), x(b))}%`, width: `${Math.abs(x(b) - x(a))}%` }} />
  );
  return (
    <Block
      title="Which factors matter most"
      intro="Net present social value when one number moves to the low or high end of its range and the rest stay the same. Longest bars first."
    >
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-meta text-grey">
        <Swatch className="bg-violet">number at its low end</Swatch>
        <Swatch className="bg-green">number at its high end</Swatch>
        <Swatch className="bg-ink">now</Swatch>
        <Swatch className="bg-red">benefits equal costs</Swatch>
      </p>
      <ul className="flex flex-col gap-2.5">
        {rows.map((t) => {
          const p = model.parameters.find((q) => q.id === t.id)!;
          return (
            <li key={t.id}>
              <p className="text-meta text-ink [overflow-wrap:anywhere]">
                {p.label}{" "}
                <span className="text-grey">
                  ({fmt(p.low, p.unit)} to {fmt(p.high, p.unit)})
                </span>
              </p>
              <Bar value={`${money(Math.min(t.low, t.high))} to ${money(Math.max(t.low, t.high))}`}>
                {seg(mid, t.low, "bg-violet")}
                {seg(mid, t.high, "bg-green")}
                <span className="absolute -inset-y-[3px] w-0.5 bg-red" style={{ left: `${x(0)}%` }} />
                <span className="absolute -inset-y-[3px] w-0.5 bg-ink" style={{ left: `${x(mid)}%` }} />
              </Bar>
            </li>
          );
        })}
      </ul>
    </Block>
  );
}

/** A bar's track and its figure at the end. */
function Bar({ value, children }: { value: string; children: ReactNode }) {
  return (
    <div className="mt-1 flex items-center gap-2">
      <span className="relative block h-[18px] min-w-0 flex-1 bg-ground">{children}</span>
      <span className="min-w-20 text-right text-meta font-bold whitespace-nowrap">{value}</span>
    </div>
  );
}
