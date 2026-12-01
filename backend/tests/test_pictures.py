"""Pictures read into the text (services/workspace/pictures.py).

Live 2026-12-01: a 9-page step-response lecture had every display equation and every
plot as a picture; the text the model read said "(6)" where G(s) = Kωn²/(…) was. These
build real PDFs in PyMuPDF and stand a fake vision model in for the provider."""
import io

import pytest

from services.workspace import pictures as P

fitz = pytest.importorskip("fitz")
real_fitz = pytest.mark.skipif(type(fitz).__name__ == "MagicMock" or not hasattr(fitz, "Document"),
                               reason="PyMuPDF not installed in this venv (run with backend/.venv)")

from services.workspace.pdf_elements import PICTURE_MARK_RE, extract_pdf  # noqa: E402

FORMULA = "KIND: formula\nLATEX: G(s)=\\frac{K\\omega_n^2}{s^2+2\\zeta\\omega_n s+\\omega_n^2},\\quad 0<\\zeta<1"
CHART = ("KIND: chart\nTITLE: Example 1 – first-order identification\n"
         "READING: y(t) against t (s), 0–45 s. Measured response and model 3/(1+8s). "
         "Marked: 0.632·y_ss = 3.79 at t = 8 s ⇒ T = 8 s; y_ss = 6.")


def _png(w, h, seed=0):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(im)
    for k in range(0, w, 9):
        d.line([(k, (k * 7 + seed * 13) % h), (k + 5, h - 1 - (k * 3 + seed) % h)], fill=(0, 0, 0), width=2)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _lecture(path, logo_pages=0):
    """Page 1: a sentence, an equation set as a picture, its number "(6)", then a plot."""
    doc = fitz.open()
    logo = _png(120, 60, seed=99)
    for pno in range(max(1, logo_pages)):
        page = doc.new_page(width=595, height=842)
        if pno == 0:
            page.insert_text((60, 80), "A process with overshoot is described by the model", fontsize=11)
            page.insert_image(fitz.Rect(150, 100, 350, 136), stream=_png(400, 72, seed=1))
            page.insert_text((60, 160), "(6)", fontsize=11)
            page.insert_image(fitz.Rect(100, 200, 460, 400), stream=_png(720, 400, seed=2))
            page.insert_text((60, 430), "Figure 3 Example 1: reading T at 63.2% of the final value.",
                             fontsize=10)
        else:
            page.insert_text((60, 80), f"Page {pno + 1} text", fontsize=11)
        if logo_pages:
            page.insert_image(fitz.Rect(500, 780, 560, 810), stream=logo)
    doc.save(path)
    doc.close()


def _ask(answers):
    seen = []

    def ask(png, prompt):
        seen.append(prompt)
        for key, answer in answers.items():
            if key in prompt:
                return answer
        return "KIND: decoration"
    ask.seen = seen
    return ask


# ── where a picture sits ─────────────────────────────────────────────────────

@real_fitz
def test_a_picture_is_marked_where_it_sits_in_the_text(tmp_path):
    path = str(tmp_path / "l.pdf")
    _lecture(path)
    data = extract_pdf(path, mark_pictures=True)
    lines = data["pages_text"][0].splitlines()
    marks = [i for i, ln in enumerate(lines) if PICTURE_MARK_RE.fullmatch(ln)]
    assert len(marks) == 2
    said = next(i for i, ln in enumerate(lines) if "described by the model" in ln)
    six = next(i for i, ln in enumerate(lines) if ln.strip() == "(6)")
    assert said < marks[0] < six < marks[1]          # the equation between its sentence and "(6)"
    assert not PICTURE_MARK_RE.search(extract_pdf(path)["pages_text"][0])   # off by default


# ── reading ──────────────────────────────────────────────────────────────────

def test_a_formula_reading_is_parsed_without_its_dollars():
    r = P.parse(FORMULA.replace("LATEX: ", "LATEX: $$") + "$$")
    assert r["kind"] == "formula" and r["latex"].startswith("G(s)=\\frac") and not r["latex"].endswith("$")


def test_a_chart_reading_keeps_title_and_every_value():
    r = P.parse(CHART)
    assert r["kind"] == "chart" and r["title"].startswith("Example 1")
    assert "3.79" in r["text"] and "T = 8 s" in r["text"]


