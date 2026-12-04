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

NAMES = {"note.insert", "note.replace", "note.delete", "note.insert_live",
         "note.read", "note.move", "note.undo",
         # A page that changes blocks in place (note_edit.py).
         "note.format", "note.text", "note.table", "note.wrap", "note.page"}
#: Need a page that answers (client_calls): a page loaded before 2026-12-02 can't.
ACK_ONLY = {"note.read", "note.move", "note.undo"}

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


def _near(a: str, b: str) -> bool:
    """One edit apart (a letter changed, missing or too many; two swapped)."""
    if abs(len(a) - len(b)) > 1:
        return False
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    x, y = a[i:], b[i:]
    return x[1:] == y[1:] or x[1:] == y or x == y[1:] or (x[:2] == y[:2][::-1] and x[2:] == y[2:])


@dataclass
class NoteTurn:
    """The open note as the browser sent it: [{id, depth, type, text}], page order."""
    note_id: str
    outline: list[dict] = field(default_factory=list)
    #: The page answers each change (services/agent/client_calls.py).
    acks: bool = False
    #: What the source tools made this turn: token → its record, for html that uses it.
    inserts: dict[str, dict] = field(default_factory=dict)
    #: Tokens put straight into the note (so the reply needn't carry them).
    placed: set[str] = field(default_factory=set)
    guide: "GuideTurn | None" = None
    #: What the page can apply: 2 = blocks changed in place (note_edit.py).
    version: int = 0
    #: This request, so one undo takes back all it changed.
    turn_id: str = ""
    title: str = ""
    #: {ids, text?, cursor?}: what the student has selected, where their cursor is.
    selection: dict = field(default_factory=dict)
    #: The chat's changes since the page was opened: [{id, what, undone}].
    changes: list[dict] = field(default_factory=list)
    #: The student's message, to check a choice against their own words.
    asked: str = ""
    #: What "last table" named the first time in this turn: it stays that one.
    pinned: dict[str, str] = field(default_factory=dict)
    #: Ids of blocks that were in the note earlier in this turn.
    was: set[str] = field(default_factory=set)
    #: note.undo was called in this turn (asked to take back, it comes before any other change).
    undid: bool = False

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
        if not hits and len(r) > 8 and re.fullmatch(r"[0-9a-f-]+", r):
            # A short id with characters after it ("cdda33ce7c").
            hits = [i for i in ids if i.lower().startswith(r[:8])]
        if not hits and 6 <= len(r) <= 10 and re.fullmatch(r"[0-9a-f]+", r) and not any(i.lower().startswith(r[:8]) for i in self.was):
            # One character lost, added or mistaken ("27f2279" for 27fa2279), and no other id near it.
            hits = [i for i in ids if _near(r, i.lower()[:8])]
            if len(hits) > 1:
                hits = []
        if len(hits) == 1:
            return hits[0]
        if not hits:
            if any(i.lower().startswith(r) for i in self.was if len(r) >= 4):
                raise NoteOpError(f"Block {r} is no longer in the note: a change above took it out. Nothing is left to do about it.")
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


_KINDS = {"bulletListItem": "bullet", "numberedListItem": "numbered", "checkListItem": "todo",
          "toggleListItem": "toggle", "codeBlock": "code", "interactive": "live",
          "math": "formula", "checkpoint": "source pill"}


def _line(b: dict, width: int = 110) -> str:
    bid = str(b.get("id") or "")[:SHORT]
    depth = int(b.get("depth") or 0)
    pad = "  " * min(depth, 6)
    if b.get("empty"):
        return f"{pad}[{bid}] empty line"
    kind = _KINDS.get(str(b.get("type")), str(b.get("type") or "block"))
    if b.get("type") == "heading":
        kind = f"h{b.get('level') or 2}"
    # What it is made of, as the student sees it: a callout's kind, a toggle, a
    # colour, a code block's language ("it should be a toggle, like the others" had
    # no answer in the outline, live 2026-12-02).
    if b.get("kind"):
        kind += f" {b['kind']}"
    if b.get("icon"):
        kind += f" {b['icon']}"
    if b.get("toggle"):
        kind += " toggle"
    if b.get("type") == "checkListItem" and b.get("checked") is not None:
        kind += " ☑" if b["checked"] else " ☐"
    if b.get("color"):
        kind += f" {b['color']}"
    if b.get("bg"):
        kind += f" bg-{b['bg']}"
    if b.get("align"):
        kind += f" {b['align']}"
    if b.get("width"):
        kind += f" width {b['width']}%"
    text = str(b.get("text") or "")
    text = text.replace("\n", " ⏎ ") if b.get("type") == "codeBlock" else text
    text = re.sub(r"\s+", " ", text).strip()
    text = text[:width] + ("…" if len(text) > width else "")
    return f"{pad}[{bid}] {kind}" + (f": {text}" if text else "")


#: A note short enough to show whole: what it says can be changed without reading it.
WHOLE_NOTE = 9_000


def _width(outline: list[dict]) -> int:
    return 1500 if sum(len(str(b.get("text") or "")) for b in outline) <= WHOLE_NOTE else 110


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


#: A note the page changes in place: more lines, and what a request names always shows.
LONG_LINES = 380
_NAMED = ({"callout", "table", "image", "codeBlock", "math", "interactive", "columnList", "video", "audio", "file", "database",
           "button", "quote", "toggleListItem"},
          {"callout", "table", "image", "codeBlock", "math", "interactive", "columnList", "video", "audio", "file", "database"},
          {"table", "image", "interactive"}, set())


