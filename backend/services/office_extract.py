"""Word, PowerPoint and Excel files → clean markdown (ArtCraft study item 4).

The PDF path learned to keep tables and headings in 2026-09; Office files never did. These
readers follow what WordCraft / DeckCraft / GridCraft do (ideas only, written here from the
public OOXML structure):

- .docx: walk the body IN ORDER (paragraphs and tables interleaved, as the author placed them);
  a heading is a paragraph whose *resolved* outline level says so — direct, or inherited
  through the style's `basedOn` chain — not one whose style happens to be named "Heading 1",
  so custom and localized heading styles still count; list items keep their indent level;
  equations are handed to `math` (plain text by default, so no words are lost).
- .pptx: one `## ` heading per slide (its title placeholder), shapes top-to-bottom, group shapes
  opened, tables as markdown tables, charts as "Chart:" + the numbers they carry, picture alt
  text, then the speaker notes. Reading the .pptx avoids the PowerPoint→PDF glyph mojibake.
- .xlsx: one `## ` heading per visible sheet; each block of cells separated by blank rows is a
  markdown table; cells read as Excel *displays* them (cached values, dates as dates, percents
  as percents), blank outer rows/columns trimmed.

Every reader is bounded (rows, columns, characters, nesting) and turns a malformed file into a
ValueError, never a crash. Unknown elements keep their text.
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Callable

MAX_CHARS = 2_000_000
MAX_SHEET_ROWS = 2_000
MAX_SHEET_COLS = 50
MAX_DEPTH = 20

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_W = lambda t: f"{{{W_NS}}}{t}"  # noqa: E731
_M = lambda t: f"{{{M_NS}}}{t}"  # noqa: E731


def office_to_markdown(path: str, ext: str, pictures: list | None = None) -> str:
    """Dispatch on extension. Raises ValueError for an unreadable or empty file.
    `pictures`: when a list is given, every picture in a .docx / .pptx is appended
    to it ({"bytes", "ext", "alt", "where", "group"}) and leaves PICTURE_MARK.format(i)
    as a block of its own where it sits (services/workspace/pictures.py reads them)."""
    ext = ext.lower()
    readers = {".docx": lambda p: docx_to_markdown(p, math=omml_math, pictures=pictures),
               ".pptx": lambda p: pptx_to_markdown(p, pictures=pictures),
               ".xlsx": xlsx_to_markdown}
    if ext not in readers:
        raise ValueError(f"Unsupported Office file type: {ext}")
    try:
        md = readers[ext](path)
    except ValueError:
        raise
    except Exception as e:  # a damaged or hostile file is an error, not a crash
        raise ValueError(f"Could not read this {ext} file ({type(e).__name__}).") from e
    md = md.strip("\n")  # not strip(): a leading indented list item keeps its indent
    if not md.strip():
        raise ValueError(f"No readable text found in the {ext} file.")
    return md[:MAX_CHARS]


# ── shared ──────────────────────────────────────────────────────────────────

_MARK_ONLY = re.compile("\u27e6pic:\\d+\u27e7")
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
V_NS = "urn:schemas-microsoft-com:vml"


def _add_picture(pictures: list, blob: bytes, ext: str, alt: str, where: str, group) -> str:
    from services.workspace.pdf_elements import PICTURE_MARK
    pictures.append({"bytes": blob, "ext": (ext or "").lower().lstrip("."), "alt": alt,
                     "where": where, "group": group})
    return PICTURE_MARK.format(len(pictures) - 1)


def _docx_pictures(el, part, pictures: list) -> list[str]:
    """Marks for the pictures in a w:drawing / w:pict (each image part once)."""
    marks, seen = [], set()
    rids = [b.get(f"{{{R_NS}}}embed") for b in el.iter(f"{{{A_NS}}}blip")]
    rids += [v.get(f"{{{R_NS}}}id") for v in el.iter(f"{{{V_NS}}}imagedata")]
    alt = ""
    for d in el.iter():
        if d.tag.endswith("}docPr"):
            alt = (d.get("descr") or d.get("title") or "").strip()
            break
    for rid in rids:
        if not rid or rid in seen:
            continue
        seen.add(rid)
        try:
            img = part.related_parts[rid]
            name = str(getattr(img, "partname", "") or "")
            marks.append(_add_picture(pictures, img.blob, name.rsplit(".", 1)[-1], alt,
                                      "the document", 0))
        except Exception:
            continue
    return marks

def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().replace("|", "\\|")


def markdown_table(rows: list[list[str]]) -> str:
    """Rows of cell strings → a markdown table, first row as the header."""
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [[_cell(c) for c in r] + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _join_blocks(blocks: list[tuple[str, str]]) -> str:
    """Blocks are separated by a blank line (one section each), except consecutive list items,
    which stay together so a list is one section."""
    out: list[str] = []
    prev = ""
    for kind, text in blocks:
        if not text.strip():
            continue
        if out and not (kind == "list" and prev == "list"):
            out.append("")
        out.append(text)
        prev = kind
    return "\n".join(out)



# ── Office Math (OMML) → LaTeX (ArtCraft study item 8, after wordcraft read/math.rs) ─────

_NARY = {"∑": r"\sum", "∏": r"\prod", "∐": r"\coprod", "∫": r"\int", "∬": r"\iint",
         "∭": r"\iiint", "∮": r"\oint", "⋃": r"\bigcup", "⋂": r"\bigcap", "⋁": r"\bigvee",
         "⋀": r"\bigwedge"}
_ACCENT = {"\u0302": r"\hat", "^": r"\hat", "\u0303": r"\tilde", "~": r"\tilde", "\u0304": r"\bar",
           "\u0305": r"\bar", "\u20d7": r"\vec", "\u2192": r"\vec", "\u0307": r"\dot", "\u0308": r"\ddot"}
_FUNCS = {"sin", "cos", "tan", "cot", "sec", "csc", "sinh", "cosh", "tanh", "arcsin", "arccos",
          "arctan", "log", "ln", "exp", "lim", "max", "min", "sup", "inf", "det", "deg", "arg", "gcd"}
_TEX_ESCAPE = {"\\": r"\backslash ", "{": r"\{", "}": r"\}", "#": r"\#", "%": r"\%",
               "&": r"\&", "$": r"\$"}
_DELIM = {"{": r"\{", "}": r"\}", "|": "|", "‖": r"\|", "⟨": r"\langle", "⟩": r"\rangle",
          "⌈": r"\lceil", "⌉": r"\rceil", "⌊": r"\lfloor", "⌋": r"\rfloor", "": "."}


def _mval(el, path: str, default: str | None = None) -> str | None:
    """`m:val` of the first descendant at `path` (e.g. "naryPr/chr")."""
    node = el
    for part in path.split("/"):
        node = node.find(_M(part)) if node is not None else None
    if node is None:
        return default
    v = node.get(_M("val"))
    return default if v is None else v


def _tex_text(t: str) -> str:
    word = t.strip()
    if word in _FUNCS:
        return "\\" + word + " "
    return "".join(_TEX_ESCAPE.get(c, c) for c in t)


def omml_to_latex(el, depth: int = 0) -> str:
    """LaTeX for an OMML element (m:oMath, m:oMathPara or any part of one)."""
    if depth > MAX_DEPTH or el is None:
        return ""
    tag = el.tag
    sub = lambda name: omml_to_latex(el.find(_M(name)), depth + 1)  # noqa: E731
    kids = lambda: "".join(omml_to_latex(c, depth + 1) for c in el)  # noqa: E731

    if tag == _M("r"):
        return "".join(_tex_text(t.text or "") for t in el.iter(_M("t")))
    if tag == _M("t"):
        return _tex_text(el.text or "")
    if tag == _M("f"):
        num, den = sub("num"), sub("den")
        return f"{num}/{den}" if _mval(el, "fPr/type") == "lin" else f"\\frac{{{num}}}{{{den}}}"
    if tag == _M("sSup"):
        return f"{{{sub('e')}}}^{{{sub('sup')}}}"
    if tag == _M("sSub"):
        return f"{{{sub('e')}}}_{{{sub('sub')}}}"
    if tag == _M("sSubSup"):
        return f"{{{sub('e')}}}_{{{sub('sub')}}}^{{{sub('sup')}}}"
    if tag == _M("sPre"):
        return f"{{}}_{{{sub('sub')}}}^{{{sub('sup')}}}{{{sub('e')}}}"
    if tag == _M("rad"):
        deg = sub("deg")
        hide = _mval(el, "radPr/degHide") in ("1", "on", "true")
        return f"\\sqrt{{{sub('e')}}}" if hide or not deg.strip() else f"\\sqrt[{deg}]{{{sub('e')}}}"
    if tag == _M("nary"):
        op = _NARY.get(_mval(el, "naryPr/chr", "∫") or "∫", r"\int")
        lo = "" if _mval(el, "naryPr/subHide") in ("1", "on", "true") else sub("sub")
        hi = "" if _mval(el, "naryPr/supHide") in ("1", "on", "true") else sub("sup")
        return op + (f"_{{{lo}}}" if lo else "") + (f"^{{{hi}}}" if hi else "") + f" {sub('e')}"
    if tag == _M("d"):
        beg = _mval(el, "dPr/begChr", "(")
        end = _mval(el, "dPr/endChr", ")")
        sep = _mval(el, "dPr/sepChr", "|")
        parts = [omml_to_latex(e, depth + 1) for e in el.findall(_M("e"))]
        inner = f" {_DELIM.get(sep, sep)} ".join(parts)
        return f"\\left{_DELIM.get(beg, beg)} {inner} \\right{_DELIM.get(end, end)}"
    if tag == _M("func"):
        name = sub("fName").strip()
        if name in _FUNCS:
            name = "\\" + name
        return f"{name} {sub('e')}"
    if tag == _M("acc"):
        cmd = _ACCENT.get(_mval(el, "accPr/chr", "\u0302") or "\u0302", r"\hat")
        return f"{cmd}{{{sub('e')}}}"
    if tag == _M("bar"):
        under = _mval(el, "barPr/pos") == "bot"
        return f"\\underline{{{sub('e')}}}" if under else f"\\overline{{{sub('e')}}}"
    if tag == _M("limLow"):
        base = sub("e").strip()
        if base.startswith("\\") and base[1:].strip() in _FUNCS:
            return f"{base}_{{{sub('lim')}}}"
        return f"\\underset{{{sub('lim')}}}{{{base}}}"
    if tag == _M("limUpp"):
        return f"\\overset{{{sub('lim')}}}{{{sub('e')}}}"
    if tag == _M("m"):
        rows = [" & ".join(omml_to_latex(e, depth + 1) for e in mr.findall(_M("e")))
                for mr in el.findall(_M("mr"))]
        return "\\begin{matrix} " + " \\\\ ".join(rows) + " \\end{matrix}"
    if tag == _M("eqArr"):
        rows = [omml_to_latex(e, depth + 1) for e in el.findall(_M("e"))]
        return "\\begin{aligned} " + " \\\\ ".join(rows) + " \\end{aligned}"
    if tag.endswith("Pr") or tag == _M("ctrlPr"):
        return ""  # properties, never content
    return kids()  # oMath, e, num, den, box, groupChr, phant, unknowns: keep their content


def omml_math(el) -> str:
    """An equation as it sits in the text: `$$…$$` for a display equation, `$…$` inline."""
    latex = re.sub(r"\s+", " ", omml_to_latex(el)).strip()
    if not latex:
        return ""
    return f"$${latex}$$" if el.tag == _M("oMathPara") else f"${latex}$"


# ── .docx ───────────────────────────────────────────────────────────────────

def _omml_plain(el) -> str:
    """Default equation handling: its text, so no words are lost."""
    return "".join(t.text or "" for t in el.iter(_M("t")))


def _run_text(el, math: Callable, depth: int = 0, pic: Callable | None = None) -> str:
    """Text of a paragraph (or any run container) in document order. `pic`: a
    w:drawing / w:pict → its pictures' marks ("" keeps reading its text boxes)."""
    if depth > MAX_DEPTH:
        return ""
    out: list[str] = []
    for ch in el:
        tag = ch.tag
        if pic is not None and tag in (_W("drawing"), _W("pict")):
            marks = pic(ch)
            if marks:
                out.append(" " + " ".join(marks) + " ")
                continue
        if tag == f"{{{MC_NS}}}AlternateContent":
            # The same drawing twice (new form, old fallback): read the first choice only.
            choice = next(iter(ch), None)
            if choice is not None:
                out.append(_run_text(choice, math, depth + 1, pic))
            continue
        if tag in (_M("oMath"), _M("oMathPara")):
            out.append(math(ch))
        elif tag == _W("t"):
            out.append(ch.text or "")
        elif tag == _W("tab"):
            out.append("\t")
        elif tag in (_W("br"), _W("cr")):
            out.append(" ")
        elif tag in (_W("del"), _W("instrText"), _W("delText"), _W("pPr"), _W("rPr")):
            continue  # deleted tracked changes, field codes, formatting
        else:
            out.append(_run_text(ch, math, depth + 1, pic))
    return "".join(out)