def test_an_unlabelled_answer_still_gives_something():
    assert P.parse("\\frac{1}{1+Ts}")["kind"] == "formula"
    assert P.parse("A block diagram: controller then plant.")["kind"] == "diagram"
    assert P.parse("KIND: Equation\nLATEX: a=b")["kind"] == "formula"          # alias
    assert P.parse("KIND: formula\nREADING: y = 2")["kind"] == "text"          # no LaTeX given
    assert P.parse("```\nKIND: logo\n```")["kind"] == "decoration"


@real_fitz
def test_each_picture_is_read_with_the_text_around_it_and_spliced_in(tmp_path):
    path = str(tmp_path / "l.pdf")
    _lecture(path)
    data = extract_pdf(path, mark_pictures=True)
    ask = _ask({"63.2": CHART, "(6)": FORMULA})
    text, stats = P.read_into(path, data["elements"], data["pages_text"], "u", ask=ask)
    page = text[0]
    assert "$$ G(s)=\\frac{K\\omega_n^2}" in page
    assert "[Figure, page 1 — Example 1 – first-order identification]" in page and "3.79" in page
    assert page.index("$$ G(s)") < page.index("(6)") < page.index("[Figure, page 1")
    assert not PICTURE_MARK_RE.search(page)
    assert stats == {"status": P.VERSION, "read": 2, "formulas": 1}
    eq = next(e for e in data["elements"] if e.get("latex"))
    assert eq["element_type"] == "formula" and eq["content"] == eq["latex"]
    fig = next(e for e in data["elements"] if e.get("description"))
    assert fig["element_type"] == "image" and fig["description"].startswith("Example 1")


@real_fitz
def test_a_logo_on_every_page_is_not_read_and_leaves_nothing(tmp_path):
    path = str(tmp_path / "l.pdf")
    _lecture(path, logo_pages=5)
    data = extract_pdf(path, mark_pictures=True)
    ask = _ask({"63.2": CHART, "(6)": FORMULA})
    text, stats = P.read_into(path, data["elements"], data["pages_text"], "u", ask=ask)
    assert len(ask.seen) == 2                         # the equation and the plot, never the logo
    assert all(not PICTURE_MARK_RE.search(t) and "\n\n" not in t for t in text)
    assert "Page 3 text" in text[2] and "Figure" not in text[2]


@real_fitz
def test_with_no_vision_provider_a_big_figure_is_still_there(tmp_path, monkeypatch):
    path = str(tmp_path / "l.pdf")
    _lecture(path)
    data = extract_pdf(path, mark_pictures=True)

    def no_vision(*a, **k):
        raise P.NoVision()
    monkeypatch.setattr(P, "read", no_vision)
    text, stats = P.read_into(path, data["elements"], data["pages_text"], "u")
    assert stats["status"] == P.UNREAD
    assert "[Figure on page 1 — not read]" in text[0]          # the 360×200 plot
    assert text[0].count("not read") == 1                      # not the 200×36 equation


@real_fitz
def test_a_picture_saved_before_is_not_asked_again(tmp_path):
    path = str(tmp_path / "l.pdf")
    _lecture(path)
    data = extract_pdf(path, mark_pictures=True)
    imgs = [i for i, e in enumerate(data["elements"]) if e["element_type"] == "image"]
    ask = _ask({"63.2": CHART})
    got = P.read(path, data["elements"], "u", ask=ask,
                 known={imgs[0]: P.known_from({"latex": "G(s)=1"})})
    assert got[imgs[0]]["latex"] == "G(s)=1" and len(ask.seen) == 1


def test_splice_keeps_a_scanned_pages_blank_lines_and_drops_unknown_marks():
    els = [{"page": 1, "element_type": "image", "bbox": [0, 0, 300, 200]}]
    text = ["[page 1]\n## Title\n\npara one\n\npara two\n⟦pic:0⟧\n⟦pic:7⟧"]
    out = P.splice(text, els, {0: {"kind": "decoration", "latex": "", "title": "", "text": ""}})
    assert out == ["[page 1]\n## Title\n\npara one\n\npara two"]


# ── a source read before this existed ───────────────────────────────────────

