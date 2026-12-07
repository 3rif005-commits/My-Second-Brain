"""The study guide on the worksheet's engine: map → write → check → fix (Phase 3,
docs/plans/2026-11-29-guide-phase3.md).

  map    — the chapter plan (`chaptered.plan`, unchanged) is saved as `note_units`
           rows (skill "study-guide"), one per chapter, and its skeleton goes into
           the note. Nothing is written yet; **Write all** writes.
  write  — one call per chapter, in parallel (`chaptered._write_chapter`: the
           study-guide instructions UNCHANGED plus the engine note). Each chapter
           lands in its heading as it arrives; its <h3> sections become sub-units,
           bound by heading order.
  check  — free, per chapter: an Overview box, page links that point somewhere,
           depth for its own pages, and coverage: every table and formula the PDF
           reader found on its pages must be in it.
  fix    — Redo / Redo with a note of a chapter or of one section, with Keep / Back.

The study-guide instructions are never edited (HARNESS.md): every call is today's
prompt plus an engine note.

Storage, without a migration: a chapter's pages per source are in `rules`
([{"source": 1, "pages": [3, 4]}]); what the coverage check found missing is in
`needs` ([{"resource_id", "page", "text", "what"}]) — the viewer marks those pages.
"""
from __future__ import annotations

import contextvars
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Iterator

from services import privacy

logger = logging.getLogger(__name__)

SKILL = "study-guide"
WORKERS = 4
NOT_WRITTEN = "<p><em>Not written yet.</em></p>"
GREY = '<span data-style-type="textColor" data-value="gray">'
#: keys of chapter rows are 1, 2, …; a chapter's sections are 1.1, 1.2, …
STEP = 1000


def is_guide(rows: list[dict]) -> bool:
    return any(r.get("skill") == SKILL for r in rows)


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def page_runs(pages) -> str:
    """[3, 4, 5, 9] → "3–5, 9"."""
    ps = sorted({int(p) for p in pages})
    runs: list[str] = []
    i = 0
    while i < len(ps):
        j = i
        while j + 1 < len(ps) and ps[j + 1] == ps[j] + 1:
            j += 1
        runs.append(str(ps[i]) if i == j else f"{ps[i]}–{ps[j]}")
        i = j + 1
    return ", ".join(runs)


def _pages_line(pages: dict[int, set[int]], sources: list[dict]) -> str:
    parts = []
    for src in sorted(pages):
        if pages[src] and 0 < src <= len(sources):
            title = sources[src - 1].get("title") or f"Source {src}"
            parts.append(f"{title} p. {page_runs(pages[src])}")
    return " · ".join(parts)


# ── map ─────────────────────────────────────────────────────────────────────

def skeleton_html(outline: dict, sources: list[dict]) -> str:
    """The guide before anything is written: its title, and each chapter's
    heading with a grey "covers" line, its pages, and "Not written yet." """
    parts = [f'<h1 data-unit="">{_esc(outline["title"])}</h1>']
    for n, ch in enumerate(outline["chapters"], start=1):
        parts.append(f'<h2 data-unit="{n}">{_esc(ch["title"])}</h2>')
        if ch.get("covers"):
            parts.append(f"<p>{GREY}{_esc(ch['covers'])}</span></p>")
        line = _pages_line(ch["pages"], sources)
        if line:
            parts.append(f"<p>{GREY}{_esc(line)}</span></p>")
        parts.append(NOT_WRITTEN)
    return "\n".join(parts)


def _rules(pages: dict[int, set[int]]) -> list[dict]:
    return [{"source": int(s), "pages": sorted(int(p) for p in ps)}
            for s, ps in sorted(pages.items()) if ps]


def _pages(rules) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    for r in rules or []:
        if isinstance(r, dict) and str(r.get("source", "")).isdigit():
            out.setdefault(int(r["source"]), set()).update(int(p) for p in r.get("pages") or []
                                                           if str(p).isdigit())
    return out


def _first_page(pages: dict[int, set[int]], source_ids: list[str]) -> tuple[str | None, int | None]:
    for src in sorted(pages):
        if pages[src] and 0 < src <= len(source_ids):
            return source_ids[src - 1], min(pages[src])
    return None, None


def plan_rows(note_id: str, user_id: str, outline: dict, source_ids: list[str],
              focus: str = "") -> list[dict]:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    base = {"note_id": note_id, "user_id": user_id, "skill": SKILL, "label": "", "quote": "",
            "importance": "", "needs": [], "problems": [], "state": "planned", "updated_at": now}
    # The title row keeps the student's request: Write all and every Redo use it.
    rows = [{**base, "key": "", "parent_key": None, "depth": 1, "title": outline["title"],
             "question": (focus or "")[:1000], "resource_id": None, "page": None,
             "kind": "guide", "rules": [], "position": 0}]
    for n, ch in enumerate(outline["chapters"], start=1):
        rid, page = _first_page(ch["pages"], source_ids)
        rows.append({**base, "key": str(n), "parent_key": "", "depth": 2, "title": ch["title"],
                     "question": ch.get("covers") or "", "resource_id": rid, "page": page,
                     "kind": "chapter", "rules": _rules(ch["pages"]), "position": n * STEP})
    return rows


def _db():
    from services.database import get_supabase
    return get_supabase()


def save_plan(note_id: str, user_id: str, rows: list[dict]) -> list[dict]:
    db = _db()
    db.table("note_units").delete().eq("note_id", note_id).execute()
    db.table("note_units").insert(rows).execute()
    return rows


