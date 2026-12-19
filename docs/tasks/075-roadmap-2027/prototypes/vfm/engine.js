// Value model engine, JavaScript mirror of engine.py. Same grammar, same maths, same
// random draws. Runs in the browser (inlined by build_explorer.py) and under node:
//   node engine.js        -> re-runs golden.json and reports parity with Python
"use strict";
const VfM = (() => {
  // ------------------------------------------------------------ formulas
  const FUNCS = {
    min: [2, Infinity, Math.min], max: [2, Infinity, Math.max], abs: [1, 1, Math.abs],
    exp: [1, 1, Math.exp], log: [1, 1, (x) => (x > 0 ? Math.log(x) : NaN)],
    sqrt: [1, 1, Math.sqrt], clip: [3, 3, (x, lo, hi) => Math.max(lo, Math.min(hi, x))],
  };
  class FormulaError extends Error {}
  const TOKEN = /\s*(?:(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([A-Za-z_]\w*)|(\*\*|[-+*/(),]))/y;
  const cache = new Map();

  function parse(text) {
    if (cache.has(text)) return cache.get(text);
    const toks = [];
    TOKEN.lastIndex = 0;
    let m;
    while (TOKEN.lastIndex < text.length) {
      const at = TOKEN.lastIndex;
      if (/^\s*$/.test(text.slice(at))) break;
      if (!(m = TOKEN.exec(text))) throw new FormulaError(`"${text.slice(at).trim()[0]}" is not allowed in "${text}"`);
      toks.push(m[1] !== undefined ? { num: parseFloat(m[1]) } : m[2] !== undefined ? { name: m[2] } : { op: m[3] });
    }
    let i = 0;
    const peek = (op) => toks[i] && toks[i].op === op;
    const eat = (op) => { if (!peek(op)) throw new FormulaError(`expected "${op}" in "${text}"`); i++; };
    const expr = () => { let n = term(); while (peek("+") || peek("-")) { const op = toks[i++].op; n = { op, a: n, b: term() }; } return n; };
    const term = () => { let n = unary(); while (peek("*") || peek("/")) { const op = toks[i++].op; n = { op, a: n, b: unary() }; } return n; };
    const unary = () => { if (peek("-")) { i++; return { op: "neg", a: unary() }; } if (peek("+")) { i++; return unary(); } return power(); };
    const power = () => { const n = atom(); if (peek("**")) { i++; return { op: "**", a: n, b: unary() }; } return n; };
    const atom = () => {
      const t = toks[i++];
      if (!t) throw new FormulaError(`"${text}" ends too early`);
      if (t.num !== undefined) return { num: t.num };
      if (t.op === "(") { const n = expr(); eat(")"); return n; }
      if (t.name !== undefined) {
        if (!peek("(")) return { name: t.name };
        const f = Object.hasOwn(FUNCS, t.name) ? FUNCS[t.name] : null;
        if (!f) throw new FormulaError(`only ${Object.keys(FUNCS).sort().join(", ")} may be called in "${text}"`);
        i++;
        const args = [expr()];
        while (peek(",")) { i++; args.push(expr()); }
        eat(")");
        if (args.length < f[0] || args.length > f[1]) throw new FormulaError(`${t.name} has the wrong number of arguments in "${text}"`);
        return { fn: t.name, args };
      }
      throw new FormulaError(`unexpected "${t.op}" in "${text}"`);
    };
    const tree = expr();
    if (i !== toks.length) throw new FormulaError(`cannot read "${text}"`);
    cache.set(text, tree);
    return tree;
  }

  function namesIn(text) {
    const out = new Set();
    const walk = (n) => { if (n.name) out.add(n.name); if (n.a) walk(n.a); if (n.b) walk(n.b); (n.args || []).forEach(walk); };
    walk(parse(text));
    return out;
  }

  function calc(text, env) {
    const ev = (n) => {
      let out;
      if (n.num !== undefined) return n.num;
      if (n.name !== undefined) {
        if (!Object.hasOwn(env, n.name)) throw new FormulaError(`unknown name "${n.name}" in "${text}"`);
        return env[n.name];
      }
      if (n.fn) out = FUNCS[n.fn][2](...n.args.map(ev));
      else if (n.op === "neg") out = -ev(n.a);
      else {
        const a = ev(n.a), b = ev(n.b);
        out = n.op === "+" ? a + b : n.op === "-" ? a - b : n.op === "*" ? a * b : n.op === "/" ? a / b : Math.pow(a, b);
      }
      if (!Number.isFinite(out)) throw new FormulaError(`result is not a finite number in "${text}"`);
      return out;
    };
    return ev(parse(text));
  }

  // ------------------------------------------------------------ model
  function evaluate(model, overrides = {}) {
    const env = {};
    for (const p of model.parameters) env[p.id] = p.id in overrides ? overrides[p.id] : p.value;
    for (const s of model.steps) env[s.id] = calc(s.formula, env);
    return env;
  }

  function discountFactors(settings) {
    const sched = settings.discount.schedule;
    const dfs = [1];
    for (let t = 1; t < settings.appraisal_years; t++) {
      const r = sched.find((x) => x.from_year <= t && t <= x.to_year);
      dfs.push(dfs[t - 1] / (1 + (r ? r.rate : sched[sched.length - 1].rate)));
    }
    return dfs;
  }

  function appraise(model, values) {
    const st = model.settings, years = st.appraisal_years, dfs = discountFactors(st);
    const up = st.health_uprating.rate;
    const rows = dfs.map((df, t) => ({ year: t, df, cost: 0, benefit: 0 }));
    const pv = { cost: 0, benefit: 0 }, byWho = {};
    for (const s of model.streams) {
      const last = s.profile === "one_off" ? s.start_year : Math.min(s.end_year, years - 1);
      for (let t = s.start_year; t <= Math.min(last, years - 1); t++) {
        let amount = values[s.step];
        if (s.health) amount *= Math.pow(1 + up, t);
        rows[t][s.type] += amount;
        pv[s.type] += amount * dfs[t];
        const who = (byWho[s.who] ||= { cost: 0, benefit: 0 });
        who[s.type] += amount * dfs[t];
      }
    }
    return { years: rows, pv_costs: pv.cost, pv_benefits: pv.benefit, npsv: pv.benefit - pv.cost,
      bcr: pv.cost ? pv.benefit / pv.cost : null, by_who: byWho };
  }

  function metric(model, overrides, name) {
    const values = evaluate(model, overrides);
    return name === "headline" ? values[model.headline] : appraise(model, values)[name];
  }

  const neutral = (p) => ("neutral" in p ? p.neutral : p.kind === "delivery" ? 1 : 0);

  function waterfall(model) {
    const factors = model.parameters.filter((p) => p.kind === "delivery" || p.kind === "additionality");
    const over = Object.fromEntries(factors.map((p) => [p.id, neutral(p)]));
    const out = [{ id: null, label: "In full", value: metric(model, over, "headline") }];
    for (const p of factors) {
      delete over[p.id];
      out.push({ id: p.id, label: p.label, value: metric(model, over, "headline") });
    }
    return out;
  }

  function tornado(model, name = "npsv") {
    const rows = model.parameters.map((p) => {
      const low = metric(model, { [p.id]: p.low }, name), high = metric(model, { [p.id]: p.high }, name);
      return { id: p.id, low, high, swing: Math.abs(high - low) };
    });
    return rows.sort((a, b) => b.swing - a.swing);
  }

  function mulberry32(seed) {
    let a = seed | 0;
    return () => {
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), a | 1);
      t = (t + Math.imul(t ^ (t >>> 7), t | 61)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function triangular(u, a, m, b) {
    if (b === a) return a;
    if (u < (m - a) / (b - a)) return a + Math.sqrt(u * (b - a) * (m - a));
    return b - Math.sqrt((1 - u) * (b - a) * (b - m));
  }

  function pct(xs, p) {
    xs = [...xs].sort((x, y) => x - y);
    const k = (xs.length - 1) * p, f = Math.floor(k), c = Math.min(f + 1, xs.length - 1);
    return xs[f] + (xs[c] - xs[f]) * (k - f);
  }

  function simulate(model, draws = 2000, seed = 20261219) {
    const rnd = mulberry32(seed);
    const uncertain = model.parameters.filter((p) => p.kind !== "choice");
    const npsv = [], bcr = [], head = [];
    for (let d = 0; d < draws; d++) {
      const over = {};
      for (const p of uncertain) over[p.id] = triangular(rnd(), p.low, p.value, p.high);
      const values = evaluate(model, over), a = appraise(model, values);
      npsv.push(a.npsv);
      head.push(values[model.headline]);
      if (a.bcr !== null) bcr.push(a.bcr);
    }
    const summ = {};
    for (const [k, xs] of [["npsv", npsv], ["bcr", bcr], ["headline", head]])
      if (xs.length) summ[k] = { p10: pct(xs, 0.1), p50: pct(xs, 0.5), p90: pct(xs, 0.9) };
    summ.share_positive = npsv.filter((x) => x > 0).length / draws;
    summ.draws = draws;
    return summ;
  }

  function switching(model, paramId) {
    const p = model.parameters.find((q) => q.id === paramId);
    let lo = 0, hi = p.high > 0 ? 10 * p.high : 1;
    const f = (x) => metric(model, { [paramId]: x }, "npsv");
    let flo = f(lo);
    const fhi = f(hi);
    if (flo === 0) return { id: paramId, value: lo };
    if (flo > 0 === fhi > 0) return { id: paramId, value: null };
    for (let k = 0; k < 100; k++) {
      const mid = (lo + hi) / 2, fm = f(mid);
      if (fm > 0 === flo > 0) { lo = mid; flo = fm; } else hi = mid;
    }
    return { id: paramId, value: (lo + hi) / 2 };
  }

  // ------------------------------------------------------------ packages
  function pyFloat(x) { return Number.isInteger(x) ? x.toFixed(1) : String(x); } // mirrors repr(float)

  function pkg(models) {
    // ponytail: multiplicative overlap only; add sourced interaction factors when needed
    const params = [], steps = [], streams = [], boxes = [], links = [], channels = {};
    for (const m of models) {
      const pre = m.id + "__";
      const ids = new Set([...m.parameters.map((p) => p.id), ...m.steps.map((s) => s.id)]);
      const ren = (f) => f.replace(/\b[A-Za-z_]\w*/g, (g) => (ids.has(g) ? pre + g : g));
      const retoc = (ref) => (ref ? Object.fromEntries(Object.entries(ref).map(([k, v]) => [k, pre + v])) : null);
      m.parameters.forEach((p) => params.push({ ...p, id: pre + p.id, model: m.id, toc: retoc(p.toc) }));
      m.steps.forEach((s) => steps.push({ ...s, id: pre + s.id, formula: ren(s.formula), toc: retoc(s.toc) }));
      m.toc.boxes.forEach((b) => boxes.push({ ...b, id: pre + b.id, model: m.id }));
      m.toc.links.forEach((k) => links.push({ ...k, id: pre + k.id, from: pre + k.from, to: pre + k.to }));
      const ch = m.channel;
      if (ch) (channels[ch.id] ||= { base: ch.base, heads: [], benefits: [] }).heads.push(pre + m.headline);
      for (let s of m.streams) {
        s = { ...s, step: pre + s.step };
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
      id: "package", title: "Package: " + models.map((m) => m.title).join(" + "),
      plain: "All options run together, with overlap counted once.",
      toc_ref: null, toc: { boxes, links }, channel: null, parameters: params, steps, streams,
      headline: "package__headline", settings: models[0].settings, members: models.map((m) => m.id),
    };
  }

  function report(model, draws = 2000, seed = 20261219) {
    const values = evaluate(model), torn = tornado(model, "npsv");
    return { evaluate: values, appraise: appraise(model, values), waterfall: waterfall(model), tornado: torn,
      simulate: simulate(model, draws, seed), switching: torn.slice(0, 3).map((r) => switching(model, r.id)) };
  }

  // ------------------------------------------------------------ parity with Python
  function compare(a, b, path, out) {
    if (typeof a === "number" && typeof b === "number") {
      out.checks++;
      if (!(Math.abs(a - b) <= 1e-9 * Math.max(Math.abs(a), Math.abs(b), 1e-300))) out.failures.push(`${path}: python ${a}, js ${b}`);
    } else if (Array.isArray(a) && Array.isArray(b) && a.length === b.length) {
      // rows with ids match by id, so a near-tie in sort order is not a failure
      const key = (x, i) => (x && typeof x === "object" && "id" in x ? x.id : i);
      const bi = new Map(b.map((x, i) => [key(x, i), x]));
      a.forEach((x, i) => compare(x, bi.get(key(x, i)), `${path}[${key(x, i)}]`, out));
    } else if (a && b && typeof a === "object" && typeof b === "object") {
      const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
      for (const k of keys) compare(a[k], b[k], `${path}.${k}`, out);
    } else if (a !== b) {
      out.checks++;
      out.failures.push(`${path}: python ${JSON.stringify(a)}, js ${JSON.stringify(b)}`);
    }
    return out;
  }

  function selfCheck(golden) {
    const out = { checks: 0, failures: [] };
    const all = [...golden.models, pkg(golden.models)];
    for (const m of all) compare(golden.results[m.id], report(m, golden.draws, golden.seed), m.id, out);
    return out;
  }

  return { FormulaError, parse, namesIn, calc, evaluate, appraise, metric, waterfall, tornado, mulberry32,
    triangular, pct, simulate, switching, package: pkg, report, selfCheck };
})();

if (typeof module !== "undefined") {
  module.exports = VfM;
  if (require.main === module) {
    const golden = JSON.parse(require("fs").readFileSync(require("path").join(__dirname, "golden.json"), "utf8"));
    const r = VfM.selfCheck(golden);
    console.log(`Matches Python engine: ${r.checks - r.failures.length}/${r.checks} checks`);
    r.failures.slice(0, 20).forEach((f) => console.log("  " + f));
    process.exit(r.failures.length ? 1 : 0);
  }
}
