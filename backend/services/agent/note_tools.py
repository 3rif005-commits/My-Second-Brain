"""The workspace chat changes the open note, block by block.

docs/NOTE_EDITING_DIAGNOSIS.md, plan docs/plans/2026-11-28-note-ops.md. Before
this the chat could only write its answer for the student to Insert (replace the
whole note or append at its end), and it could not see the note it sat beside.

The browser sends an outline of the open note with each request (fresh from the
editor, never the database copy). These tools address its blocks by id. Nothing
here writes the database: a valid operation becomes a `note_op` event that the
browser applies in the open editor as a proposal the student keeps or undoes.

Content comes in the skills' dialect (HTML with `$…$` maths, Mermaid, callout
divs) and goes through the skills' converter, so it lands the way a worksheet
answer does. A live block's code is passed as is, never inside HTML or Markdown,
where escaping and `*` broke it (live 2026-11-28). Everything is checked before
it is sent; a problem goes back to the model so it fixes it in the same turn.
"""
from __future__ import annotations

import html as _html
import json
import re
from dataclasses import dataclass, field
from typing import Any

NAMES = {"note.insert", "note.replace", "note.delete", "note.insert_live"}

#: Outline lines the model sees at most; the rest is folded.
OUTLINE_LINES = 220
SHORT = 8

_KIND_WORDS = ("flowchart", "graph", "sequenceDiagram", "classDiagram", "stateDiagram",
               "stateDiagram-v2", "erDiagram", "gantt", "pie", "mindmap", "timeline",
               "journey", "quadrantChart", "gitGraph", "xychart-beta", "sankey-beta", "block-beta")
_MERMAID_START = re.compile(r"^\s*(" + "|".join(re.escape(k) for k in _KIND_WORDS) + r")\b")
_LIVE_PAGE = re.compile(r"<(script|style|canvas|svg|div|button|input)\b", re.I)


class NoteOpError(Exception):
    """Told to the model: what to fix before the change can be proposed."""


@dataclass
class NoteTurn:
    """The open note as the browser sent it: [{id, depth, type, text}], page order."""
    note_id: str
    outline: list[dict] = field(default_factory=list)

    def ids(self) -> list[str]:
        return [str(b.get("id")) for b in self.outline if b.get("id")]

    def resolve(self, ref: Any, *, allow_ends: bool = False) -> str:
        """A block id from what the model wrote: the full id, its first characters,
        or the outline's `[ab12cd34]` copied whole."""
        r = str(ref or "").strip().strip("[]`'\" ").lower()
        if allow_ends and r in ("start", "end", "top", "bottom"):
            return {"top": "start", "bottom": "end"}.get(r, r)
        if not r:
            raise NoteOpError("Give a block id from the note's outline"
                              + (', or "start" / "end".' if allow_ends else "."))
        ids = self.ids()
        exact = [i for i in ids if i.lower() == r]
        if exact:
            return exact[0]
        hits = [i for i in ids if len(r) >= 4 and i.lower().startswith(r)]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise NoteOpError(f"No block {r} in the open note. Use an id from the outline.")
        raise NoteOpError(f"{r} matches several blocks; give more of the id.")

    def label(self, block_id: str) -> str:
        """How a block is named to the student: its type and first words."""
        b = next((x for x in self.outline if x.get("id") == block_id), None)
        if not b:
            return "the note"
        text = re.sub(r"\s+", " ", str(b.get("text") or "")).strip()
        return f"{_TYPE_NAMES.get(b.get('type'), b.get('type') or 'block')}" + (
            f" “{text[:48]}{'…' if len(text) > 48 else ''}”" if text else "")


_TYPE_NAMES = {"heading": "heading", "paragraph": "paragraph", "table": "table",
               "interactive": "live block", "math": "formula", "callout": "callout",
               "codeBlock": "code", "bulletListItem": "list item",
               "numberedListItem": "list item", "toggleListItem": "toggle", "image": "image"}