def estimate_write(note_id: str, user_id: str) -> dict:
    """What Write all would cost: the chaptered guide's own estimate (the plan
    call is already paid, so this errs high)."""
    from services.workspace import synthesis
    e = synthesis.estimate_synthesis(note_id, user_id, "chapters")
    return {"usd": e.get("usd")}


def map_result(note_id: str, user_id: str, focus: str = "") -> dict | None:
    """The /study-guide job on the loop: plan the chapters, save them, return the
    skeleton. None when the plan is unusable (fewer than two chapters, a failed
    call): the caller writes the guide in one call, as before."""
    from services.workspace import chaptered, skill_run, units
    blocks, source_ids = skill_run._blocks_for(note_id)
    outline = chaptered.plan(blocks, user_id, focus)
    if outline is None:
        return None
    rows = save_plan(note_id, user_id, plan_rows(note_id, user_id, outline, source_ids, focus))
    return {"kind": "units", "guide": True, "html": skeleton_html(outline, blocks),
            "source_ids": source_ids, "units": units.public(rows),
            "found": {"chapters": len(outline["chapters"])},
            "solve": estimate_write(note_id, user_id)}


def part_skeleton(note_id: str, user_id: str, key: str) -> dict:
    """A chapter's heading, put back when it left the note (live 2026-12-02: a plan whose
    chapters were all gone from the note could not be written at all). → {key, title,
    html, after: the chapters before it, nearest first | before: the ones after it}."""
    from services.workspace import skill_run, units
    rows = units.load_rows(note_id, user_id)
    outline, _ = outline_from_rows(rows)
    keys = [c["key"] for c in outline["chapters"]]
    row = next((r for r in rows if r["key"] == key), None)
    chapter = key if key in keys else (row or {}).get("parent_key")
    if chapter not in keys:
        raise ValueError("That part is not in this guide's plan.")
    i = keys.index(chapter)
    blocks, _ = skill_run._blocks_for(note_id)
    one = {"title": "", "chapters": [outline["chapters"][i]]}
    html = skeleton_html(one, blocks).replace('<h2 data-unit="1">', f'<h2 data-unit="{chapter}">')
    return {"key": chapter, "title": outline["chapters"][i]["title"], "guide": True,
            "html": _H1.sub("", html).strip(),
            "after": list(reversed(keys[:i])), "before": keys[i + 1:]}


def outline_from_rows(rows: list[dict]) -> tuple[dict, str]:
    """The stored rows → the outline `chaptered` writes from, and the focus."""
    root = next((r for r in rows if r["key"] == ""), None)
    if root is None:
        raise ValueError("This note has no study-guide plan: run /study-guide first.")
    chapters = sorted((r for r in rows if r.get("parent_key") == "" and r.get("kind") == "chapter"),
                      key=lambda r: r["position"])
    outline = {"title": root["title"],
               "chapters": [{"key": r["key"], "title": r["title"], "covers": r["question"] or "",
                             "pages": _pages(r.get("rules"))} for r in chapters]}
    return outline, root.get("question") or ""


# ── a chapter lands ─────────────────────────────────────────────────────────

_H1 = re.compile(r"<h1\b[^>]*>.*?</h1>", re.I | re.S)
_HEAD = re.compile(r"<h([23])\b([^>]*)>(.*?)</h\1>", re.I | re.S)
_UNIT_ATTR = re.compile(r'\sdata-unit="[^"]*"')
_ANCHOR = re.compile(r'data-anchor="(\d+):p:(\d+)')
_TAGS = re.compile(r"<[^>]+>")


def _plain(html: str) -> str:
    import html as html_lib
    # A space for each tag: table cells and list items are words apart.
    return re.sub(r"\s+", " ", html_lib.unescape(_TAGS.sub(" ", html or ""))).strip()


def key_headings(html: str, key: str, *, section: bool = False) -> tuple[str, list[dict]]:
    """Tag the chapter's <h2> with its key and each <h3> with key.1, key.2, …
    (a section's own <h3> with its key). Returns the HTML and the sections found:
    [{key, title, source, page}] in order."""
    out, pos, sections = [], 0, []
    h2_done = section
    for m in _HEAD.finditer(html):
        level, attrs, inner = m.group(1), _UNIT_ATTR.sub("", m.group(2)), m.group(3)
        new_key = None
        if level == "2" and not h2_done:
            new_key, h2_done = key, True
        elif level == "3":
            if section:
                new_key = key if not sections else None
                if new_key:
                    sections.append({"key": key})
            else:
                new_key = f"{key}.{len(sections) + 1}"
                sections.append({"key": new_key})
            if new_key:
                a = _ANCHOR.search(attrs)
                sections[-1].update({"title": _plain(inner)[:300],
                                     "source": int(a.group(1)) if a else None,
                                     "page": int(a.group(2)) if a else None})
        unit = f' data-unit="{new_key}"' if new_key is not None else ""
        tag = f"<h{level}{attrs}{unit}>"
        out.append(html[pos:m.start()] + tag + inner + f"</h{level}>")
        pos = m.end()
    out.append(html[pos:])
    return "".join(out), sections