class Q:
    def __init__(self, db, name):
        self.db, self.name, self.f, self.op, self.payload = db, name, [], "select", None

    def select(self, *_):
        return self

    def eq(self, k, v):
        self.f.append(lambda r, k=k, v=v: r.get(k) == v)
        return self

    def in_(self, k, vs):
        self.f.append(lambda r, k=k, vs=vs: r.get(k) in vs)
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_):
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def delete(self):
        self.op = "delete"
        return self

    def insert(self, rows):
        self.op, self.payload = "insert", rows
        return self

    def execute(self):
        rows = self.db.setdefault(self.name, [])
        hit = [r for r in rows if all(f(r) for f in self.f)]
        if self.op == "update":
            for r in hit:
                r.update(self.payload)
        elif self.op == "delete":
            self.db[self.name] = [r for r in rows if r not in hit]
        elif self.op == "insert":
            rows.extend(dict(r) for r in (self.payload if isinstance(self.payload, list) else [self.payload]))
        return type("R", (), {"data": [dict(r) for r in hit]})()


@real_fitz
def test_backfill_reads_a_processed_pdf_keeps_element_ids_and_rebuilds_chunks(tmp_path, monkeypatch):
    path = tmp_path / "l.pdf"
    _lecture(str(path))
    old = extract_pdf(str(path))
    db = {"note_resources": [{"id": "s1", "note_id": "n1", "user_id": "u", "kind": "pdf",
                              "storage_path": "u/s1/source.pdf", "meta": {"pages": 1}}],
          "resource_elements": [{"id": f"e{i}", "resource_id": "s1", "page": e["page"],
                                 "element_type": e["element_type"], "bbox": e["bbox"],
                                 "description": None, "latex": None, "image_path": f"p{i}"}
                                for i, e in enumerate(old["elements"]) if e["element_type"] == "image"],
          "resource_chunks": [{"resource_id": "s1", "chunk_text": "[page 1]\nold", "anchor_type": "page"}]}
    fake = type("DB", (), {"table": lambda self, n: Q(db, n)})()
    import contextlib
    from services import privacy
    from services.database import get_supabase  # noqa: F401 — patched below
    monkeypatch.setattr("services.database.get_supabase", lambda: fake)
    monkeypatch.setattr("services.workspace.storage.download", lambda p: path.read_bytes())
    monkeypatch.setattr(privacy, "handling", lambda *a, **k: contextlib.nullcontext())
    chunks = {}
    monkeypatch.setattr("services.workspace.processor._insert_chunks",
                        lambda res, c: chunks.update(res=res, c=c))
    ask = _ask({"63.2": CHART, "(6)": FORMULA})
    real = P.read
    monkeypatch.setattr(P, "read", lambda pdf, els, uid, **k: real(pdf, els, uid, ask=ask, **k))
    out = P.backfill(db["note_resources"][0], "u")
    assert out["formulas"] == 1 and out["read"] == 2 and out["elements_updated"] == 2
    eq = next(r for r in db["resource_elements"] if r.get("latex"))
    assert eq["id"].startswith("e") and eq["element_type"] == "formula"
    text = " ".join(c["chunk_text"] for c in chunks["c"])
    assert "$$ G(s)=" in text and "3.79" in text and chunks["res"]["note_id"] == "n1"
    assert db["note_resources"][0]["meta"][P.FLAG] == P.VERSION
    assert P.backfill(db["note_resources"][0], "u") == {"skipped": "already read"}



def test_a_note_opened_with_an_unread_pdf_is_pending():
    assert P.pending([{"kind": "pdf", "status": "ready", "meta": {}}])
    assert not P.pending([{"kind": "pdf", "status": "ready", "meta": {P.FLAG: P.VERSION}}])
    assert not P.pending([{"kind": "youtube", "status": "ready", "meta": {}}])


def test_only_saved_latex_is_reused_a_chat_description_is_read_again():
    assert P.known_from({"latex": "a=b"})["kind"] == "formula"
    assert P.known_from({"description": "G(s) = K n /(s + 2 s + )"}) is None


# ── Word and PowerPoint ─────────────────────────────────────────────────────