def render_outline(turn: NoteTurn) -> str:
    """The outline as the model reads it: `[id] type: first words`, indented by depth."""
    if not turn.outline:
        return "(the note is empty)"
    lines = []
    for b in turn.outline[:OUTLINE_LINES]:
        bid = str(b.get("id") or "")[:SHORT]
        depth = int(b.get("depth") or 0)
        kind = str(b.get("type") or "block")
        if kind == "heading":
            kind = f"h{b.get('level') or 2}"
        text = re.sub(r"\s+", " ", str(b.get("text") or "")).strip()[:110]
        lines.append(f"{'  ' * min(depth, 6)}[{bid}] {kind}" + (f": {text}" if text else ""))
    rest = len(turn.outline) - OUTLINE_LINES
    if rest > 0:
        lines.append(f"[… {rest} more blocks not shown …]")
    return "\n".join(lines)


NOTICE = """
CHANGING THE OPEN NOTE. The note beside you is outlined at the end of the user's
message, one block per line: [id] type: first words. To change it, use the note tools
— never ask the student to paste or insert something you could place yourself:
- note.insert(after, html): new blocks after a block id ("start" / "end" for the ends);
- note.replace(id, html): one block rewritten (a heading takes the section under it);
- note.delete(id);
- note.insert_live(after | replace, kind, code, title): a diagram (kind "mermaid": Mermaid
  source) or a live page (kind "html": a self-contained HTML/CSS/JS page — a graph, a
  simulation, a calculator). Pass the code as is.
The html is this app's: <h2>–<h4>, <p>, lists, <table>, <blockquote>, maths as $…$ (inline)
or $$…$$ (own line), callouts <div data-type="callout" data-callout-type="TIP|NOTE|IMPORTANT|
WARNING|CAUTION|FORMULA|EXAM">…</div>, toggles <details><summary>…</summary>…</details>,
colours <span data-style-type="textColor" data-value="red">…</span>. No <script> or <style>
there — a page goes through note.insert_live.
Each change is shown to the student, who keeps or undoes it: make one change per call, in
the place the student means, and say in one line what you changed.
""".strip()


SCHEMAS: list[dict] = [
    {"name": "note.insert",
     "description": "Add blocks to the open note after a block (its id from the outline), or "
                    "at \"start\" / \"end\". The student keeps or undoes the change.",
     "input_schema": {"type": "object", "properties": {
         "after": {"type": "string", "description": "block id from the outline, or start / end"},
         "html": {"type": "string", "description": "the new blocks, in this app's HTML"}},
         "required": ["after", "html"]}},
    {"name": "note.replace",
     "description": "Rewrite one block of the open note (a heading: the heading itself).",
     "input_schema": {"type": "object", "properties": {
         "id": {"type": "string"}, "html": {"type": "string"}}, "required": ["id", "html"]}},
    {"name": "note.delete",
     "description": "Remove one block from the open note.",
     "input_schema": {"type": "object", "properties": {"id": {"type": "string"}},
                      "required": ["id"]}},
    {"name": "note.insert_live",
     "description": "Put a diagram (Mermaid) or a live HTML page (graph, simulation, "
                    "calculator) in the open note, after a block or in place of one.",
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["mermaid", "html"]},
         "code": {"type": "string", "description": "the Mermaid source or the whole page, as is"},
         "title": {"type": "string"},
         "after": {"type": "string", "description": "block id, start or end"},
         "replace": {"type": "string", "description": "block id to replace instead"}},
         "required": ["kind", "code"]}},
]


# ── checking and converting ─────────────────────────────────────────────────

_FENCE = re.compile(r"^\s*```[a-z0-9-]*\s*\n([\s\S]*?)\n?```\s*$", re.I)
_SCRIPT = re.compile(r"<(script|style|iframe)\b", re.I)
_TEXT_DOLLARS = re.compile(r"(?<!\\)\$[^$<>\n]{1,200}\$")


def _unfence(text: str) -> str:
    m = _FENCE.match(text or "")
    return m.group(1) if m else (text or "")


