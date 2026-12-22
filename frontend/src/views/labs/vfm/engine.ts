/**
 * Cost-benefit model engine: the browser copy of `backend/src/policy_atlas/labs/vfm/engine.py`.
 *
 * Same formula grammar, same maths, same random draws (mulberry32), so a model gives the
 * same numbers here as on the server; `engine.test.ts` checks that against the Python
 * golden file. Every function is a pure function of the model.
 */

export type Evidence = "sourced" | "assumed";
export type TocRef = { box?: string; link?: string } | null;

export interface Source {
  title?: string;
  url?: string | null;
  doi?: string | null;
  quote: string;
  reason?: string;
  /** "overton": the quote is from Overton's summary of a policy document. */
  origin?: string | null;
}

export interface Parameter {
  id: string;
  label: string;
  value: number;
  low: number;
  high: number;
  unit: string;
  kind: string;
  evidence: Evidence;
  /** For a sourced number: weak when its figure is a proxy or was adjusted by judgement. */
  strength?: "strong" | "weak" | null;
  source: Source | null;
  assumption: string | null;
  toc: TocRef;
  neutral?: number;
  model?: string;
  /** The range the evidence gave, kept once a value past it widened low and high. */
  evidence_range?: { low: number; high: number };
}

export interface Step {
  id: string;
  label: string;
  formula: string;
  unit: string;
  toc: TocRef;
}

export interface Stream {
  step: string;
  type: "cost" | "benefit";
  who: string;
  profile: "one_off" | "annual";
  start_year: number;
  end_year: number;
  health?: boolean;
}

export interface TocBox {
  id: string;
  layer: string;
  text: string;
  code?: string;
  model?: string;
}

export interface TocLink {
  id: string;
  from: string;
  to: string;
  text: string;
  code?: string;
}

export interface Settings {
  appraisal_years: number;
  discount: { schedule: { from_year: number; to_year: number; rate: number }[] };
  health_uprating: { rate: number };
}

export interface Model {
  id: string;
  title: string;
  plain?: string;
  /** What one unit of the outcome is, for a drafted model ("a pupil at the expected level"). */
  outcome_unit?: string;
  toc: { boxes: TocBox[]; links: TocLink[] };
  channel: { id: string; base: number } | null;
  parameters: Parameter[];
  steps: Step[];
  streams: Stream[];
  headline: string;
  settings: Settings;
  members?: string[];
}

export type Values = Record<string, number>;

export interface Appraisal {
  years: { year: number; df: number; cost: number; benefit: number }[];
  pv_costs: number;
  pv_benefits: number;
  npsv: number;
  bcr: number | null;
  by_who: Record<string, { cost: number; benefit: number }>;
}

type Metric = "npsv" | "bcr" | "headline" | "pv_costs" | "pv_benefits";
type Node =
  | { num: number }
  | { name: string }
  | { fn: string; args: Node[] }
  | { op: string; a: Node; b?: Node };

// ------------------------------------------------------------------ formulas

const FUNCS: Record<string, [number, number, (...xs: number[]) => number]> = {
  min: [2, Infinity, Math.min],
  max: [2, Infinity, Math.max],
  abs: [1, 1, Math.abs],
  exp: [1, 1, Math.exp],
  log: [1, 1, (x) => (x > 0 ? Math.log(x) : NaN)],
  sqrt: [1, 1, Math.sqrt],
  clip: [3, 3, (x, lo, hi) => Math.max(lo, Math.min(hi, x))],
};

/** A formula breaks the grammar or cannot be evaluated. */
export class FormulaError extends Error {}

