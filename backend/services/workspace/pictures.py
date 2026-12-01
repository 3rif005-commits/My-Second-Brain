"""Every picture in a PDF, read once and written into the text where it sits.

The diagnosis (live 2026-12-01, "Non-Parametric Step-Response Identification", 9
pages): the lecture's display equations — G(s) = Kωn²/(s²+2ζωn s+ωn²), the overshoot
and peak-time relations, the identified model of each worked example — and its
step-response plots (with the values to read off them: 0.632·y_ss = 3.79 at t = 8 s,
y1 = 2.51, Tp = 6.9 s) were all PICTURES. The reader cropped them out as `image`
elements for the viewer, and the text the model reads kept only "(6)" where the
equation was. So the guide, the worksheet solver and the chat wrote about a lecture
whose formulas and figures, for them, did not exist. Chat could `look_at` one figure
when it thought to (2 of 27 were ever read); nothing else ever saw one.

The way document pipelines solve this (Docling's picture description and formula
enrichment, Marker's --use_llm processors, MinerU's formula recognition): read each
picture once, at ingestion, with a vision model, and put what it says INTO the
document text at the picture's place. Every consumer of the text — chunks for chat
retrieval, the guide's chapters, the worksheet solver, the coverage check — then
sees it with no change of its own:

  formula  → its LaTeX, as `$$…$$`, and the element becomes a `formula` with `latex`
  chart / diagram / photo → "[Figure, page N — title] what it shows, every printed
             value copied exactly, estimates marked ≈"; saved as the element's
             `description` (what chat's look_at would have asked for)
  table / text in a picture → the table as markdown, the text as text
  decoration (a logo, a template panel) → nothing

A picture repeated on several pages is page furniture and is not read; identical
pictures are read once. With no vision-capable provider allowed for the note, a
large picture still leaves "[Figure on page N — not read]", so the model at least
knows something is there.
"""
from __future__ import annotations

import contextvars
import hashlib
import io
import logging
import re
import tempfile
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from services.workspace.pdf_elements import PICTURE_MARK, PICTURE_MARK_RE

logger = logging.getLogger(__name__)

#: meta[FLAG] == VERSION: this source's pictures were read (bump to read all again);
#: == UNREAD: marked in its text, not read (no vision provider was allowed then).
FLAG = "pictures_read"
VERSION = 1
UNREAD = 0
#: Pictures read per source; the rest stay marked "not read".
MAX_PICTURES = 120
WORKERS = 4
#: Smaller than this on the page (points) in either direction: a speck, a bullet.
MIN_PT = 10
#: Big enough that, unread, it is worth telling the model a figure is there.
NOTE_UNREAD_PT = (80, 50)
#: Identical on this many distinct pages: a logo, a watermark, the slide template.
FURNITURE_PAGES = 4
#: Greyscale spread below which a crop holds nothing (a flat template panel).
MIN_STDDEV = 4.0
#: Long edge of what is sent, in pixels; a small equation is rendered sharper.
MAX_EDGE = 1280
MIN_DPI, MAX_DPI = 110, 300

KINDS = ("formula", "chart", "diagram", "table", "text", "photo", "decoration")
_ALIASES = {"equation": "formula", "math": "formula", "maths": "formula",
            "plot": "chart", "graph": "chart", "figure": "diagram", "schematic": "diagram",
            "block diagram": "diagram", "logo": "decoration", "icon": "decoration",
            "image": "photo", "picture": "photo", "screenshot": "photo"}

READ_PROMPT = """\
This picture was cropped from {where} of a study document (lecture notes, slides, an
exercise sheet). Text printed near it on the page: "{near}"

Say what it is, then read it, in exactly this form (no preamble, no code fences):
KIND: formula | chart | diagram | table | text | photo | decoration
Then, by kind:
- formula → LATEX: the whole formula in LaTeX on one line — every relation in it,
  joined as printed (e.g. with \\Longrightarrow), conditions like 0<\\zeta<1 included.
- chart → TITLE: its title. READING: what is plotted against what (axis labels, units,
  ranges); each curve or series and its legend label; every value, point, dashed line
  and annotation printed on it, copied exactly; then what the chart shows. A value you
  estimate from the curve itself (not printed on it) is written with ≈.
- diagram → TITLE: its title if any. READING: its parts and how they connect (blocks,
  arrows, signals, labels), in order.
- table → READING: the table in markdown.
- text → READING: the text, exactly.
- photo → READING: one sentence.
- decoration (a logo, an icon, a background, a separator) → nothing more."""