def section_pages(sections: list[dict], chapter: dict[int, set[int]]) -> list[dict[int, set[int]]]:
    """Each section's pages: from its page link to the page before the next
    section's link in the same source, inside the chapter's pages. A section
    without a link gets the chapter's pages."""
    out = []
    for i, s in enumerate(sections):
        src, start = s.get("source"), s.get("page")
        if not src or not start or not chapter.get(src):
            out.append({k: set(v) for k, v in chapter.items()})
            continue
        nxt = next((t["page"] for t in sections[i + 1:]
                    if t.get("source") == src and t.get("page") and t["page"] > start), None)
        end = (nxt - 1) if nxt else max(chapter[src])
        pages = {p for p in chapter[src] if start <= p <= max(start, end)}
        out.append({src: pages or {start}})
    return out


# ── checks, free ────────────────────────────────────────────────────────────

THIN = "thin for its pages"
_GREEK = {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ζ": "zeta",
          "η": "eta", "θ": "theta", "λ": "lambda", "μ": "mu", "π": "pi", "ρ": "rho",
          "σ": "sigma", "τ": "tau", "φ": "phi", "ω": "omega", "Δ": "delta", "Σ": "sigma",
          "Ω": "omega", "∞": "infty", "√": "sqrt"}
_LATEX_ATTR = re.compile(r'data-latex="([^"]*)"')
_WORDS = re.compile(r"[a-z0-9]{3,}")


def _alnum(text: str) -> str:
    for k, v in _GREEK.items():
        text = text.replace(k, v)
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _grams(s: str, n: int = 3) -> set[str]:
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def _table_words(md: str) -> set[str]:
    cells = " ".join(c for line in (md or "").splitlines() if not re.fullmatch(r"[\s|:-]*", line)
                     for c in line.split("|"))
    return set(_WORDS.findall(cells.lower())) - {"col", "the", "and"}


def _table_mark(md: str) -> str:
    cells = [c.strip() for line in (md or "").splitlines() for c in line.split("|")
             if c.strip() and not re.fullmatch(r"[\s:-]*", c)]
    return max(cells, key=len, default="")[:120]


def covered(el: dict, words: set[str], grams: set[str]) -> bool:
    """Is this table or formula in the chapter? Tables by their cell words, a
    formula by the letters and digits it is made of (LaTeX in the note, PDF text
    in the element). Too little to tell → counted as covered."""
    if el.get("element_type") == "table":
        w = _table_words(el.get("content") or "")
        return len(w) < 3 or len(w & words) / len(w) >= 0.5
    f = _alnum(el.get("content") or "")
    if len(f) < 6:
        return True
    g = _grams(f)
    return len(g & grams) / len(g) >= 0.5


def chapter_problems(html: str, pages: dict[int, set[int]], sources: list[dict],
                     elements: list[dict], source_ids: list[str], *,
                     section: bool = False, truncated: bool = False) -> tuple[list[str], list[dict]]:
    """What the free checks find in one chapter (or section) → (problems, missing
    elements for the viewer)."""
    from services.workspace.chaptered import pages_of
    from services.workspace.guide_check import SLIDE_LIKE_BELOW, THIN_BELOW
    from services.workspace.note_score import score_note
    problems: list[str] = []
    if not section and 'data-callout-type="OVERVIEW"' not in html:
        problems.append("no Overview box")
    s = score_note(html, source_count=len(sources))
    if s.anchor_validity < 1.0:
        problems.append("a page link points nowhere (" + "; ".join(s.anchor_problems[:2]) + ")")
    if s.anchored_h3 == 0 and "<h3" in html.lower():
        problems.append("no section has a page link to its source")
    chars = n_pages = 0
    for src, ps in pages.items():
        if 0 < src <= len(sources):
            text = pages_of(sources[src - 1].get("text") or "")
            chars += sum(len(text.get(p, "")) for p in ps)
            n_pages += len(ps)
    if chars and n_pages and chars / n_pages < SLIDE_LIKE_BELOW:
        ratio = s.text_chars / chars
        if ratio < THIN_BELOW:
            problems.append(f"{THIN}: {ratio:.2f} characters per source character "
                            f"(under {THIN_BELOW:g})")
    text = _plain(html) + " " + " ".join(_LATEX_ATTR.findall(html))
    words = set(_WORDS.findall(text.lower()))
    grams = _grams(_alnum(text))
    by_id = {rid: i for i, rid in enumerate(source_ids, start=1)}
    missing: list[dict] = []
    for el in elements:
        src = by_id.get(str(el.get("resource_id")))
        if not src or el.get("page") not in pages.get(src, ()):
            continue
        if covered(el, words, grams):
            continue
        what = "table" if el["element_type"] == "table" else "formula"
        mark = (_table_mark(el.get("content") or "") if what == "table"
                else (el.get("content") or "").strip()[:160])
        title = sources[src - 1].get("title") or f"Source {src}"
        problems.append(f"the {what} on {title} p. {el['page']} isn't in it")
        missing.append({"resource_id": el["resource_id"], "page": el["page"], "text": mark,
                        "what": what})
    if truncated:
        problems.append("cut off at the length limit")
    return problems, missing


def load_elements(source_ids: list[str]) -> list[dict]:
    """The tables and formulas the PDF reader found in these sources."""
    if not source_ids:
        return []
    try:
        return (_db().table("resource_elements")
                .select("resource_id,page,element_type,content,order_index")
                .in_("resource_id", source_ids).in_("element_type", ["table", "formula"])
                .order("order_index").execute().data or [])
    except Exception as e:                          # noqa: BLE001
        logger.warning(f"guide coverage: elements not read: {e}")
        return []