def convert(raw: str) -> str:
    """The skills' dialect → the editor's HTML (formulas, diagrams), checked."""
    from services.workspace import skill_html
    src = _unfence(raw).strip()
    if not src:
        raise NoteOpError("The html is empty.")
    if _SCRIPT.search(src):
        raise NoteOpError("No <script>, <style> or <iframe> in note html: a live page goes "
                          "through note.insert_live with kind \"html\".")
    if "<" not in src:
        src = "".join(f"<p>{_html.escape(p.strip(), quote=False)}</p>"
                      for p in re.split(r"\n\s*\n", src) if p.strip())
    out = skill_html.inline_math(skill_html.diagrams(skill_html._EMBED_ATTR.sub("", src)))
    left = _TEXT_DOLLARS.findall(re.sub(r"<[^>]+>", " ", re.sub(
        r'<span[^>]*data-inline-content-type="inlineMath"[^>]*>.*?</span>', " ", out, flags=re.S)))
    if left:
        raise NoteOpError(f"These formulas would show as text: {', '.join(left[:3])}. "
                          "Write valid LaTeX between single $…$.")
    return out


def live_block(kind: str, code: str, title: str) -> str:
    """A diagram or a live page as the editor's block, inside the envelope the
    editor reads (data-sb-blocks), its code untouched."""
    code = _unfence(code).strip()
    if kind == "mermaid":
        if not _MERMAID_START.match(code):
            raise NoteOpError("Mermaid source must start with its diagram keyword "
                              "(flowchart LR, sequenceDiagram, …).")
    elif kind == "html":
        if not _LIVE_PAGE.search(code):
            raise NoteOpError("A live page needs its markup: elements, a <style> or a <script>.")
    else:
        raise NoteOpError('kind is "mermaid" or "html".')
    block = {"type": "interactive", "props": {
        "title": (title or ("Diagram" if kind == "mermaid" else "Interactive")).strip()[:80],
        "html": code, "view": "preview"}}
    return f'<div data-sb-blocks="{_html.escape(json.dumps([block]), quote=True)}"></div>'


# ── the tools ───────────────────────────────────────────────────────────────

def execute(tool: str, args: dict, turn: NoteTurn) -> tuple[dict, dict]:
    """→ (what the model is told, the operation for the browser)."""
    if tool == "note.delete":
        bid = turn.resolve(args.get("id"))
        op = {"action": "delete", "target": bid}
        what = f"remove the {turn.label(bid)}"
    elif tool == "note.replace":
        bid = turn.resolve(args.get("id"))
        op = {"action": "replace", "target": bid, "html": convert(args.get("html") or "")}
        what = f"rewrite the {turn.label(bid)}"
    elif tool == "note.insert":
        after = turn.resolve(args.get("after"), allow_ends=True)
        op = {"action": "insert", "after": after, "html": convert(args.get("html") or "")}
        what = _where(turn, after, "add blocks")
    elif tool == "note.insert_live":
        block = live_block(str(args.get("kind") or ""), str(args.get("code") or ""),
                           str(args.get("title") or ""))
        if args.get("replace"):
            bid = turn.resolve(args.get("replace"))
            op = {"action": "replace", "target": bid, "html": block}
            what = f"replace the {turn.label(bid)} with a live block"
        else:
            after = turn.resolve(args.get("after") or "end", allow_ends=True)
            op = {"action": "insert", "after": after, "html": block}
            what = _where(turn, after, "add a live block")
    else:
        raise NoteOpError(f"Unknown note tool {tool}.")
    op["note_id"] = turn.note_id
    op["summary"] = what[0].upper() + what[1:]
    return ({"proposed": what, "status": "shown to the student, who keeps or undoes it"}, op)


def _where(turn: NoteTurn, after: str, verb: str) -> str:
    if after == "start":
        return f"{verb} at the top of the note"
    if after == "end":
        return f"{verb} at the end of the note"
    return f"{verb} after the {turn.label(after)}"


# ── the open note's worksheet plan (services/workspace/units.py) ─────────────
#
# Live 2026-11-28: "let's continue on exo 2" was solved in the chat — from cut
# excerpts, with a guessed coefficient, none of the worksheet's checks — while
# the note held a plan with that exercise waiting. The chat hands it over now:
# the note writes it with the worksheet solver (its rules, checks, repair pass).