def _folded(turn: NoteTurn, budget: int) -> str:
    """A long note: its titles, tables, boxes, pictures, code… each on a line; runs of the
    rest keep their first lines and fold into one that says what is in it."""
    out = turn.outline

    def segments(named: set[str]) -> list[list[int]]:
        segs: list[list[int]] = [[]]
        for i, b in enumerate(out):
            if b.get("type") == "heading" or b.get("type") in named:
                segs.append([])
            else:
                segs[-1].append(i)
        return [s for s in segs if s]

    def shows(seg: list[int], k: int) -> int:
        return len(seg) if len(seg) <= k + 1 else k

    best = None
    for named in _NAMED:
        segs = segments(named)
        fixed = len(out) - sum(len(s) for s in segs)
        for k in (8, 5, 3, 2, 1, 0):
            n = fixed + sum(shows(s, k) + (shows(s, k) < len(s)) for s in segs)
            if best is None or n < best[0]:
                best = (n, segs, k)
            if n <= budget:
                best = (n, segs, k)
                break
        if best[0] <= budget:
            break
    _, segs, k = best
    hide: dict[int, str] = {}
    for s in segs:
        rest = s[shows(s, k):]
        if not rest:
            continue
        count: dict[str, int] = {}
        for i in rest:
            kind = _KINDS.get(str(out[i].get("type")), str(out[i].get("type") or "block"))
            count[kind] = count.get(kind, 0) + 1
        what = ", ".join(f"{c} {kind}{'s' if c > 1 else ''}" for kind, c in count.items())
        pad = "  " * min(int(out[rest[0]].get("depth") or 0), 6)
        ends = f"[{str(out[rest[0]].get('id'))[:SHORT]}] … [{str(out[rest[-1]].get('id'))[:SHORT]}]"
        hide.update({i: "" for i in rest})
        hide[rest[0]] = f"{pad}[… {len(rest)} blocks folded: {ends}: {what} …]"
    lines = []
    for i, b in enumerate(out):
        line = hide[i] if i in hide else _line(b, 110 if b.get("type") in ("heading", "table") else 70)
        if i not in hide and b.get("type") == "callout" and i + 1 in hide and hide[i + 1]:
            line += f": {str(out[i + 1].get('text') or '')[:60]}"
        lines.append(line)
    return "\n".join(x for x in lines if x)


def render_outline(turn: NoteTurn, budget: int = OUTLINE_LINES) -> str:
    """The outline, and what the student's "first", "second", "last" stand for in it."""
    if turn.version < 2 or budget != OUTLINE_LINES:
        return _outline(turn, budget)
    from services.agent import note_edit
    counted = note_edit.counted_lines(turn)
    return _outline(turn, budget) + (f"\n{counted}" if counted else "")


def _outline(turn: NoteTurn, budget: int = OUTLINE_LINES) -> str:
    """The outline as the model reads it: `[id] type: first words`, indented by depth.

    Over the budget, every heading still shows and each run of other blocks keeps
    its first lines; the rest of the run folds into one line naming its first and
    last ids — so the end of a long note is never just cut off (live 2026-11-29:
    the answer key was past line 220 and invisible), and a folded run can still be
    deleted in one call (`through`)."""
    out = turn.outline
    if not out:
        return "(the note is empty)"
    wide = _width(out)
    if len(out) <= budget:
        return "\n".join(_line(b, wide if b.get("type") != "table" else max(wide, 640)) for b in out)
    if turn.version >= 2 and budget == OUTLINE_LINES:
        return _folded(turn, LONG_LINES)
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
message, one block per line: [id] type: first words. INDENTATION IS NESTING: lines
indented under a block are inside it (a toggle's or heading's section). To change the
note, use the note tools. The student never has to click, paste or insert anything:
everything happens through you, in this chat.
- note.read(id, through?): a block's or section's full html, as it is now, in the form you
  write. Read before you change how something looks, and before you explain what is wrong in
  the note. To make one part look like another, read the good one and copy its markup. In it
  <div data-keep="ab12cd34">…</div> stands for a block you can't write (a picture, a live
  block, a source pill): leave it, or put it elsewhere, and that very block stays;
- a picture of the note that shows nothing is marked "image BLANK" or "image DOES NOT LOAD" in
  the outline; the others are fine, whatever the source's own crops look like. Put the right
  figure in its place (workspace.find_elements, workspace.look_at, then workspace.insert_figure
  with `replace`), or delete it when the source has none;
- note.insert(after, html): new blocks right after a block, at that block's level
  ("start" / "end" for the ends of the note). After a nested section's heading = after the
  whole section; after a line inside a section = inside that section;
- note.replace(id, html, through?): blocks rewritten — with `through`, every block from id
  to through in ONE call; a heading is replaced WITH what is nested under it;
- note.delete(id, through?): one block, or every block from id to through (same level);
- note.move(id, after, through?): blocks moved elsewhere, kept exactly as they are;
- note.undo(steps?): takes back your last change(s), in this message or an earlier one;
- a line "[… 12 blocks folded: [id1] … [id2] …]" stands for blocks not shown: their ids work;
- note.insert_live(after | replace, kind, code, title): a diagram (kind "mermaid": Mermaid
  source) or a live page (kind "html": a self-contained HTML/CSS/JS page — a graph, a
  simulation, a calculator). Pass the code as is. ONLY when the student wants something
  that runs or that they can click in the note.
The html is this app's: <h2>–<h6>, <p>, lists, <table>, quotes <blockquote>, maths as $…$
(inline) or $$…$$ (own line), callouts <div data-type="callout" data-callout-type="TIP|NOTE|
IMPORTANT|WARNING|CAUTION|FORMULA|EXAM|OVERVIEW"><p>…</p></div> (its icon comes by itself),
toggles <details><summary>…</summary>…</details> (a toggle HEADING: <details><summary><h5>…</h5>
</summary>…</details>) — what is in the box or the toggle goes INSIDE its tag —, text colour
<span data-style-type="textColor" data-value="red">…</span> (or backgroundColor: a highlight), inline code <code>…</code>, and
CODE BLOCKS <pre><code class="language-python">…</code></pre> (any language). Code the student
asks to write, read, learn or copy — HTML included — is a code block through note.insert,
written whole, never a live page. A [[src:…]] token alone in a <p> becomes the real quote,
figure, table or formula there. No source markers like [2] in the note.
HOW TO WORK:
- Do everything the student asked in this one message, change after change, then answer. Never
  stop to ask them to say "continue", and don't ask permission for what they asked for.
- Each change is applied at once and its result tells you what the note holds now, with the new
  blocks' ids: use those ids next. "NOT DONE" means the note did not change: fix it and try
  again, or tell the student it was not done and why.
- Nothing changes without a tool call. Never write that you changed something a tool result in
  this message doesn't show. When the student says something is wrong or missing, look
  (note.read, the sources) before you answer, and never make up a cause.