# ── the source's figures, in the guide ──────────────────────────────────────
#
# The writer gets its pages' figures as a numbered list BEFORE it writes, and puts the
# ones it uses where it explains them, with a caption of its own (live 2026-12-03: put in
# afterwards by code, they were a pile at the end of a section nobody had written about).
# A picture of code, text or a table is never a figure: its reading is in the source text
# and becomes a code block, prose or a table.

FIGURE_NOTE = """

THE FIGURES OF THIS PART'S PAGES are material for what you write, not decoration:
{figures}

Choose like a good teacher making notes. Use a figure only where seeing it makes the idea
clearer than words; leave out one that only repeats what is written or shows little. Put it
right after the sentence that needs it (inside that toggle if it is there) and make the text
work with it: say what to look at and what it shows. Don't gather figures at the end of a
section. To place figure 3, on a line of its own:
<figure data-fig="3"><figcaption>what to notice in it, in one short line</figcaption></figure>
Only these numbers exist; each at most once. Never write an <img>."""

TEXT_NOTE = """

CODE, TEXT AND TABLES that were pictures in the source are in the source material above as
text (often with editor line numbers or fold marks: drop those). They are content, so they
become part of the note: code you discuss goes in a code block
(<pre><code class="language-vhdl">…</code></pre>, with its real language), with the lines that
matter explained beside it; a table becomes a table; plain text becomes your explanation.
Keep the code that teaches something, whole enough to understand; don't copy the rest."""

#: How wide a figure is shown, in pixels, and the height it stays under.
MIN_W, MAX_W, MAX_H = 280, 640, 380
_FIG = re.compile(r'<figure\b[^>]*\bdata-fig="?(\d+)"?[^>]*>(.*?)</figure>'
                  r'|<figure\b[^>]*\bdata-fig="?(\d+)"?[^>]*/>', re.I | re.S)
_STRAY = re.compile(r"<img\b[^>]*>", re.I)
#: A crop this much of its page is the slide itself.
WHOLE_PAGE = 0.6


_CODE_LINE = re.compile(
    r"^\s*\d+\s+\S|[;{}]\s*(?:(?:--|//|#).*)?$|:=|<=\s|^\s*(?:begin|end|else|elsif|process|entity|"
    r"architecture|library|use|case|when|if|for|while|def|class|import|return)\b", re.I)


def _is_text(reading: str) -> bool:
    """A picture of code, text or a table (its reading is that text), not a figure."""
    t = reading.strip()
    if t.startswith(("```", "|")):
        return True
    lines = [ln for ln in t.splitlines() if ln.strip()]
    return len(lines) > 1 and sum(bool(_CODE_LINE.search(ln)) for ln in lines) >= 0.6 * len(lines)


def _caption(reading: str) -> str:
    t = reading.strip()
    if t.startswith("|"):                           # a table's reading: its column names
        first = t.split("\n", 1)[0]
        cap = " · ".join(c.strip() for c in first.split("|") if c.strip(" -:")) or "Table"
    elif _is_text(t):
        cap = "From the source"
    else:                                           # "1. VHDL language." is one title, not "1."
        cap = ""
        for part in re.split(r"(?<=[.!?])\s+|\n+", t):
            cap = f"{cap} {part}".strip()
            if len(cap) >= 25:
                break
    return cap if len(cap) <= 140 else cap[:137].rsplit(" ", 1)[0] + "…"


def figure_width(bbox) -> int:
    """Big enough to read its labels, never taller than a third of a screen or so."""
    if not bbox or len(bbox) != 4:
        return 0
    w, h = float(bbox[2]) - float(bbox[0]), float(bbox[3]) - float(bbox[1])
    if w <= 0 or h <= 0:
        return 0
    return int(min(max(MIN_W, min(MAX_W, w * 1.5)), MAX_H * w / h))


def _page_shares(rows: list[dict], source_ids: list[str]) -> dict[int, float]:
    """How much of its page each picture covers, by its place in `rows`."""
    try:
        metas = {r["id"]: (r.get("meta") or {}).get("page_sizes") or [] for r in
                 _db().table("note_resources").select("id,meta").in_("id", source_ids).execute().data or []}
        out = {}
        for i, r in enumerate(rows):
            sizes, b, page = metas.get(r["resource_id"]) or [], r.get("bbox") or [], int(r.get("page") or 0)
            if len(b) == 4 and 0 < page <= len(sizes):
                w, h = sizes[page - 1]
                out[i] = (b[2] - b[0]) * (b[3] - b[1]) / ((w * h) or 1)
        return out
    except Exception as e:                          # noqa: BLE001
        logger.info(f"guide figures: page sizes not read: {e}")
        return {}


def _thumb(path: str):
    from services.workspace import storage
    import io
    from PIL import Image
    if path not in _thumbs:
        try:
            im = Image.open(io.BytesIO(storage.download(path))).convert("RGB")
            _thumbs[path] = (im.width / im.height, im.resize((128, 128)).convert("L").tobytes())
        except Exception as e:                      # noqa: BLE001
            logger.info(f"guide figure not compared: {e}")
            return None
        if len(_thumbs) > 300:
            _thumbs.pop(next(iter(_thumbs)))
    return _thumbs.get(path)


_thumbs: dict[str, tuple] = {}


def _same_picture(a: str, b: str) -> bool:
    """The same figure, shown again on another slide."""
    x, y = _thumb(a), _thumb(b)
    if not x or not y or abs(x[0] - y[0]) > 0.03:
        return False
    return sum(abs(p - q) > 60 for p, q in zip(x[1], y[1])) < 0.003 * len(x[1])


