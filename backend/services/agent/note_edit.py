"""The chat's editing tools for a page that changes blocks in place
(docs/plans/2026-12-03-agent-note-editing.md; NOTE_OPS_VERSION 2 in frontend/lib/noteOps.ts).

Before this there was one way to change anything: rewrite the block's html. Colouring
four titles took eleven calls; ticking a to-do, a callout's icon, a picture's size, the
page's title, columns, "put it inside" were not possible (baseline 2026-12-03: 59 of 87
requests right). Now each kind of change is a tool that takes many blocks at once, and
the page does it on the blocks themselves.

The page has the last word (frontend/lib/noteRunner.ts): here the request is understood,
blocks are found in the outline, and what can be refused early is."""
from __future__ import annotations

import json
import re
from typing import Any

from services.agent import note_tools as nt
from services.agent.note_tools import NoteOpError, NoteTurn

NAMES = {"note.read", "note.insert", "note.insert_live", "note.replace", "note.delete", "note.move",
         "note.format", "note.text", "note.table", "note.wrap", "note.page", "note.undo"}

# ── colours ─────────────────────────────────────────────────────────────────

COLORS = ("gray", "brown", "red", "orange", "yellow", "green", "blue", "purple", "pink")
_COLOR_WORDS = {
    "none": "default", "normal": "default", "black": "default", "no": "default", "remove": "default", "white": "default",
    "clear": "default", "transparent": "default", "inherit": "default", "": "default", "auto": "default",
    "grey": "gray", "silver": "gray", "violet": "purple", "indigo": "purple", "lavender": "purple", "magenta": "pink",
    "rose": "pink", "fuchsia": "pink", "teal": "green", "turquoise": "green", "lime": "green", "olive": "green",
    "emerald": "green", "cyan": "blue", "aqua": "blue", "navy": "blue", "sky": "blue", "azure": "blue",
    "gold": "yellow", "amber": "yellow", "beige": "brown", "tan": "brown", "maroon": "red", "crimson": "red",
    "scarlet": "red", "salmon": "pink", "coral": "orange", "dark": "default",
    "rouge": "red", "bleu": "blue", "bleue": "blue", "vert": "green", "verte": "green", "jaune": "yellow", "gris": "gray",
    "grise": "gray", "violette": "purple", "marron": "brown", "noir": "default", "noire": "default"}
_RGB = {"gray": (120, 119, 116), "brown": (159, 107, 83), "red": (212, 76, 71), "orange": (217, 115, 13), "yellow": (240, 200, 50),
        "green": (68, 131, 97), "blue": (51, 126, 169), "purple": (144, 101, 176), "pink": (193, 76, 138)}


def color(word: Any, what: str) -> str:
    w = re.sub(r"[^a-z0-9#]", "", str(word or "").strip().lower().replace("light", "").replace("dark", "").replace("bright", ""))
    if w in COLORS or w == "default":
        return w
    if w in _COLOR_WORDS:
        return _COLOR_WORDS[w]
    m = re.fullmatch(r"#?([0-9a-f]{6}|[0-9a-f]{3})", w)
    if m:
        h = m.group(1) if len(m.group(1)) == 6 else "".join(c * 2 for c in m.group(1))
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        if max(r, g, b) < 60 or min(r, g, b) > 235:
            return "default"
        return min(_RGB, key=lambda k: sum((x - y) ** 2 for x, y in zip(_RGB[k], (r, g, b))))
    raise NoteOpError(f"{what}: “{word}” is not a colour here. Use {', '.join(COLORS)}, or default for none.")


# ── which blocks ────────────────────────────────────────────────────────────

#: A kind of block in words → (block type, level).
_KIND_OF = {
    "h1": ("heading", 1), "h2": ("heading", 2), "h3": ("heading", 3), "h4": ("heading", 4), "h5": ("heading", 5), "h6": ("heading", 6),
    "heading": ("heading", None), "title": ("heading", None), "section": ("heading", None), "paragraph": ("paragraph", None),
    "text": ("paragraph", None), "bullet": ("bulletListItem", None), "bulleted": ("bulletListItem", None),
    "numbered": ("numberedListItem", None), "todo": ("checkListItem", None), "task": ("checkListItem", None),
    "checkbox": ("checkListItem", None), "checklist": ("checkListItem", None), "toggle": ("toggleListItem", None),
    "quote": ("quote", None), "callout": ("callout", None), "box": ("callout", None), "code": ("codeBlock", None),
    "formula": ("math", None), "equation": ("math", None), "math": ("math", None), "table": ("table", None),
    "image": ("image", None), "picture": ("image", None), "figure": ("image", None), "video": ("video", None),
    "audio": ("audio", None), "file": ("file", None), "live": ("interactive", None), "diagram": ("interactive", None),
    "divider": ("divider", None), "line": ("divider", None), "empty": ("empty", None), "blank": ("empty", None),
    "column": ("columnList", None), "source": ("checkpoint", None), "pill": ("checkpoint", None), "button": ("button", None),
    "database": ("database", None),
    "p": ("paragraph", None), "li": ("bulletListItem", None), "ul": ("bulletListItem", None), "ol": ("numberedListItem", None),
    "number": ("numberedListItem", None), "ordered": ("numberedListItem", None), "unordered": ("bulletListItem", None),
    "blockquote": ("quote", None), "pre": ("codeBlock", None), "img": ("image", None), "hr": ("divider", None),
    "bulletlistitem": ("bulletListItem", None), "numberedlistitem": ("numberedListItem", None),
    "checklistitem": ("checkListItem", None), "togglelistitem": ("toggleListItem", None), "codeblock": ("codeBlock", None),
    "subheading": ("heading", 3), "subtitle": ("heading", 3),
    "tableau": ("table", None), "tableaux": ("table", None), "photo": ("image", None), "citation": ("quote", None),
    "titre": ("heading", None), "paragraphe": ("paragraph", None), "formule": ("math", None), "équation": ("math", None),
    "encadré": ("callout", None), "puce": ("bulletListItem", None), "diagramme": ("interactive", None), "schéma": ("interactive", None)}
_CALLOUTS = ("OVERVIEW", "NOTE", "TIP", "IMPORTANT", "WARNING", "CAUTION", "FORMULA", "ANALOGY", "EXAM")
_ALL = re.compile(r"^(?:all|every|each)\s+(?:the\s+|of\s+the\s+)?(.+)$", re.I)


def _words(s: Any) -> str:
    return re.sub(r"[^\w]+", " ", str(s or "").lower()).strip()


def _span(turn: NoteTurn, heading: str) -> range:
    """Outline places of a heading's section (its line included): what is nested in it, and
    for a plain heading what follows it, up to the next heading of its level or higher."""
    i = turn.index(heading)
    b = turn.outline[i]
    end = i + 1 + turn.under(i)
    if b.get("type") == "heading" and not b.get("toggle"):
        d, level = turn.depth(i), int(b.get("level") or 1)
        while end < len(turn.outline):
            x = turn.outline[end]
            if turn.depth(end) < d or (turn.depth(end) == d and x.get("type") == "heading"
                                       and int(x.get("level") or 1) <= level):
                break
            end += 1
    return range(i, end)


def flat_section(turn: NoteTurn, bid: str) -> int:
    """How many blocks stand under a plain heading, not inside it (0: nothing to decide)."""
    i = turn.index(bid)
    b = turn.outline[i]
    if b.get("type") != "heading" or b.get("toggle"):
        return 0
    return len(_span(turn, bid)) - 1 - turn.under(i)


def _of_kind(turn: NoteTurn, what: str, scope: range | None) -> list[str] | None:
    """“all h2”, “all TIP callouts”, “all empty lines”… None: not a kind of block."""
    words = _words(re.sub(r"to[- ]dos?\b", "todo", str(what), flags=re.I)).split()
    kind = level = None
    callout = next((w.upper() for w in words if w.upper() in _CALLOUTS and len(words) > 1), None)
    for w in words:
        one = _KIND_OF.get(w) or _KIND_OF.get(w[:-1] if w.endswith("s") else w) or _KIND_OF.get(w[:-2] if w.endswith("es") else w)
        if w in ("list", "lists", "item", "items"):
            one = one or ("list", None)
        if one and (kind is None or kind in ("list", "paragraph") or one[0] == "empty"):
            if not (kind and one[0] in ("list", "paragraph", "divider")):
                kind, level = one
    if any(w in ("block", "blocks", "everything", "note", "page") for w in words) and kind is None:
        kind = "*"
    toggles = any(w.startswith("toggle") for w in words)
    if kind is None:
        return None
    out = []
    for i, b in enumerate(turn.outline):
        if scope is not None and i not in scope:
            continue
        t = b.get("type")
        if kind == "*":
            ok = turn.depth(i) == 0 if scope is None else turn.depth(i) == turn.depth(scope.start)
        elif kind == "empty":
            ok = bool(b.get("empty"))
        elif kind == "list":
            ok = t in ("bulletListItem", "numberedListItem", "checkListItem")
        elif kind == "toggleListItem":
            ok = t == kind or (t == "heading" and bool(b.get("toggle")))
            if any(w.startswith(("heading", "title")) for w in words):
                ok = t == "heading" and bool(b.get("toggle"))
        else:
            ok = t == kind and (level is None or int(b.get("level") or 0) == level)
            if kind == "heading" and toggles:
                ok = ok and bool(b.get("toggle"))
            if kind == "paragraph":
                ok = ok and not b.get("empty")
            if callout and kind == "callout":
                ok = ok and b.get("kind") == callout
        if ok:
            out.append(str(b["id"]))
    return out


_WHOLE = ("all", "everything", "the whole note", "the note", "*")
_ORDER = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
          "tenth": 10, "last": -1, "final": -1, "second last": -2, "second to last": -2, "second-to-last": -2, "last but one": -2,
          "premier": 1, "première": 1, "deuxième": 2, "seconde": 2, "troisième": 3, "dernier": -1, "dernière": -1}