const TOKEN = /\s*(?:(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([A-Za-z_]\w*)|(\*\*|[-+*/(),]))/y;
const parsed = new Map<string, Node>();

type Token = { num?: number; name?: string; op?: string };

/** Parse a formula such as `cohort * (1 - deadweight)`; throws FormulaError outside the grammar. */
export function parse(text: string): Node {
  const hit = parsed.get(text);
  if (hit) return hit;
  const toks: Token[] = [];
  TOKEN.lastIndex = 0;
  while (TOKEN.lastIndex < text.length) {
    const at = TOKEN.lastIndex;
    if (/^\s*$/.test(text.slice(at))) break;
    const m = TOKEN.exec(text);
    if (!m) throw new FormulaError(`"${text.slice(at).trim()[0]}" is not allowed in "${text}"`);
    toks.push(m[1] !== undefined ? { num: parseFloat(m[1]) } : m[2] !== undefined ? { name: m[2] } : { op: m[3] });
  }
  let i = 0;
  const peek = (op: string) => toks[i]?.op === op;
  const eat = (op: string) => {
    if (!peek(op)) throw new FormulaError(`expected "${op}" in "${text}"`);
    i++;
  };
  const expr = (): Node => {
    let n = term();
    while (peek("+") || peek("-")) n = { op: toks[i++].op!, a: n, b: term() };
    return n;
  };
  const term = (): Node => {
    let n = unary();
    while (peek("*") || peek("/")) n = { op: toks[i++].op!, a: n, b: unary() };
    return n;
  };
  const unary = (): Node => {
    if (peek("-")) {
      i++;
      return { op: "neg", a: unary() };
    }
    if (peek("+")) {
      i++;
      return unary();
    }
    return power();
  };
  const power = (): Node => {
    const n = atom();
    if (peek("**")) {
      i++;
      return { op: "**", a: n, b: unary() };
    }
    return n;
  };
  const atom = (): Node => {
    const t = toks[i++];
    if (!t) throw new FormulaError(`"${text}" ends too early`);
    if (t.num !== undefined) return { num: t.num };
    if (t.op === "(") {
      const n = expr();
      eat(")");
      return n;
    }
    if (t.name !== undefined) {
      if (!peek("(")) return { name: t.name };
      const f = Object.hasOwn(FUNCS, t.name) ? FUNCS[t.name] : null;
      if (!f) throw new FormulaError(`only ${Object.keys(FUNCS).sort().join(", ")} may be called in "${text}"`);
      i++;
      const args = [expr()];
      while (peek(",")) {
        i++;
        args.push(expr());
      }
      eat(")");
      if (args.length < f[0] || args.length > f[1]) throw new FormulaError(`${t.name} has the wrong number of arguments in "${text}"`);
      return { fn: t.name, args };
    }
    throw new FormulaError(`unexpected "${t.op}" in "${text}"`);
  };
  const tree = expr();
  if (i !== toks.length) throw new FormulaError(`cannot read "${text}"`);
  parsed.set(text, tree);
  return tree;
}

/** Evaluate a formula against `env`. */
export function calc(text: string, env: Values): number {
  const ev = (n: Node): number => {
    let out: number;
    if ("num" in n) return n.num;
    if ("name" in n) {
      if (!Object.hasOwn(env, n.name)) throw new FormulaError(`unknown name "${n.name}" in "${text}"`);
      return env[n.name];
    }
    if ("fn" in n) out = FUNCS[n.fn][2](...n.args.map(ev));
    else if (n.op === "neg") out = -ev(n.a);
    else {
      const a = ev(n.a);
      const b = ev(n.b!);
      out = n.op === "+" ? a + b : n.op === "-" ? a - b : n.op === "*" ? a * b : n.op === "/" ? a / b : Math.pow(a, b);
    }
    if (!Number.isFinite(out)) throw new FormulaError(`result is not a finite number in "${text}"`);
    return out;
  };
  return ev(parse(text));
}

// ------------------------------------------------------------------ model

/** Every parameter and step value, central values unless overridden. */
export function evaluate(model: Model, overrides: Values = {}): Values {
  const env: Values = {};
  for (const p of model.parameters) env[p.id] = p.id in overrides ? overrides[p.id] : p.value;
  for (const s of model.steps) env[s.id] = calc(s.formula, env);
  return env;
}

function discountFactors(settings: Settings): number[] {
  const sched = settings.discount.schedule;
  const dfs = [1];
  for (let t = 1; t < settings.appraisal_years; t++) {
    const r = sched.find((x) => x.from_year <= t && t <= x.to_year);
    dfs.push(dfs[t - 1] / (1 + (r ? r.rate : sched[sched.length - 1].rate)));
  }
  return dfs;
}

/** Yearly streams, present values, NPSV (net present social value) and BCR (benefit-cost ratio). */
export function appraise(model: Model, values: Values): Appraisal {
  const st = model.settings;
  const years = st.appraisal_years;
  const dfs = discountFactors(st);
  const up = st.health_uprating.rate;
  const rows = dfs.map((df, t) => ({ year: t, df, cost: 0, benefit: 0 }));
  const pv = { cost: 0, benefit: 0 };
  const byWho: Appraisal["by_who"] = {};
  for (const s of model.streams) {
    const last = s.profile === "one_off" ? s.start_year : Math.min(s.end_year, years - 1);
    for (let t = s.start_year; t <= Math.min(last, years - 1); t++) {
      let amount = values[s.step];
      if (s.health) amount *= Math.pow(1 + up, t);
      rows[t][s.type] += amount;
      pv[s.type] += amount * dfs[t];
      const who = (byWho[s.who] ??= { cost: 0, benefit: 0 });
      who[s.type] += amount * dfs[t];
    }
  }
  return {
    years: rows,
    pv_costs: pv.cost,
    pv_benefits: pv.benefit,
    npsv: pv.benefit - pv.cost,
    bcr: pv.cost ? pv.benefit / pv.cost : null,
    by_who: byWho,
  };
}

/** One headline number. */
export function metric(model: Model, overrides: Values, name: Metric): number | null {
  const values = evaluate(model, overrides);
  return name === "headline" ? values[model.headline] : appraise(model, values)[name];
}

const neutral = (p: Parameter) => (p.neutral !== undefined ? p.neutral : p.kind === "delivery" ? 1 : 0);

/** Headline outcome from "in full" to "likely": delivery and additionality switched on in order. */
export function waterfall(model: Model): { id: string | null; label: string; value: number }[] {
  const factors = model.parameters.filter((p) => p.kind === "delivery" || p.kind === "additionality");
  const over: Values = Object.fromEntries(factors.map((p) => [p.id, neutral(p)]));
  const out = [{ id: null as string | null, label: "In full", value: metric(model, over, "headline")! }];
  for (const p of factors) {
    delete over[p.id];
    out.push({ id: p.id, label: p.label, value: metric(model, over, "headline")! });
  }
  return out;
}

export interface TornadoRow {
  id: string;
  low: number;
  high: number;
  swing: number;
}

/** Metric with each parameter at low and at high, others central; biggest swing first. */
export function tornado(model: Model, name: Metric = "npsv"): TornadoRow[] {
  const rows = model.parameters.map((p) => {
    const low = metric(model, { [p.id]: p.low }, name) ?? 0;
    const high = metric(model, { [p.id]: p.high }, name) ?? 0;
    return { id: p.id, low, high, swing: Math.abs(high - low) };
  });
  return rows.sort((a, b) => b.swing - a.swing);
}

/** Tiny 32-bit random generator, bit-identical to the Python one. */
export function mulberry32(seed: number): () => number {
  let a = seed | 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), a | 1);
    t = (t + Math.imul(t ^ (t >>> 7), t | 61)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function triangular(u: number, a: number, m: number, b: number): number {
  if (b === a) return a;
  if (u < (m - a) / (b - a)) return a + Math.sqrt(u * (b - a) * (m - a));
  return b - Math.sqrt((1 - u) * (b - a) * (b - m));
}

function pct(xs: number[], p: number): number {
  const s = [...xs].sort((x, y) => x - y);
  const k = (s.length - 1) * p;
  const f = Math.floor(k);
  const c = Math.min(f + 1, s.length - 1);
  return s[f] + (s[c] - s[f]) * (k - f);
}

type Spread = { p10: number; p50: number; p90: number };
export type Simulation = { npsv?: Spread; bcr?: Spread; headline?: Spread; share_positive: number; draws: number };

/** Monte Carlo ranges: each non-choice parameter drawn triangular(low, value, high). */
export function simulate(model: Model, draws = 2000, seed = 20261219): Simulation {
  const rnd = mulberry32(seed);
  const uncertain = model.parameters.filter((p) => p.kind !== "choice");
  const npsv: number[] = [];
  const bcr: number[] = [];
  const head: number[] = [];
  for (let d = 0; d < draws; d++) {
    const over: Values = {};
    for (const p of uncertain) over[p.id] = triangular(rnd(), p.low, p.value, p.high);
    const values = evaluate(model, over);
    const a = appraise(model, values);
    npsv.push(a.npsv);
    head.push(values[model.headline]);
    if (a.bcr !== null) bcr.push(a.bcr);
  }
  const out: Simulation = { share_positive: npsv.filter((x) => x > 0).length / draws, draws };
  for (const [k, xs] of [["npsv", npsv], ["bcr", bcr], ["headline", head]] as const)
    if (xs.length) out[k] = { p10: pct(xs, 0.1), p50: pct(xs, 0.5), p90: pct(xs, 0.9) };
  return out;
}

/** Value of one parameter at which NPSV = 0, by bisection over [0, 10 x high]; null when none. */
export function switching(model: Model, paramId: string): { id: string; value: number | null } {
  const p = model.parameters.find((q) => q.id === paramId)!;
  let lo = 0;
  let hi = p.high > 0 ? 10 * p.high : 1;
  const f = (x: number) => metric(model, { [paramId]: x }, "npsv")!;
  let flo = f(lo);
  const fhi = f(hi);
  if (flo === 0) return { id: paramId, value: lo };
  if (flo > 0 === fhi > 0) return { id: paramId, value: null };
  for (let k = 0; k < 100; k++) {
    const mid = (lo + hi) / 2;
    const fm = f(mid);
    if (fm > 0 === flo > 0) {
      lo = mid;
      flo = fm;
    } else hi = mid;
  }
  return { id: paramId, value: (lo + hi) / 2 };
}

// ------------------------------------------------------------------ packages

/** Mirrors Python's repr(float). */
const pyFloat = (x: number) => (Number.isInteger(x) ? x.toFixed(1) : String(x));

/** Combine options into one model; options sharing a channel count each person once. */
export function packageModels(models: Model[]): Model {
  // ponytail: multiplicative overlap only; add sourced interaction factors when needed
  const params: Parameter[] = [];
  const steps: Step[] = [];
  const streams: Stream[] = [];
  const boxes: TocBox[] = [];
  const links: TocLink[] = [];
  const channels: Record<string, { base: number; heads: string[]; benefits: Stream[] }> = {};
  for (const m of models) {
    const pre = m.id + "__";
    const ids = new Set([...m.parameters.map((p) => p.id), ...m.steps.map((s) => s.id)]);
    const ren = (f: string) => f.replace(/\b[A-Za-z_]\w*/g, (g) => (ids.has(g) ? pre + g : g));
    const retoc = (ref: TocRef): TocRef =>
      ref ? Object.fromEntries(Object.entries(ref).map(([k, v]) => [k, pre + v])) : null;
    m.parameters.forEach((p) => params.push({ ...p, id: pre + p.id, model: m.id, toc: retoc(p.toc) }));
    m.steps.forEach((s) => steps.push({ ...s, id: pre + s.id, formula: ren(s.formula), toc: retoc(s.toc) }));
    m.toc.boxes.forEach((b) => boxes.push({ ...b, id: pre + b.id, model: m.id }));
    m.toc.links.forEach((k) => links.push({ ...k, id: pre + k.id, from: pre + k.from, to: pre + k.to }));
    const ch = m.channel;
    if (ch) (channels[ch.id] ??= { base: ch.base, heads: [], benefits: [] }).heads.push(pre + m.headline);
    for (const raw of m.streams) {
      const s = { ...raw, step: pre + raw.step };
      if (ch && s.type === "benefit") channels[ch.id].benefits.push(s);
      else streams.push(s);
    }
  }
  const heads = models.filter((m) => !m.channel).map((m) => m.id + "__" + m.headline);
  for (const [cid, c] of Object.entries(channels)) {
    const b = pyFloat(c.base);
    const pool = c.heads.map((h) => `(1 - clip(${h} / ${b}, 0, 1))`).join(" * ");
    steps.push(
      { id: `${cid}__combined`, label: "Combined effect, each child counted once", formula: `${b} * (1 - ${pool})`, unit: "children", toc: null },
      { id: `${cid}__sum`, label: "Sum of the options' effects on their own", formula: c.heads.join(" + "), unit: "children", toc: null },
      { id: `${cid}__overlap`, label: "Share of the summed effect left after overlap", formula: `${cid}__combined / max(${cid}__sum, 0.000000001)`, unit: "share", toc: null },
    );
    for (const s of c.benefits) {
      steps.push({ id: s.step + "__in_package", label: "Benefit after overlap", formula: `${s.step} * ${cid}__overlap`, unit: "£", toc: null });
      streams.push({ ...s, step: s.step + "__in_package" });
    }
    heads.push(`${cid}__combined`);
  }
  steps.push({ id: "package__headline", label: "Package outcome", formula: heads.join(" + "), unit: "children", toc: null });
  return {
    id: "package",
    title: "Package: " + models.map((m) => m.title).join(" + "),
    plain: "All options run together, with overlap counted once.",
    toc: { boxes, links },
    channel: null,
    parameters: params,
    steps,
    streams,
    headline: "package__headline",
    settings: models[0].settings,
    members: models.map((m) => m.id),
  };
}

/** Everything the panel shows for one model, at central values. */
export function report(model: Model, draws = 2000, seed = 20261219) {
  const values = evaluate(model);
  const torn = tornado(model, "npsv");
  return {
    evaluate: values,
    appraise: appraise(model, values),
    waterfall: waterfall(model),
    tornado: torn,
    simulate: simulate(model, draws, seed),
    switching: torn.slice(0, 3).map((r) => switching(model, r.id)),
  };
}