- Change only what they asked about; keep the rest of a block you rewrite.
""".strip()


_ID = {"type": "string", "description": "a block id from the outline"}
_THROUGH = {"type": "string", "description": "optional: the last block of the run, at the same "
                                             "level as id"}

SCHEMAS: list[dict] = [
    {"name": "note.read",
     "description": "Read part of the open note in full, as html (its formats, callouts, toggles, "
                    "colours included): one block with what is nested under it, a heading's whole "
                    "section, or every block from id to through.",
     "input_schema": {"type": "object", "properties": {"id": _ID, "through": _THROUGH},
                      "required": ["id"]}},
    {"name": "note.insert",
     "description": "Add blocks to the open note after a block (its id from the outline), or "
                    "at \"start\" / \"end\".",
     "input_schema": {"type": "object", "properties": {
         "after": {"type": "string", "description": "block id from the outline, or start / end"},
         "html": {"type": "string", "description": "the new blocks, in this app's HTML"}},
         "required": ["after", "html"]}},
    {"name": "note.replace",
     "description": "Rewrite one block of the open note (a heading: with ALL that is nested under it; "
                    "to change one line of a section, give that line's own id), or with `through` "
                    "every block from id to through.",
     "input_schema": {"type": "object", "properties": {
         "id": _ID, "html": {"type": "string", "description": "the new blocks, in this app's HTML"},
         "through": _THROUGH,
         "shorten": {"type": "boolean", "description": "true only when the student asked for this "
                                                       "part to be cut down or summarised"}},
         "required": ["id", "html"]}},
    {"name": "note.delete",
     "description": "Remove a block from the open note (with what is nested under it), or with "
                    "`through` every block from id to through, in one change.",
     "input_schema": {"type": "object", "properties": {"id": _ID, "through": _THROUGH},
                      "required": ["id"]}},
    {"name": "note.move",
     "description": "Move a block (or a run of blocks) of the open note to another place, unchanged.",
     "input_schema": {"type": "object", "properties": {
         "id": _ID, "through": _THROUGH,
         "after": {"type": "string", "description": "where: the block to put it after, or start / end"}},
         "required": ["id", "after"]}},
    {"name": "note.undo",
     "description": "Take back the last change(s) you made to the open note, newest first. Works "
                    "for changes from earlier messages too.",
     "input_schema": {"type": "object", "properties": {
         "steps": {"type": "integer", "description": "how many changes to take back (default 1)"}}}},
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


def notice(turn: NoteTurn) -> str:
    if turn.version >= 2:
        from services.agent import note_edit
        return note_edit.NOTICE
    return NOTICE


def around(turn: NoteTurn) -> str:
    """Besides the outline: the note's title, what is selected, what the chat changed."""
    if turn.version < 2:
        return ""
    from services.agent import note_edit
    return note_edit.context(turn)


def schemas(turn: NoteTurn) -> list[dict]:
    if turn.version >= 2:
        from services.agent import note_edit
        return note_edit.SCHEMAS
    return [t for t in SCHEMAS if turn.acks or t["name"] not in ACK_ONLY]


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


#: The chat's own [n] markers, after a word's space or punctuation: they mean something
#: in a reply, nothing in the note (live 2026-12-02: "for this process. [4]").
_CITE = re.compile(r"(?:[ \t\u00a0]+|(?<=[.,;:!?)]))(?:\[\d{1,2}\])+(?=[\s.,;:)<]|$)")
_KEEP = re.compile(r"<pre\b[^>]*>[\s\S]*?</pre>|<code\b[^>]*>[\s\S]*?</code>|\$\$[\s\S]*?\$\$|\$[^$\n]+\$", re.I)


def _no_citations(src: str) -> str:
    out, pos = [], 0
    for m in _KEEP.finditer(src):
        out += [_CITE.sub("", src[pos:m.start()]), m.group(0)]
        pos = m.end()
    return "".join(out) + _CITE.sub("", src[pos:])


def convert(raw: str) -> str:
    """The skills' dialect → the editor's HTML (formulas, diagrams), checked."""
    from services.workspace import skill_html
    src = _code_blocks(_unwrap(raw)).strip()
    if not src:
        raise NoteOpError("The html is empty.")
    if _SCRIPT.search(_PRE.sub(" ", src)):
        raise NoteOpError("No <script>, <style> or <iframe> in note html: a live page goes "
                          "through note.insert_live with kind \"html\".")
    _no_empty_boxes(src)
    if "<" not in src:
        src = "".join(f"<p>{_html.escape(p.strip(), quote=False)}</p>"
                      for p in re.split(r"\n\s*\n", src) if p.strip())
    src = _no_citations(src)
    out = skill_html.inline_math(skill_html.diagrams(skill_html._EMBED_ATTR.sub("", src)))
    left = _TEXT_DOLLARS.findall(re.sub(r"<[^>]+>", " ", re.sub(
        r'<span[^>]*data-inline-content-type="inlineMath"[^>]*>.*?</span>', " ",
        _PRE.sub(" ", out), flags=re.S)))
    if left:
        raise NoteOpError(f"These formulas would show as text: {', '.join(left[:3])}. "
                          "Write valid LaTeX between single $…$.")
    return out


_EMPTY_CALLOUT = re.compile(r'<div\b[^>]*data-type="callout"[^>]*>\s*(?:<p>)?\s*[^\w<$]{0,6}\s*(?:</p>)?\s*</div>')
_EMPTY_TOGGLE = re.compile(r"<details\b[^>]*>\s*<summary\b[^>]*>(.*?)</summary>\s*</details>", re.I | re.S)


def _no_empty_boxes(src: str) -> None:
    """A callout or a toggle with nothing in it: what belongs inside was written after
    it (live 2026-12-02: an empty formula box, and its formula below it)."""
    bare = _PRE.sub(" ", src)
    if _EMPTY_CALLOUT.search(bare):
        raise NoteOpError('A callout in this html is empty. Write its content inside it: '
                          '<div data-type="callout" data-callout-type="FORMULA"><p>…</p></div>.')
    m = _EMPTY_TOGGLE.search(bare)
    if m:
        title = re.sub(r"<[^>]+>", "", m.group(1)).strip()[:60]
        raise NoteOpError(f"The toggle “{title}” is empty. Write what it hides inside it, after its "
                          "</summary> and before its </details>.")


#: Blocks the model can't write as html: in html they are <div data-keep="id">.
KEPT_TYPES = {"image": "picture", "video": "video", "audio": "audio", "file": "file",
              "interactive": "live block"}
_BLOCK_TAG = re.compile(r"<(h[1-6]|p|ul|ol|li|table|blockquote|details|pre|div|figure|hr)\b", re.I)