_ORDINAL = re.compile(r"(?:the\s+)?(" + "|".join(sorted(map(re.escape, _ORDER), key=len, reverse=True))
                      + r"|\d+(?:st|nd|rd|th|e|er|ère|ème))\s+(.+)", re.I)


#: Not one block of the note by itself: an item of some list, a line of a text.
_NOT_COUNTED = {"list", "line", "section", "item", "row", "text", "number", "ordered", "unordered", "p", "li", "ul", "ol"}
_MENTION = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _ORDER), key=len, reverse=True))
                      + r"|\d+(?:st|nd|rd|th|er|ère|ème|e))\s+((?:[^\W\d_][\w’'-]*[ ]?){1,4})", re.I)


def counted_lines(turn: NoteTurn) -> str:
    """“The second picture”, found by the app before the model starts: it counts badly."""
    said: list[str] = []
    last = ""
    for m in _MENTION.finditer(turn.asked or ""):
        words = m.group(2).split()
        kind: list[str] = []
        for w in words:
            low = w.lower().strip("’'")
            known = low in _KIND_OF or low.rstrip("s") in _KIND_OF or low.upper() in _CALLOUTS
            if not known or low.rstrip("s") in _NOT_COUNTED:
                break
            kind.append(low)
        if not kind and words[0].lower() in ("one", "ones"):
            kind, rest = last.split(), words[1:]
        else:
            rest = words[len(kind):]
        if not kind:
            continue
        last = " ".join(kind)
        # "…of the Memory section", "…in chapter 2": theirs to find there.
        after = " ".join(rest).lower()
        if re.match(r"(?:of|in|from|under|inside|after|before|below|above|du|de|des|dans|sous)\b", after) \
                and not re.match(r"(?:of|in|from|de|du|dans)\s+(?:the |this |my |la |ma |cette )?(?:note|page|document|guide)\b",
                                 (turn.asked or "")[m.end(1):].strip()[len(last):].strip().lower()):
            continue
        name = f"{m.group(1).lower()} {last}"
        try:
            ids = _counted(turn, name, None)
        except NoteOpError:
            continue
        if ids:
            b = turn.outline[turn.index(ids[0])]
            line = f"\"{name}\" = {nt._line({**b, 'depth': 0}, 60)}"
            if line not in said:
                said.append(line)
    return "THE APP COUNTED: " + "; ".join(said) if said else ""


def low_words(s: str) -> str:
    return re.sub(r"^the\s+", "", re.sub(r"\s+", " ", s.strip().lower()))


def _counted(turn: NoteTurn, r: str, scope: range | None) -> list[str] | None:
    """“2nd paragraph”, “last table”: the app counts. What is in a box or in columns is not
    a paragraph of the note, an item under another is not an item of the list."""
    m = _ORDINAL.fullmatch(r)
    ids = _of_kind(turn, m.group(2), scope) if m else None
    if not ids:
        return None
    n = _ORDER.get(m.group(1).lower()) or int(re.match(r"\d+", m.group(1)).group())
    rows = [(i, turn.index(i)) for i in ids]
    if not any(turn.outline[at].get("type") in ("heading", "table", "image", "codeBlock", "math", "callout", "interactive", "quote")
               for _, at in rows):
        low = min(turn.depth(at) for _, at in rows)
        rows = [x for x in rows if turn.depth(x[1]) == low]
    name = f"{low_words(r)}@{scope.start if scope else ''}"
    if name in turn.pinned:
        bid = turn.pinned[name]
        if bid not in turn.ids():
            raise NoteOpError(f"“{r}” was [{bid[:nt.SHORT]}], and a call above already took it out. Nothing is left to do about it. "
                              "If the student asked for another one too, name that one by its id.")
        return [bid]
    if n > len(rows) or -n > len(rows):
        raise NoteOpError(f"There are {len(rows)} of those ({m.group(2)}): there is no {m.group(1)}.")
    turn.pinned[name] = rows[n - 1 if n > 0 else n][0]
    return [turn.pinned[name]]


def find(turn: NoteTurn, ref: Any, *, scope: range | None = None) -> list[str]:
    """The blocks one reference names: an id, a run "id1..id2", a kind ("all h2"),
    "selection", or words that only one block has."""
    r = str(ref or "").strip().strip("`'\" ")
    low = r.lower()
    if low in ("selection", "selected", "this", "the selection"):
        sel = turn.selection or {}
        ids = [str(i) for i in sel.get("ids") or []] or ([str(sel["cursor"])] if sel.get("cursor") else [])
        ids = [i for i in ids if i in turn.ids()]
        if not ids:
            raise NoteOpError("Nothing is selected in the note. Find what they mean in the outline (ids), or by its words (note.text "
                              "find); ask the student only when nothing there fits.")
        return ids
    if low in _WHOLE:
        return [str(b["id"]) for i, b in enumerate(turn.outline)
                if (turn.depth(i) == 0 if scope is None else i in scope and i != scope.start
                    and turn.depth(i) <= turn.depth(scope.start + 1 if len(scope) > 1 else scope.start))]
    m = re.fullmatch(r"\[?([0-9a-f-]{4,})\]?\s*(?:\.\.+|…|–|→|\bto\b|\bthrough\b)\s*\[?([0-9a-f-]{4,})\]?", low)
    if m:
        a, b = turn.resolve(m.group(1)), turn.resolve(m.group(2))
        return turn.run(a, b)[0]
    nth = _counted(turn, r, scope)
    if nth:
        return nth
    m = _ALL.match(r)
    kinds = _of_kind(turn, m.group(1) if m else r, scope) if (m or not re.fullmatch(r"\[?[0-9a-f-]{4,}\]?", low)) else None
    if m:
        if kinds is None:
            raise NoteOpError(f"“{r}” is not a kind of block. Say all h1 … h6, headings, paragraphs, bullets, numbered, "
                              "todos, toggles, quotes, callouts, TIP callouts, code, formulas, tables, images, live, "
                              "dividers or empty; or give ids.")
        if not kinds:
            raise NoteOpError(f"There is no such block ({r}) in " + ("that section." if scope else "the note."))
        return kinds
    try:
        return [turn.resolve(r)]
    except NoteOpError:
        # A title or the words of one block, instead of its id.
        want = _words(r)
        rows = [b for i, b in enumerate(turn.outline) if b.get("id") and (scope is None or i in scope)]
        hits = [b for b in rows if want and _words(b.get("text")) == want]
        heads = [b for b in hits if b.get("type") == "heading"]
        if len(hits) > 1 and len(heads) == 1:
            hits = heads
        if not hits and len(want) >= 6:
            hits = [b for b in rows if want in _words(b.get("text"))]
        if len(hits) == 1:
            return [str(hits[0]["id"])]
        if kinds:
            return kinds
        raise


def _listed(value: Any) -> list[str]:
    if value in (None, "", []):
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    s = str(value).strip()
    if s.startswith("[") and s.endswith("]") and "," in s:
        s = s[1:-1]
    if re.fullmatch(r"\[?[0-9a-f-]{4,}\]?(?:\s*[,;\s]\s*\[?[0-9a-f-]{4,}\]?)+", s, re.I):
        return [x for x in re.split(r"[,;\s]+", s) if x]
    return [s]


def blocks(turn: NoteTurn, args: dict, *, need: bool = True) -> list[str]:
    """Every block the call is about, page order kept as given."""
    refs = _listed(args.get("ids")) or _listed(args.get("id"))
    scope = None
    if args.get("within") not in (None, ""):
        w = find(turn, args["within"])
        scope = _span(turn, w[0])
    out: list[str] = []
    for r in refs:
        for bid in find(turn, r, scope=scope):
            if bid not in out:
                out.append(bid)
    _their_kind(turn, args, refs)
    if args.get("through") not in (None, "") and len(out) == 1:
        out = turn.run(out[0], turn.resolve(args.get("through")))[0]
    if not refs and scope is not None:
        out = [str(turn.outline[i]["id"]) for i in scope]
    if need and not out:
        raise NoteOpError("Say which blocks: `ids` from the outline (or \"all h2\", \"all empty\", \"selection\").")
    return out


#: A kind of box as the student names it, in their languages.
_BOX_WORDS = {"OVERVIEW": r"overview|aperçu", "TIP": r"tips?|astuces?|conseils?", "IMPORTANT": r"important(?:e?s)?",
              "WARNING": r"warnings?|avertissements?", "CAUTION": r"cautions?|prudence", "FORMULA": r"formulas?|formules?",
              "ANALOGY": r"analog(?:y|ies|ie)", "EXAM": r"exams?|examens?", "NOTE": r"notes? (?:box|boxes|callouts?)"}


def _their_kind(turn: NoteTurn, args: dict, refs: list[str]) -> None:
    """“Every warning box” is not every box: 69 boxes were changed for 6 (live 2026-12-04)."""
    if not any(re.fullmatch(r"(?:all|every|each)\s+(?:the\s+)?(?:callout|box)(?:es|s)?", r.strip().lower()) for r in refs):
        return
    if re.search(r"\b(?:all|every|each|any)\s+(?:the\s+|of the\s+)?(?:callouts?|box(?:es)?)\b|\b(?:tous|toutes) les (?:encadrés?|boîtes?|callouts?)\b",
                 turn.asked, re.I):
        return
    target = str(args.get("callout") or "").upper()
    there: dict[str, int] = {}
    for b in turn.outline:
        if b.get("type") == "callout":
            there[str(b.get("kind") or "")] = there.get(str(b.get("kind") or ""), 0) + 1
    meant = [k for k, words in _BOX_WORDS.items() if k in there and k != target and re.search(rf"\b(?:{words})\b", turn.asked, re.I)]
    if len(there) > 1 and len(meant) == 1:
        raise NoteOpError(f"They named {meant[0]} boxes ({there[meant[0]]}); \"all callouts\" is every kind "
                          f"({sum(there.values())}). Use ids [\"all {meant[0]} callouts\"].")


