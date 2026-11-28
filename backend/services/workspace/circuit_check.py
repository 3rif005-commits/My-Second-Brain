"""Is a Mermaid logic circuit the function the question asked for? No model, exact.

Live 2026-11-28 (ESD 2 Tutorial 3): asked "I think the diagram is wrong, can
you check it", the diagram's AI turned a right PLA diagram into a wrong one —
F1 = x1x2 instead of x1, F2 = x3 instead of x1x2 + x3, and a box labelled
"AND: x2x3" wired to x2 only. Nothing checked a drawing; only answer bands were.

A circuit drawn as a Mermaid flowchart is read as a graph: input nodes (a
variable: x₁, A, x̄₂), gate nodes (a label with AND / OR / NOT / NAND / NOR /
XOR / XNOR), and output nodes (a function name: F₁, F2, Y). Each output is
turned into an expression in logic_check's syntax and compared with the
question's function on every input.

Only what parses is checked; anything else is skipped, never flagged.
"""
from __future__ import annotations

import re
import unicodedata

from services.workspace import logic_check

_ID = r"[A-Za-z_][\w-]*"
# A node as written in an edge or alone: id, then an optional shape with its label.
_NODE = re.compile(
    rf"({_ID})\s*(\(\(\s*(.*?)\s*\)\)|\[\[\s*(.*?)\s*\]\]|\[\(\s*(.*?)\s*\)\]|\(\[\s*(.*?)\s*\]\)"
    rf"|\[\s*(.*?)\s*\]|\(\s*(.*?)\s*\)|\{{\s*(.*?)\s*\}}|>\s*(.*?)\s*\])?(?::::{_ID})?")
_ARROW = re.compile(r"\s*(?:-->|---|==>|-\.->|--[^->]*-->)\s*(?:\|[^|]*\|\s*)?")
_GATE = re.compile(r"\b(XNOR|NAND|NOR|XOR|AND|OR|NOT|BUF)\b")
_FUNCTION = re.compile(r"^([A-Z])(\d*)$")
_LABEL_TERM = re.compile(r"\b(?:AND|NAND)\b\s*[:\-]?\s*(.+)$", re.I)


def _norm(label: str) -> str:
    """'x₁' → 'x1', 'F₁' → 'F1', quotes and markup dropped; bars kept as combining marks."""
    t = unicodedata.normalize("NFKC", label or "")
    t = re.sub(r"<[^>]+>", "", t).strip().strip('"').strip()
    return t


def _variable(label: str) -> tuple[str, bool] | None:
    """An input node's label → (name, negated), or None when it isn't one variable."""
    t = _norm(label)
    neg = False
    plain = logic_check._plain(t).replace(" ", "")
    if plain.endswith("'"):
        neg, plain = True, plain[:-1]
    if plain.startswith("(") and plain.endswith(")"):
        plain = plain[1:-1]
    if plain.endswith("'"):
        neg, plain = not neg, plain[:-1]
    return (plain, neg) if re.fullmatch(r"[A-Za-z]\d*", plain) else None


def parse(code: str) -> tuple[dict[str, str], dict[str, list[str]]] | None:
    """Mermaid flowchart → ({node id: label}, {node id: [input node ids]}), or None."""
    lines = [ln.strip() for ln in (code or "").splitlines()]
    if not lines or not re.match(r"^(flowchart|graph)\b", lines[0]):
        return None
    labels: dict[str, str] = {}
    inputs: dict[str, list[str]] = {}
    for line in lines[1:]:
        if not line or line.startswith(("%%", "classDef", "class ", "style ", "linkStyle", "subgraph",
                                         "end", "direction", "click ")):
            continue
        for stmt in line.split(";"):
            parts = [p for p in _ARROW.split(stmt.strip()) if p.strip()]
            ids = []
            for part in parts:
                # "A & B --> C": several nodes on one side
                side = []
                for piece in part.split("&"):
                    m = _NODE.match(piece.strip())
                    if not m:
                        return None
                    nid = m.group(1)
                    label = next((g for g in m.groups()[2:] if g is not None), None)
                    if label is not None:
                        labels[nid] = label
                    labels.setdefault(nid, nid)
                    side.append(nid)
                ids.append(side)
            for left, right in zip(ids, ids[1:]):
                for r in right:
                    for l_ in left:
                        if l_ not in inputs.setdefault(r, []):
                            inputs[r].append(l_)
    return (labels, inputs) if labels else None