def _same_type(turn: NoteTurn, bid: str, html: str) -> str:
    """Only text given for a block: it stays the kind of block it was (a quote rewritten
    as bare text came out a plain paragraph, live 2026-12-02)."""
    if _BLOCK_TAG.search(html) or TOKEN.search(html):
        return html
    b = turn.outline[turn.index(bid)]
    kind = str(b.get("type"))
    if kind == "quote":
        return f"<blockquote>{html}</blockquote>"
    if kind == "heading":
        h = f"<h{int(b.get('level') or 2)}>{html}</h{int(b.get('level') or 2)}>"
        return h
    if kind == "bulletListItem":
        return f"<ul><li>{html}</li></ul>"
    if kind == "numberedListItem":
        return f"<ol><li>{html}</li></ol>"
    if kind == "checkListItem":
        return f'<ul><li><input type="checkbox"{" checked" if b.get("checked") else ""}>{html}</li></ul>'
    return html


def _keep_special(turn: NoteTurn, bid: str, through: str | None, html: str) -> None:
    """A rewrite never drops a picture or a live block by accident (live 2026-12-02: a
    formula meant to be added replaced the figure under it)."""
    first = turn.index(bid)
    last = turn.index(through) if through else first
    last += turn.under(last)
    if not through and first == last and (TOKEN.search(html) or "data-sb-blocks" in html):
        return                                      # one picture for another
    lost = [b for b in turn.outline[first:last + 1] if b.get("type") in KEPT_TYPES
            and not any(str(b.get("id")).startswith(k) for k in _KEEP_ID.findall(html))]
    if not lost:
        return
    names = ", ".join(f"the {KEPT_TYPES[b['type']]} [{str(b.get('id'))[:SHORT]}]"
                      + (f" “{str(b.get('text'))[:40]}”" if b.get("text") else "") for b in lost[:4])
    keep = " ".join(f'<div data-keep="{str(b.get("id"))[:SHORT]}"></div>' for b in lost[:4])
    raise NoteOpError(f"This would remove {names}. To add something beside it, use note.insert. To "
                      f"rewrite around it, put {keep} in your html where it should stay. To remove "
                      "it, use note.delete.")


def _keep_the_rest(turn: NoteTurn, bid: str, html: str) -> None:
    """A section's heading replaced to change one line of it loses the rest (live
    2026-12-02: "make that definition a quote" rewrote the heading and dropped the five
    blocks after the quote). Less than half of the text: refused, with the lines."""
    at = turn.index(bid)
    n = turn.under(at)
    if n < 2:
        return
    part = turn.outline[at:at + n + 1]
    had = sum(len(str(b.get("text") or "")) for b in part)
    if had < 120 or _text_len(html) >= had * 0.5:
        return
    lines = "\n".join(_line(b) for b in part[:30])
    raise NoteOpError(f"This would replace {turn.label(bid)} AND the {n} blocks under it with much "
                      "less: the rest would be lost. Rewrite only the block that changes, by its own "
                      f"id:\n{lines}\n(When the student asked for this part to be cut down, pass "
                      '"shorten": true.)')


_KEEP_ID = re.compile(r'data-keep="([0-9a-zA-Z-]{4,})"')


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


TOKEN = re.compile(r"\[\[src:[0-9a-f]{6}\]\]")


def _tokens(html: str, turn: NoteTurn) -> list[dict]:
    """The source items this html places: their records, for the page to build."""
    out = []
    wrong = [t for t in re.findall(r"\[\[src:[^\]]{0,60}\]\]", html) if not TOKEN.fullmatch(t)]
    if wrong:
        raise NoteOpError(f"{wrong[0]} is not a token. A token comes from a source tool "
                          "(workspace.insert_figure, insert_table, insert_quote, insert_formula), which can also "
                          "put it in the note itself: `after` a block, or `replace` a block.")
    for tok in dict.fromkeys(TOKEN.findall(html)):
        if not turn.acks:
            raise NoteOpError("Put the [[src:…]] token in your reply, not in the note's html.")
        rec = turn.inserts.get(tok)
        if rec is not None:
            out.append(rec)
        turn.placed.add(tok)
    return out


_PLAIN_TAGS = re.compile(r"<[^>]+>")


def _text_len(html: str) -> int:
    return len(re.sub(r"\s+", " ", _PLAIN_TAGS.sub(" ", html or "")).strip())


def _html_op(turn: NoteTurn, worksheet: "WorksheetTurn | None", raw: str, *,
             at: str | None) -> tuple[str, list[dict]]:
    _no_hand_written_exercise(raw, worksheet)
    if turn.guide is not None:
        _no_hand_written_chapter(raw, turn, at)
    html = convert(raw)
    return html, _tokens(html, turn)


def execute(tool: str, args: dict, turn: NoteTurn,
            worksheet: "WorksheetTurn | None" = None) -> tuple[dict, dict]:
    """→ (what the model is told, the operation for the browser)."""
    if tool in ACK_ONLY and not turn.acks:
        raise NoteOpError("This page is an older version: ask the student to reload it.")
    if turn.version >= 2:
        from services.agent import note_edit
        what, op = note_edit.execute(tool, args, turn, worksheet)
        op = {**op, "note_id": turn.note_id, "turn": turn.turn_id, "summary": what[0].upper() + what[1:]}
        return {"proposed": what, "status": "shown to the student, who keeps or undoes it"}, op
    through = args.get("through") not in (None, "")
    if tool == "note.read":
        bid = turn.resolve(args.get("id"))
        op: dict = {"action": "read", "target": bid}
        if through:
            op["through"] = turn.resolve(args.get("through"))
            turn.run(bid, op["through"])
        what = f"read the {turn.label(bid)}"
    elif tool == "note.undo":
        try:
            steps = max(1, min(20, int(args.get("steps") or 1)))
        except (TypeError, ValueError):
            steps = 1
        op = {"action": "undo", "steps": steps}
        what = "take back the last change" if steps == 1 else f"take back the last {steps} changes"
    elif tool == "note.move":
        bid = turn.resolve(args.get("id"))
        after = turn.resolve(args.get("after"), allow_ends=True)
        op = {"action": "move", "target": bid, "after": after}
        if through:
            op["through"] = turn.resolve(args.get("through"))
            ids, _ = turn.run(bid, op["through"])
        else:
            ids = [bid]
        if after in ids:
            raise NoteOpError("`after` is one of the blocks being moved.")
        what = _where(turn, after, f"move the {turn.label(bid)}")
    elif tool == "note.delete":
        bid = turn.resolve(args.get("id"))
        if through:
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
        html, recs = _html_op(turn, worksheet, _same_type(turn, bid, args.get("html") or "")
                              if not through else args.get("html") or "", at=bid)
        _keep_special(turn, bid, turn.resolve(args.get("through")) if through else None, html)
        if not through and not args.get("shorten"):
            _keep_the_rest(turn, bid, html)
        op = {"action": "replace", "target": bid, "html": html}
        if recs:
            op["inserts"] = recs
        if through:
            if not turn.acks:
                raise NoteOpError("`through` works after the student reloads the page; replace one "
                                  "block at a time.")
            op["through"] = turn.resolve(args.get("through"))
            _, total = turn.run(bid, op["through"])
            what = (f"rewrite {total} block{'s' if total != 1 else ''}, from the {turn.label(bid)} "
                    f"to the {turn.label(op['through'])}")
        else:
            n = turn.under(turn.index(bid))
            what = f"rewrite the {turn.label(bid)}" + (
                f" and the {n} block{'s' if n != 1 else ''} under it" if n else "")
    elif tool == "note.insert":
        after = turn.resolve(args.get("after"), allow_ends=True)
        html, recs = _html_op(turn, worksheet, args.get("html") or "", at=after)
        op = {"action": "insert", "after": after, "html": html}
        if recs:
            op["inserts"] = recs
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