SOLVE_TOOL = {
    "name": "worksheet.solve",
    "description": "Solve (or redo) one exercise or part of the open note's worksheet, in the "
                   "note, with the worksheet solver and its checks. Use it whenever the student "
                   "asks to solve, continue, finish or redo an exercise — never solve it in the chat.",
    "input_schema": {"type": "object", "properties": {
        "part": {"type": "string", "description": "the exercise or part: its key from the plan "
                                                  "(\"2\", \"2.3\") or its label (\"Exercise 2\")"},
        "note": {"type": "string", "description": "optional: what the student wants different, "
                                                  "in their words (for a redo)"}},
        "required": ["part"]},
}

_LEAD = re.compile(r"^(?:exercise|exercice|exo|ex|question|q|part|problem)\.?\s*", re.I)


@dataclass
class WorksheetTurn:
    """The open note's plan rows (key, label, title, state), page order."""
    note_id: str
    rows: list[dict] = field(default_factory=list)

    def units(self) -> list[dict]:
        return [r for r in self.rows if r.get("key") not in ("", "revision", "overview", None)]

    def resolve(self, ref: Any) -> dict:
        r = str(ref or "").strip()
        units = self.units()
        by_key = {u["key"]: u for u in units}
        if r in by_key:
            return by_key[r]
        bare = _LEAD.sub("", r).strip().rstrip(".")
        num = re.match(r"^0*(\d+)(?:[.\s]*\(?([a-z])\)?)?$", bare, re.I)
        if num:
            ex = next((u for u in units if u.get("parent_key") == "" and _number(u) == int(num.group(1))), None)
            if ex and num.group(2):            # "2 (c)" → the exercise's third part
                kids = [u for u in units if u.get("parent_key") == ex["key"]]
                i = ord(num.group(2).lower()) - 97
                if 0 <= i < len(kids):
                    return kids[i]
            if ex:
                return ex
        low = r.lower()
        hits = [u for u in units if low and low in f"{u.get('label', '')} {u.get('title', '')}".lower()]
        if len(hits) == 1:
            return hits[0]
        raise NoteOpError(f"No part “{r}” in the plan. The plan's parts: "
                          + ", ".join(f"{u['key']} {u.get('title', '')[:30]}" for u in units
                                      if u.get("parent_key") == "")[:400]
                          + ". To add an exercise the plan lacks, run the solve-worksheet job.")


def _number(u: dict) -> int | None:
    m = re.search(r"\d+", f"{u.get('label') or ''} {u.get('title') or ''}")
    return int(m.group(0)) if m else None


def render_plan(w: WorksheetTurn) -> str:
    lines = []
    for u in w.units():
        depth = 0 if u.get("parent_key") == "" else 1
        state = {"planned": "not solved", "written": "written", "checked": "checked by the student",
                 "flagged": "written, something to look at"}.get(u.get("state"), u.get("state") or "")
        lines.append(f"{'  ' * depth}{u['key']}: {u.get('title') or u.get('label') or ''} — {state}")
    return "\n".join(lines[:120])


WORKSHEET_NOTICE = """
THE OPEN NOTE HAS A WORKSHEET PLAN (in <worksheet_plan> with the user's message). To solve,
continue, finish or redo an exercise or part, call worksheet.solve — the note writes it with
the worksheet's rules and checks. NEVER solve a plan's exercise in the chat; say in one line
that it is being written in the note. For an exercise the plan lacks, run the solve-worksheet
job, which adds it to the plan.
""".strip()


def solve_op(args: dict, w: WorksheetTurn) -> tuple[dict, dict]:
    u = w.resolve(args.get("part"))
    note = str(args.get("note") or "").strip()[:500]
    redo = u.get("state") not in ("planned", None)
    what = f"{'rewrite' if redo else 'write'} {u.get('title') or u['key']} in the note"
    return ({"started": what, "status": "the note is writing it with the worksheet solver; "
             "its answer and checks appear there"},
            {"note_id": w.note_id, "key": u["key"], "note": note, "redo": redo,
             "summary": what[0].upper() + what[1:]})