_NUMBER_WORDS = re.compile(r"\b(?:re)?num[bé]\w*|\border\w*|\bn°|\b1\s*[,.]\s*2|رقم|ترقيم", re.I)


def _bool(v: Any) -> bool | None:
    if v is None or v == "":
        return None
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1", "on")
    return bool(v)


def _section(turn: NoteTurn, args: dict, ids: list[str], verb: str) -> bool:
    """Whether headings bring their sections. Not said, for a plain heading with blocks under
    it: asked, as half the note hangs on it."""
    said = _bool(args.get("section"))
    if said is not None:
        return said
    if args.get("through") not in (None, ""):
        return False
    heads = [b for b in ids if flat_section(turn, b)]
    # Every block of its section is named too: nothing to ask.
    heads = [b for b in heads if not all(str(turn.outline[i]["id"]) in ids or turn.depth(i) > turn.depth(turn.index(b))
                                         for i in _span(turn, b))]
    if heads and verb in ("move", "copy"):
        return True                                 # a title alone is hardly ever moved
    if heads:
        n = flat_section(turn, heads[0])
        raise NoteOpError(f"{turn.label(heads[0])} is a title with {n} block{'s' if n > 1 else ''} under it. "
                          f"Call it again with \"section\": true to {verb} the whole section, or false for the title line only.")
    return False


_ITEMS = ("bulletListItem", "numberedListItem", "checkListItem")


def _where(turn: NoteTurn, args: dict, *, need: bool) -> dict:
    out = {}
    place = str(args.get("place") or "").strip().lower()
    of = args.get("of")
    if str(of or "").strip().lower() in ("", "note", "the note", "page", "start", "end", "start of note", "end of note"):
        of = None
    if place in ("start", "end", "top", "bottom") and of in (None, ""):
        args = {**args, "after": "start" if place in ("start", "top") else "end"}
    elif place in ("start", "end", "top", "bottom"):
        # "The end of" a block is in it; "the start of" it, before what is in it.
        i = turn.index(find(turn, of)[0])
        if place in ("end", "bottom") and turn.outline[i].get("type") in _ITEMS and not turn.under(i):
            # The end of a list, named by one of its items.
            last, d = i, turn.depth(i)
            for j in range(i + 1, len(turn.outline)):
                if turn.depth(j) < d or (turn.depth(j) == d and turn.outline[j].get("type") != turn.outline[i].get("type")):
                    break
                last = j if turn.depth(j) == d else last
            args = {**args, "after": str(turn.outline[last]["id"])}
        elif place in ("end", "bottom"):
            args = {**args, "inside": of}
        elif turn.under(i):
            args = {**args, "before": str(turn.outline[i + 1]["id"])}
        else:
            args = {**args, "after" if turn.outline[i].get("type") == "heading" else "inside": of}
    elif place in ("inside", "in", "into"):
        args = {**args, "inside": of}
    elif place in ("before", "above"):
        args = {**args, "before": of}
    elif of not in (None, "") or place in ("after", "below", "under"):
        args = {**args, "after": of}
    for side in ("inside", "before", "after"):
        v = args.get(side)
        if v in (None, ""):
            continue
        low = str(v).strip().strip("[]\"'").lower()
        if low in ("start", "end", "top", "bottom", "beginning", "the end", "the start"):
            out[side if side != "inside" else "after"] = "start" if low in ("start", "top", "beginning", "the start") else "end"
            if side == "before" and out.get("before") in ("start", "end"):
                out = {"after": out["before"]}
        else:
            ids = find(turn, v)
            out[side] = ids[-1] if side == "after" else ids[0]
        break
    if need and not out:
        raise NoteOpError("Say where: `place` (before, after or inside) and `of` (a block's id), or place: start / end.")
    return out


def _place(turn: NoteTurn, where: dict) -> str:
    if where.get("after") == "start":
        return "at the top of the note"
    if where.get("after") == "end":
        return "at the end of the note"
    side, bid = next(iter(where.items()))
    if side == "inside":
        b = turn.outline[turn.index(bid)]
        if b.get("type") == "heading" and not b.get("toggle"):
            return f"at the end of the section {turn.label(bid).replace('heading ', '')}"
    return f"{side} the {turn.label(bid)}"


#: The student asked for an order the app can make itself.
_SORT_ASKED = re.compile(r"\b(?:sort|alphabetic|a ?- ?z|z ?- ?a|trie|trier|ordre alphab)", re.I)


def _these(turn: NoteTurn, ids: list[str]) -> str:
    """“the heading “Memory””, “4 headings”, “6 blocks”."""
    if len(ids) == 1:
        return f"the {turn.label(ids[0])}"
    names = {nt._TYPE_NAMES.get(turn.outline[turn.index(i)].get("type"), "block") for i in ids}
    kind = names.pop() if len(names) == 1 else "block"
    return f"{len(ids)} {kind}s" if kind != "code" else f"{len(ids)} code blocks"


# ── the tools ───────────────────────────────────────────────────────────────

_IDS = {"type": "array", "items": {"type": "string"},
        "description": "block ids from the outline. Also: \"id1..id2\" (a run), \"all\" (the whole note), \"2nd paragraph\" / \"last table\" (never count yourself: the app does), \"all h2\", \"all bullets\", "
                       "\"all callouts\", \"all WARNING callouts\" (one kind only), \"all images\", \"all empty\"…, \"selection\""}
_WITHIN = {"type": "string", "description": "optional: a heading's id; \"all …\" means in that section only"}
_SECTION = {"type": "boolean", "description": "for headings: true = the whole section under it too (how they are moved), false = its line only"}
_PLACE = {"type": "string", "enum": ["before", "after", "inside", "start", "end"],
          "description": "before / after the block `of`, at its level (after a heading: right under its title). inside `of`: "
                         "SUB-items of a list item; content of a toggle, callout or column; one more column of columns; the END of a "
                         "heading's section. "
                         "start / end of the whole note"}
_OF = {"type": "string", "description": "the block's id"}
_COLOR = {"type": "string", "description": "gray, brown, red, orange, yellow, green, blue, purple, pink, or default (none)"}
_FLAG = {"type": "boolean"}
_REF = {"type": "array", "items": {"type": "string"}}

