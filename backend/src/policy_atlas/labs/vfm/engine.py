"""Cost-benefit model engine: a theory of change (ToC) with numbers.

A cost-benefit model is a JSON dict holding parameters, steps (formulas over parameters
and earlier steps) and money streams; ``models/`` holds three examples and
``appraisal.json`` the shared discounting settings. Every function here is a pure
function of the model dict, so the same model always gives the same numbers.
The random draws use a small generator (``mulberry32``) that a browser copy of
this engine can reproduce bit for bit. Standard library only.
"""

from __future__ import annotations

import ast
import json
import math
import re
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent

#: A cost-benefit model, as JSON.
Model = dict[str, Any]

# ---------------------------------------------------------------- formulas

FUNCS: dict[str, tuple[int, int | None, Callable[..., float]]] = {
    "min": (2, None, min),
    "max": (2, None, max),
    "abs": (1, 1, abs),
    "exp": (1, 1, math.exp),
    "log": (1, 1, math.log),
    "sqrt": (1, 1, math.sqrt),
    "clip": (3, 3, lambda x, lo, hi: max(lo, min(hi, x))),
}
_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a**b,
}
_ALLOWED = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.Call,
    ast.USub,
    ast.UAdd,
    *_OPS,
)


class FormulaError(ValueError):
    """A formula breaks the grammar or cannot be evaluated."""


@cache
def parse(text: str) -> ast.Expression:
    """Parse ``text`` and reject anything outside the formula grammar.

    Args:
        text: formula such as ``"cohort * (1 - deadweight)"``.

    Returns:
        The checked syntax tree.

    Raises:
        FormulaError: on a syntax error or any disallowed construct.
    """
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"cannot read {text!r}: {exc.msg}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise FormulaError(f"{type(node).__name__} is not allowed in {text!r}")
        if isinstance(node, ast.Constant) and type(node.value) not in (int, float):
            raise FormulaError(f"only numbers are allowed as constants in {text!r}")
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else None
            if name not in FUNCS or node.keywords:
                raise FormulaError(f"only {sorted(FUNCS)} may be called in {text!r}")
            lo, hi, _ = FUNCS[name]
            if len(node.args) < lo or (hi is not None and len(node.args) > hi):
                raise FormulaError(f"{name} has the wrong number of arguments in {text!r}")
    return tree


def names_in(text: str) -> set[str]:
    """Names a formula reads (function names excluded)."""
    calls = {id(n.func) for n in ast.walk(parse(text)) if isinstance(n, ast.Call)}
    return {n.id for n in ast.walk(parse(text)) if isinstance(n, ast.Name) and id(n) not in calls}


def calc(text: str, env: dict[str, float]) -> float:
    """Evaluate a formula against ``env``.

    Raises:
        FormulaError: unknown name, or a result that is not a finite number.
    """

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)  # type: ignore[arg-type]  # parse allows numbers only
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise FormulaError(f"unknown name {node.id!r} in {text!r}")
            return env[node.id]
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand)
            out = -v if isinstance(node.op, ast.USub) else v
        elif isinstance(node, ast.BinOp):
            try:
                out = _OPS[type(node.op)](ev(node.left), ev(node.right))
            except (ZeroDivisionError, OverflowError) as exc:
                raise FormulaError(f"{exc} in {text!r}") from exc
        else:  # Call, checked by parse
            assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            try:
                out = FUNCS[node.func.id][2](*[ev(a) for a in node.args])
            except ValueError as exc:
                raise FormulaError(f"{exc} in {text!r}") from exc
        if not isinstance(out, float) or not math.isfinite(out):
            raise FormulaError(f"result is not a finite number in {text!r}")
        return out

    return ev(parse(text))


# ---------------------------------------------------------------- model


def load_model(path: str | Path, settings_path: Path = HERE / "appraisal.json") -> Model:
    """Read a model file and fill ``settings`` from the shared appraisal file.

    Settings in the model win over the shared ones.
    """
    model: Model = json.loads(Path(path).read_text())
    shared = json.loads(Path(settings_path).read_text())
    model["settings"] = {**shared, **model.get("settings", {})}
    return model