def _outline_from_ppr(ppr) -> int | None:
    if ppr is None:
        return None
    ol = ppr.find(_W("outlineLvl"))
    if ol is None:
        return None
    try:
        v = int(ol.get(_W("val")))
    except (TypeError, ValueError):
        return None
    return v if 0 <= v < 9 else None  # 9 = body text


def _numbered_ilvl(ppr) -> int | None:
    if ppr is None:
        return None
    num = ppr.find(_W("numPr"))
    if num is None:
        return None
    num_id = num.find(_W("numId"))
    if num_id is not None and num_id.get(_W("val")) == "0":
        return None  # numId 0 = numbering explicitly removed
    ilvl = num.find(_W("ilvl"))
    try:
        return max(0, min(int(ilvl.get(_W("val"))), 8)) if ilvl is not None else 0
    except (TypeError, ValueError):
        return 0


def _style_chain(style):
    seen = 0
    while style is not None and seen < MAX_DEPTH:
        yield style
        style = getattr(style, "base_style", None)
        seen += 1


def docx_heading_level(paragraph) -> int | None:
    """0-based outline level of a paragraph, or None for body text.

    Direct formatting first, then the style and everything it is based on. Names are only a
    fallback for files whose built-in styles carry no outline level.
    """
    direct = _outline_from_ppr(paragraph._p.pPr)
    if direct is not None:
        return direct
    for st in _style_chain(paragraph.style):
        lvl = _outline_from_ppr(st.element.pPr)
        if lvl is not None:
            return lvl
        name = (st.name or "").strip().lower()
        if name == "title":
            return 0
        m = re.fullmatch(r"heading ([1-9])", name)
        if m:
            return int(m.group(1)) - 1
    return None


