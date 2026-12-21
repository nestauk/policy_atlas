import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router";

import { useTask } from "../../../api/queries";
import { Button } from "../../../ui/brand/Button";
import { Chip } from "../../../ui/brand/Chip";
import { ListEmpty, ListError, LIST_FRAME_CLASS } from "../../../ui/brand/list/ListStates";
import { useLabsObject, useLabsObjects, useLabsOp, type LabsObject } from "../labsApi";
import {
  appraise,
  evaluate,
  packageModels,
  switching,
  tornado,
  waterfall,
  type Appraisal,
  type Model,
  type Parameter,
} from "./engine";

const EXAMPLES = [
  ["a_oral_language", "Oral language programme in reception"],
  ["b_home_learning", "Health-visitor home learning support"],
  ["c_nursery_hours", "Extra funded nursery hours"],
] as const;

const KINDS: [string, string][] = [
  ["scale", "Scale: how many people"],
  ["delivery", "Delivery: how well it is run (take-up, fidelity)"],
  ["effect", "Effect: how much it changes things when delivered"],
  ["additionality", "Additionality: what would have happened anyway, or moved from elsewhere"],
  ["value", "Money value"],
  ["cost", "Cost"],
  ["choice", "Design choice: a decision, held fixed"],
];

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

function fmt(x: number | null | undefined, unit = ""): string {
  if (x === null || x === undefined) return "–";
  if (unit.startsWith("£")) return money(x) + unit.slice(1);
  if (unit.startsWith("share")) return `${(x * 100).toLocaleString("en-GB", { maximumFractionDigits: 1 })}%${unit.slice(5)}`;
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

/** Value models on the task: the list, drafting, examples, compare, and one model in detail. */
export function ValueModelsPanel() {
  const taskId = useParams().taskId ?? "";
  // A theory of change drafts from itself; a Value for money task from the theory it starts from.
  const capability = useTask(taskId).data?.capability;
  const isToc = capability === "theory_of_change" || capability === "value_for_money";
  const models = useLabsObjects(taskId, "value_model");
  const draft = useLabsOp(taskId, "vfm.draft_from_toc");
  const create = useLabsOp(taskId, "vfm.create");
  const staleCheck = useLabsOp(taskId, "vfm.check_stale");
  const checkStale = staleCheck.mutate;
  const [openId, setOpenId] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [example, setExample] = useState<string>(EXAMPLES[0][0]);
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
  const open = rows.find((row) => row.id === openId);
  const failed = draft.error ?? create.error;

  return (
    <div className="flex flex-col gap-6">
      <p role="note" className="border border-yellow-tint-edge bg-yellow-tint px-3 py-2 text-meta font-semibold text-yellow-deep">
        Prototype. Check every number before you use it.
      </p>
      <div className="flex flex-wrap items-end gap-3">
        {isToc && (
          <Button
            disabled={draft.isPending || runId !== null}
            onClick={() =>
              draft.mutate({}, { onSuccess: (out) => setRunId(String((out.run as { id: string }).id)) })
            }
          >
            Draft from theory of change
          </Button>
        )}
        <label className="flex flex-col gap-1 text-meta text-grey">
          Example
          <select
            value={example}
            onChange={(event) => setExample(event.target.value)}
            className="h-10 border border-line-2 bg-paper px-2 text-meta text-navy"
          >
            {EXAMPLES.map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <Button
          variant="outline"
          disabled={create.isPending}
          onClick={() =>
            create.mutate(
              { example },
              { onSuccess: (out) => setOpenId(String((out.object as { id: string }).id)) },
            )
          }
        >
          Start from an example
        </Button>
      </div>
      {runId !== null && (
        <DraftRun
          taskId={taskId}
          runId={runId}
          onDone={(modelId) => {
            setRunId(null);
            if (modelId !== null) setOpenId(modelId);
          }}
        />
      )}
      {failed !== null && (
        <p role="alert" className="text-body text-red-deep">
          {failed.message}
        </p>
      )}
      <ModelList
        rows={rows}
        loading={models.isPending}
        error={models.isError}
        onRetry={() => void models.refetch()}
        openId={openId}
        onOpen={setOpenId}
        compare={compare}
        onCompare={setCompare}
      />
      {compare.length >= 2 && <Compare rows={rows.filter((row) => compare.includes(row.id))} />}
      {open !== undefined && <ModelDetail key={open.id} taskId={taskId} row={open} onOpen={setOpenId} />}
    </div>
  );
}

/** Progress of one draft run; reports the new model when it finishes. */
function DraftRun({ taskId, runId, onDone }: { taskId: string; runId: string; onDone: (modelId: string | null) => void }) {
  const run = useLabsObject(taskId, runId);
  const status = run.data?.status;
  const result = run.data?.payload.result as { value_model_id?: string } | undefined;
  useEffect(() => {
    if (status === "succeeded") onDone(result?.value_model_id ?? null);
  }, [status, result, onDone]);
  if (status === "failed")
    return (
      <p role="alert" className="text-body text-red-deep">
        The draft failed: {String(run.data?.payload.error ?? "unknown error")}{" "}
        <Button size="sm" variant="ghost" onClick={() => onDone(null)}>
          Close
        </Button>
      </p>
    );
  return (
    <p role="status" className="text-meta text-grey">
      Drafting a value model from the theory of change… this takes up to a minute.
    </p>
  );
}

function ModelList(props: {
  rows: LabsObject[];
  loading: boolean;
  error: boolean;
  onRetry: () => void;
  openId: string | null;
  onOpen: (id: string) => void;
  compare: string[];
  onCompare: (ids: string[]) => void;
}) {
  const { rows, compare, onCompare } = props;
  if (props.loading) return <p className="text-meta text-grey">Loading…</p>;
  if (props.error)
    return (
      <ListError actionLabel="Try again" onRetry={props.onRetry}>
        Value models couldn't be loaded.
      </ListError>
    );
  if (rows.length === 0) return <ListEmpty label="No value models yet." />;
  return (
    <table className={`${LIST_FRAME_CLASS} w-full text-left text-meta`}>
      <thead>
        <tr className="border-b border-line">
          {["Compare", "Value model", "NPSV", "BCR", ""].map((heading) => (
            <th key={heading} scope="col" className="px-3 py-2 font-semibold text-navy">
              {heading === "NPSV" ? <abbr title="Net present social value: benefits minus costs, in today's money">NPSV</abbr> : heading === "BCR" ? <abbr title="Benefit-cost ratio: benefits per £1 of cost">BCR</abbr> : heading}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const result = safeAppraise(modelOf(row));
          const title = row.title ?? row.id;
          return (
            <tr key={row.id} className="border-b border-line last:border-b-0">
              <td className="px-3 py-2">
                <input
                  type="checkbox"
                  aria-label={`Compare ${title}`}
                  checked={compare.includes(row.id)}
                  onChange={(event) =>
                    onCompare(event.target.checked ? [...compare, row.id] : compare.filter((id) => id !== row.id))
                  }
                />
              </td>
              <td className="px-3 py-2 text-navy">
                {title} {row.stale && <Chip tone="yellow">Out of date</Chip>}
              </td>
              <td className="px-3 py-2 tabular-nums">{typeof result === "string" ? "–" : money(result.npsv)}</td>
              <td className="px-3 py-2 tabular-nums">{typeof result === "string" ? "–" : bcrText(result.bcr)}</td>
              <td className="px-3 py-2 text-right">
                <Button size="sm" variant="outline" disabled={props.openId === row.id} onClick={() => props.onOpen(row.id)}>
                  Open
                </Button>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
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
    <section aria-labelledby="vfm-compare" className="flex flex-col gap-2">
      <h2 id="vfm-compare" className="text-heading font-semibold text-navy">
        Compare
      </h2>
      <table className={`${LIST_FRAME_CLASS} w-full text-left text-meta`}>
        <thead>
          <tr className="border-b border-line">
            {["Option", "Costs (present value)", "Benefits (present value)", "NPSV", "BCR"].map((h) => (
              <th key={h} scope="col" className="px-3 py-2 font-semibold text-navy">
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
    </section>
  );
}

// ------------------------------------------------------------------ one model

type Patch = Record<string, { value?: number; low?: number; high?: number }>;

function ModelDetail({ taskId, row, onOpen }: { taskId: string; row: LabsObject; onOpen: (id: string) => void }) {
  const save = useLabsOp(taskId, "vfm.update").mutate;
  const duplicate = useLabsOp(taskId, "vfm.duplicate");
  const [model, setModel] = useState<Model>(() => modelOf(row));
  const [revision, setRevision] = useState(row.revision);
  const [pending, setPending] = useState<Patch>({});
  const [saveState, setSaveState] = useState<"saved" | "saving" | "conflict" | string>("saved");

  const out = useMemo(() => {
    try {
      const values = evaluate(model);
      const torn = tornado(model, "npsv");
      return {
        values,
        appraisal: appraise(model, values),
        waterfall: waterfall(model),
        tornado: torn,
        switching: torn.filter((r) => r.swing > 0).slice(0, 3).map((r) => ({ ...r, at: switching(model, r.id).value })),
      };
    } catch (error) {
      return error instanceof Error ? error.message : String(error);
    }
  }, [model]);

  const badRange = model.parameters.find((p) => !(p.low <= p.value && p.value <= p.high));

  useEffect(() => {
    if (Object.keys(pending).length === 0 || badRange !== undefined || saveState === "conflict" || saveState === "saving")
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
  }, [pending, badRange, saveState, revision, row.id, save]);

  function change(p: Parameter, field: "value" | "low" | "high", raw: string) {
    const x = Number(raw);
    if (raw.trim() === "" || !Number.isFinite(x)) return;
    setModel((m) => ({ ...m, parameters: m.parameters.map((q) => (q.id === p.id ? { ...q, [field]: x } : q)) }));
    setPending((now) => ({ ...now, [p.id]: { ...now[p.id], [field]: x } }));
  }

  function reload() {
    setModel(modelOf(row));
    setRevision(row.revision);
    setPending({});
    setSaveState("saved");
  }

  const label = (id: string) => model.parameters.find((p) => p.id === id)?.label ?? id;
  const unit = (id: string) => model.parameters.find((p) => p.id === id)?.unit ?? "";
  const tocText = (ref: { box?: string; link?: string } | null) => {
    if (!ref) return null;
    const hit = ref.box !== undefined ? model.toc.boxes.find((b) => b.id === ref.box) : model.toc.links.find((k) => k.id === ref.link);
    return hit ? `${hit.code ? hit.code + " " : ""}${hit.text}` : null;
  };

  return (
    <section aria-labelledby="vfm-detail" className="flex flex-col gap-5 border-t border-line pt-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id="vfm-detail" className="text-heading font-semibold text-navy">
            {model.title}
          </h2>
          {model.plain && <p className="max-w-prose-measure text-body text-grey">{model.plain}</p>}
        </div>
        <Button
          size="sm"
          variant="outline"
          disabled={duplicate.isPending}
          onClick={() => duplicate.mutate({ id: row.id }, { onSuccess: (r) => onOpen(String((r.object as { id: string }).id)) })}
        >
          Try a variant
        </Button>
      </div>
      {row.stale && (
        <p role="note" className="border border-yellow-tint-edge bg-yellow-tint px-3 py-2 text-meta text-yellow-deep">
          The theory of change has changed since this model was drafted. Check the chain still fits, or draft again.
        </p>
      )}
      <p role="status" className="text-meta text-grey">
        {saveState === "saved" && Object.keys(pending).length === 0 && "All changes saved."}
        {saveState === "saving" && "Saving…"}
        {badRange !== undefined && `Not saved: keep low ≤ value ≤ high for “${badRange.label}”.`}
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
      {typeof out === "string" ? (
        <p role="alert" className="text-body text-red-deep">
          These numbers cannot be worked out: {out}
        </p>
      ) : (
        <>
          <dl className="grid grid-cols-[repeat(auto-fit,minmax(180px,1fr))] gap-3">
            {(
              [
                ["Net present social value (NPSV)", money(out.appraisal.npsv)],
                ["Benefit-cost ratio (BCR)", bcrText(out.appraisal.bcr)],
                ["Costs, present value", money(out.appraisal.pv_costs)],
                ["Benefits, present value", money(out.appraisal.pv_benefits)],
              ] as const
            ).map(([term, value]) => (
              <div key={term} className="border border-line bg-paper px-3 py-2">
                <dt className="text-meta font-semibold text-grey">{term}</dt>
                <dd className="text-heading font-semibold text-navy tabular-nums">{value}</dd>
              </div>
            ))}
          </dl>
          <div>
            <h3 className="mb-2 text-meta font-semibold text-navy">The chain</h3>
            <ol className="flex flex-wrap items-stretch gap-2 text-meta">
              {model.steps.map((s, i) => (
                <li key={s.id} className="flex items-center gap-2">
                  {i > 0 && <span aria-hidden="true">→</span>}
                  <span className="border border-line-2 bg-paper px-2 py-1">
                    <span className="block font-semibold text-navy">{s.label}</span>
                    <span className="block tabular-nums">{fmt(out.values[s.id], s.unit)}</span>
                    {tocText(s.toc) && <span className="block text-caption text-grey">ToC: {tocText(s.toc)}</span>}
                  </span>
                </li>
              ))}
            </ol>
          </div>
          <ParameterTable model={model} onChange={change} tocText={tocText} />
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,420px),1fr))] gap-6">
            <div>
              <h3 className="mb-2 text-meta font-semibold text-navy">From “in full” to “likely”: {model.steps.find((s) => s.id === model.headline)?.label}</h3>
              <HBars rows={out.waterfall.map((r) => ({ label: r.label, from: 0, to: r.value, text: num(r.value) }))} color="var(--color-blue)" />
            </div>
            <div>
              <h3 className="mb-2 text-meta font-semibold text-navy">What moves NPSV most (each number from low to high)</h3>
              <HBars
                rows={out.tornado.slice(0, 8).map((r) => ({
                  label: label(r.id),
                  from: Math.min(r.low, r.high),
                  to: Math.max(r.low, r.high),
                  text: `${money(Math.min(r.low, r.high))} to ${money(Math.max(r.low, r.high))}`,
                }))}
                marks={[
                  { at: out.appraisal.npsv, color: "var(--color-ink)", name: "NPSV" },
                  { at: 0, color: "var(--color-red)", name: "zero" },
                ]}
                color="var(--color-violet)"
              />
            </div>
          </div>
          <div>
            <h3 className="mb-2 text-meta font-semibold text-navy">Where the answer flips</h3>
            <ul className="list-disc pl-5 text-body">
              {out.switching.map((r) => (
                <li key={r.id}>{flipSentence(label(r.id), unit(r.id), r.at, r.high > r.low, out.appraisal.npsv > 0)}</li>
              ))}
            </ul>
          </div>
        </>
      )}
    </section>
  );
}

/** "BCR falls below 1 if effect per child is under 0.04 SD", in plain words. */
export function flipSentence(label: string, unit: string, at: number | null, rises: boolean, positive: boolean): string {
  if (at === null) return `${label}: the answer does not flip anywhere from 0 to ten times its high value.`;
  const side = rises === positive ? "under" : "over";
  const flip = positive ? "BCR falls below 1" : "BCR rises above 1";
  return `${flip} if ${label.charAt(0).toLowerCase()}${label.slice(1)} is ${side} ${fmt(at, unit)}.`;
}

function ParameterTable({
  model,
  onChange,
  tocText,
}: {
  model: Model;
  onChange: (p: Parameter, field: "value" | "low" | "high", raw: string) => void;
  tocText: (ref: Parameter["toc"]) => string | null;
}) {
  return (
    <table className={`${LIST_FRAME_CLASS} w-full text-left text-meta`}>
      <thead>
        <tr className="border-b border-line">
          {["Parameter", "Low", "Value", "High", "Evidence"].map((h) => (
            <th key={h} scope="col" className="px-3 py-2 font-semibold text-navy">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      {KINDS.map(([kind, heading]) => {
        const params = model.parameters.filter((p) => p.kind === kind);
        if (params.length === 0) return null;
        return (
          <tbody key={kind}>
            <tr className="bg-paper-2">
              <th colSpan={5} scope="colgroup" className="px-3 py-2 text-caption font-semibold text-grey">
                {heading}
              </th>
            </tr>
            {params.map((p) => (
              <tr key={p.id} className="border-b border-line align-top">
                <td className="px-3 py-2">
                  <span className="block text-navy">{p.label}</span>
                  <span className="block text-caption text-grey">
                    {p.unit}
                    {tocText(p.toc) && ` · ToC: ${tocText(p.toc)}`}
                  </span>
                </td>
                {(["low", "value", "high"] as const).map((field) => (
                  <td key={field} className="px-2 py-2">
                    <input
                      type="number"
                      step="any"
                      aria-label={`${p.label}: ${field}`}
                      defaultValue={p[field]}
                      onChange={(event) => onChange(p, field, event.target.value)}
                      className="w-28 border border-line-2 bg-paper px-2 py-1 tabular-nums"
                    />
                  </td>
                ))}
                <td className="px-3 py-2">
                  <details>
                    <summary className="cursor-pointer">
                      <Chip tone={p.evidence === "sourced" ? "green" : "yellow"}>{p.evidence === "sourced" ? "Sourced" : "Assumed"}</Chip>
                    </summary>
                    {p.source ? (
                      <div className="mt-2 max-w-sm">
                        <blockquote className="border-l-2 border-green pl-2 italic">“{p.source.quote}”</blockquote>
                        <p className="mt-1 text-grey">
                          {p.source.url ? (
                            <a href={p.source.url} target="_blank" rel="noreferrer" className="text-blue underline">
                              {p.source.title || p.source.url}
                            </a>
                          ) : (
                            p.source.title
                          )}
                        </p>
                        {p.source.reason && <p className="mt-1 text-grey">{p.source.reason}</p>}
                      </div>
                    ) : (
                      <p className="mt-2 max-w-sm text-grey">{p.assumption}</p>
                    )}
                  </details>
                </td>
              </tr>
            ))}
          </tbody>
        );
      })}
    </table>
  );
}

/** Horizontal bars, each from `from` to `to` on one shared scale, with its value as text. */
function HBars({
  rows,
  marks = [],
  color,
}: {
  rows: { label: string; from: number; to: number; text: string }[];
  marks?: { at: number; color: string; name: string }[];
  color: string;
}) {
  const points = [0, ...rows.flatMap((r) => [r.from, r.to]), ...marks.map((m) => m.at)];
  const low = Math.min(...points);
  const span = Math.max(...points) - low || 1;
  const pct = (x: number) => `${((x - low) / span) * 100}%`;
  return (
    <ul className="flex flex-col gap-1.5">
      {rows.map((r) => (
        <li key={r.label} className="grid grid-cols-[minmax(0,180px)_1fr] items-center gap-3 text-caption">
          <span className="truncate text-navy" title={r.label}>
            {r.label}
          </span>
          <span className="relative block h-6" aria-label={`${r.label}: ${r.text}`}>
            <span
              className="absolute inset-y-1"
              style={{ left: pct(Math.min(r.from, r.to)), width: `max(1px, calc(${pct(Math.max(r.from, r.to))} - ${pct(Math.min(r.from, r.to))}))`, background: color }}
            />
            {marks.map((m) => (
              <span key={m.name} aria-hidden="true" className="absolute inset-y-0 w-px" style={{ left: pct(m.at), background: m.color }} />
            ))}
            <span aria-hidden="true" className="absolute right-0 -top-0.5 text-grey tabular-nums">
              {r.text}
            </span>
          </span>
        </li>
      ))}
    </ul>
  );
}