def check(model: Model) -> list[str]:
    """Return a list of problems with a model (empty when it is fine)."""
    problems: list[str] = []
    seen: set[str] = set()
    boxes = {b["id"] for b in model["toc"]["boxes"]}
    links = {k["id"] for k in model["toc"]["links"]}
    for k in model["toc"]["links"]:
        if k["from"] not in boxes or k["to"] not in boxes:
            problems.append(f"link {k['id']} joins a missing box")

    def toc_ok(where: str, ref: dict[str, str] | None) -> None:
        if ref and not (ref.get("box") in boxes or ref.get("link") in links):
            problems.append(f"{where}: toc points at a missing box or link")

    for p in model["parameters"]:
        if p["id"] in seen:
            problems.append(f"duplicate id {p['id']}")
        seen.add(p["id"])
        if not p["low"] <= p["value"] <= p["high"]:
            problems.append(f"{p['id']}: value outside low..high")
        if p["evidence"] == "sourced" and not (p.get("source") or {}).get("quote"):
            problems.append(f"{p['id']}: sourced but no quote")
        if p["evidence"] == "assumed" and not p.get("assumption"):
            problems.append(f"{p['id']}: assumed but no reason")
        toc_ok(p["id"], p.get("toc"))
    for s in model["steps"]:
        try:
            missing = names_in(s["formula"]) - seen
        except FormulaError as exc:
            problems.append(f"{s['id']}: {exc}")
            missing = set()
        if missing:
            problems.append(f"{s['id']}: uses {sorted(missing)} before they exist")
        if s["id"] in seen:
            problems.append(f"duplicate id {s['id']}")
        seen.add(s["id"])
        toc_ok(s["id"], s.get("toc"))
    for st in model["streams"]:
        if st["step"] not in seen:
            problems.append(f"stream uses unknown step {st['step']}")
    if model["headline"] not in seen:
        problems.append("headline is not a step")
    return problems


def evaluate(model: Model, overrides: dict[str, float] | None = None) -> dict[str, float]:
    """Every parameter and step value, central values unless overridden."""
    overrides = overrides or {}
    env = {p["id"]: float(overrides.get(p["id"], p["value"])) for p in model["parameters"]}
    for s in model["steps"]:
        env[s["id"]] = calc(s["formula"], env)
    return env


def discount_factors(settings: dict[str, Any]) -> list[float]:
    """Discount factor for each appraisal year; year 0 is 1, then compounding."""
    sched = settings["discount"]["schedule"]
    dfs = [1.0]
    for t in range(1, settings["appraisal_years"]):
        rate = next(
            (r["rate"] for r in sched if r["from_year"] <= t <= r["to_year"]), sched[-1]["rate"]
        )
        dfs.append(dfs[-1] / (1 + rate))
    return dfs


def appraise(model: Model, values: dict[str, float]) -> dict[str, Any]:
    """Yearly streams, present values (PV), NPSV and BCR.

    NPSV (net present social value) = PV benefits - PV costs. BCR (benefit-cost ratio)
    = PV benefits / PV costs, None when costs are zero. Health benefits are uprated by
    ``health_uprating`` a year before discounting.
    """
    st = model["settings"]
    years = st["appraisal_years"]
    dfs = discount_factors(st)
    up = st["health_uprating"]["rate"]
    rows = [{"year": t, "df": dfs[t], "cost": 0.0, "benefit": 0.0} for t in range(years)]
    pv = {"cost": 0.0, "benefit": 0.0}
    by_who: dict[str, dict[str, float]] = {}
    for s in model["streams"]:
        last = s["start_year"] if s["profile"] == "one_off" else min(s["end_year"], years - 1)
        for t in range(s["start_year"], min(last, years - 1) + 1):
            amount = values[s["step"]]
            if s.get("health"):
                amount *= (1 + up) ** t
            rows[t][s["type"]] += amount
            pv[s["type"]] += amount * dfs[t]
            who = by_who.setdefault(s["who"], {"cost": 0.0, "benefit": 0.0})
            who[s["type"]] += amount * dfs[t]
    return {
        "years": rows,
        "pv_costs": pv["cost"],
        "pv_benefits": pv["benefit"],
        "npsv": pv["benefit"] - pv["cost"],
        "bcr": pv["benefit"] / pv["cost"] if pv["cost"] else None,
        "by_who": by_who,
    }


def metric(model: Model, overrides: dict[str, float], name: str) -> Any:
    """One headline number: ``npsv``, ``bcr`` or ``headline``."""
    values = evaluate(model, overrides)
    return values[model["headline"]] if name == "headline" else appraise(model, values)[name]