def docx_list_level(paragraph) -> int | None:
    direct = _numbered_ilvl(paragraph._p.pPr)
    if direct is not None:
        return direct
    for st in _style_chain(paragraph.style):
        lvl = _numbered_ilvl(st.element.pPr)
        if lvl is not None:
            # "List Bullet 2" / "List Number 3" indent with a separate list, not with ilvl.
            m = re.fullmatch(r"list (?:bullet|number|continue) ([2-9])", (st.name or "").strip().lower())
            return max(lvl, int(m.group(1)) - 1) if m else lvl
    return None


def _docx_table(tbl, parent, math: Callable = _omml_plain) -> str:
    from docx.table import Table
    rows: list[list[str]] = []
    for row in Table(tbl, parent).rows:
        cells, prev = [], None
        for c in row.cells:
            if c._tc is prev:  # a horizontally merged cell repeats; keep it once
                continue
            prev = c._tc
            # Not `c.text`: that skips equations, and lab sheets keep formulas in tables.
            cells.append(" ".join(t for t in (_run_text(p, math).strip()
                                              for p in c._tc.iter(_W("p"))) if t))
        rows.append(cells)
    return markdown_table(rows)


def docx_to_markdown(path: str, math: Callable = _omml_plain, pictures: list | None = None) -> str:
    from docx import Document
    from docx.text.paragraph import Paragraph

    doc = Document(path)
    blocks: list[tuple[str, str]] = []
    pic = (lambda el: _docx_pictures(el, doc.part, pictures)) if pictures is not None else None

    def walk(container, depth: int = 0) -> None:
        if depth > MAX_DEPTH:
            return
        for el in container.iterchildren():
            if el.tag == _W("p"):
                para = Paragraph(el, doc)
                text = _run_text(el, math, pic=pic).strip()
                marks = _MARK_ONLY.findall(text)
                if marks:
                    # A picture is a block of its own, after its paragraph's words.
                    text = re.sub(r"\s+", " ", _MARK_ONLY.sub(" ", text)).strip()
                    if text:
                        blocks.append(("text", text))
                    blocks.extend(("picture", m) for m in marks)
                    continue
                if not text:
                    continue
                level = docx_heading_level(para)
                if level is not None and len(text) < 300:
                    blocks.append(("heading", "#" * min(level + 1, 6) + " " + text))
                    continue
                ilvl = docx_list_level(para)
                if ilvl is not None:
                    blocks.append(("list", "  " * ilvl + "- " + text))
                else:
                    blocks.append(("text", text))
            elif el.tag == _W("tbl"):
                blocks.append(("table", _docx_table(el, doc, math)))
            elif el.tag == _W("sdt"):  # content controls wrap ordinary paragraphs/tables
                content = el.find(_W("sdtContent"))
                if content is not None:
                    walk(content, depth + 1)

    walk(doc.element.body)
    return _join_blocks(blocks)