class NoVision(Exception):
    """No vision-capable provider is allowed for this note."""


# ── reading one picture ─────────────────────────────────────────────────────

_FIELD = re.compile(r"^\s*(KIND|LATEX|TITLE|READING)\s*:\s*", re.I | re.M)


def _clean_latex(s: str) -> str:
    s = s.strip().strip("`").strip()
    for a, b in (("$$", "$$"), ("\\[", "\\]"), ("$", "$"), ("\\(", "\\)")):
        if s.startswith(a) and s.endswith(b) and len(s) > len(a) + len(b):
            s = s[len(a):-len(b)].strip()
            break
    return s


def parse(raw: str) -> dict:
    """A model's answer → {"kind", "latex", "title", "text"}. Tolerant: a model
    that leaves out the labels still gives something usable."""
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    fields: dict[str, str] = {}
    parts = _FIELD.split(raw)
    # ["preamble", "KIND", "chart\n", "TITLE", "…", …]
    for name, value in zip(parts[1::2], parts[2::2]):
        fields[name.upper()] = value.strip()
    kind = (fields.get("KIND", "").splitlines() or [""])[0].strip().lower().strip(".*` ")
    kind = _ALIASES.get(kind, kind)
    latex = _clean_latex(fields.get("LATEX", ""))
    text = fields.get("READING", "")
    title = (fields.get("TITLE", "").splitlines() or [""])[0].strip()
    if not fields:                                   # no labels at all
        text = raw
        if re.search(r"\\(frac|sqrt|zeta|omega|int|sum)|\^\{|_\{", raw) and "\n" not in raw.strip():
            kind, latex, text = "formula", _clean_latex(raw), ""
    if kind not in KINDS:
        kind = "formula" if latex else ("diagram" if text else "decoration")
    if kind == "formula" and not latex:
        kind = "text" if text else "decoration"
    return {"kind": kind, "latex": latex, "title": title, "text": text.strip()}


def as_text(reading: dict | None, page, big: bool) -> str:
    """What goes into the text in the picture's place. `page`: a page number or
    a place ("slide 4", "the document")."""
    where = f"page {page}" if isinstance(page, int) else str(page)
    if not reading:
        return f"[Figure on {where} — not read]" if big else ""
    kind = reading["kind"]
    if kind == "decoration":
        return ""
    if kind == "formula":
        return f"$$ {reading['latex']} $$"
    if kind in ("table", "text"):
        return reading["text"]
    head = f"[Figure, {where}" + (f" — {reading['title']}" if reading.get("title") else "") + "]"
    return f"{head} {reading['text']}".strip()


def description(reading: dict) -> str:
    """A figure's reading as the element's saved description (look_at's cache)."""
    t = reading.get("title") or ""
    return (f"{t}. {reading['text']}" if t and reading.get("text") else t or reading.get("text") or "").strip()


# ── which pictures, rendered how ────────────────────────────────────────────

def _render(doc, page: int, bbox) -> bytes:
    """The picture as the reader sees it on the page (labels drawn over an
    image included), sharp enough for a small equation, no bigger than needed."""
    import fitz
    rect = fitz.Rect(bbox) + (-2, -2, 2, 2)
    long_pt = max(rect.width, rect.height, 1.0)
    dpi = max(MIN_DPI, min(MAX_DPI, int(72 * MAX_EDGE / long_pt)))
    return doc[page - 1].get_pixmap(clip=rect, dpi=dpi).tobytes("png")


def _flat(png: bytes) -> bool:
    try:
        from PIL import Image, ImageStat
        return ImageStat.Stat(Image.open(io.BytesIO(png)).convert("L")).stddev[0] < MIN_STDDEV
    except Exception:                                # noqa: BLE001
        return False


def _near(elements: list[dict], el: dict) -> str:
    """The text closest above and below the picture: its caption, its "(6)"."""
    top, bottom = el["bbox"][1], el["bbox"][3]
    scored = []
    for e in elements:
        if e["page"] != el["page"] or e["element_type"] not in ("text", "heading") or not e.get("bbox"):
            continue
        gap = max(e["bbox"][1] - bottom, top - e["bbox"][3], 0.0)
        if gap <= 120:
            scored.append((gap, (e.get("content") or "").strip()))
    near = " … ".join(t for _, t in sorted(scored)[:3] if t)
    return near[:400].replace('"', "'")