def _by_shape(png, prompt):
    """A fake model that tells a wide, short equation from a plot by its shape."""
    from PIL import Image
    w, h = Image.open(io.BytesIO(png)).size
    return FORMULA if w > 4 * h else CHART

def _docx(path):
    docx = pytest.importorskip("docx")
    from docx.shared import Inches
    d = docx.Document()
    d.add_heading("Second-order model", level=1)
    d.add_paragraph("A process with overshoot is described by the model")
    eq = tmp_png = path.parent / "eq.png"
    eq.write_bytes(_png(400, 72, seed=1))
    d.add_picture(str(tmp_png), width=Inches(2))
    d.add_paragraph("(6)")
    plot = path.parent / "plot.png"
    plot.write_bytes(_png(720, 400, seed=2))
    d.add_picture(str(plot), width=Inches(4))
    d.add_paragraph("Figure 3 Example 1: reading T at 63.2% of the final value.")
    d.save(str(path))


def _pptx(path):
    pptx = pytest.importorskip("pptx")
    from pptx.util import Inches
    prs = pptx.Presentation()
    logo = path.parent / "logo.png"
    logo.write_bytes(_png(120, 60, seed=99))
    plot = path.parent / "plot.png"
    plot.write_bytes(_png(720, 400, seed=2))
    for n in range(5):
        s = prs.slides.add_slide(prs.slide_layouts[5])
        s.shapes.title.text = f"Slide title {n + 1}"
        s.shapes.add_picture(str(logo), Inches(8.5), Inches(6.8), width=Inches(1))
        if n == 1:
            tb = s.shapes.add_textbox(Inches(1), Inches(1.5), Inches(6), Inches(1))
            tb.text_frame.text = "Figure 3 Example 1: reading T at 63.2% of the final value."
            s.shapes.add_picture(str(plot), Inches(1), Inches(2.5), width=Inches(6))
    prs.save(str(path))


def test_a_word_files_pictures_are_marked_in_place_and_read(tmp_path):
    from services.office_extract import office_to_markdown
    from services.workspace.sections import (chunk_sections, sections_as_elements,
                                             split_markdown_sections)
    path = tmp_path / "l.docx"
    _docx(path)
    pics: list = []
    md = office_to_markdown(str(path), ".docx", pictures=pics)
    assert len(pics) == 2 and md.index("described by") < md.index("⟦pic:0⟧") < md.index("(6)")
    assert "⟦pic" not in office_to_markdown(str(path), ".docx")      # off unless asked
    out, figs, stats = P.read_office(md, pics, "u", ask=_by_shape)
    assert "$$ G(s)=\\frac{K\\omega_n^2}" in out and stats["formulas"] == 1 and list(figs) == [1]
    sections = P.image_sections(split_markdown_sections(out), figs)
    img = next(s for s in sections if s["kind"] == "image")
    assert img["image_bytes"] and img["reading"].startswith("[Figure, the document — Example 1")
    text = " ".join(c["chunk_text"] for c in chunk_sections(sections))
    assert "3.79" in text and "G(s)" in text                             # the model reads both
    el = next(e for e in sections_as_elements(sections) if e["element_type"] == "image")
    assert el["image_bytes"] and el["description"].startswith("Example 1")


def test_a_slide_decks_logo_is_furniture_and_its_plot_is_read_with_its_slide(tmp_path):
    from services.office_extract import office_to_markdown
    path = tmp_path / "l.pptx"
    _pptx(path)
    pics: list = []
    md = office_to_markdown(str(path), ".pptx", pictures=pics)
    assert len(pics) == 6
    ask = _ask({"63.2": CHART})
    out, figs, stats = P.read_office(md, pics, "u", ask=ask)
    assert len(ask.seen) == 1 and "slide 2 (Slide title 2)" in ask.seen[0]
    assert len(figs) == 1 and "⟦" not in out.replace("⟦img", "")


def test_a_picture_that_cannot_be_drawn_is_said_not_silently_dropped():
    md = "Intro\n\n⟦pic:0⟧\n\nAfter"
    out, figs, _ = P.read_office(md, [{"bytes": b"\x01\x00\x09\x00WMF", "ext": "wmf", "alt": "",
                                       "where": "the document", "group": 0}], "u",
                                 ask=_ask({}))
    assert "could not be read" in out and not figs