# ── .pptx ───────────────────────────────────────────────────────────────────

def _pptx_shapes(shapes, depth: int = 0):
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    if depth > MAX_DEPTH:
        return
    for sh in sorted(shapes, key=lambda s: ((s.top or 0), (s.left or 0))):
        if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _pptx_shapes(sh.shapes, depth + 1)
        else:
            yield sh


def _is_title(sh) -> bool:
    from pptx.enum.shapes import PP_PLACEHOLDER
    if not getattr(sh, "is_placeholder", False):
        return False
    try:
        return sh.placeholder_format.type in (PP_PLACEHOLDER.TITLE, PP_PLACEHOLDER.CENTER_TITLE)
    except Exception:
        return False


def _chart_markdown(chart) -> str:
    title = ""
    try:
        if chart.has_title and chart.chart_title.has_text_frame:
            title = chart.chart_title.text_frame.text.strip()
    except Exception:
        pass
    rows: list[list[str]] = []
    try:
        plot = chart.plots[0]
        cats = [str(c) for c in plot.categories]
        series = [s for p in chart.plots for s in p.series]
        rows.append([""] + [str(s.name or f"Series {i + 1}") for i, s in enumerate(series)])
        values = [list(s.values) for s in series]
        for r, cat in enumerate(cats):
            rows.append([cat] + [_num(v[r]) if r < len(v) else "" for v in values])
    except Exception:
        rows = []
    head = f"Chart: {title}" if title else "Chart"
    table = markdown_table(rows) if len(rows) > 1 else ""
    return head + ("\n" + table if table else "")