def _neutral(p: dict[str, Any]) -> float:
    return float(p.get("neutral", 1.0 if p["kind"] == "delivery" else 0.0))


def waterfall(model: Model) -> list[dict[str, Any]]:
    """Headline outcome from "in full" to "likely".

    Starts with every delivery and additionality parameter at its neutral value, then
    switches each to its central value in model order, cumulatively.
    """
    factors = [p for p in model["parameters"] if p["kind"] in ("delivery", "additionality")]
    over = {p["id"]: _neutral(p) for p in factors}
    out = [{"id": None, "label": "In full", "value": metric(model, over, "headline")}]
    for p in factors:
        del over[p["id"]]
        out.append({"id": p["id"], "label": p["label"], "value": metric(model, over, "headline")})
    return out


def tornado(model: Model, metric_name: str = "npsv") -> list[dict[str, Any]]:
    """Metric with each parameter at low and at high, others central; biggest swing first."""
    rows = []
    for p in model["parameters"]:
        lo = metric(model, {p["id"]: p["low"]}, metric_name)
        hi = metric(model, {p["id"]: p["high"]}, metric_name)
        rows.append({"id": p["id"], "low": lo, "high": hi, "swing": abs(hi - lo)})
    return sorted(rows, key=lambda r: -r["swing"])