def _size(el: dict) -> tuple[float, float]:
    b = el["bbox"]
    return b[2] - b[0], b[3] - b[1]


def read(pdf_path: str, elements: list[dict], user_id: str, *, skip_pages=(),
         known: dict[int, dict] | None = None, ask=None) -> dict[int, dict | None]:
    """{element index: reading, or None when it was not read} for every picture
    in `elements`. Raises NoVision when no provider may read images (before
    rendering anything)."""
    import fitz
    known = known or {}
    pics = [i for i, e in enumerate(elements)
            if e["element_type"] == "image" and e.get("bbox") and e["page"] not in set(skip_pages)
            and min(_size(e)) >= MIN_PT]
    if not pics:
        return {}
    if ask is None:
        ask = vision_ask(user_id)

    images: dict[int, dict] = {}
    with fitz.open(pdf_path) as doc:
        for i in pics:
            el = elements[i]
            if i in known:
                images[i] = {"png": None, "group": el["page"]}
                continue
            try:
                images[i] = {"png": _render(doc, el["page"], el["bbox"]), "group": el["page"],
                             "where": f"page {el['page']}", "near": _near(elements, el)}
            except Exception as e:                   # noqa: BLE001
                logger.warning(f"picture {i} (p.{el['page']}): not rendered: {e}")
                images[i] = {"png": None, "group": el["page"]}
    return read_images(images, ask, known)


def vision_ask(user_id: str):
    """One vision call per picture, through the switchboard. Raises NoVision
    when no provider may read images."""
    from services.ai.router import candidates, complete_with_fallback
    if not candidates("vision", user_id):
        raise NoVision()

    def ask(png: bytes, prompt: str) -> str:
        return complete_with_fallback("vision", user_id, [{
            "role": "user", "content": [{"type": "text", "text": prompt},
                                        {"type": "image", "data": png, "mime": "image/png"}],
        }], max_tokens=900)
    return ask


def read_images(images: dict[int, dict], ask, known: dict[int, dict] | None = None
                ) -> dict[int, dict | None]:
    """The reading part, for pictures from anywhere: {i: {"png", "group" (a page
    or slide — the same image on FURNITURE_PAGES groups is furniture), "where"
    ("page 3", "slide 4"), "near" (text around it)}} → {i: reading | None}.
    Identical pictures are read once, in parallel."""
    known = known or {}
    out: dict[int, dict | None] = {}
    digest = {i: hashlib.sha1(im["png"]).hexdigest() for i, im in images.items() if im.get("png")}
    groups_of: dict[str, set] = defaultdict(set)
    for i, d in digest.items():
        groups_of[d].add(images[i].get("group"))

    todo: dict[str, int] = {}                        # digest → the one index asked
    for i in images:
        if i in known:
            out[i] = known[i]
        elif i not in digest:
            out[i] = None
        elif len(groups_of[digest[i]]) >= FURNITURE_PAGES or _flat(images[i]["png"]):
            out[i] = {"kind": "decoration", "latex": "", "title": "", "text": ""}
        elif digest[i] not in todo and len(todo) < MAX_PICTURES:
            todo[digest[i]] = i
    ctx = contextvars.copy_context()

    def one(i: int) -> tuple[int, dict | None]:
        im = images[i]
        prompt = READ_PROMPT.format(where=im.get("where") or "a page", near=im.get("near") or "")
        try:
            return i, parse(ask(im["png"], prompt))
        except Exception as e:                       # noqa: BLE001 — one picture never fails the source
            logger.warning(f"picture {i} ({im.get('where')}): not read: {e}")
            return i, None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        got = dict(pool.map(lambda i: ctx.copy().run(one, i), list(todo.values())))
    by_digest = {digest[i]: r for i, r in got.items()}
    for i in images:
        if i not in out:
            out[i] = by_digest.get(digest.get(i, ""))
    return out


# ── into the text, onto the elements ────────────────────────────────────────