def place_token(turn: NoteTurn, after: Any, record: dict, *, replace: Any = None) -> dict:
    """A source tool called with `after` (or `replace`, a block it takes the place of):
    its block goes into the note at once. → the operation for the browser."""
    thing = f"the {record.get('kind') or 'item'}" + (f" ({record['label']})" if record.get("label") else "")
    if replace:
        bid = turn.resolve(replace)
        if turn.under(turn.index(bid)):
            raise NoteOpError("`replace` takes one block, not a section.")
        turn.placed.add(str(record["token"]))
        return {"action": "replace", "target": bid, "html": f"<p>{record['token']}</p>", "inserts": [record],
                "note_id": turn.note_id, "turn": turn.turn_id, "summary": f"Put {thing} in place of the {turn.label(bid)}"}
    where = turn.resolve(after, allow_ends=True)
    turn.placed.add(str(record["token"]))
    what = _where(turn, where, f"add {thing}")
    return {"action": "insert", "after": where, "html": f"<p>{record['token']}</p>",
            "inserts": [record], "note_id": turn.note_id, "turn": turn.turn_id, "summary": what[0].upper() + what[1:]}


#: Lines of the note shown back after a change.
LANDED_LINES = 40
READ_CAP = 14_000


def _around(turn: NoteTurn, roots: set[str]) -> str:
    """What is just above and below blocks that were put somewhere, so that a wrong place shows."""
    ids = [str(b.get("id")) for b in turn.outline]
    at = [i for i, b in enumerate(ids) if b in roots]
    if not at or at[-1] - at[0] > 60:
        return ""
    end = at[-1] + turn.under(at[-1])
    def name(i: int) -> str:
        return re.sub(r"^\s+", "", _line(turn.outline[i], 50))
    first, depth = at[0], int(turn.outline[at[0]].get("depth") or 0)
    above = f"right after {name(first - 1)}" if first else "at the top of the note"
    below = f", right before {name(end + 1)}" if end + 1 < len(ids) else ", at the end of the note"
    parent = next((i for i in range(first - 1, -1, -1) if int(turn.outline[i].get("depth") or 0) < depth), None)
    return above + below + (f"; inside {name(parent)}" if parent is not None else "")


def applied(op: dict, answer: dict, turn: NoteTurn) -> dict:
    """What the model is told once the browser has applied a change: what it did and
    the blocks it made, with their ids — the next change needs them."""
    before = {json.dumps(b, sort_keys=True) for b in turn.outline}
    if answer.get("outline") is not None:
        turn.was |= set(turn.ids())
        turn.outline = list(answer["outline"])
    if op["action"] == "read":
        html = str(answer.get("html") or "")
        more = len(html) - READ_CAP
        return {"html": html[:READ_CAP], **({"more": f"{more} characters not shown: read it in "
                                             "smaller parts (a section at a time)."} if more > 0 else {}),
                **{k: v for k, v in (answer.get("data") or {}).items() if k == "live_code"}}
    data = dict(answer.get("data") or {})
    if data.pop("unchanged", None):
        out = {"status": "no change needed: the note is like that already", "asked": op["summary"], **data}
        if (op.get("set") or {}).get("type") == "todo" and "checked" not in op["set"]:
            out["hint"] = "They are to-dos already. To tick them: checked: true (untick: false)."
        return out
    out: dict = {"done": op["summary"], "status": "applied in the note"}
    if op.get("left"):
        out["left_as_they_were"] = op["left"] + ["(the rest of that part: rewrite them too in one more call if they belong to what was asked)"]
    landed = [str(x) for x in answer.get("landed") or []]
    if landed:
        roots = set(landed)
        lines, under = [], None
        wide = 640 if len(landed) <= 4 else 110
        for b in turn.outline:
            d = int(b.get("depth") or 0)
            if str(b.get("id")) in roots:
                under = d if under is None or d <= under else under
                lines.append(_line(b, wide))
            elif under is not None and d > under:
                lines.append(_line(b, 110))
            else:
                under = None
        out["now_in_the_note"] = lines[:LANDED_LINES]
        if len(lines) > LANDED_LINES:
            out["and"] = f"{len(lines) - LANDED_LINES} more blocks"
        if op["action"] in ("insert", "move") and op.get("set") is None:
            out["where"] = _around(turn, roots)
    out.update({k: v for k, v in data.items() if k not in out})
    if op["action"] == "undo":
        # What came back, as it is now: the reply said "restored as a green quote" of a
        # plain line (live 2026-12-02).
        back = [_line(b) for b in turn.outline
                if json.dumps(b, sort_keys=True) not in before]
        out["back_in_the_note"] = back[:20] or "nothing new: what the change had added is gone again"
    return out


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
                                                  "(\"2\", \"2.3\") or its label (\"Exercise 2\"); \"all\" "
                                                  "for everything not solved yet; \"revision\" for the "
                                                  "revision sheet"},
        "note": {"type": "string", "description": "optional: what the student wants different, "
                                                  "in their words (for a redo)"}},
        "required": ["part"]},
}

CHECK_TOOL = {
    "name": "worksheet.check",
    "description": "Check the worksheet's written answers: each is solved again blind and compared. "
                   "Returns what agrees and what differs.",
    "input_schema": {"type": "object", "properties": {
        "part": {"type": "string", "description": "an exercise or part, or \"all\""}},
        "required": ["part"]},
}