def load_figures(source_ids: list[str]) -> list[dict]:
    """The read figures of these sources: {"source" (1-based), "kind" ("p" page |
    "s" section), "pos", "url" (long-lived), "caption"}. Best-effort."""
    if not source_ids:
        return []
    try:
        rows = (_db().table("resource_elements")
                .select("resource_id,page,order_index,bbox,image_path,description")
                .in_("resource_id", source_ids).eq("element_type", "image")
                .order("page").order("order_index").execute().data or [])
    except Exception as e:                          # noqa: BLE001
        logger.warning(f"guide figures: not read: {e}")
        return []
    rows = [r for r in rows if r.get("image_path") and (r.get("description") or "").strip()]
    if not rows:
        return []
    from services.workspace import storage
    from services.agent.source_tools import LONG_LIVED
    try:
        urls = storage.signed_urls([r["image_path"] for r in rows], LONG_LIVED)
    except Exception as e:                          # noqa: BLE001
        logger.warning(f"guide figures: not signed: {e}")
        return []
    index = {sid: n for n, sid in enumerate(source_ids, start=1)}
    share = _page_shares(rows, source_ids)
    per_page: dict[tuple, int] = {}
    for r in rows:
        k = (r["resource_id"], r.get("page"))
        per_page[k] = per_page.get(k, 0) + 1
    out = []
    for i, r in enumerate(rows):
        url = urls.get(r["image_path"])
        if not url:
            continue
        # The whole slide beside its own figures shows them twice.
        if share.get(i, 0) > WHOLE_PAGE and per_page[(r["resource_id"], r.get("page"))] > 1:
            continue
        page = int(r.get("page") or 0)
        out.append({"source": index[r["resource_id"]], "kind": "p" if page else "s",
                    "pos": page or int(r.get("order_index") or 0), "url": url, "path": r["image_path"],
                    "text": _is_text(r["description"]), "reading": r["description"].strip(),
                    "width": figure_width(r.get("bbox")),
                    "caption": _caption(r["description"]) + (f" (p. {page})" if page else "")})
    return out


_flat: dict[str, bool] = {}


def is_blank(path: str) -> bool:
    """A crop that shows nothing (one flat colour: a masked picture read before
    2026-12-02 is a black rectangle, live in a student's guide). Best-effort."""
    if path not in _flat:
        from services.workspace import storage
        from services.workspace.figures import _downscale
        try:
            _flat[path] = _downscale(storage.download(path)) is None
        except Exception as e:                      # noqa: BLE001
            logger.info(f"guide figure not checked: {e}")
            return False
        if len(_flat) > 2000:
            _flat.pop(next(iter(_flat)))
    return _flat[path]


def offered(pages: dict[int, set[int]], figures: list[dict]) -> tuple[list[dict], bool]:
    """The figures the writer may use for these pages, in order, and whether these pages
    also hold code, text or tables that were pictures."""
    out: list[dict] = []
    text = False
    for f in figures:
        # A Word/PowerPoint figure has no page: any chapter of its source may use it.
        if f["kind"] == "p" and f["pos"] not in pages.get(f["source"], set()):
            continue
        if f["kind"] != "p" and f["source"] not in pages:
            continue
        if f.get("text"):
            text = True
            continue
        path = f.get("path")
        if path and (is_blank(path) or any(_same_picture(path, o["path"]) for o in out if o.get("path"))):
            continue
        out.append(f)
    return out, text


def figure_note(figures: list[dict], text: bool) -> str:
    """What the writer is told about them ("" when there are none)."""
    lines = []
    for n, f in enumerate(figures, start=1):
        where = f"source {f['source']}, " + (f"page {f['pos']}" if f["kind"] == "p" else f"part {f['pos']}")
        said = re.sub(r"\s+", " ", f.get("reading") or f["caption"])
        lines.append(f"{n}. ({where}) " + (said if len(said) <= 400 else said[:397] + "…"))
    return (FIGURE_NOTE.format(figures="\n".join(lines)) if lines else "") + (TEXT_NOTE if text else "")


def figure_html(f: dict, caption: str = "") -> str:
    cap = caption or f["caption"]
    page = f" (p. {f['pos']})" if f["kind"] == "p" and f"(p. {f['pos']})" not in cap else ""
    cap = _esc(cap + page)
    attr = lambda t: _esc(t).replace('"', "&quot;")  # noqa: E731
    size = f' width="{f["width"]}"' if f.get("width") else ""
    return (f'<figure><img src="{attr(f["url"])}" alt="{attr(f["caption"])}"{size}>'
            f'<figcaption>{cap}</figcaption></figure>')


def use_figures(html: str, figures: list[dict]) -> tuple[str, int]:
    """The writer's placements become the pictures, where it put them. → (html, used)."""
    import html as h
    used: set[int] = set()

    def sub(m: re.Match) -> str:
        n = int(m.group(1) or m.group(3))
        if n in used or not 1 <= n <= len(figures):
            return ""
        used.add(n)
        cap = h.unescape(_TAGS.sub(" ", m.group(2) or ""))
        return figure_html(figures[n - 1], re.sub(r"\s+", " ", cap).strip())
    html = _STRAY.sub("", html)                     # a made-up address never loads
    # A figure inside a paragraph would split it in the browser's parser.
    html = re.sub(r"<p>\s*(<figure\b[^>]*data-fig.*?</figure>)\s*</p>", r"\1", html, flags=re.I | re.S)
    return _FIG.sub(sub, html), len(used)