def circuit_functions(code: str) -> tuple[dict[str, str], list[str]] | None:
    """{output name: expression} the circuit computes, and wiring problems
    (a gate whose label names a product it isn't wired for). None when the
    drawing is not a circuit this can read."""
    parsed = parse(code)
    if not parsed:
        return None
    labels, inputs = parsed
    problems: list[str] = []
    memo: dict[str, str | None] = {}

    def expr(nid: str, seen: frozenset = frozenset()) -> str | None:
        if nid in memo:
            return memo[nid]
        if nid in seen:
            return None                                        # a loop: not combinational
        label = _norm(labels.get(nid, nid))
        ins = inputs.get(nid, [])
        if not ins:
            var = _variable(label)
            out = None if var is None else (f"({var[0]})'" if var[1] else var[0])
            memo[nid] = out
            return out
        subs = [expr(i, seen | {nid}) for i in ins]
        if any(s is None for s in subs):
            memo[nid] = None
            return None
        gate = _GATE.search(label.upper())
        kind = gate.group(1) if gate else ("BUF" if len(subs) == 1 else None)
        wrapped = [f"({s})" for s in subs]
        if kind in ("AND", "NAND"):
            out = "".join(wrapped)
        elif kind in ("OR", "NOR"):
            out = " + ".join(wrapped)
        elif kind in ("NOT",) and len(subs) == 1:
            out = f"({subs[0]})'"
        elif kind == "BUF" and len(subs) == 1:
            out = subs[0]
        elif kind in ("XOR", "XNOR") and len(subs) == 2:
            a, b = wrapped
            out = f"{a}({b})' + ({a})'{b}"
        else:
            out = None
        if out is not None and kind in ("NAND", "NOR", "XNOR"):
            out = f"({out})'"
        memo[nid] = out
        return out

    # Wiring the label promises: "AND: x₁x₂" must be fed by exactly x₁ and x₂.
    for nid, label in labels.items():
        m = _LABEL_TERM.search(_norm(label))
        ins = inputs.get(nid, [])
        if not m or not ins or not all(not inputs.get(i) for i in ins):
            continue
        named = logic_check._variables(m.group(1))
        wired = [v[0] for i in ins if (v := _variable(labels.get(i, i)))]
        if named and len(wired) == len(ins) and sorted(set(wired)) != named:
            problems.append(f"the gate \"{_norm(label)}\" is wired to {', '.join(sorted(set(wired)))} only"
                            if set(wired) < set(named) else
                            f"the gate \"{_norm(label)}\" is wired to {', '.join(sorted(set(wired)))}")

    outputs: dict[str, str] = {}
    for nid, label in labels.items():
        if not inputs.get(nid):
            continue
        name = _norm(label)
        gate_label = _GATE.search(name.upper())
        # "F₁" as its own node, or the last gate's "OR: F₁"
        cand = re.sub(r"^(?:OR|AND|NOR|NAND|XOR|XNOR|NOT)\s*[:\-]\s*", "", name) if gate_label else name
        m = _FUNCTION.match(cand.replace("_", ""))
        if not m:
            continue
        e = expr(nid)
        if e is None:
            return None
        fname = m.group(1) + m.group(2)
        # The OR gate and the F node after it are one output: keep the last.
        outputs[fname] = e
    return (outputs, problems) if outputs else None


def check(question: str, code: str) -> dict | None:
    """Compare a circuit with the question's functions.

    Returns None when either can't be read; otherwise {"ok", "lines": [what is
    wrong, for the student and the model], "computed": {name: expr},
    "right": {name: simplest correct form}}."""
    refs = logic_check.reference_functions(question)
    got = circuit_functions(code)
    if not refs or not got:
        return None
    outputs, problems = got
    lines = list(problems)
    right: dict[str, str] = {}
    compared = 0
    for name, ref in refs.items():
        e = outputs.get(name)
        if e is None:
            if len(refs) > 1:
                lines.append(f"{name} has no output in the drawing")
            continue
        bad = logic_check.wrong_inputs(ref, e)
        if bad is None:
            continue
        compared += 1
        simplest = logic_check.simplest(ref, e)
        if simplest:
            right[name] = simplest
        if bad:
            shown = ", ".join(map(str, bad[:6])) + ("…" if len(bad) > 6 else "")
            lines.append(f"{name} as drawn computes {logic_check.simplest({'names': _names(ref, e), 'ones': _ones(e, _names(ref, e)), 'dc': set()}) or e}"
                         f" — wrong for minterm{'s' if len(bad) > 1 else ''} {shown}"
                         + (f"; it should be {name} = {simplest}" if simplest else ""))
    if not compared:
        return None
    return {"ok": not lines, "lines": lines, "computed": outputs, "right": right}


def _names(ref: dict, e: str) -> list[str]:
    return ref["names"] if "names" in ref else logic_check._variables(ref["expr"], e)


def _ones(e: str, names: list[str]) -> set[int]:
    import itertools
    f = logic_check.evaluate(e, names)
    if f is None:
        return set()
    return {i for i, bits in enumerate(itertools.product([False, True], repeat=len(names)))
            if f(dict(zip(names, bits)))}