SCHEMAS: list[dict] = [
    {"name": "note.format",
     "description": "Change what blocks ARE or how they LOOK, keeping their words: type, heading level, toggle, colours, "
                    "alignment, a to-do's tick, a callout's kind and icon, code language, a picture's caption and size. "
                    "Any number of blocks in one call.",
     "input_schema": {"type": "object", "properties": {
         "ids": _IDS, "within": _WITHIN, "section": _SECTION,
         "type": {"type": "string", "enum": ["paragraph", "heading", "bullet", "numbered", "todo", "toggle", "quote",
                                             "code", "callout", "math"]},
         "level": {"type": "integer", "description": "heading level 1-6"},
         "toggle": {"type": "boolean", "description": "a heading: true = collapsible, its section goes inside; false = plain"},
         "text_color": _COLOR, "background": {**_COLOR, "description": _COLOR["description"] + ". A callout takes the kind of that colour"},
         "align": {"type": "string", "enum": ["left", "center", "right", "justify"]},
         "checked": {"type": "boolean", "description": "a to-do: true = ticked (done), false = not"},
         "callout": {"type": "string", "enum": list(_CALLOUTS)},
         "icon": {"type": "string", "description": "a callout's emoji"},
         "language": {"type": "string", "description": "a code block's language"},
         "caption": {"type": "string", "description": "a picture's caption"},
         "title": {"type": "string", "description": "a live block's or diagram's title"},
         "width": {"type": "number", "description": "a picture's, live block's or column's width, percent of the page (100 = full)"},
         "height": {"type": "integer", "description": "a live block's height in px"},
         "view": {"type": "string", "enum": ["preview", "code", "split"], "description": "how a live block shows"},
         "start": {"type": "integer", "description": "a numbered list's first number"},
         "number": {"type": "boolean", "description": "titles: true = numbered 1., 1.1, 2.… in page order, again after a move "
                                                      "(ids [\"all headings\"]); false = their numbers taken off"},
         "bold": _FLAG, "italic": _FLAG, "underline": _FLAG, "strike": _FLAG},
         "required": ["ids"]}},
    {"name": "note.text",
     "description": "Change WORDS where they are: find + replace_with, or find + a style (bold, text_color, link…), in one call. "
                    "Everywhere in the note, or in some blocks; in tables, captions, code and formulas too. The rest is untouched.",
     "input_schema": {"type": "object", "properties": {
         "find": {"type": "string", "description": "the exact words (without it: the whole text of `ids`, to style it)"},
         "replace_with": {"type": "string", "description": "what they become; \"\" removes them. $…$ is a formula. Without `find`: "
                                                           "the whole new text of the ONE block in `ids` (rename a title)"},
         "ids": {**_IDS, "description": "optional: only in these blocks. " + _IDS["description"]}, "within": _WITHIN,
         "whole": {"type": "string", "enum": ["sentence", "block"], "description": "what is found grows to the whole sentence it "
                                                                              "is in (\"the sentence that starts with…\"), or to the block's whole text"},
         "texts": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                                               "required": ["id", "text"]},
                   "description": "to translate or reword a part: the whole new text of each of its blocks (titles, quotes, boxes, "
                                  "items; a table as \"a | b / c | d\"), all in ONE call. Each keeps its type, look and place."},
         "bold": _FLAG, "italic": _FLAG, "underline": _FLAG, "strike": _FLAG, "code": _FLAG,
         "text_color": _COLOR, "background": {**_COLOR, "description": "highlight: " + _COLOR["description"]},
         "link": {"type": "string", "description": "a web address; \"\" removes the link"},
         "nth": {"type": "integer", "description": "only that occurrence (1 = first, -1 = last)"},
         "whole_word": {"type": "boolean", "description": "default true: \"cat\" is not found in \"category\""},
         "match_case": _FLAG, "regex": _FLAG}}},
    {"name": "note.table",
     "description": "Change a table where it is: cells, rows, columns, order, colours. Rows go by their first cell's words "
                    "or a number (1 = first under the header; \"header\"), columns by their header or a number.",
     "input_schema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "the table's id"},
         "set": {"type": "array", "items": {"type": "object", "properties": {
             "row": {"type": "string"}, "column": {"type": "string"}, "text": {"type": "string"}}, "required": ["row", "column", "text"]},
             "description": "cells to rewrite"},
         "add_rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}, "description": "new rows, each its cells"},
         "after_row": {"type": "string", "description": "where rows are added (default: the end; \"start\")"},
         "add_columns": {"type": "array", "items": {"type": "object", "properties": {
             "header": {"type": "string"}, "cells": {"type": "array", "items": {"type": "string"}}}}},
         "after_column": {"type": "string", "description": "where columns are added (default: the end; \"start\")"},
         "delete_rows": _REF, "delete_columns": _REF,
         "order_rows": {**_REF, "description": "rows in their new order"},
         "order_columns": {**_REF, "description": "columns in their new order"},
         "sort_by": {"type": "string", "description": "column to sort the rows by (the header stays)"}, "descending": _FLAG,
         "style": {"type": "array", "items": {"type": "object", "properties": {
             "rows": _REF, "columns": _REF, "background": _COLOR, "text_color": _COLOR, "bold": _FLAG, "italic": _FLAG,
             "align": {"type": "string", "enum": ["left", "center", "right"]}}},
             "description": "looks of rows, columns, or where they cross"},
         "merge": {"type": "array", "items": {"type": "object", "properties": {
             "row": {"type": "string"}, "column": {"type": "string"}, "rows": {"type": "integer"}, "columns": {"type": "integer"}}},
             "description": "cells merged: from that cell, so many rows down and columns across"},
         "header_row": _FLAG, "header_column": _FLAG, "transpose": _FLAG},
         "required": ["id"]}},
    {"name": "note.insert",
     "description": "Add NEW blocks to the note, at a place.",
     "input_schema": {"type": "object", "properties": {
         "place": _PLACE, "of": _OF,
         "html": {"type": "string", "description": "the new blocks, in this app's html"}}, "required": ["place", "html"]}},
    {"name": "note.replace",
     "description": "Rewrite the content of a block (or, with `through`, of a run of blocks; with section: true, of a heading's "
                    "whole section). For a change of look, words, table cells or place use the other tools: they keep the rest.",
     "input_schema": {"type": "object", "properties": {
         "id": {"type": "string", "description": "block id"}, "html": {"type": "string", "description": "its new version, in this app's html"},
         "through": {"type": "string", "description": "optional: the last block of the run"}, "section": _SECTION,
         "shorten": {"type": "boolean", "description": "true only when the student asked for this part to be cut down"}},
         "required": ["id", "html"]}},
    {"name": "note.delete",
     "description": "Remove blocks (with what is nested in them). Any number in one call.",
     "input_schema": {"type": "object", "properties": {"ids": _IDS, "within": _WITHIN, "section": _SECTION}, "required": ["ids"]}},
    {"name": "note.move",
     "description": "Move blocks, unchanged, to a place, in the order given. Without a place: they "
                    "are put in the order given, in the places they have now (swap); `sort` sorts or reverses them. copy: true duplicates.",
     "input_schema": {"type": "object", "properties": {
         "ids": _IDS, "section": _SECTION, "place": _PLACE, "of": _OF,
         "sort": {"type": "string", "enum": ["a-z", "z-a", "reverse"], "description": "instead of a place: the blocks of a list put in "
                                                                                    "that order by the app"},
         "copy": {"type": "boolean", "description": "true: a copy goes there (right below when no place is given)"}}, "required": ["ids"]}},
    {"name": "note.wrap",
     "description": "Put existing blocks, kept as they are, in a box around them, or take them out of one: a callout, a toggle, a toggle "
                    "heading, columns side by side (one per block given). To turn a block INTO a callout: note.format.",
     "input_schema": {"type": "object", "properties": {
         "ids": _IDS, "section": _SECTION,
         "in": {"type": "string", "enum": ["callout", "toggle", "toggle_heading", "columns", "nothing"],
                "description": "\"nothing\": opens the box (ids = the callout, toggle or columns), keeping what is in it"},
         "title": {"type": "string", "description": "the toggle's title"}, "level": {"type": "integer"},
         "callout": {"type": "string", "enum": list(_CALLOUTS)}, "icon": {"type": "string"}}, "required": ["ids", "in"]}},
    {"name": "note.insert_live",
     "description": "Put a diagram (Mermaid) or a live HTML page (graph, simulation, calculator) in the note, or give an "
                    "existing live block new code (`replace`; read it first: note.read shows its code).",
     "input_schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["mermaid", "html"]},
         "code": {"type": "string", "description": "the Mermaid source or the whole page, as is"},
         "title": {"type": "string"}, "place": _PLACE, "of": _OF,
         "replace": {"type": "string", "description": "block id to replace instead"}}, "required": ["kind", "code"]}},
    {"name": "note.read",
     "description": "Read blocks of the note in full, as html in the form you write (a heading: its whole section). Only "
                    "needed when the outline doesn't show enough: it cuts long blocks and hides words' styles.",
     "input_schema": {"type": "object", "properties": {"ids": _IDS}, "required": ["ids"]}},
    {"name": "note.page", "description": "Rename the note (its page title, not a heading in it).",
     "input_schema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]}},
    {"name": "note.undo",
     "description": "Take back your changes: without arguments, all that your last request changed; `steps`: the last n "
                    "changes; `change`: that very one (its id in <your_changes>). redo: true does them again.",
     "input_schema": {"type": "object", "properties": {
         "steps": {"type": "integer"}, "change": {"type": "string"}, "redo": {"type": "boolean"}}}},
]

NOTICE = """
CHANGING THE OPEN NOTE. The note beside you is outlined at the end of the user's message, one
block per line: [id] what it is: its words. INDENTATION IS NESTING: lines indented under a block
are inside it. A plain heading's SECTION is the lines after it, down to the next heading of its
level or higher. You change the note with the note tools, and only with them: the student never
has to click, paste or insert anything.
PICK THE TOOL BY WHAT CHANGES, and give it every block at once:
- titles' numbers: note.format number, never by hand. Only when they ask for it, or when titles that have
  numbers were moved, added or deleted.
- what blocks are or look like (type, level, toggle, colour, alignment, a to-do's tick = checked,
  callout kind or icon, language, caption, size): note.format. "Titles in blue": ids ["all h2"].
- some words (replace, remove, bold, colour, highlight, link): note.text. Everywhere or in `ids`.
- a table's cells, rows, columns, order, colours: note.table. A table's "header row" is its top row
  (rows ["header"]), not the note's headings.
- place or order: note.move (sort for a list; a list of ids without a place = that order).
- a box AROUND blocks (callout, toggle, columns), or out of one: note.wrap. "Turn this into a
  callout / a quote / a list / a toggle": note.format with its type.
- new content: note.insert. A rewritten text: note.replace. Gone: note.delete.
- the page's name: note.page. "Undo", "put back what you removed", "as it was before": note.undo, with the
  `change` in <your_changes> when only that one; a block you deleted is no longer in the outline.
Never rewrite (note.replace) what one of the others changes: it would lose formats, pictures, ids.
Never read first what the outline already shows: act. note.read is for text the outline cuts and
for the styles of words; live blocks' code too. In what it returns <div data-keep="ab12cd34">…</div>
stands for a block you can't write (picture, live block, source pill): leave it where it must stay.
THE HTML you write: <h2>–<h6>, <p>, <ul>/<ol>/<li> (a list in an <li> is nested), to-dos
<ul><li><input type="checkbox"> …</li></ul> (checked: ticked), <table> with <th>, <blockquote>,
<hr>, maths $…$ (in a line) or $$…$$ (alone), callouts <div data-type="callout"
data-callout-type="TIP"><p>…</p></div> (kinds and their colours: TIP green, NOTE gray, IMPORTANT yellow, WARNING
orange, CAUTION red, FORMULA purple, EXAM pink, OVERVIEW blue, ANALOGY brown; "a red box" is CAUTION), toggles
<details><summary>title</summary>…</details> (a toggle heading: <summary><h3>…</h3></summary>),
columns <div data-type="columns"><div data-type="column">…</div><div data-type="column">…</div></div>,
code <pre><code class="language-python">…</code></pre>, <strong>, <em>, <u>, <s>, <code>, <a href>,
coloured words <span data-style-type="textColor" data-value="red">…</span> (backgroundColor: highlight),
a coloured block: data-text-color / data-background-color on its tag. Code the student asks to see
or copy is a code block, never a live page. note.insert_live is ONLY for a diagram or a page that
runs. A [[src:…]] token alone in a <p> becomes the real figure, table or quote there. A picture
marked BLANK or DOES NOT LOAD shows nothing: put the right figure in its place (workspace.find_elements,
workspace.look_at, then workspace.insert_figure with `replace`), or delete it. No source markers like [2].
HOW TO WORK:
- Do everything the student asked in this one message, then answer in a sentence or two. Several
  independent changes: several calls at once. Never ask permission for what they asked, never stop
  to ask them to say "continue".
- Exactly what they asked, nothing else: no other block, word, colour or order changes. A part deleted
  or moved: what mentions it elsewhere stays as it is (say it in your answer if it matters). Words
  given in quotes or after a colon are written as given.
- "this", "here", "the selected text": ids ["selection"] (<selection> below). "The second paragraph", "the
  last table": ids ["2nd paragraph"], ["last table"]. The app counts; you never do.
- A part translated or reworded: ALL of its words (title, quotes, boxes, list items, table cells), in ONE
  note.text call with `texts` (each block's id and its whole new text). Read it first if the outline cuts it.
- Each result tells you what the note holds now, with the ids of new blocks: use those next. NOT DONE
  means the note did not change: fix the call, or tell the student why it can't be done.
- Nothing changes without a tool call. Never say you changed something that no result shows. When
  what they name is not in the note, say so and change nothing. When they say something is wrong,
  look (note.read, the sources) before you answer.
""".strip()