RESTORE_PART_TOOL = {
    "name": "worksheet.restore",
    "description": "Put back the version of an exercise or part from before its last rewrite.",
    "input_schema": {"type": "object", "properties": {
        "part": {"type": "string", "description": "the exercise or part"}}, "required": ["part"]},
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
        # A number is an exercise's number, never text to look for: "2" found "2. Time
        # constant" and rewrote Exercise 1 (b) (live 2026-12-02).
        low = "" if num or len(r) < 4 else r.lower()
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
continue, finish or redo an exercise or part — or "all" of them — call worksheet.solve: the note
writes it with the worksheet's rules and checks and tells you when it is there. worksheet.check
checks written answers; worksheet.restore puts an earlier version back. The student never has to
click anything. NEVER solve a plan's exercise in the chat. For an exercise the plan lacks, run the solve-worksheet
job, which adds it to the plan — then call worksheet.solve for it in the same turn. For ONE
question the plan missed, call worksheet.add_question with the sheet's words, then worksheet.solve.
A part the plan marks NO LONGER IN THE NOTE is written back by worksheet.solve too: the note puts
its heading back first. Never write
a worksheet exercise yourself with note.insert, even when the outline doesn't show it yet: the
note may still be writing it.
""".strip()


def solve_op(args: dict, w: WorksheetTurn, tool: str = "worksheet.solve") -> tuple[dict, dict]:
    part = str(args.get("part") or "").strip()
    note = str(args.get("note") or "").strip()[:500]
    low = part.lower()
    if tool == "worksheet.check":
        key = "" if low in ("", "all", "everything", "*") else w.resolve(part)["key"]
        what = "check all the answers" if not key else f"check {w.resolve(part).get('title') or key}"
        return _under_way(what), {"note_id": w.note_id, "key": key or "*", "note": "", "redo": False,
                                  "action": "check", "summary": what[0].upper() + what[1:]}
    if tool == "worksheet.solve" and low in ("all", "everything", "the rest", "rest", "*"):
        what = "solve everything that is left"
        return _under_way(what), {"note_id": w.note_id, "key": "*", "note": "", "redo": False,
                                  "action": "all", "summary": what[0].upper() + what[1:]}
    if tool == "worksheet.solve" and "revision" in low:
        what = "write the revision sheet"
        return _under_way(what), {"note_id": w.note_id, "key": "revision", "note": "", "redo": False,
                                  "action": "sheet", "summary": what[0].upper() + what[1:]}
    u = w.resolve(part)
    if tool == "worksheet.restore":
        what = f"put back the earlier version of {u.get('title') or u['key']}"
        return _under_way(what), {"note_id": w.note_id, "key": u["key"], "note": "", "redo": True,
                                  "action": "restore", "summary": what[0].upper() + what[1:]}
    redo = u.get("state") not in ("planned", None)
    what = f"{'rewrite' if redo else 'write'} {u.get('title') or u['key']} in the note"
    return _under_way(what), {"note_id": w.note_id, "key": u["key"], "note": note, "redo": redo,
                              "action": "write", "summary": what[0].upper() + what[1:]}


def _under_way(what: str) -> dict:
    # "Done" while the solver was still writing (live 2026-11-30): the reply has
    # to say it is under way, not finished — the status line shows when it is.
    return {"started": what, "status": "STARTED, NOT FINISHED: the note is writing it now with "
            "its own writer; the result and its checks appear there",
            "tell_the_student": "say it is being written now and shows in the note in a "
            "moment — never 'done' or 'written', it isn't yet"}


def run_result(run: dict, answer: dict | None, turn: "NoteTurn | None") -> tuple[bool | None, str]:
    """(done: True / False / None for still under way, what the model is told) once the
    note has answered about a part it was asked to write."""
    if answer is None:
        return None, json.dumps(_under_way(run["summary"]))
    if answer.get("outline") is not None and turn is not None:
        turn.outline = list(answer["outline"])
    data = answer.get("data") or {}
    if not answer.get("ok"):
        return False, (f"NOT DONE: {answer.get('error') or 'it could not be written'}. The note was not "
                       "changed by this. Tell the student plainly, with the reason; try once more "
                       "only if the reason looks temporary.")
    return True, json.dumps({"done": run["summary"], "status": "in the note now", **data})


# ── the open note's study guide (services/workspace/guide_units.py) ──────────
#
# Live 2026-12-02: "go ahead with chapter two" was hand-written in the chat, in
# another format, because the guide's own writer sat behind buttons in the note.
# The chat writes chapters with that writer now, and is told how it went.

GUIDE_TOOL = {
    "name": "guide.write",
    "description": "Write, continue or rewrite a chapter (or one section) of the open note's study "
                   "guide, with the study-guide writer, its format and its checks. The only way to "
                   "write a chapter. Takes a minute or two; returns when it is in the note. Also puts "
                   "back a planned chapter that is no longer in the note.",
    "input_schema": {"type": "object", "properties": {
        "part": {"type": "string", "description": "\"next\" (the first chapter not written yet), a "
                                                  "chapter's number or title, a section's key from the "
                                                  "plan (\"2.1\"), or \"all\" (every chapter not "
                                                  "written yet)"},
        "note": {"type": "string", "description": "optional: what the student wants, in their words, "
                                                  "kept whole (level of detail, what to add or leave "
                                                  "out, how to show things)"}},
        "required": ["part"]},
}

RESTORE_TOOL = {
    "name": "guide.restore",
    "description": "Put back the version of a chapter or section from before its last rewrite.",
    "input_schema": {"type": "object", "properties": {
        "part": {"type": "string", "description": "the chapter's number or title, or a section's key"}},
        "required": ["part"]},
}

GUIDE_NOTICE = """
THE OPEN NOTE HAS A STUDY GUIDE (its plan is in <guide_plan> with the user's message). It is
written chapter by chapter, in this chat:
- "go on", "continue", "write chapter 2", "next", "looks good" → guide.write. It writes with the
  student's own study-guide instructions and returns when the chapter is in the note. NEVER write
  a chapter yourself with note.insert, and never tell the student to click something.
- A whole chapter or section done again or differently → guide.write with that part and what they
  want, in their words, as `note`.
- A change inside what is written (a sentence, a figure, a colour, a quote, one concept) → the
  note tools. Before you change the format, skill.load "study-guide" and note.read a part that is
  already right, then follow exactly that format.
- A chapter marked NOT IN THE NOTE: guide.write puts it back and writes it.
- Plan the chapters again (workspace.run_job study-guide) only when the student asks for a new
  plan in so many words: it throws the current plan away.
After a chapter is written, say in one or two sentences what is in it and what the checks found,
then offer the next chapter. Don't repeat its content.
""".strip()


@dataclass
class GuideTurn:
    """The open note's study-guide plan (rows of note_units)."""
    note_id: str
    rows: list[dict] = field(default_factory=list)

    def chapters(self) -> list[dict]:
        return sorted((r for r in self.rows if r.get("kind") == "chapter"),
                      key=lambda r: r.get("position") or 0)

    def number(self, row: dict) -> int:
        return next((i for i, c in enumerate(self.chapters(), start=1) if c["key"] == row["key"]), 0)

    def next(self) -> dict | None:
        return next((c for c in self.chapters() if c.get("state") == "planned"), None)

    def resolve(self, ref: Any) -> dict:
        r = re.sub(r"\s+", " ", str(ref or "")).strip()
        low = re.sub(r"^(?:the\s+)?", "", r.lower())
        chapters = self.chapters()
        if low in ("next", "continue", "next chapter", ""):
            c = self.next()
            if c is None:
                raise NoteOpError("Every chapter of the plan is written. To change one, give its number.")
            return c
        if low in ("last", "last chapter", "final", "final chapter") and chapters:
            return chapters[-1]
        by_key = {str(u.get("key")): u for u in self.rows if u.get("key")}
        if r in by_key:
            return by_key[r]
        bare = re.sub(r"^(?:chapter|chapitre|ch|section|part)\.?\s*", "", low)
        words = {"one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3, "four": 4,
                 "fourth": 4, "five": 5, "fifth": 5, "six": 6, "sixth": 6}
        n = words.get(re.sub(r"\s+chapter$", "", bare)) or (
            int(m.group(1)) if (m := re.match(r"^0*(\d+)\b", bare)) and "." not in bare else None)
        if n and 1 <= n <= len(chapters):
            return chapters[n - 1]
        # A number that is no chapter's is not text to look for in titles.
        hits = [] if n or len(bare) < 3 else [u for u in self.rows if u.get("key") and
                bare in re.sub(r"\s+", " ", str(u.get("title") or "")).lower()]
        if len(hits) == 1:
            return hits[0]
        raise NoteOpError(f"No chapter or section “{r}” in the guide's plan. Its chapters: "
                          + "; ".join(f"{i} {c.get('title', '')[:40]}"
                                      for i, c in enumerate(chapters, start=1))[:500]
                          + ". To change text that is already in the note, use the note tools.")

    def missing(self, row: dict, present: set[str]) -> bool:
        return not row.get("block_id") or str(row["block_id"]) not in present


def render_guide(g: GuideTurn, turn: NoteTurn) -> str:
    """The plan, one line per chapter and section, and whether each is in the note."""
    present = set(turn.ids())
    states = {"planned": "not written", "written": "written", "checked": "written, approved",
              "flagged": "written"}
    lines = []
    for i, c in enumerate(g.chapters(), start=1):
        state = states.get(c.get("state"), str(c.get("state") or ""))
        if c.get("state") == "flagged" and c.get("problems"):
            state += " (checks: " + "; ".join(str(p) for p in c["problems"][:4])[:240] + ")"
        if g.missing(c, present):
            state += " — NOT IN THE NOTE" + ("" if c.get("state") == "planned" else " any more")
        pages = "; ".join(f"p. {_runs_of(r.get('pages') or [])}" for r in c.get("rules") or [])
        lines.append(f"Chapter {i}: {c.get('title')}" + (f" ({pages})" if pages else "") + f" — {state}")
        for x in sorted((r for r in g.rows if r.get("parent_key") == c["key"]),
                        key=lambda r: r.get("position") or 0):
            lines.append(f"  section {x['key']}: {x.get('title')}")
    planned = {re.sub(r"\W+", " ", str(c.get("title") or "")).strip().lower() for c in g.chapters()}
    bound = {str(r.get("block_id")) for r in g.rows if r.get("block_id")}
    other = [b for b in turn.outline if b.get("type") == "heading" and b.get("level") == 2
             and str(b.get("id")) not in bound
             and re.sub(r"\W+", " ", str(b.get("text") or "")).strip().lower() not in planned]
    if other:
        lines.append("In the note but not from this plan: "
                     + "; ".join(str(b.get("text") or "")[:60] for b in other[:8]))
    return "\n".join(lines[:120])


def _runs_of(pages: list) -> str:
    from services.workspace.guide_units import page_runs
    return page_runs([p for p in pages if str(p).isdigit()])


def guide_op(args: dict, g: GuideTurn, *, tool: str = "guide.write") -> dict:
    """The run handed to the note: {note_id, key, note, redo, summary, action}."""
    part = str(args.get("part") or "next").strip()
    note = str(args.get("note") or "").strip()[:1500]
    if tool == "guide.write" and part.lower() in ("all", "the rest", "rest", "everything"):
        left = [c for c in g.chapters() if c.get("state") == "planned"]
        if not left:
            raise NoteOpError("Every chapter of the plan is written already: " + "; ".join(
                f"{g.number(c)}. {c.get('title')}" for c in g.chapters()) + ".")
        if len(left) > 1:
            return {"note_id": g.note_id, "key": "*", "note": note, "redo": False, "action": "all",
                    "summary": f"Write the {len(left)} chapters left"}
        part = left[0]["key"]
    row = g.resolve(part)
    if row.get("key") == "":
        raise NoteOpError("Give a chapter's number, or \"next\".")
    name = (f"chapter {g.number(row)}: {row.get('title')}" if row.get("kind") == "chapter"
            else f"section {row['key']}: {row.get('title')}")
    if tool == "guide.restore":
        return {"note_id": g.note_id, "key": row["key"], "note": "", "redo": True,
                "action": "restore", "summary": f"Put back the earlier version of {name}"}
    redo = row.get("state") not in ("planned", None)
    return {"note_id": g.note_id, "key": row["key"], "note": note, "redo": redo, "action": "write",
            "summary": f"{'Rewrite' if redo else 'Write'} {name}"}


RUN_ACTIONS = {"write", "all", "check", "sheet", "restore"}


def resumed(args: dict, note_id: str | None) -> dict:
    """The run a message whose time was up was waiting for (the page is still writing it)."""
    raw = args.get("run") if isinstance(args.get("run"), dict) else {}
    action = raw.get("action") if raw.get("action") in RUN_ACTIONS else "write"
    return {"note_id": note_id, "key": str(raw.get("key") or "")[:60], "note": "", "action": action,
            "redo": bool(raw.get("redo")), "summary": str(raw.get("summary") or "Write it")[:200],
            "resume": str(args.get("resume"))[:80]}


def written_lines(turn: NoteTurn, block_id: str | None, cap: int = 60) -> list[str]:
    """A written part as the note has it now, its new ids included: a heading's section
    (flat) or a block with what is under it. Deep lines are left out when it is long."""
    at = turn.index(str(block_id)) if block_id and str(block_id) in turn.ids() else -1
    if at < 0:
        return []
    head = turn.outline[at]
    level, depth = int(head.get("level") or 9), turn.depth(at)
    part = [head]
    for b in turn.outline[at + 1:]:
        d = int(b.get("depth") or 0)
        if d < depth or (d == depth and b.get("type") == "heading" and int(b.get("level") or 9) <= level):
            break
        if d == depth and head.get("type") != "heading":
            break
        part.append(b)
    for limit in (9, 1, 0):
        shown = [b for b in part if int(b.get("depth") or 0) - depth <= limit]
        if len(shown) <= cap:
            break
    lines = [_line(b) for b in shown[:cap]]
    if len(part) > len(lines):
        lines.append(f"(… {len(part) - len(lines)} more blocks inside these: note.read a heading to see them)")
    return lines


def guide_report(run: dict, g: GuideTurn, turn: NoteTurn | None = None) -> dict:
    """What the model is told about a chapter that landed: its sections, what its
    checks found, its blocks with their new ids, and what comes next."""
    out: dict = {}
    if run.get("action") == "all":
        out["chapters"] = [f"{g.number(c)}. {c.get('title')}: "
                           + ("NOT written" if c.get("state") == "planned" else "written")
                           + (f" (checks: {'; '.join(map(str, c['problems'][:3]))[:200]})"
                              if c.get("problems") else "") for c in g.chapters()]
    else:
        row = next((r for r in g.rows if r.get("key") == run["key"]), None)
        if row is not None:
            if row.get("kind") == "chapter":
                out["sections"] = [str(r.get("title")) for r in sorted(
                    (r for r in g.rows if r.get("parent_key") == row["key"]),
                    key=lambda r: r.get("position") or 0)]
            problems = [str(p) for p in row.get("problems") or []]
            out["checks"] = problems[:6] or "nothing found wrong"
            if turn is not None:
                out["now_in_the_note"] = written_lines(turn, row.get("block_id"))
    nxt = g.next()
    out["next"] = f"chapter {g.number(nxt)}: {nxt.get('title')}" if nxt else "every chapter is written"
    return out


_H2 = re.compile(r"<h[12][^>]*>(.*?)</h[12]>", re.I | re.S)
#: More text than this, put by hand where a planned chapter goes, is the chapter.
CHAPTER_SIZED = 700


def _no_hand_written_chapter(html: str, turn: NoteTurn, at: str | None) -> None:
    """A planned chapter is written by the guide's writer, never by hand (live
    2026-12-02: chapter two hand-written in another format; and chapter one typed
    under its "Not written yet.", with the plan still saying it wasn't written)."""
    g = turn.guide
    if g is None:
        return
    squash = lambda t: re.sub(r"\W+", " ", _html.unescape(_PLAIN_TAGS.sub(" ", t))).strip().lower()  # noqa: E731
    planned = [c for c in g.chapters() if c.get("state") == "planned"]
    titles = {squash(str(c.get("title") or "")): c for c in planned}
    for m in _H2.finditer(html or ""):
        c = titles.get(re.sub(r"^(?:chapter|ch)\s*\d+\s*", "", squash(m.group(1)))) \
            or titles.get(squash(m.group(1)))
        if c:
            raise NoteOpError(f"Chapter {g.number(c)} is in the guide's plan: it is written with "
                              f"guide.write (part \"{c['key']}\"), never by hand.")
    if not at or at in ("start", "end") or _text_len(html) <= CHAPTER_SIZED:
        return
    blocks = {str(c["block_id"]): c for c in planned if c.get("block_id")}
    here: dict | None = None
    for b in turn.outline:
        bid = str(b.get("id"))
        if b.get("type") == "heading" and int(b.get("level") or 9) <= 2:
            here = blocks.get(bid)
        if bid == at:
            break
    if here is not None:
        raise NoteOpError(f"That place is chapter {g.number(here)}, which isn't written yet: write it "
                          f"with guide.write (part \"{here['key']}\"). Pass what the student asked "
                          "for as its note.")


def units_suggestions(guide: GuideTurn | None, worksheet: WorksheetTurn | None) -> list[dict]:
    """What the student can say next, as one-tap messages: [{label, send, do} | {label, draft}].
    `do` is the step itself: it runs whatever the model makes of the words."""
    def tap(label: str, send: str, tool: str, **args) -> dict:
        return {"label": label, "send": send, "do": {"tool": tool, "args": args}}
    if guide is not None:
        left = [c for c in guide.chapters() if c.get("state") == "planned"]
        written = [c for c in guide.chapters() if c.get("state") != "planned"]
        out = []
        if left:
            n = guide.number(left[0])
            out.append(tap(f"Write chapter {n}", f"Write chapter {n}.", "guide.write", part=left[0]["key"]))
            if len(left) > 1:
                out.append(tap("Write all the rest" if written else "Write all chapters",
                               "Write all the chapters that are left.", "guide.write", part="all"))
        if written:
            n = guide.number(written[-1])
            out.append({"label": f"Change chapter {n}…", "draft": f"In chapter {n}, "})
        elif left:
            out.append({"label": "Change the plan…", "draft": "Plan the chapters again: "})
        return out
    if worksheet is not None:
        tops = [u for u in worksheet.units() if u.get("parent_key") == ""]
        left = [u for u in tops if u.get("state") == "planned"
                and not any(k.get("parent_key") == u["key"] and k.get("state") != "planned"
                            for k in worksheet.units())]
        out = []
        if left:
            name = str(left[0].get("label") or left[0].get("title") or left[0]["key"])[:40]
            out.append(tap(f"Solve {name}", f"Solve {name}.", "worksheet.solve", part=left[0]["key"]))
            if len(left) > 1:
                out.append(tap("Solve everything", "Solve all the exercises that are left.",
                               "worksheet.solve", part="all"))
        elif tops:
            out.append(tap("Check my answers", "Check all the answers.", "worksheet.check", part="all"))
            # Planned for one exercise only: the sheet may have more.
            out.append({"label": "Solve the next exercise", "send": "Solve the next exercise of the sheet."})
        return out
    return []
