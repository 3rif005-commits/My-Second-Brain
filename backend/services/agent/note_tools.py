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

    def index(self, block_id: str) -> int:
        return next(i for i, b in enumerate(self.outline) if str(b.get("id")) == block_id)

    def depth(self, i: int) -> int:
        return int(self.outline[i].get("depth") or 0)

    def under(self, i: int) -> int:
        """How many blocks are nested under outline line i (its children, theirs…)."""
        d, n = self.depth(i), 0
        for b in self.outline[i + 1:]:
            if int(b.get("depth") or 0) <= d:
                break
            n += 1
        return n

    def run(self, first: str, last: str) -> tuple[list[str], int]:
        """Blocks `first` to `last` at one level, in page order → (their ids, how many
        blocks go with them, nested ones included). Live 2026-11-29: 49 blocks of a
        failed attempt took one call each, ten a turn, one Keep/Undo each."""
        a, b = self.index(first), self.index(last)
        if b < a:
            raise NoteOpError("`through` must come after `id` in the note.")
        d = self.depth(a)
        if self.depth(b) != d:
            raise NoteOpError("`id` and `through` must be at the same level (same indentation "
                              "in the outline).")
        if any(self.depth(k) < d for k in range(a, b + 1)):
            raise NoteOpError("`id` and `through` are in different sections; delete each "
                              "section's run separately, or the section's heading.")
        ids = [str(self.outline[k]["id"]) for k in range(a, b + 1) if self.depth(k) == d]
        return ids, (b - a + 1) + self.under(b)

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


def _line(b: dict) -> str:
    bid = str(b.get("id") or "")[:SHORT]
    depth = int(b.get("depth") or 0)
    kind = str(b.get("type") or "block")
    if kind == "heading":
        kind = f"h{b.get('level') or 2}"
    text = re.sub(r"\s+", " ", str(b.get("text") or "")).strip()[:110]
    return f"{'  ' * min(depth, 6)}[{bid}] {kind}" + (f": {text}" if text else "")


def _runs(outline: list[dict]) -> list[list[int]]:
    """The outline's non-heading lines, in runs between headings."""
    runs: list[list[int]] = []
    cur: list[int] = []
    for i, b in enumerate(outline):
        if b.get("type") == "heading":
            if cur:
                runs.append(cur)
            cur = []
        else:
            cur.append(i)
    if cur:
        runs.append(cur)
    return runs


def render_outline(turn: NoteTurn, budget: int = OUTLINE_LINES) -> str:
    """The outline as the model reads it: `[id] type: first words`, indented by depth.

    Over the budget, every heading still shows and each run of other blocks keeps
    its first lines; the rest of the run folds into one line naming its first and
    last ids — so the end of a long note is never just cut off (live 2026-11-29:
    the answer key was past line 220 and invisible), and a folded run can still be
    deleted in one call (`through`)."""
    out = turn.outline
    if not out:
        return "(the note is empty)"
    if len(out) <= budget:
        return "\n".join(_line(b) for b in out)
    runs = _runs(out)
    heads = len(out) - sum(len(r) for r in runs)
    keep = 0
    for k in range(12, -1, -1):
        if heads + sum(min(len(r), k) + (len(r) > k) for r in runs) <= budget:
            keep = k
            break
    shown: dict[int, str] = {}
    for r in runs:
        for i in r[:keep]:
            shown[i] = _line(out[i])
        hidden = r[keep:]
        if hidden:
            first, last = out[hidden[0]], out[hidden[-1]]
            pad = "  " * min(int(first.get("depth") or 0), 6)
            shown[hidden[0]] = (f"{pad}[… {len(hidden)} blocks folded: [{str(first.get('id'))[:SHORT]}]"
                                f" … [{str(last.get('id'))[:SHORT]}] …]")
            for i in hidden[1:]:
                shown[i] = ""
    lines = [(_line(b) if b.get("type") == "heading" else shown.get(i, ""))
             for i, b in enumerate(out)]
    return "\n".join(x for x in lines if x)