def _has_image(sh) -> bool:
    try:
        return bool(sh.image.blob)
    except Exception:
        return False


def _alt_text(sh) -> str:
    try:
        for el in sh._element.iter():
            if el.tag.endswith("}cNvPr"):
                return (el.get("descr") or el.get("title") or "").strip()
    except Exception:
        pass
    return ""


def pptx_to_markdown(path: str, pictures: list | None = None) -> str:
    from pptx import Presentation

    prs = Presentation(path)
    out: list[str] = []
    for i, slide in enumerate(prs.slides, 1):
        shapes = list(_pptx_shapes(slide.shapes))
        title_shape = next((s for s in shapes if _is_title(s) and s.has_text_frame
                            and s.text_frame.text.strip()), None)
        title = re.sub(r"\s+", " ", title_shape.text_frame.text).strip() if title_shape else ""
        blocks: list[tuple[str, str]] = [("heading", f"## {title or f'Slide {i}'}")]
        for sh in shapes:
            if sh is title_shape:
                continue
            if getattr(sh, "has_table", False) and sh.has_table:
                rows = [[c.text for c in row.cells] for row in sh.table.rows]
                blocks.append(("table", markdown_table(rows)))
            elif getattr(sh, "has_chart", False) and sh.has_chart:
                blocks.append(("table", _chart_markdown(sh.chart)))
            elif getattr(sh, "has_text_frame", False) and sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    text = re.sub(r"\s+", " ", p.text.replace("\v", " ")).strip()
                    if not text:
                        continue
                    if p.level > 0:
                        blocks.append(("list", "  " * (p.level - 1) + "- " + text))
                    else:
                        blocks.append(("text", text))
            elif (sh.shape_type is not None and "PICTURE" in str(sh.shape_type)) or \
                    (pictures is not None and _has_image(sh)):
                alt = _alt_text(sh)
                if pictures is not None and _has_image(sh):
                    blocks.append(("picture", _add_picture(pictures, sh.image.blob, sh.image.ext,
                                                           alt, f"slide {i} ({title})" if title
                                                           else f"slide {i}", i)))
                elif alt:
                    blocks.append(("text", f"[Image: {alt}]"))
        try:
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text.strip()
                if notes:
                    blocks.append(("text", "Speaker notes: " + re.sub(r"\s+", " ", notes)))
        except Exception:
            pass
        out.append(_join_blocks(blocks))
    return "\n\n".join(out)