def splice(pages_text: list[str], elements: list[dict], readings: dict[int, dict | None]) -> list[str]:
    """Every picture mark replaced by its reading (or removed). Safe on text
    with no marks, and removes marks of pictures that were never considered."""
    def sub(m: re.Match) -> str:
        i = int(m.group(1))
        if i >= len(elements):
            return ""
        el = elements[i]
        w, h = _size(el) if el.get("bbox") else (0, 0)
        big = w >= NOTE_UNREAD_PT[0] and h >= NOTE_UNREAD_PT[1]
        return as_text(readings.get(i), el["page"], big and i in readings)

    out = []
    for text in pages_text:
        lines = []
        for ln in text.split("\n"):
            m = PICTURE_MARK_RE.fullmatch(ln.strip())
            if m:                                     # a mark is a line of its own
                got = sub(m)
                if got:
                    lines.append(got)
            else:
                lines.append(PICTURE_MARK_RE.sub(sub, ln))
        out.append("\n".join(lines))
    return out


def element_fields(reading: dict | None) -> dict:
    """What a reading changes on its element row."""
    if not reading or reading["kind"] == "decoration":
        return {}
    if reading["kind"] == "formula":
        return {"element_type": "formula", "latex": reading["latex"], "content": reading["latex"]}
    text = description(reading)
    if not text:
        return {}
    return {"description": text[:4000], "described_at": datetime.now(timezone.utc).isoformat()}


def known_from(row: dict) -> dict | None:
    """A reading already saved on an element row — reused, not asked again. Only
    LaTeX is exact enough: an earlier look_at description is 1-3 sentences from
    another prompt, and does not say whether the picture is a formula (live
    2026-12-01: equation (6) kept "G(s) = K n /(s + 2 s + )" as a figure)."""
    if row.get("latex"):
        return {"kind": "formula", "latex": row["latex"], "title": "", "text": ""}
    return None


def read_into(pdf_path: str, elements: list[dict], pages_text: list[str], user_id: str,
              skip_pages=(), ask=None) -> tuple[list[str], dict]:
    """At processing: read the pictures, put each reading on its element (in
    memory, before the rows are inserted) and into the text. Never raises.
    → (pages_text, {"status": VERSION | UNREAD, "read", "formulas"})."""
    status = VERSION
    try:
        readings = read(pdf_path, elements, user_id, skip_pages=skip_pages, ask=ask)
    except NoVision:
        logger.info("pictures: no vision provider allowed for this note — marked, not read")
        readings = {i: None for i, e in enumerate(elements)
                    if e["element_type"] == "image" and e.get("bbox")}
        status = UNREAD
    except Exception as e:                           # noqa: BLE001
        logger.warning(f"pictures: reading failed, text kept without them: {e}")
        readings, status = {}, UNREAD
    for i, r in readings.items():
        elements[i].update(element_fields(r))
    stats = {"status": status,
             "read": sum(1 for r in readings.values() if r and r["kind"] != "decoration"),
             "formulas": sum(1 for r in readings.values() if r and r["kind"] == "formula")}
    return splice(pages_text, elements, readings), stats


# ── a source read before this existed ───────────────────────────────────────

_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)


def _match(new: dict, rows: list[dict]) -> dict | None:
    """The stored element row for a picture found again: same page, same place."""
    for r in rows:
        b = r.get("bbox") or []
        if r.get("page") == new["page"] and len(b) == 4 and all(
                abs(float(x) - float(y)) <= 4 for x, y in zip(b, new["bbox"])):
            return r
    return None