# ── storing what landed ─────────────────────────────────────────────────────

def _update(note_id: str, user_id: str, key: str, fields: dict) -> None:
    from services.workspace import units
    units.update_unit(note_id, user_id, key, fields)


def replace_sections(note_id: str, user_id: str, chapter: dict, sections: list[dict],
                     source_ids: list[str], per_section: list[dict[int, set[int]]]) -> list[dict]:
    """The chapter's section rows, from the headings that landed."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    db = _db()
    db.table("note_units").delete().eq("note_id", note_id).eq("parent_key", chapter["key"]).execute()
    rows = []
    position = chapter.get("position") or 0
    for j, (s, pages) in enumerate(zip(sections, per_section), start=1):
        rid, page = (source_ids[s["source"] - 1], s["page"]) if (
            s.get("source") and 0 < s["source"] <= len(source_ids) and s.get("page")) \
            else _first_page(pages, source_ids)
        rows.append({"note_id": note_id, "user_id": user_id, "skill": SKILL, "key": s["key"],
                     "parent_key": chapter["key"], "depth": 3, "label": "",
                     "title": s.get("title") or f"Section {j}", "question": "", "quote": "",
                     "resource_id": rid, "page": page, "kind": "section",
                     "rules": _rules(pages), "importance": "", "needs": [], "problems": [],
                     "state": "written", "position": position + j, "updated_at": now})
    if rows:
        db.table("note_units").insert(rows).execute()
    return rows


def land_chapter(note_id: str, user_id: str, chapter: dict, html: str, truncated: bool,
                 sources: list[dict], source_ids: list[str], elements: list[dict],
                 pending: bool = False, figures: list[dict] | None = None
                 ) -> tuple[str, dict[str, list[str]]]:
    """A written chapter → its HTML with keys, its sections stored, its checks
    on its row. Returns (html for the note, problems by key)."""
    from services.workspace.anchors import repair_anchors
    html = _H1.sub("", html).strip()
    html, _ = repair_anchors(html, sources)
    html, sections = key_headings(html, chapter["key"])
    pages = chapter["pages"]
    html, used = use_figures(html, figures or [])
    replace_sections(note_id, user_id, chapter, sections, source_ids,
                     section_pages(sections, pages))
    problems, missing = chapter_problems(html, pages, sources, elements, source_ids,
                                         truncated=truncated)
    if len(figures or []) >= 3 and not used:
        problems.append(f"none of the {len(figures or [])} figures of its pages is used")
    _update(note_id, user_id, chapter["key"], {
        "state": "flagged" if problems else "written", "problems": problems, "needs": missing,
        **({"pending": True} if pending else {})})
    return html, {chapter["key"]: problems}


# ── Write all ───────────────────────────────────────────────────────────────

def write_sync(note_id: str, user_id: str) -> Iterator[dict]:
    """Every chapter not yet written, WORKERS at a time; each yielded as it lands."""
    from core.config import settings
    from services.ai import budget as budget_guard
    from services.ai import usage as usage_log
    from services.workspace import chaptered, pictures, skill_run, units
    pictures.ensure(note_id, user_id)               # a plan made before pictures were read
    blocks, source_ids = skill_run._blocks_for(note_id)
    rows = units.load_rows(note_id, user_id)
    outline, focus = outline_from_rows(rows)
    state = {r["key"]: r["state"] for r in rows}
    todo = [n for n, ch in enumerate(outline["chapters"], start=1)
            if state.get(ch["key"], "planned") == "planned"]
    position = {r["key"]: r["position"] for r in rows}
    elements = load_elements(source_ids)
    figures = load_figures(source_ids)
    mark = len(usage_log.RECENT)
    with usage_log.annotate(surface="workspace", job="skill", skill=SKILL, trigger="user",
                            note_id=note_id, user_id=user_id), \
         budget_guard.limit(settings.max_usd_per_run or None):
        budget_guard.check(estimate_write(note_id, user_id)["usd"], what="Writing the study guide")
        yield {"type": "start", "keys": [outline["chapters"][n - 1]["key"] for n in todo],
               "source_ids": source_ids}
        ctx = contextvars.copy_context()
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            mine = {n: offered(outline["chapters"][n - 1]["pages"], figures) for n in todo}
            futures = {pool.submit(ctx.copy().run, chaptered._write_chapter, n, outline, blocks,
                                   user_id, False, focus, figure_note(*mine[n])): n for n in todo}
            for f in as_completed(futures):
                n = futures[f]
                ch = {**outline["chapters"][n - 1]}
                ch["position"] = position.get(ch["key"], n * STEP)
                try:
                    html, truncated = f.result()
                    html, problems = land_chapter(note_id, user_id, ch, html, truncated,
                                                  blocks, source_ids, elements, figures=mine[n][0])
                except Exception as e:              # noqa: BLE001
                    logger.warning(f"guide chapter {n} failed: {e}")
                    yield {"type": "unit_error", "key": ch["key"], "content": str(e)[:300]}
                    continue
                yield {"type": "unit", "key": ch["key"], "html": html, "problems": problems,
                       "source_ids": source_ids}
    spent = [r["estimated_usd"] for r in list(usage_log.RECENT)[mark:]
             if r.get("estimated_usd") is not None]
    yield {"type": "done", "usd": round(sum(spent), 4) if spent else None}


# ── Redo a chapter or a section ─────────────────────────────────────────────

SECTION_NOTE = """
---
THIS CALL REWRITES ONE SECTION OF A LONGER GUIDE.
The whole guide's chapters, in order:
{outline}