def mulberry32(seed: int) -> Callable[[], float]:
    """Tiny 32-bit random generator, bit-identical to the JS version."""
    state = seed & 0xFFFFFFFF

    def nxt() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = ((state ^ (state >> 15)) * (state | 1)) & 0xFFFFFFFF
        t = ((t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF) ^ t
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    return nxt


def triangular(u: float, a: float, m: float, b: float) -> float:
    """Inverse cumulative distribution of the triangular(low a, mode m, high b)."""
    if b == a:
        return a
    if u < (m - a) / (b - a):
        return a + math.sqrt(u * (b - a) * (m - a))
    return b - math.sqrt((1 - u) * (b - a) * (b - m))


def pct(xs: list[float], p: float) -> float:
    """Percentile ``p`` (0..1) of ``xs`` by linear interpolation."""
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    f = math.floor(k)
    c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def simulate(model: Model, draws: int = 2000, seed: int = 20261219) -> dict[str, Any]:
    """Monte Carlo ranges: each non-choice parameter drawn triangular(low, value, high).

    Draws are independent. Design choices (kind ``choice``) stay at their value.
    """
    rnd = mulberry32(seed)
    uncertain = [p for p in model["parameters"] if p["kind"] != "choice"]
    npsv, bcr, head = [], [], []
    for _ in range(draws):
        over = {p["id"]: triangular(rnd(), p["low"], p["value"], p["high"]) for p in uncertain}
        values = evaluate(model, over)
        a = appraise(model, values)
        npsv.append(a["npsv"])
        head.append(values[model["headline"]])
        if a["bcr"] is not None:
            bcr.append(a["bcr"])
    summ: dict[str, Any] = {
        k: {f"p{q}": pct(xs, q / 100) for q in (10, 50, 90)}
        for k, xs in (("npsv", npsv), ("bcr", bcr), ("headline", head))
        if xs
    }
    summ["share_positive"] = sum(x > 0 for x in npsv) / draws
    summ["draws"] = draws
    return summ


def switching(model: Model, param_id: str) -> dict[str, Any]:
    """Value of one parameter at which NPSV = 0, by bisection over [0, 10 x high]."""
    p = next(p for p in model["parameters"] if p["id"] == param_id)
    lo, hi = 0.0, 10 * p["high"] if p["high"] > 0 else 1.0

    def f(x: float) -> float:
        return float(metric(model, {param_id: x}, "npsv"))

    flo, fhi = f(lo), f(hi)
    if flo == 0:
        return {"id": param_id, "value": lo}
    if (flo > 0) == (fhi > 0):
        return {"id": param_id, "value": None}
    for _ in range(100):
        mid = (lo + hi) / 2
        fm = f(mid)
        if (fm > 0) == (flo > 0):
            lo, flo = mid, fm
        else:
            hi = mid
    return {"id": param_id, "value": (lo + hi) / 2}


# ---------------------------------------------------------------- packages

_NAME = re.compile(r"\b[A-Za-z_]\w*")


def package(models: list[Model]) -> Model:
    """Combine options into one model that every function above can run.

    Ids get a ``<model id>__`` prefix. Costs simply add. Options sharing a ``channel``
    combine on a shrinking pool: combined = base * (1 - prod(1 - e_i / base)), so no child
    is counted twice, and each option's benefit streams are scaled by
    combined / sum of individual effects.
    """
    # ponytail: multiplicative overlap only; add sourced interaction factors when needed
    params: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    streams: list[dict[str, Any]] = []
    boxes: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []
    channels: dict[str, dict[str, Any]] = {}
    for m in models:
        pre = m["id"] + "__"
        ids = {p["id"] for p in m["parameters"]} | {s["id"] for s in m["steps"]}

        def ren(f: str, pre: str = pre, ids: set[str] = ids) -> str:
            return _NAME.sub(lambda g: pre + g[0] if g[0] in ids else g[0], f)

        def retoc(ref: dict[str, str] | None, pre: str = pre) -> dict[str, str] | None:
            return {k: pre + v for k, v in ref.items()} if ref else None

        params += [
            {**p, "id": pre + p["id"], "model": m["id"], "toc": retoc(p.get("toc"))}
            for p in m["parameters"]
        ]
        steps += [
            {**s, "id": pre + s["id"], "formula": ren(s["formula"]), "toc": retoc(s.get("toc"))}
            for s in m["steps"]
        ]
        boxes += [{**b, "id": pre + b["id"], "model": m["id"]} for b in m["toc"]["boxes"]]
        links += [
            {**k, "id": pre + k["id"], "from": pre + k["from"], "to": pre + k["to"]}
            for k in m["toc"]["links"]
        ]
        ch = m.get("channel")
        if ch:
            channels.setdefault(ch["id"], {"base": ch["base"], "heads": [], "benefits": []})
            channels[ch["id"]]["heads"].append(pre + m["headline"])
        for s in m["streams"]:
            s = {**s, "step": pre + s["step"]}
            if ch and s["type"] == "benefit":
                channels[ch["id"]]["benefits"].append(s)
            else:
                streams.append(s)
    heads = [m["id"] + "__" + m["headline"] for m in models if not m.get("channel")]
    for cid, c in channels.items():
        b = repr(float(c["base"]))
        pool = " * ".join(f"(1 - clip({h} / {b}, 0, 1))" for h in c["heads"])
        steps += [
            {
                "id": f"{cid}__combined",
                "label": "Combined effect, each child counted once",
                "formula": f"{b} * (1 - {pool})",
                "unit": "children",
                "toc": None,
            },
            {
                "id": f"{cid}__sum",
                "label": "Sum of the options' effects on their own",
                "formula": " + ".join(c["heads"]),
                "unit": "children",
                "toc": None,
            },
            {
                "id": f"{cid}__overlap",
                "label": "Share of the summed effect left after overlap",
                "formula": f"{cid}__combined / max({cid}__sum, 0.000000001)",
                "unit": "share",
                "toc": None,
            },
        ]
        for s in c["benefits"]:
            steps.append(
                {
                    "id": s["step"] + "__in_package",
                    "label": "Benefit after overlap",
                    "formula": f"{s['step']} * {cid}__overlap",
                    "unit": "£",
                    "toc": None,
                }
            )
            streams.append({**s, "step": s["step"] + "__in_package"})
        heads.append(f"{cid}__combined")
    steps.append(
        {
            "id": "package__headline",
            "label": "Package outcome",
            "formula": " + ".join(heads),
            "unit": "children",
            "toc": None,
        }
    )
    return {
        "id": "package",
        "title": "Package: " + " + ".join(m["title"] for m in models),
        "plain": "All options run together, with overlap counted once.",
        "toc_ref": None,
        "toc": {"boxes": boxes, "links": links},
        "channel": None,
        "parameters": params,
        "steps": steps,
        "streams": streams,
        "headline": "package__headline",
        "settings": models[0]["settings"],
        "members": [m["id"] for m in models],
    }


def report(model: Model, draws: int = 2000, seed: int = 20261219) -> dict[str, Any]:
    """Everything the explorer shows for one model, at central values."""
    values = evaluate(model)
    torn = tornado(model, "npsv")
    return {
        "evaluate": values,
        "appraise": appraise(model, values),
        "waterfall": waterfall(model),
        "tornado": torn,
        "simulate": simulate(model, draws, seed),
        "switching": [switching(model, r["id"]) for r in torn[:3]],
    }