def backfill(source: dict, user_id: str, force: bool = False) -> dict:
    """Read the pictures of a PDF processed before they were read: its elements
    keep their ids (anchors, inserted figures stay valid), the ones that were
    pictures of formulas become formulas, and its chunks are rebuilt with every
    reading in place. Runs under the note's privacy level. → stats."""
    from services import privacy
    from services.ai import usage as usage_log
    from services.database import get_supabase
    from services.workspace import storage
    from services.workspace.pdf_elements import chunk_pages, extract_pdf
    from services.workspace.processor import _insert_chunks

    sid = str(source["id"])
    if source.get("kind") != "pdf" or not source.get("storage_path"):
        return {"skipped": "not a PDF"}
    with _locks[sid]:
        db = get_supabase()
        fresh = (db.table("note_resources").select("*").eq("id", sid).limit(1).execute().data or [source])[0]
        meta = dict(fresh.get("meta") or {})
        if meta.get(FLAG) == VERSION and not force:
            return {"skipped": "already read"}
        note_id = str(fresh["note_id"])
        rows = (db.table("resource_elements")
                .select("id,page,element_type,bbox,description,latex,image_path")
                .eq("resource_id", sid).in_("element_type", ["image", "formula"])
                .execute().data or [])
        with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
            tmp.write(storage.download(fresh["storage_path"]))
            tmp.flush()
            data = extract_pdf(tmp.name, mark_pictures=True)
            elements = data["elements"]
            matched: dict[int, dict] = {}
            known: dict[int, dict] = {}
            for i, e in enumerate(elements):
                if e["element_type"] != "image" or not e.get("bbox"):
                    continue
                row = _match(e, rows)
                if row:
                    matched[i] = row
                    k = None if force else known_from(row)
                    if k:
                        known[i] = k
            # Pages a vision model read whole (scanned) keep the text they have.
            scanned = set(data.get("textless_pages") or [])
            status = VERSION
            with privacy.handling([note_id], user_id), \
                    usage_log.annotate(surface="workspace", job="pictures", trigger="auto",
                                       note_id=note_id, user_id=user_id):
                try:
                    readings = read(tmp.name, elements, user_id, skip_pages=scanned, known=known)
                except NoVision:
                    # Marked, not read: the model still learns a figure is there.
                    readings = {i: known.get(i) for i, e in enumerate(elements)
                                if e["element_type"] == "image" and e.get("bbox")}
                    status = UNREAD
        pages_text = splice(data["pages_text"], elements, readings)
        if scanned:
            old = (db.table("resource_chunks").select("chunk_text,anchor_start")
                   .eq("resource_id", sid).eq("anchor_type", "page").order("chunk_index")
                   .execute().data or [])
            for pno in scanned:
                kept = "\n".join(c["chunk_text"] for c in old if int(c.get("anchor_start") or 0) == pno)
                if kept and pno - 1 < len(pages_text):
                    pages_text[pno - 1] = kept if kept.startswith("[page") else f"[page {pno}]\n{kept}"
        changed = 0
        for i, r in readings.items():
            fields = element_fields(r)
            if fields and i in matched and i not in known:
                db.table("resource_elements").update(fields).eq("id", matched[i]["id"]).execute()
                changed += 1
        _insert_chunks({"id": sid, "note_id": note_id, "user_id": fresh["user_id"]},
                       chunk_pages(pages_text))
        meta[FLAG] = status
        read_n = sum(1 for r in readings.values() if r and r["kind"] != "decoration")
        meta["pictures"] = {"read": read_n, "formulas": sum(
            1 for r in readings.values() if r and r["kind"] == "formula"),
            "skipped": sum(1 for r in readings.values() if r and r["kind"] == "decoration"),
            "unread": sum(1 for r in readings.values() if r is None)}
        db.table("note_resources").update({"meta": meta}).eq("id", sid).execute()
        logger.info(f"source {sid[:8]}: pictures read — {meta['pictures']}, {changed} element(s) updated")
        return {**meta["pictures"], "elements_updated": changed}


def ensure(note_id: str, user_id: str) -> None:
    """Before a job reads a note's sources: every PDF among them has had its
    pictures read (waits for one already reading). Never raises."""
    from services import database               # looked up now: tests block the real client
    try:
        rows = (database.get_supabase().table("note_resources").select("*")
                .eq("note_id", note_id).eq("status", "ready").execute().data or [])
        for s in rows:
            flag = (s.get("meta") or {}).get(FLAG)
            if s.get("kind") != "pdf" or flag == VERSION:
                continue
            if flag == UNREAD and not can_see(note_id, user_id):
                continue                             # still no provider: nothing new to do
            try:
                backfill(s, user_id)
            except Exception as e:                   # noqa: BLE001
                logger.warning(f"source {str(s['id'])[:8]}: pictures not read: {e}")
    except Exception as e:                           # noqa: BLE001
        logger.warning(f"note {note_id}: pictures check failed: {e}")


def can_see(note_id: str, user_id: str) -> bool:
    """May a vision-capable provider look at this note's pictures now?"""
    from services import privacy
    from services.ai.router import candidates
    try:
        with privacy.handling([note_id], user_id):
            return bool(candidates("vision", user_id))
    except Exception:                                # noqa: BLE001
        return False


def pending(sources: list[dict]) -> bool:
    return any(s.get("kind") == "pdf" and s.get("status") == "ready"
               and (s.get("meta") or {}).get(FLAG) != VERSION for s in sources)