# ── .xlsx ───────────────────────────────────────────────────────────────────

def _num(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return f"{v:.10g}"
    return str(v)


def xlsx_display(value, number_format: str = "General") -> str:
    """A cell as Excel shows it, for the formats that change meaning: dates, times, percents."""
    if value is None:
        return ""
    if isinstance(value, _dt.datetime):
        if value.time() == _dt.time(0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, (_dt.date, _dt.time)):
        return value.isoformat()
    fmt = number_format or "General"
    if isinstance(value, (int, float)) and not isinstance(value, bool) and "%" in fmt:
        decimals = len(fmt.split(".")[1].split("%")[0]) if "." in fmt else 0
        return f"{value * 100:.{decimals}f}%"
    return _num(value)


def sheet_islands(grid: list[list[str]]) -> list[list[list[str]]]:
    """Blocks of rows separated by fully blank rows, each trimmed of blank outer columns."""
    islands: list[list[list[str]]] = []
    cur: list[list[str]] = []
    for row in grid + [[]]:
        if any(c.strip() for c in row):
            cur.append(row)
        elif cur:
            islands.append(cur)
            cur = []
    trimmed = []
    for isl in islands:
        width = max(len(r) for r in isl)
        rows = [r + [""] * (width - len(r)) for r in isl]
        used = [j for j in range(width) if any(r[j].strip() for r in rows)]
        lo, hi = min(used), max(used)
        trimmed.append([r[lo:hi + 1] for r in rows])
    return trimmed


def xlsx_to_markdown(path: str) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out: list[str] = []
    try:
        for ws in wb.worksheets:
            if getattr(ws, "sheet_state", "visible") != "visible":
                continue
            grid: list[list[str]] = []
            truncated = False
            for r, row in enumerate(ws.iter_rows(max_col=MAX_SHEET_COLS)):
                if r >= MAX_SHEET_ROWS:
                    truncated = True
                    break
                grid.append([xlsx_display(c.value, getattr(c, "number_format", "General"))
                             for c in row])
            tables = [markdown_table(isl) for isl in sheet_islands(grid)]
            tables = [t for t in tables if t]
            if not tables:
                continue
            body = "\n\n".join(tables)
            if truncated:
                body += f"\n\n(First {MAX_SHEET_ROWS} rows of this sheet.)"
            out.append(f"## {ws.title}\n\n{body}")
    finally:
        wb.close()
    return "\n\n".join(out)