This section is in chapter {n}: "{chapter}".
Write ONLY the section "{title}": start directly with its <h3> (with its page
link), then its concepts, at full depth. No <h1>, no <h2>, no chapter Overview:
the rest of the chapter stays as it is. The source material above holds only
this section's pages; anchors keep each source's own number."""


APPROVED_NOTE = """

THE CHAPTERS BEFORE THIS ONE, as the student read, edited and approved them
(their words now, not yours — they are already in the guide, above this chapter):
{approved}

Build on them: keep their notation, symbols and terms; where this chapter needs
an idea they already explain, use it and say where it was explained (e.g. "as in
chapter 1") instead of explaining it again; don't repeat their worked examples or
tables. Everything else follows the instructions above."""

APPROVED_CAP = 16_000
_LATEX_SPAN = re.compile(r'<[^>]*\sdata-latex="([^"]*)"[^>]*>.*?</[a-z]+>', re.I | re.S)
_H2_SPLIT = re.compile(r"(?=<h2\b)", re.I)


def _as_text(html: str) -> str:
    """HTML as readable lines: headings as #-lines, formulas as $…$."""
    import html as html_mod
    part = _LATEX_SPAN.sub(lambda m: f" ${html_mod.unescape(m.group(1))}$ ", html)
    part = re.sub(r"<h([2-5])\b[^>]*>(.*?)</h\1>",
                  lambda m: "\n" + "#" * int(m.group(1)) + " " + m.group(2) + "\n",
                  part, flags=re.I | re.S)
    part = re.sub(r"</(p|li|tr|div|blockquote|h[1-6])>|<br\s*/?>", "\n", part, flags=re.I)
    text = html_mod.unescape(_TAGS.sub(" ", part))
    text = "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines())
    return re.sub(r"\n{2,}", "\n", text).strip()


def approved_digest(before_html: str, cap: int = APPROVED_CAP) -> str:
    """The approved chapters as text the next call can read: headings kept as
    lines, formulas as $…$, every chapter given its fair share of `cap` (its
    start — headings and definitions — rather than only the last chapter)."""
    if not before_html.strip():
        return ""
    chapters = [t for t in (_as_text(part) for part in _H2_SPLIT.split(before_html)) if t]
    if not chapters:
        return ""
    share = max(300, cap // len(chapters) - 10)
    out = []
    for c in chapters:
        if len(c) > share:
            cut = c[:share]
            nl = cut.rfind("\n")
            c = (cut[:nl] if nl > share // 2 else cut) + " […]"
        out.append(c)
    return "\n\n".join(out)[:cap]


STUDENT_NOTE = """

WHAT THE STUDENT CHANGED in those chapters, by hand, before approving them. This
is how they want their guide: it comes before the source's wording and before
your habits. Follow every instruction or preference in it (names, notation,
level of detail, what to leave out) in this chapter too.
{changes}"""

CHANGES_CAP = 4_000


def student_changes(ai_html: str, now_html: str, cap: int = CHANGES_CAP) -> str:
    """What the student changed in the approved chapters: the lines in the note
    now that the AI did not write (added or reworded), and the AI's lines they
    deleted. Lines are compared as text, so a moved block is not a change."""
    if not ai_html.strip() or not now_html.strip():
        return ""
    norm = lambda ln: re.sub(r"\W+", " ", ln).strip().lower()  # noqa: E731
    ai = [ln for ln in _as_text(ai_html).splitlines() if norm(ln)]
    now = [ln for ln in _as_text(now_html).splitlines() if norm(ln)]
    ai_set, now_set = {norm(x) for x in ai}, {norm(x) for x in now}
    added = [ln for ln in now if norm(ln) not in ai_set]
    removed = [ln for ln in ai if norm(ln) not in now_set and not ln.startswith("#")]
    out = ""
    if added:
        out += "Added or reworded by the student:\n" + "\n".join(f"+ {ln}" for ln in added)
    if removed:
        out += ("\n" if out else "") + "Deleted by the student (leave such things out):\n" + \
            "\n".join(f"- {ln[:300]}" for ln in removed)
    return out[:cap]


def redo_note(current_html: str, note: str) -> str:
    note = (note or "").strip()
    ask = (f'The student read it and asks: "{note}". Do what they ask and keep everything '
           "they did not ask to change." if note else
           "The student wants it written again: write it afresh from the pages, at full "
           "depth, and keep what was right.")
    current = (f"\n\nITS CURRENT VERSION, which this call replaces:\n{current_html.strip()[:40_000]}"
               if current_html.strip() else "")
    return f"{current}\n\n{ask}\n"


def _write_section(outline: dict, n: int, title: str, pages: dict[int, set[int]],
                   sources: list[dict], user_id: str, focus: str, extra: str) -> tuple[str, bool]:
    from prompts.note_synthesis import build_note_synthesis_prompt
    from services.ai.client import last_call_truncated
    from services.ai.router import complete_with_fallback
    from services.workspace.chaptered import _only_pages
    from services.workspace.skill_run import _focused
    from services.workspace.synthesis import OUTPUT_CAP, _strip_fences, synthesis_messages
    subset = [{**s, "text": _only_pages(s["text"], pages.get(i, set()))}
              for i, s in enumerate(sources, start=1)]
    listing = "\n".join(f"{i}. {c['title']} — {c['covers']}"
                        for i, c in enumerate(outline["chapters"], start=1))
    prompt = _focused(build_note_synthesis_prompt(subset)
                      + SECTION_NOTE.format(outline=listing, n=n,
                                            chapter=outline["chapters"][n - 1]["title"],
                                            title=title) + extra, focus)
    html = _strip_fences(complete_with_fallback(
        "summarize_text", user_id, synthesis_messages(prompt), max_tokens=OUTPUT_CAP,
        validate=lambda h: bool(h) and "<h3" in h.lower() and len(h) >= 200))
    from services.workspace.skill_html import inline_math
    html = re.sub(r"<h2\b[^>]*>.*?</h2>", "", _H1.sub("", html), flags=re.I | re.S).strip()
    return inline_math(html), last_call_truncated()


@privacy.reads_note
def redo(note_id: str, user_id: str, key: str, current_html: str, note: str = "",
         before_html: str = "", ai_html: str = "") -> dict:
    """Write one chapter or section again (or for the first time, from its
    mark); the version it replaces is kept for Back to old. `before_html`: the
    chapters before it as the student approved them (part by part), so a
    chapter builds on them; `ai_html`: the same chapters as the AI wrote them, so
    what the student changed by hand is told apart and followed first."""
    from datetime import datetime, timezone
    from core.config import settings
    from services.ai import budget as budget_guard
    from services.ai import usage as usage_log
    from services.workspace import chaptered, skill_run, units
    from services.workspace import pictures
    from services.workspace.anchors import repair_anchors
    pictures.ensure(note_id, user_id)               # a plan made before pictures were read
    blocks, source_ids = skill_run._blocks_for(note_id)
    rows = units.load_rows(note_id, user_id)
    outline, focus = outline_from_rows(rows)
    row = next((r for r in rows if r["key"] == key), None)
    if row is None or key == "":
        raise ValueError("That part is not in this guide's plan.")
    elements = load_elements(source_ids)
    figures = load_figures(source_ids)
    extra = redo_note(current_html, note)
    mark = len(usage_log.RECENT)
    with usage_log.annotate(surface="workspace", job="skill", skill=SKILL, trigger="user",
                            note_id=note_id, user_id=user_id), \
         budget_guard.limit(settings.max_usd_per_run or None):
        if row.get("kind") == "chapter":
            n = next(i for i, c in enumerate(outline["chapters"], start=1) if c["key"] == key)
            ch = {**outline["chapters"][n - 1], "position": row["position"]}
            approved = approved_digest(before_html)
            if approved:
                extra += APPROVED_NOTE.format(approved=approved)
            changes = student_changes(ai_html, before_html)
            if changes:
                extra += STUDENT_NOTE.format(changes=changes)
            mine, text = offered(ch["pages"], figures)
            html, truncated = chaptered._write_chapter(n, outline, blocks, user_id, False, focus,
                                                       extra=figure_note(mine, text) + extra)
            html, problems = land_chapter(note_id, user_id, ch, html, truncated, blocks,
                                          source_ids, elements,
                                          pending=row.get("state") != "planned", figures=mine)
        else:
            parent = row.get("parent_key") or ""
            n = next(i for i, c in enumerate(outline["chapters"], start=1) if c["key"] == parent)
            pages = _pages(row.get("rules")) or outline["chapters"][n - 1]["pages"]
            mine, text = offered(pages, figures)
            html, truncated = _write_section(outline, n, row["title"], pages, blocks, user_id,
                                             focus, figure_note(mine, text) + extra)
            html, _ = repair_anchors(html, blocks)
            html, found = key_headings(html, key, section=True)
            html, _ = use_figures(html, mine)
            probs, missing = chapter_problems(html, pages, blocks, elements, source_ids,
                                              section=True, truncated=truncated)
            fields: dict = {"state": "flagged" if probs else "written", "problems": probs,
                            "needs": missing, "pending": True}
            if found and found[0].get("title"):
                fields["title"] = found[0]["title"]
            _update(note_id, user_id, key, fields)
            problems = {key: probs}
    versions = list(row.get("versions") or [])[-4:]
    if current_html.strip():
        versions.append({"html": current_html, "at": datetime.now(timezone.utc).isoformat(),
                         "note": note})
        _update(note_id, user_id, key, {"versions": versions})
    spent = [r["estimated_usd"] for r in list(usage_log.RECENT)[mark:]
             if r.get("estimated_usd") is not None]
    return {"key": key, "html": html, "problems": problems, "source_ids": source_ids,
            "usd": round(sum(spent), 4) if spent else None}


def rebind(note_id: str, user_id: str, key: str, html: str) -> list[str | None]:
    """After Back to old of a chapter: its sections again, from the HTML that is
    back in the note. → the key of every heading in that HTML, in order (for the
    client to pin, as it pins a landing)."""
    from services.workspace import skill_run, units
    rows = units.load_rows(note_id, user_id)
    row = next((r for r in rows if r["key"] == key), None)
    if row is None or row.get("kind") != "chapter":
        return []
    _, source_ids = skill_run._blocks_for(note_id)
    tagged, sections = key_headings(html, key)
    replace_sections(note_id, user_id, row, sections, source_ids,
                     section_pages(sections, _pages(row.get("rules"))))
    return [m.group(1) if m else None for m in
            (re.search(r'data-unit="([^"]*)"', h.group(0))
             for h in re.finditer(r"<h[1-6]\b[^>]*>", tagged, re.I))]
