"""Charts drawn as lines become figures (docs/WORKSHEET_CHAT_DIAGNOSIS.md, fix 11).

Live 2026-11-29: a ReportLab worksheet drew each step-response graph as ~420 line
segments with its axis labels as text. Only embedded pictures were figures, so the
graph was in no element: the viewer couldn't offer it and the AI couldn't insert it
(it made up why). Builds real PDFs in PyMuPDF; no fixture files."""
import math

import pytest

fitz = pytest.importorskip("fitz")
real_fitz = pytest.mark.skipif(type(fitz).__name__ == "MagicMock" or not hasattr(fitz, "Document"),
                               reason="PyMuPDF not installed in this venv (run with backend/.venv)")

from services.workspace.pdf_elements import extract_pdf  # noqa: E402


def _page_with_chart(doc, *, chart=True, frame=False):
    page = doc.new_page(width=595, height=842)
    page.insert_text((62, 60), "Exercise 3", fontsize=14)
    page.draw_line((62, 50), (533, 50))                            # header rule
    page.insert_textbox(fitz.Rect(62, 80, 530, 140),
                        "A liquid passes through successive heating zones.", fontsize=10.5)
    if chart:
        x0, y0, w, h = 100, 200, 380, 220
        shape = page.new_shape()
        shape.draw_line((x0, y0 + h), (x0 + w, y0 + h))
        shape.draw_line((x0, y0), (x0, y0 + h))
        for i in range(6):
            shape.draw_line((x0 + i * w / 5, y0), (x0 + i * w / 5, y0 + h))
        shape.draw_polyline([(x0 + w * t / 400, y0 + h - h * (1 - math.exp(-((t / 80) ** 2))))
                             for t in range(401)])
        shape.finish(color=(0, 0, 0), width=0.8)
        shape.commit()
        for i, lab in enumerate(["0", "120", "240", "360", "480", "600"]):
            page.insert_text((x0 + i * w / 5 - 6, y0 + h + 14), lab, fontsize=8)
        page.insert_text((x0 + 140, y0 + h + 30), "Time t (s)", fontsize=9)
    if frame:
        page.draw_rect(fitz.Rect(60, 470, 535, 530))               # a box around prose
        page.insert_textbox(fitz.Rect(66, 476, 530, 526),
                            "Define Tu as the first tangent-intersection time and Tg as "
                            "the time between the two intersections.", fontsize=10.5)
    return page


def _figures(tmp_path, **kw):
    doc = fitz.open()
    _page_with_chart(doc, **kw)
    path = tmp_path / "sheet.pdf"
    doc.save(path)
    doc.close()
    return [e for e in extract_pdf(str(path))["elements"] if e["element_type"] == "image"]


@real_fitz
def test_a_chart_drawn_as_lines_is_a_figure_with_its_axis_labels(tmp_path):
    figs = _figures(tmp_path)
    assert len(figs) == 1
    x0, y0, x1, y1 = figs[0]["bbox"]
    assert x0 <= 100 and x1 >= 480 and y0 <= 200
    assert y1 >= 450                                   # "Time t (s)" under the axis is in
    assert figs[0]["image_bytes"][:4] == b"\x89PNG"
    assert y1 < 476                                    # the prose below is not


@real_fitz
def test_a_rule_or_a_box_around_text_is_not_a_figure(tmp_path):
    assert _figures(tmp_path, chart=False, frame=True) == []


@real_fitz
def test_a_pdf_read_before_this_gets_its_charts_once_on_first_look(tmp_path, monkeypatch):
    from services.agent import source_tools
    from services.workspace import storage
    doc = fitz.open()
    _page_with_chart(doc)
    data = doc.tobytes()
    doc.close()
    inserted, updates, uploaded = [], [], []

    class DB:
        def table(self, name):
            self.name = name
            return self
        def select(self, *a):
            return self
        def eq(self, *a):
            return self
        def insert(self, rows):
            inserted.extend(rows)
            return self
        def update(self, patch):
            updates.append(patch)
            return self
        def execute(self):
            return type("R", (), {"data": [{"page": 1, "element_type": "heading", "bbox": [62, 46, 140, 62],
                                            "order_index": 3}]})()
    monkeypatch.setattr(source_tools, "get_supabase", lambda: DB())
    monkeypatch.setattr(storage, "download", lambda path: data)
    monkeypatch.setattr(storage, "upload", lambda path, b, mime: uploaded.append(path))
    source = {"id": "src-1", "kind": "pdf", "storage_path": "u/src-1/sheet.pdf", "meta": {"pages": 1}}
    assert source_tools.backfill_vector_figures(source, "u") == 1
    assert inserted[0]["element_type"] == "image" and inserted[0]["page"] == 1
    assert inserted[0]["order_index"] == 4 and uploaded == [inserted[0]["image_path"]]
    assert updates[-1] == {"meta": {"pages": 1, "vector_figures": 1}}
    # once: the flag stops a second look, and a PDF read after the fix never needs one
    assert source_tools.backfill_vector_figures(source, "u") == 0
    assert len(inserted) == 1