def kick(note_id: str, user_id: str) -> None:
    """The same, in the background: opening a note gets its pictures read
    before the student asks the chat about them."""
    threading.Thread(target=contextvars.copy_context().run, args=(ensure, note_id, user_id),
                     daemon=True, name=f"pictures-{note_id[:8]}").start()


# ── Word and PowerPoint ─────────────────────────────────────────────────────

#: A figure's own section in an Office document's markdown (pictures.image_sections).
IMG_MARK = "\u27e6img:{}\u27e7"
IMG_MARK_RE = re.compile("\u27e6img:(\\d+)\u27e7")
#: Formats a vision model can be sent once converted; WMF/EMF (old MathType
#: equations, clip art) cannot be drawn on this server and stay "not read".
MIN_PX = 24


def to_png(blob: bytes) -> bytes | None:
    """An embedded picture as a PNG no bigger than MAX_EDGE; None when it cannot
    be drawn (WMF/EMF) or is a speck."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(blob))
        im.load()
        if min(im.size) < MIN_PX:
            return None
        if im.mode not in ("RGB", "RGBA", "L"):
            im = im.convert("RGBA")
        if max(im.size) > MAX_EDGE:
            scale = MAX_EDGE / max(im.size)
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:                                # noqa: BLE001
        return None


def read_office(md: str, pics: list[dict], user_id: str, ask=None) -> tuple[str, dict, dict]:
    """A .docx / .pptx's markdown with every picture mark replaced: a formula by
    its LaTeX, a table or text by itself, a logo by nothing, and a figure by an
    IMG_MARK paragraph that image_sections turns into its own section.
    → (markdown, {i: {"png", "reading", "where"}}, stats). Never raises."""
    images: dict[int, dict] = {}
    for i, p in enumerate(pics):
        at = max(0, md.find(PICTURE_MARK.format(i)))
        near = (p.get("alt") or "") + " … " + PICTURE_MARK_RE.sub(" ", md[max(0, at - 250):at + 250]).strip()
        images[i] = {"png": to_png(p["bytes"]), "group": p.get("group"), "where": p.get("where"),
                     "near": near[:400].replace('"', "'")}
    status = VERSION
    try:
        readings = read_images(images, ask or vision_ask(user_id))
    except NoVision:
        readings, status = {i: None for i in images}, UNREAD
    except Exception as e:                           # noqa: BLE001
        logger.warning(f"pictures: office reading failed: {e}")
        readings, status = {i: None for i in images}, UNREAD
    figures: dict[int, dict] = {}

    def sub(m: re.Match) -> str:
        i = int(m.group(1))
        if i not in images:
            return ""
        r, im = readings.get(i), images[i]
        if r and r["kind"] == "decoration":
            return ""
        if r and r["kind"] in ("formula", "table", "text"):
            return "\n\n" + as_text(r, im["where"], True) + "\n\n"
        if im["png"] is None and r is None and "slide" not in str(im["where"]):
            # a WMF/EMF picture (an old equation, clip art): say so, it may matter
            return f"\n\n[A picture in {im['where']} — in a format that could not be read]\n\n"
        if im["png"] is None:
            return ""
        figures[i] = {"png": im["png"], "reading": r, "where": im["where"]}
        return f"\n\n{IMG_MARK.format(i)}\n\n"

    out = PICTURE_MARK_RE.sub(sub, md)
    out = re.sub(r"\n{3,}", "\n\n", out).strip("\n")
    stats = {"status": status,
             "read": sum(1 for r in readings.values() if r and r["kind"] != "decoration"),
             "formulas": sum(1 for r in readings.values() if r and r["kind"] == "formula")}
    return out, figures, stats


def image_sections(sections: list[dict], figures: dict[int, dict]) -> list[dict]:
    """Each figure paragraph → an image section: its picture for the viewer, its
    reading for the model (chunk_sections sends `reading`)."""
    out = []
    for s in sections:
        m = IMG_MARK_RE.fullmatch((s.get("content") or "").strip())
        if m and int(m.group(1)) in figures:
            f = figures[int(m.group(1))]
            s = {**s, "kind": "image", "content": None, "image_bytes": f["png"],
                 "reading": as_text(f["reading"], f["where"], True)}
            if f["reading"] and f["reading"]["kind"] != "decoration":
                s["description"] = description(f["reading"])
        elif s.get("content") and IMG_MARK_RE.search(s["content"]):
            s = {**s, "content": IMG_MARK_RE.sub("", s["content"]).strip()}
        out.append(s)
    return out