NOTICE = """
CHANGING THE OPEN NOTE. The note beside you is outlined at the end of the user's
message, one block per line: [id] type: first words. INDENTATION IS NESTING: a heading
holds its section as children, so the lines indented under it are that section. To
change the note, use the note tools — never ask the student to paste or insert
something you could place yourself:
- note.insert(after, html): new blocks right after a block, at that block's level
  ("start" / "end" for the ends of the note). After a section's heading = after the
  whole section; after a line inside a section = inside that section. A new section
  of its own goes after the previous section's heading, not after its last line;
- note.replace(id, html): one block rewritten — a heading is replaced WITH its section;
- note.delete(id, through?): one block — a heading goes WITH its whole section; with
  `through`, every block from id to through (same level, page order) in ONE call;
- a line "[… 12 blocks folded: [id1] … [id2] …]" stands for blocks not shown: their
  ids work, and id1 … id2 can be deleted with through;
- note.insert_live(after | replace, kind, code, title): a diagram (kind "mermaid": Mermaid
  source) or a live page (kind "html": a self-contained HTML/CSS/JS page — a graph, a
  simulation, a calculator). Pass the code as is. ONLY when the student wants something
  that runs or that they can click in the note.
The html is this app's: <h2>–<h4>, <p>, lists, <table>, <blockquote>, maths as $…$ (inline)
or $$…$$ (own line), callouts <div data-type="callout" data-callout-type="TIP|NOTE|IMPORTANT|
WARNING|CAUTION|FORMULA|EXAM">…</div>, toggles <details><summary>…</summary>…</details>,
colours <span data-style-type="textColor" data-value="red">…</span>, inline code <code>…</code>,
and CODE BLOCKS <pre><code class="language-python">…</code></pre> (any language: python, js,
html, css, sql, c, java, bash…). Code the student asks to write, read, learn or copy — HTML
included ("write the HTML for a form") — is a code block through note.insert, never a live
page: the student sees and copies the code. Write the code as is inside the code block (or as
a ```lang fence); it is kept exactly. No <script> or <style> outside a code block.
Each change is shown to the student, who keeps or undoes it: make one change per call, in
the place the student means, and say in one line what you changed — only what a tool
result in this turn shows. Nothing changes without a tool call: never write that you
inserted, removed or drew something you did not call a tool for.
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
     "description": "Rewrite one block of the open note. A heading is replaced together with "
                    "the section nested under it.",
     "input_schema": {"type": "object", "properties": {
         "id": {"type": "string"}, "html": {"type": "string"}}, "required": ["id", "html"]}},
    {"name": "note.delete",
     "description": "Remove a block from the open note (a heading: with its whole section). "
                    "With `through`, remove every block from `id` to `through` — same level, "
                    "page order — in one change.",
     "input_schema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "the first (or only) block to remove"},
         "through": {"type": "string", "description": "optional: the last block of the run, "
                                                      "at the same level as id"}},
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


# Code blocks (live 2026-12-01: "write the code" came out as paragraphs or as a
# live page). A ```lang fence anywhere in the html becomes <pre><code>; markup
# inside a code block is escaped, so a code sample's <script> or <div> stays text
# to read instead of being rejected (which sent the model to note.insert_live)
# or parsed away by the editor.
_MD_CODE = re.compile(r"^[ \t]*```[ \t]*([\w+#.-]*)[^\n]*\n([\s\S]*?)\n?[ \t]*```[ \t]*$", re.M)
_PRE = re.compile(r"(<pre\b[^>]*>\s*<code\b[^>]*>)([\s\S]*?)(</code>\s*</pre>)", re.I)
_APP_HTML = re.compile(r"\s*<(h[1-6]|p|ul|ol|table|blockquote|details|pre|div\s+data-type)\b", re.I)
_PAGE_BITS = re.compile(r"<(script|style|!doctype|html|head|body|form|button|input)\b", re.I)


def _unwrap(raw: str) -> str:
    """The whole html wrapped in one ```html fence is the model quoting its
    answer: unwrap it — unless what is inside is code to show (a page, a
    script), which becomes a code block."""
    m = _FENCE.match(raw or "")
    if not m:
        return raw or ""
    lang = re.match(r"\s*```\s*([\w+#.-]*)", raw).group(1).lower()
    inner = m.group(1)
    if lang in ("", "html") and _APP_HTML.match(inner) and not _PAGE_BITS.search(inner):
        return inner
    return raw


def _code_blocks(src: str) -> str:
    def fence(m: re.Match) -> str:
        lang = (m.group(1) or "text").lower()
        if lang == "mermaid":       # skill_html.diagrams draws it
            return f'<pre><code class="language-mermaid">{_html.escape(m.group(2), quote=False)}</code></pre>'
        return f'<pre><code class="language-{lang}">{_html.escape(m.group(2), quote=False)}</code></pre>'

    def escape_inside(m: re.Match) -> str:
        body = m.group(2)
        if "<" in body:             # raw markup: written as is by the model
            body = body.replace("<", "&lt;").replace(">", "&gt;")
        return m.group(1) + body + m.group(3)

    return _PRE.sub(escape_inside, _MD_CODE.sub(fence, src))


def convert(raw: str) -> str:
    """The skills' dialect → the editor's HTML (formulas, diagrams), checked."""
    from services.workspace import skill_html
    src = _code_blocks(_unwrap(raw)).strip()
    if not src:
        raise NoteOpError("The html is empty.")
    if _SCRIPT.search(_PRE.sub(" ", src)):
        raise NoteOpError("No <script>, <style> or <iframe> in note html: a live page goes "
                          "through note.insert_live with kind \"html\".")
    if "<" not in src:
        src = "".join(f"<p>{_html.escape(p.strip(), quote=False)}</p>"
                      for p in re.split(r"\n\s*\n", src) if p.strip())
    out = skill_html.inline_math(skill_html.diagrams(skill_html._EMBED_ATTR.sub("", src)))
    left = _TEXT_DOLLARS.findall(re.sub(r"<[^>]+>", " ", re.sub(
        r'<span[^>]*data-inline-content-type="inlineMath"[^>]*>.*?</span>', " ",
        _PRE.sub(" ", out), flags=re.S)))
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

_HEADING = re.compile(r"<h[1-4][^>]*>(.*?)</h[1-4]>", re.I | re.S)
_EXERCISE_TITLE = re.compile(r"^\s*(?:exercise|exercice|exo)\s*0*(\d+)\s*(?:[·:.\-–—(]|$)", re.I)


def _no_hand_written_exercise(html: str, worksheet: "WorksheetTurn | None") -> None:
    """A worksheet exercise is written by the worksheet solver, never by hand.
    Live 2026-11-29: the job had just handed Exercise 3 to the note's solver,
    and the chat wrote it as well with note.insert — two Exercise 3s, the
    chat's with the wrong method, nested inside Exercise 2."""
    if worksheet is None:
        return
    for m in _HEADING.finditer(html or ""):
        title = _html.unescape(re.sub(r"<[^>]+>", "", m.group(1)))
        num = _EXERCISE_TITLE.match(title)
        if not num:
            continue
        n = int(num.group(1))
        ex = next((u for u in worksheet.units()
                   if u.get("parent_key") == "" and _number(u) == n), None)
        if ex:
            raise NoteOpError(f"Exercise {n} is in the worksheet plan (part \"{ex['key']}\"): it "
                              "is written with worksheet.solve, never with note.insert. Call "
                              f"worksheet.solve with part \"{ex['key']}\".")
        raise NoteOpError(f"Exercise {n} is not in the worksheet plan yet. Run the solve-worksheet "
                          f"job (focus \"Exercise {n}\") to add it, then worksheet.solve — never "
                          "write a worksheet exercise yourself.")


def execute(tool: str, args: dict, turn: NoteTurn,
            worksheet: "WorksheetTurn | None" = None) -> tuple[dict, dict]:
    """→ (what the model is told, the operation for the browser)."""
    if tool == "note.delete":
        bid = turn.resolve(args.get("id"))
        if args.get("through") not in (None, ""):
            last = turn.resolve(args.get("through"))
            ids, total = turn.run(bid, last)
            op = {"action": "delete", "target": bid, "through": last}
            what = (f"remove {total} block{'s' if total != 1 else ''}, from the {turn.label(bid)} "
                    f"to the {turn.label(last)}")
        else:
            op = {"action": "delete", "target": bid}
            n = turn.under(turn.index(bid))
            what = f"remove the {turn.label(bid)}" + (
                f" and the {n} block{'s' if n != 1 else ''} under it" if n else "")
    elif tool == "note.replace":
        bid = turn.resolve(args.get("id"))
        _no_hand_written_exercise(args.get("html") or "", worksheet)
        op = {"action": "replace", "target": bid, "html": convert(args.get("html") or "")}
        n = turn.under(turn.index(bid))
        what = f"rewrite the {turn.label(bid)}" + (
            f" and the {n} block{'s' if n != 1 else ''} under it" if n else "")
    elif tool == "note.insert":
        after = turn.resolve(args.get("after"), allow_ends=True)
        _no_hand_written_exercise(args.get("html") or "", worksheet)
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

ADD_TOOL = {
    "name": "worksheet.add_question",
    "description": "Add a question the worksheet plan missed (the student points at it, or you find "
                   "it in the sheet): it becomes a part of the plan — under its exercise, or a new "
                   "exercise — and its outline goes into the note, ready to solve. The same as the "
                   "sheet's \"Add as a question\".",
    "input_schema": {"type": "object", "properties": {
        "passage": {"type": "string", "description": "the question's words, exactly as the sheet "
                                                     "writes them (from search_source)"},
        "page": {"type": "integer", "description": "its page in the sheet, if known"}},
        "required": ["passage"]},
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


def render_plan(w: WorksheetTurn, present: set[str] | None = None) -> str:
    """The plan, one part per line. `present`: the open note's block ids — a part
    marked written whose heading is gone says so (live 2026-11-29: Exercise 01
    (d) and (e) vanished from the note while the plan still said written)."""
    lines = []
    for u in w.units():
        depth = 0 if u.get("parent_key") == "" else 1
        state = {"planned": "not solved", "written": "written", "checked": "checked by the student",
                 "flagged": "written, something to look at"}.get(u.get("state"), u.get("state") or "")
        if (present is not None and u.get("state") not in ("planned", None)
                and u.get("block_id") and str(u["block_id"]) not in present):
            state += " — but it is NO LONGER IN THE NOTE (removed)"
        lines.append(f"{'  ' * depth}{u['key']}: {u.get('title') or u.get('label') or ''} — {state}")
    return "\n".join(lines[:120])


WORKSHEET_NOTICE = """
THE OPEN NOTE HAS A WORKSHEET PLAN (in <worksheet_plan> with the user's message). To solve,
continue, finish or redo an exercise or part, call worksheet.solve — the note writes it with
the worksheet's rules and checks. NEVER solve a plan's exercise in the chat; say in one line
that it is being written in the note. For an exercise the plan lacks, run the solve-worksheet
job, which adds it to the plan — then call worksheet.solve for it in the same turn. For ONE
question the plan missed, call worksheet.add_question with the sheet's words, then worksheet.solve.
A part the plan marks NO LONGER IN THE NOTE is written back by worksheet.solve too: the note puts
its heading back first. Never write
a worksheet exercise yourself with note.insert, even when the outline doesn't show it yet: the
note may still be writing it.
""".strip()


def solve_op(args: dict, w: WorksheetTurn) -> tuple[dict, dict]:
    u = w.resolve(args.get("part"))
    note = str(args.get("note") or "").strip()[:500]
    redo = u.get("state") not in ("planned", None)
    what = f"{'rewrite' if redo else 'write'} {u.get('title') or u['key']} in the note"
    # "Done" while the solver was still writing (live 2026-11-30): the reply has
    # to say it is under way, not finished — the status line shows when it is.
    return ({"started": what, "status": "STARTED, NOT FINISHED: the note is writing it now with "
             "the worksheet solver (about a minute); its answer and checks appear there",
             "tell_the_student": "say it is being written now and shows in the note in a "
             "moment — never 'done' or 'written', it isn't yet"},
            {"note_id": w.note_id, "key": u["key"], "note": note, "redo": redo,
             "summary": what[0].upper() + what[1:]})