_ALIASES = {"todo": "todo", "to-do": "todo", "checklist": "todo", "check": "todo", "checkbox": "todo", "bulletlistitem": "bullet",
            "numberedlistitem": "numbered", "checklistitem": "todo", "togglelistitem": "toggle", "codeblock": "code",
            "bulleted": "bullet", "ordered": "numbered", "number": "numbered", "text": "paragraph", "p": "paragraph",
            "formula": "math", "equation": "math", "box": "callout", "blockquote": "quote", "list": "bullet",
            "toggle_heading": "heading", "toggle heading": "heading", "bullet list": "bullet", "numbered list": "numbered"}


def _format_set(turn: NoteTurn, args: dict, ids: list[str]) -> tuple[dict, str]:
    s: dict = {}
    said: list[str] = []
    t = str(args.get("type") or "").strip().lower()
    if t:
        m = re.fullmatch(r"h(?:eading)?\s*_?([1-6])", t)
        if m:
            s["level"], t = int(m.group(1)), "heading"
        if t in ("toggle_heading", "toggle heading"):
            s["toggle"] = True
        t = _ALIASES.get(t, t)
        if t not in ("paragraph", "heading", "bullet", "numbered", "todo", "toggle", "quote", "code", "callout", "math"):
            raise NoteOpError(f"type “{t}”: use paragraph, heading, bullet, numbered, todo, toggle, quote, code, callout or math.")
        s["type"] = t
        said.append(f"as {'a ' if t not in ('code', 'math') else ''}{'to-do' if t == 'todo' else 'formula' if t == 'math' else t}")
    if args.get("level") not in (None, ""):
        try:
            s["level"] = max(1, min(6, int(re.sub(r"\D", "", str(args["level"])) or 0)))
        except ValueError:
            raise NoteOpError("level is 1 to 6.") from None
    if "level" in s:
        said.append(f"level {s['level']}")
    for key in ("toggle", "checked"):
        v = _bool(args.get(key))
        if v is not None:
            s[key] = v
            said.append({"toggle": ("collapsible", "not collapsible"), "checked": ("ticked", "not ticked")}[key][0 if v else 1])
    if args.get("text_color") not in (None, "") or args.get("color") not in (None, ""):
        s["text_color"] = color(args.get("text_color") or args.get("color"), "text_color")
        said.append("no text colour" if s["text_color"] == "default" else f"{s['text_color']} text")
    bg = args.get("background") if args.get("background") not in (None, "") else args.get("background_color")
    if bg not in (None, ""):
        s["background"] = color(bg, "background")
        said.append("no background" if s["background"] == "default" else f"{s['background']} background")
    if args.get("align") not in (None, ""):
        a = str(args["align"]).strip().lower().replace("centre", "center").replace("centered", "center")
        if a not in ("left", "center", "right", "justify"):
            raise NoteOpError("align is left, center, right or justify.")
        s["align"] = a
        said.append(f"aligned {a}" if a != "center" else "centred")
    if args.get("callout") not in (None, ""):
        c = str(args["callout"]).strip().upper()
        if c not in _CALLOUTS:
            raise NoteOpError(f"callout is one of {', '.join(_CALLOUTS)}.")
        # "The caution boxes blue": the colour they asked for, not a kind they never named (2026-12-04).
        if not (s.get("background") and turn.asked and not re.search(rf"\b(?:{_BOX_WORDS[c]})\b", turn.asked, re.I)):
            s["callout"] = c
            said.append(f"{c.lower()} callout")
    for key, word in (("icon", "icon"), ("language", "language"), ("caption", "caption"), ("title", "title"), ("view", "view")):
        if args.get(key) is not None and not (key == "icon" and args[key] == ""):
            s[key] = str(args[key]).strip().lower() if key in ("language", "view") else str(args[key]).strip()
            said.append(f"{word} {s[key][:40]}" if s[key] else f"no {word}")
    if "language" in s:
        s["language"] = {"js": "javascript", "ts": "typescript", "py": "python", "c++": "cpp", "c#": "csharp", "sh": "bash",
                         "shell": "bash", "yml": "yaml", "golang": "go"}.get(s["language"], s["language"])
    for key in ("width", "height", "start"):
        if args.get(key) in (None, ""):
            continue
        try:
            v = float(re.sub(r"[^\d.]", "", str(args[key])))
        except ValueError:
            raise NoteOpError(f"{key} is a number.") from None
        if key == "width":
            if "px" in str(args[key]) or v > 100:
                v = v / 7                                # px of the page's 700
            elif v <= 1:
                v *= 100
        s[key] = round(v, 1) if key == "width" else int(v)
        said.append(f"{key} {s[key]}{'%' if key == 'width' else ''}")
    for key, word in (("bold", "bold"), ("italic", "italic"), ("underline", "underlined"), ("strike", "struck")):
        v = _bool(args.get(key))
        if v is not None:
            s[key] = v
            said.append(word if v else f"not {word}")
    v = _bool(args.get("number"))
    if v is not None:
        titles = [str(b.get("text") or "") for b in turn.outline if b.get("type") == "heading"]
        had = sum(bool(re.match(r"\s*(?:\S+\s+)?\d+(?:\.\d+)*[.):]?\s", x)) for x in titles)
        if v and turn.asked and had < 2 and not _NUMBER_WORDS.search(turn.asked):
            raise NoteOpError("These titles have no numbers and the student did not ask for any: leave them so. Nothing is left to do about it.")
        s["number"] = v
        said.append("numbered in order" if v else "without numbers")
    if not s:
        raise NoteOpError("Say what to change: type, level, toggle, text_color, background, align, checked, callout, icon, "
                          "language, caption, title, width…")
    return s, ", ".join(said)


def _list_of_title(turn: NoteTurn, args: dict, ids: list[str], s: dict) -> None:
    """"Make the glossary a numbered list", aimed at the glossary's title."""
    if s.get("type") not in ("bullet", "numbered", "todo") or _bool(args.get("section")) is not None or len(ids) != 1:
        return
    n = flat_section(turn, ids[0])
    if not n:
        return
    under = [nt._line(turn.outline[i]) for i in _span(turn, ids[0])[1:6]]
    raise NoteOpError(f"{turn.label(ids[0])} is a title: this would make the title itself a list item. Give the ids of the blocks "
                      f"under it ({'; '.join(under)}), or \"section\": true for all of them.")


def _style(args: dict) -> tuple[dict, list[str]]:
    st: dict = {}
    said = []
    for key in ("bold", "italic", "underline", "strike", "code"):
        v = _bool(args.get(key))
        if v is not None:
            st[key] = v
            said.append(key if v else f"not {key}")
    if args.get("text_color") not in (None, ""):
        st["textColor"] = color(args["text_color"], "text_color")
        said.append("no colour" if st["textColor"] == "default" else st["textColor"])
    if args.get("background") not in (None, ""):
        st["backgroundColor"] = color(args["background"], "background")
        said.append("no highlight" if st["backgroundColor"] == "default" else f"{st['backgroundColor']} highlight")
    if args.get("link") is not None:
        link = str(args["link"]).strip()
        if link and not re.match(r"^(https?://|mailto:|/|#)", link):
            link = "https://" + link
        st["link"] = link
        said.append("a link" if link else "no link")
    return st, said


def _cells(turn: NoteTurn, args: dict) -> dict:
    """note.table's arguments, as the page reads them."""
    out: dict = {}
    for key in ("after_row", "after_column", "sort_by"):
        if args.get(key) not in (None, ""):
            out[key] = str(args[key])
    for key in ("delete_rows", "delete_columns", "order_rows", "order_columns"):
        v = args.get(key)
        if v not in (None, "", []):
            out[key] = [str(x) for x in (v if isinstance(v, list) else [v])]
    for key in ("descending", "header_row", "header_column", "transpose"):
        v = _bool(args.get(key))
        if v is not None:
            out[key] = v
    rows = args.get("add_rows")
    if rows:
        if isinstance(rows, list) and rows and not isinstance(rows[0], (list, dict)):
            rows = [rows]
        clean = []
        for r in rows:
            if isinstance(r, dict):
                r = r.get("cells") if isinstance(r.get("cells"), list) else list(r.values())
            clean.append([_cell(c) for c in (r if isinstance(r, list) else str(r).split("|"))])
        out["add_rows"] = clean
    cols = args.get("add_columns")
    if cols:
        if isinstance(cols, dict):
            cols = [cols]
        clean_c = []
        for c in cols if isinstance(cols, list) else [cols]:
            if isinstance(c, dict):
                clean_c.append({**({"header": _cell(c["header"])} if c.get("header") is not None else {}),
                                "cells": [_cell(x) for x in (c.get("cells") or [])]})
            elif isinstance(c, list) and c:
                clean_c.append({"header": _cell(c[0]), "cells": [_cell(x) for x in c[1:]]})
            else:
                clean_c.append({"header": _cell(c), "cells": []})
        out["add_columns"] = clean_c
    cells = args.get("set")
    if cells:
        if isinstance(cells, dict):
            cells = [cells]
        out["set"] = [{"row": str(c.get("row")), "column": str(c.get("column")), "text": _cell(c.get("text"))}
                      for c in cells if isinstance(c, dict)]
    style = args.get("style")
    if style:
        if isinstance(style, dict):
            style = [style]
        out["style"] = []
        for x in style:
            one: dict = {k: [str(v) for v in (x[k] if isinstance(x[k], list) else [x[k]])]
                         for k in ("rows", "columns") if x.get(k) not in (None, "", [])}
            if x.get("background") not in (None, ""):
                one["background"] = color(x["background"], "background")
            if x.get("text_color") not in (None, ""):
                one["text_color"] = color(x["text_color"], "text_color")
            if x.get("align"):
                one["align"] = str(x["align"]).lower()
            for k in ("bold", "italic"):
                if _bool(x.get(k)) is not None:
                    one[k] = _bool(x[k])
            out["style"].append(one)
    if args.get("merge"):
        m = args["merge"] if isinstance(args["merge"], list) else [args["merge"]]
        out["merge"] = [{"row": str(x.get("row")), "column": str(x.get("column")), "rows": int(x.get("rows") or 1),
                         "columns": int(x.get("columns") or 1)} for x in m if isinstance(x, dict)]
    if not out:
        raise NoteOpError("Say what to change in the table: set, add_rows, add_columns, delete_rows, delete_columns, "
                          "order_rows, order_columns, sort_by, style, merge, header_row…")
    return out


def _cell(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()


_TABLE_SAID = {"set": "cells", "add_rows": "new rows", "add_columns": "new columns", "delete_rows": "rows removed",
               "delete_columns": "columns removed", "order_rows": "rows in order", "order_columns": "columns in order",
               "sort_by": "sorted", "style": "looks", "merge": "merged cells", "header_row": "header", "header_column": "header",
               "transpose": "rows and columns swapped"}


def _block_count(html: str) -> int:
    """Blocks at the top of this html: more than one is more than a heading's line."""
    return len(re.findall(r"<(h[1-6]|p|ul|ol|table|blockquote|details|pre|hr|div)\b", re.sub(r"<(div|details|ul|ol|table|blockquote)\b[\s\S]*?</\1>",
                                                                                         r"<\1>", html), re.I))


#: Markdown's bold, written out of habit ("**Gain**: output"); not 2**3.
_MD_BOLD = re.compile(r"(?<![\w*])\*\*(?=\S)([^*\n]+?)(?<=\S)\*\*(?![\w*])")


def execute(tool: str, args: dict, turn: NoteTurn, worksheet: Any = None) -> tuple[str, dict]:
    """→ (what it does, in words; the operation for the page)."""
    # A single value written as a list in a string ('["callout"]').
    args = {k: m.group(1) if isinstance(v, str) and (m := re.fullmatch(r'\s*\["([^"\[\]]*)"\]\s*', v)) else v for k, v in args.items()}
    if tool == "note.read":
        refs = _listed(args.get("ids")) or _listed(args.get("id"))
        ids = blocks(turn, args)
        return (f"read {_these(turn, ids)}" if refs[:1] != ["all"] else "read the note"), {"action": "read", "ids": ids}

    if tool == "note.undo":
        turn.undid = True
    elif (not turn.undid and _UNDO.search(turn.asked or "")
          and any(not c.get("undone") for c in turn.changes)):
        # "Undo everything you just did": reversed by hand, change by change, a title came back
        # as a paragraph and a sub-item stayed nested (live 2026-12-04). Undo first, then the rest.
        raise NoteOpError("They asked to take changes back: note.undo does it exactly (no arguments = everything the "
                          "last request changed; `change` = one of <your_changes>). Call it first. Never reverse a "
                          "change by hand.")

    if tool == "note.format":
        ids = blocks(turn, args)
        s, said = _format_set(turn, args, ids)
        kinds = {turn.outline[turn.index(i)].get("type") for i in ids}
        if s.get("type") and any(x.strip().lower() in _WHOLE for x in _listed(args.get("ids"))) and len(kinds) > 2:
            # "All the paragraphs gray" as ids ["all"], type paragraph: every title and table flattened (Qwen 2026-12-03).
            raise NoteOpError(f"That would turn every block of the note ({len(ids)}, titles and tables too) into {s['type']}. "
                              f"To choose the {s['type']}s: ids [\"all {s['type']}s\"], and no `type`. To really change them, name the kinds.")
        if s.get("type") in ("callout", "quote") and len(ids) > 1:
            heads = [i for i in ids if turn.outline[turn.index(i)].get("type") == "heading"]
            under = {str(turn.outline[k]["id"]) for h in heads for k in _span(turn, h)[1:]}
            if heads and under & set(ids):
                # "The Security paragraph into a warning callout" took its title along: two boxes,
                # the title in one (live 2026-12-04).
                raise NoteOpError(f"Each block would become its own {s['type']}, the title {turn.label(heads[0])} too. Only its text: "
                                  f"leave the title out of ids. The title and its text in ONE box: note.wrap, in callout.")
        _list_of_title(turn, args, ids, s)
        op = {"action": "format", "ids": ids, "set": s}
        if _bool(args.get("section")):
            op["section"] = True
        return f"{_these(turn, ids)}: {said}", op

    if tool == "note.text" and args.get("texts"):
        many = args["texts"]
        if isinstance(many, str):
            try:
                many = json.loads(many)
            except ValueError:
                raise NoteOpError("`texts` is a list of {id, text}.") from None
        texts = []
        for x in many if isinstance(many, list) else []:
            if not isinstance(x, dict) or x.get("text") is None:
                continue
            bid = find(turn, x.get("id"))[0]
            if turn.outline[turn.index(bid)].get("type") in ("interactive", "columnList", "database"):
                raise NoteOpError(f"The {turn.label(bid)} has no text of its own: give the blocks in it.")
            texts.append({"id": bid, "replace": nt._no_citations(_MD_BOLD.sub(r"<strong>\1</strong>", str(x["text"])))})
        if not texts:
            raise NoteOpError("`texts` is a list of {id, text}: each block's whole new text.")
        op = {"action": "text", "text": {"texts": texts}, "ids": [t["id"] for t in texts]}
        left = _left_out(turn, [t["id"] for t in texts])
        if left:
            op["left"] = left
        return f"rewrite {_these(turn, op['ids'])}", op

    if tool == "note.text":
        if args.get("replace_with") is not None:
            args = {**args, "replace": args["replace_with"]}
        if re.search(r"<input\b[^>]*checkbox", str(args.get("replace") or ""), re.I):
            raise NoteOpError("To tick or untick to-dos: note.format with checked: true / false. Their words stay.")
        if args.get("replace") is not None and "**" not in str(args.get("find") or ""):
            args = {**args, "replace": _MD_BOLD.sub(r"<strong>\1</strong>", str(args["replace"]))}
        find_ = args.get("find")
        find_ = None if find_ in (None, "") else str(find_)
        ids = blocks(turn, args, need=False)
        if find_ and len(ids) == 1 and args.get("replace") is None and args.get("nth") in (None, "", 0):
            # "The Sampling title" of "2.1 Sampling": the title, number included.
            b = turn.outline[turn.index(ids[0])]
            if b.get("type") == "heading" and re.fullmatch(r"\s*(?:[^\W\d]+\s+)?\d+(?:\.\d+)*[.):]?\s*[·:–—-]?\s*" + re.escape(find_.strip())
                                                           + r"\s*", str(b.get("text") or ""), re.I):
                find_ = None
        if not ids and (args.get("ids") or args.get("within")):
            raise NoteOpError("No block of the note is meant by `ids`.")
        st, said = _style(args)
        text: dict = {}
        if find_ is None:
            if args.get("replace") not in (None, ""):
                if len(ids) != 1:
                    raise NoteOpError("Without `find`, replace_with is the whole new text of ONE block: give one id, one call per "
                                      "block. Or say which words change (`find`).")
                if turn.outline[turn.index(ids[0])].get("type") in ("table", "interactive", "columnList", "database"):
                    raise NoteOpError(f"That is the {turn.label(ids[0])}: use note.table for a table's cells, note.insert_live for a live block.")
                text["replace"] = nt._no_citations(str(args["replace"]))
            elif not ids:
                raise NoteOpError("Say which words (`find`) or which blocks (`ids`).")
        else:
            text["find"] = find_
        if args.get("replace") is not None and find_ is not None:
            text["replace"] = nt._no_citations(str(args["replace"]))
        if st:
            text["style"] = st
        if not st and "replace" not in text:
            raise NoteOpError("Say what they become in the same call: `replace_with`, or bold, italic, text_color, background, link…")
        whole = str(args.get("whole") or "").strip().lower()
        if whole in ("sentence", "block", "paragraph") and find_ is not None:
            text["whole"] = "sentence" if whole == "sentence" else "block"
        for key, name in (("match_case", "matchCase"), ("whole_word", "wholeWord"), ("regex", "regex")):
            v = _bool(args.get(key))
            if v is not None:
                text[name] = v
        if args.get("nth") not in (None, "", 0):
            try:
                text["nth"] = int(args["nth"])
            except (TypeError, ValueError):
                raise NoteOpError("nth is a number.") from None
        # Words looked for in (nearly) every block are looked for in the note: "bold in 15
        # blocks" read as 15 changes when two words were bold (live 2026-12-04).
        where = "" if not ids or (find_ is not None and len(ids) >= 0.8 * len(turn.outline)) else f" in {_these(turn, ids)}"
        if find_ is None and "replace" in text:
            what = f"{_these(turn, ids)} → “{text['replace'][:60]}”" + (f" ({', '.join(said)})" if said else "")
        elif find_ is not None and "replace" in text:
            what = (f"“{find_[:40]}” → “{text['replace'][:40]}”" if text["replace"] else f"remove “{find_[:40]}”") + where
            if said:
                what += f" ({', '.join(said)})"
        elif find_ is not None:
            what = f"“{find_[:40]}”: {', '.join(said)}{where}"
        else:
            what = f"{_these(turn, ids)}: {', '.join(said)}"
        return what, {"action": "text", "text": text, **({"ids": ids} if ids else {})}

    if tool == "note.table":
        ids = blocks(turn, args)
        tables = [i for i in ids if turn.outline[turn.index(i)].get("type") == "table"]
        if not tables:                              # a section's, a box's one table
            inside = [str(turn.outline[k]["id"]) for k in _span(turn, ids[0]) if turn.outline[k].get("type") == "table"]
            if len(inside) != 1 and turn.outline[turn.index(ids[0])].get("type") in ("columnList", "column"):
                raise NoteOpError("Those are columns side by side, not a table. One more column: note.insert, place inside, of the "
                                  "columnList. Their order: note.move a column before the other. Side by side no more: note.wrap in nothing.")
            if len(inside) != 1:
                every = [nt._line(b) for b in turn.outline if b.get("type") == "table"]
                raise NoteOpError("That block is not a table." + (f" The note's tables: {'; '.join(every[:6])}" if every else " The note has no table."))
            tables = inside
        t = _cells(turn, args)
        return f"the {turn.label(tables[0])}: {', '.join(dict.fromkeys(_TABLE_SAID[k] for k in t if k in _TABLE_SAID))}", \
            {"action": "table", "ids": tables[:1], "table": t}

    if tool == "note.delete":
        ids = blocks(turn, args)
        section = _section(turn, args, ids, "remove")
        n = sum(len(_span(turn, i)) if section else 1 + turn.under(turn.index(i)) for i in ids)
        what = f"remove {_these(turn, ids)}"
        if n > len(ids):
            what += f" ({n} blocks in all)" if section else f" and the {n - len(ids)} block{'s' if n - len(ids) > 1 else ''} in {'it' if len(ids) == 1 else 'them'}"
        return what, {"action": "delete", "ids": ids, **({"section": True} if section else {})}

    if tool == "note.move":
        ids = blocks(turn, args)
        copy = bool(_bool(args.get("copy")))
        sort = str(args.get("sort") or "").strip().lower().replace("_", "-").replace(" ", "")
        sort = {"az": "a-z", "asc": "a-z", "ascending": "a-z", "alphabetical": "a-z", "alphabetically": "a-z", "za": "z-a",
                "desc": "z-a", "descending": "z-a", "reversed": "reverse"}.get(sort, sort)
        if sort and not copy:
            if sort not in ("a-z", "z-a", "reverse"):
                raise NoteOpError("sort is a-z, z-a or reverse.")
            if len(ids) == 1:                       # a list's title, the box a list is in, one of its items
                ids = _list_at(turn, ids[0])
            return f"{'reverse' if sort == 'reverse' else 'sort'} {_these(turn, ids)}" + (" from Z to A" if sort == "z-a" else ""), \
                {"action": "move", "ids": ids, "sort": sort, **({"section": True} if _section(turn, args, ids, "move") else {})}
        lists = ("bulletListItem", "numberedListItem", "checkListItem", "toggleListItem")
        if (not copy and _SORT_ASKED.search(turn.asked or "")
                and all(turn.outline[turn.index(i)].get("type") in lists for i in ids)):
            # Sorted by hand, one move at a time, the order came out wrong (live 2026-12-04).
            raise NoteOpError("To sort a list, give its items (or one of them) with sort: \"a-z\" (or \"z-a\"): "
                              "the app puts them in order. No place.")
        where = _where(turn, args, need=False)
        section = _section(turn, args, ids, "copy" if copy else "move")
        if not where and not copy and len(ids) < 2:
            raise NoteOpError("Say where: `place` (before, after or inside) and `of` (a block's id), or place: start / end.")
        n = sum(len(_span(turn, i)) for i in ids) if section else 0
        what = f"{'copy' if copy else 'move'} {_these(turn, ids)}" + (f" with {'its' if len(ids) == 1 else 'their'} section ({n} blocks)" if n > len(ids) else "") + (
            f" {_place(turn, where)}" if where else "" if copy else " into this order")
        return what, {"action": "move", "ids": ids, **where, **({"section": True} if section else {}), **({"copy": True} if copy else {})}

    if tool == "note.wrap":
        ids = blocks(turn, args)
        kind = str(args.get("in") or args.get("kind") or "").strip().lower().replace(" ", "_").replace("-", "_")
        kind = {"none": "nothing", "unwrap": "nothing", "out": "nothing", "column": "columns", "box": "callout", "toggle_list": "toggle"}.get(kind, kind)
        if kind.upper().removesuffix("_CALLOUT").removesuffix("_BOX") in _CALLOUTS:
            args = {"callout": kind.upper().removesuffix("_CALLOUT").removesuffix("_BOX"), **args}
            kind = "callout"
        if kind == "nothing":
            return f"open {_these(turn, ids)}, keeping what is in it", {"action": "unwrap", "ids": ids}
        if kind not in ("callout", "toggle", "toggle_heading", "columns"):
            raise NoteOpError("`in` is callout, toggle, toggle_heading, columns or nothing.")
        w: dict = {"kind": kind}
        if args.get("title"):
            w["title"] = str(args["title"]).strip()
        if args.get("callout"):
            c = str(args["callout"]).strip().upper()
            if c not in _CALLOUTS:
                raise NoteOpError(f"callout is one of {', '.join(_CALLOUTS)}.")
            w["callout"] = c
        if args.get("icon"):
            w["icon"] = str(args["icon"]).strip()
        if args.get("level"):
            w["level"] = max(1, min(6, int(re.sub(r"\D", "", str(args["level"])) or 3)))
        if kind == "callout" and len(ids) == 1 and turn.outline[turn.index(ids[0])].get("type") == "quote":
            # A quote "made a box": not a quote in a box.
            return f"{_these(turn, ids)}: as a callout", {"action": "format", "ids": ids, "set": {
                "type": "callout", **{k: w[k] for k in ("callout", "icon") if k in w}}}
        if kind in ("toggle", "toggle_heading") and not w.get("title"):
            b = turn.outline[turn.index(ids[0])]
            whole = {str(turn.outline[k]["id"]) for k in _span(turn, ids[0])}
            if b.get("type") == "heading" and not b.get("toggle") and set(ids) <= whole:
                # A section put "in a toggle": its heading folds, the section inside. A toggle
                # around it showed the title twice (live 2026-12-04, "Calvin cycle" in "Calvin cycle").
                return f"{_these(turn, ids[:1])}: collapsible, its section inside", \
                    {"action": "format", "ids": ids[:1], "set": {"toggle": True}}
        section = _section(turn, args, ids, "put it in with")
        names = {"callout": "a callout", "toggle": "a toggle", "toggle_heading": "a toggle heading", "columns": "columns"}
        return f"put {_these(turn, ids)} in {names[kind]}" + (f" “{w['title'][:40]}”" if w.get("title") else ""), \
            {"action": "wrap", "ids": ids, "wrap": w, **({"section": True} if section else {})}

    if tool == "note.page":
        title = re.sub(r"\s+", " ", str(args.get("title") or "")).strip()[:200]
        if not title:
            raise NoteOpError("Give the new title.")
        return f"rename the note to “{title[:80]}”", {"action": "page", "page": {"title": title}}

    if tool == "note.undo":
        op: dict = {"action": "undo"}
        redo = bool(_bool(args.get("redo")))
        if redo:
            op["redo"] = True
        verb = "do again" if redo else "take back"
        if args.get("change"):
            op["change"] = str(args["change"]).strip().strip("[]")
            known = [c for c in turn.changes if str(c.get("id")) == op["change"]]
            return f"{verb} “{str(known[0].get('what'))[:80]}”" if known else f"{verb} that change", op
        if args.get("steps") not in (None, ""):
            try:
                op["steps"] = max(1, min(30, int(args["steps"])))
            except (TypeError, ValueError):
                op["steps"] = 1
            return f"{verb} the last {op['steps']} changes" if op["steps"] > 1 else f"{verb} the last change", op
        return f"{verb} the last request's changes", op

    if tool == "note.insert":
        where = _where(turn, args, need=True)
        side, at = next(iter(where.items()))
        html, recs = nt._html_op(turn, worksheet, _items(turn, _lines(str(args.get("html") or "")), where), at=at)
        return f"add {_what_html(html)} {_place(turn, where)}", {"action": "insert", **where, "html": html, **({"inserts": recs} if recs else {})}

    if tool == "note.insert_live":
        kind, title = str(args.get("kind") or ""), str(args.get("title") or "")
        if args.get("replace"):
            bid = find(turn, args.get("replace"))[0]
            block = nt.live_block(kind, str(args.get("code") or ""), title)
            old = turn.outline[turn.index(bid)].get("type") == "interactive"
            return (f"change the {turn.label(bid)}" if old else f"replace the {turn.label(bid)} with a live block"), \
                {"action": "replace", "ids": [bid], "html": block}
        block = nt.live_block(kind, str(args.get("code") or ""), title)
        where = _where(turn, args, need=False) or {"after": "end"}
        return f"add a {'diagram' if kind == 'mermaid' else 'live block'} {_place(turn, where)}", {"action": "insert", **where, "html": block}

    if tool == "note.replace":
        bid = find(turn, args.get("id") or (_listed(args.get("ids")) or [None])[0])[0]
        through = turn.resolve(args.get("through")) if args.get("through") not in (None, "") else None
        raw = _lines(str(args.get("html") or ""))
        section = bool(_bool(args.get("section"))) and not through
        if not section and not through and args.get("section") in (None, "") and flat_section(turn, bid):
            # Its title again and more under it: the section is what is rewritten.
            m = re.match(r"\s*<h[1-6]\b[^>]*>(.*?)</h[1-6]>\s*<", raw, re.S | re.I)
            if m and _words(re.sub(r"<[^>]+>", "", m.group(1))) == _words(turn.outline[turn.index(bid)].get("text")):
                section = True
        ids = turn.run(bid, through)[0] if through else [bid]
        raw = _items(turn, raw, {"after": bid})
        html, recs = nt._html_op(turn, worksheet, raw if through or section else nt._same_type(turn, bid, raw), at=bid)
        flat = flat_section(turn, bid) if not through else 0
        if flat and not section and _block_count(html) > 1:
            raise NoteOpError(f"This replaces only the line of the {turn.label(bid)}: the {flat} blocks under it would stay, after "
                              "your new version of them. Pass \"section\": true to rewrite the whole section, or give only the title's line.")
        last = through
        if section and flat:
            last = str(turn.outline[_span(turn, bid)[-1]]["id"])
        _keep_special(turn, bid, last, html, section=section and bool(flat))
        if not through and not args.get("shorten"):
            if section and flat:
                _keep_section(turn, bid, html)
            else:
                nt._keep_the_rest(turn, bid, html)
        n = len(_span(turn, bid)) if section else 0
        what = (f"rewrite the section {turn.label(bid).replace('heading ', '')} ({n} blocks)" if section and n > 1
                else f"rewrite {_these(turn, ids)}")
        return what, {"action": "replace", "ids": ids, "html": html, **({"section": True} if section else {}), **({"inserts": recs} if recs else {})}

    raise NoteOpError(f"Unknown note tool {tool}.")


def _left_out(turn: NoteTurn, ids: list[str]) -> list[str]:
    """The part being rewritten, its blocks with words that the call left as they were."""
    at = sorted(turn.index(i) for i in ids)
    heads = [i for i in range(at[0], -1, -1) if turn.outline[i].get("type") == "heading"]
    for h in heads:
        span = _span(turn, str(turn.outline[h]["id"]))
        if at[-1] in span:
            break
    else:
        return []
    words = [i for i in span if turn.outline[i].get("type") not in ("callout", "columnList", "column", "interactive", "image")
             and str(turn.outline[i].get("text") or "").strip()]
    rest = [i for i in words if str(turn.outline[i]["id"]) not in ids]
    if not rest or len(rest) > 15 or len(ids) < max(2, len(words) // 3):
        return []
    return [nt._line({**turn.outline[i], "depth": 0}, 60) for i in rest]


def _keep_special(turn: NoteTurn, bid: str, last: str | None, html: str, *, section: bool) -> None:
    """A rewrite never drops a picture, a live block, columns or a database by accident."""
    first = turn.index(bid)
    end = _span(turn, bid)[-1] if section else (turn.index(last) if last else first)
    end += turn.under(end) if not section else 0
    if first == end and (nt.TOKEN.search(html) or "data-sb-blocks" in html):
        return                                      # one picture for another
    if first == end and turn.outline[first].get("type") == "image" and not re.search(r"<(?:img|figure)\b", html, re.I):
        return                                      # a picture named by itself, for something else
    kept = nt._KEEP_ID.findall(html)
    special = {**nt.KEPT_TYPES, "database": "database", "button": "button"}
    lost = [b for b in turn.outline[first:end + 1] if b.get("type") in special
            and not any(str(b.get("id")).startswith(k) for k in kept)]
    if not lost:
        return
    names = ", ".join(f"the {special[b['type']]} [{str(b.get('id'))[:nt.SHORT]}]"
                      + (f" “{str(b.get('text'))[:40]}”" if b.get("text") else "") for b in lost[:4])
    keep = " ".join(f'<div data-keep="{str(b.get("id"))[:nt.SHORT]}"></div>' for b in lost[:4])
    raise NoteOpError(f"This would remove {names}. To add something beside it, use note.insert; to change its look or caption, "
                      f"note.format; a live block's code, note.insert_live with `replace`. To rewrite around it, put {keep} in your html where it "
                      "should stay. To remove it, note.delete.")


def _keep_section(turn: NoteTurn, bid: str, html: str) -> None:
    part = [turn.outline[i] for i in _span(turn, bid)]
    had = sum(len(str(b.get("text") or "")) for b in part)
    if len(part) < 4 or had < 240 or nt._text_len(html) >= had * 0.5:
        return
    raise NoteOpError(f"This would replace the {len(part)} blocks of {turn.label(bid)} with much less: the rest would be lost. Rewrite only "
                      "the block that changes, by its own id. (When the student asked for this part to be cut down, pass \"shorten\": true.)")


_WHAT = (("data-sb-blocks", "a block"), ("data-type=\"callout\"", "a callout"), ("data-type=\"columns\"", "columns"), ("<table", "a table"),
         ("<pre", "code"), ("<details", "a toggle"), ("type=\"checkbox\"", "to-dos"), ("<blockquote", "a quote"), ("<ul", "a list"),
         ("<ol", "a list"), ("<hr", "a divider"), ("<h", "a heading"), ("[[src:", "a source item"), ("<p", "a paragraph"))


def _lines(html: str) -> str:
    """The outline's ⏎, copied into html: a line break."""
    html = re.sub(r"<pre\b.*?</pre>", lambda m: re.sub(r"[ \t]*\n", "\n", re.sub(r" *⏎ ?", "\n", m.group())), html, flags=re.S | re.I)
    return re.sub(r"\s*⏎\s*", "<br>", html)


def _items(turn: NoteTurn, html: str, where: dict) -> str:
    """Bare <li>s: items of the list they are put in. A bare checkbox: a to-do."""
    if re.match(r"\s*<input\b[^>]*checkbox", html, re.I):
        rows = [x for x in re.split(r"(?=<input\b[^>]*checkbox)", html, flags=re.I) if x.strip()]
        return "<ul>" + "".join(f"<li>{x.strip()}</li>" for x in rows) + "</ul>"
    if not re.match(r"\s*<li\b", html, re.I):
        return html
    bid = next(iter(where.values()))
    kind = ""
    if bid in turn.ids():
        i = turn.index(bid)
        near = [i, i + 1] if "inside" in where else [i]
        kind = next((str(turn.outline[k].get("type")) for k in near if k < len(turn.outline)
                     and turn.outline[k].get("type") in ("bulletListItem", "numberedListItem", "checkListItem")), "")
    if kind == "checkListItem" and "checkbox" not in html:
        html = re.sub(r"<li\b([^>]*)>", r'<li\1><input type="checkbox">', html)
    return f"<ol>{html}</ol>" if kind == "numberedListItem" else f"<ul>{html}</ul>"


def _list_at(turn: NoteTurn, bid: str) -> list[str]:
    """The list a title, a box or one of its items stands for."""
    i = turn.index(bid)
    lists = ("bulletListItem", "numberedListItem", "checkListItem", "toggleListItem")
    if turn.outline[i].get("type") in lists and not turn.under(i):
        d, kind = turn.depth(i), turn.outline[i].get("type")
        def run(step: int) -> list[int]:
            out, k = [], i + step
            while 0 <= k < len(turn.outline) and turn.depth(k) >= d:
                if turn.depth(k) == d:
                    if turn.outline[k].get("type") != kind:
                        break
                    out.append(k)
                k += step
            return out
        at = sorted(run(-1) + [i] + run(1))
    else:
        span = _span(turn, bid)[1:] or list(range(i + 1, i + 1 + turn.under(i)))
        at = [k for k in span if turn.outline[k].get("type") in lists]
        at = [k for k in at if turn.depth(k) == turn.depth(at[0])]
    if len(at) < 2:
        raise NoteOpError("Give the ids of the blocks to sort.")
    return [str(turn.outline[k]["id"]) for k in at]


def _what_html(html: str) -> str:
    n = _block_count(html)
    if n > 1:
        return f"{n} blocks"
    return next((name for mark, name in _WHAT if mark in html), "a block")


# ── what the model sees besides the outline ─────────────────────────────────

_UNDO = re.compile(r"\b(?:undo|revert|take (?:it|that|this|them) back|put (?:it|that|them|\w+ \w+) back|bring (?:it|that|them|\w+ \w+) back|"
                   r"as it was|annule|annuler|remets|remettre|défais|reviens)\b", re.I)


def context(turn: NoteTurn) -> str:
    """The note's title, what is selected, what was changed: after the outline."""
    from services.text_hygiene import untrusted as safe
    out = []
    if turn.title:
        out.append(f"<page_title>{safe(turn.title[:200])}</page_title>")
    sel = turn.selection or {}
    ids = [str(i) for i in sel.get("ids") or [] if str(i) in turn.ids()]
    if ids:
        lines = safe("\n".join(nt._line(turn.outline[turn.index(i)]) for i in ids[:30]))
        words = f"\nthe words “{safe(str(sel['text'])[:400])}” of it" if sel.get("text") else ""
        out.append(f"<selection>the student has selected in the note:\n{lines}{words}\n</selection>")
    elif sel.get("cursor") and str(sel["cursor"]) in turn.ids():
        out.append("<selection>nothing is selected; the student's cursor is in:\n"
                   + safe(nt._line(turn.outline[turn.index(str(sel["cursor"]))])) + "\n</selection>")
    if turn.changes:
        lines = "\n".join(f"{str(c.get('id'))}: {safe(str(c.get('what'))[:140])}{' (undone)' if c.get('undone') else ''}" for c in turn.changes[-8:])
        out.append(f"<your_changes>since the page was opened, oldest first:\n{lines}\n</your_changes>")
        last = next((c for c in reversed(turn.changes) if not c.get("undone")), None)
        if last and _UNDO.search(turn.asked or ""):
            out.append(f"They ask to take something back: note.undo does it exactly (change \"{last.get('id')}\" is your last: "
                       f"{safe(str(last.get('what'))[:100])}). Never rewrite or re-add it by hand.")
    return "\n".join(out)
