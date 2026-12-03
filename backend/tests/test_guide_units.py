"""Phase 3: the study guide on the worksheet's engine (services/workspace/guide_units.py)."""
from __future__ import annotations

import pytest

from services.workspace import chaptered, guide_units as g, skill_run, units

SRC = [{"title": "Lecture 3", "kind": "pdf",
        "text": "[page 1]\nIntro to damping\n[page 2]\nSecond order systems zeta omega\n"
                "[page 3]\nStep response overshoot table\n[page 4]\nSettling time"}]
OUTLINE = {"title": "Step response", "chapters": [
    {"title": "Second-order systems", "covers": "damping and natural frequency",
     "pages": {1: {1, 2}}},
    {"title": "Step response", "covers": "overshoot, settling", "pages": {1: {3, 4}}},
]}

CHAPTER = """<h2>Second-order systems</h2>
<div data-type="callout" data-callout-type="OVERVIEW"><details><summary>Overview</summary><p>x</p></details></div>
<h3 data-anchor="1:p:1">Damping</h3>
<details><summary><h5>Zeta</h5></summary><p>The damping ratio <span data-latex="\\zeta = \\frac{\\sigma}{\\omega_n}">z</span> sets the shape.</p></details>
<h3 data-anchor="1:p:2">Natural frequency</h3>
<p>Second order systems oscillate at omega n.</p>"""


# ── map ──────────────────────────────────────────────────────────────────────

def test_page_runs():
    assert g.page_runs([5, 3, 4, 9]) == "3–5, 9"
    assert g.page_runs([]) == ""


def test_skeleton_has_every_chapter_with_its_key_covers_and_pages():
    html = g.skeleton_html(OUTLINE, SRC)
    assert '<h1 data-unit="">Step response</h1>' in html
    assert '<h2 data-unit="1">Second-order systems</h2>' in html
    assert '<h2 data-unit="2">Step response</h2>' in html
    assert "damping and natural frequency" in html
    assert "Lecture 3 p. 1–2" in html and "Lecture 3 p. 3–4" in html
    assert html.count("Not written yet.") == 2


def test_plan_rows_keep_pages_and_the_request():
    rows = g.plan_rows("n", "u", OUTLINE, ["s1"], focus="focus on overshoot")
    assert [r["key"] for r in rows] == ["", "1", "2"]
    assert all(r["skill"] == "study-guide" for r in rows)
    assert rows[0]["question"] == "focus on overshoot"
    assert rows[1]["rules"] == [{"source": 1, "pages": [1, 2]}]
    assert rows[2]["resource_id"] == "s1" and rows[2]["page"] == 3
    outline, focus = g.outline_from_rows(rows)
    assert focus == "focus on overshoot"
    assert outline["chapters"][1]["pages"] == {1: {3, 4}}
    assert [c["key"] for c in outline["chapters"]] == ["1", "2"]


# ── a chapter lands ──────────────────────────────────────────────────────────

def test_key_headings_tags_the_chapter_and_its_sections_in_order():
    html, sections = g.key_headings(CHAPTER, "1")
    assert '<h2 data-unit="1">' in html
    assert 'data-unit="1.1"' in html and 'data-unit="1.2"' in html
    assert [s["key"] for s in sections] == ["1.1", "1.2"]
    assert sections[0] == {"key": "1.1", "title": "Damping", "source": 1, "page": 1}
    assert "<h5>Zeta</h5>" in html              # concepts keep no key


def test_key_headings_replaces_a_key_the_model_wrote():
    html, _ = g.key_headings('<h2 data-unit="9">A</h2><h3 data-unit="x">B</h3>', "2")
    assert html == '<h2 data-unit="2">A</h2><h3 data-unit="2.1">B</h3>'


def test_section_pages_run_to_the_next_section():
    secs = [{"source": 1, "page": 3}, {"source": 1, "page": 5}, {"source": None, "page": None}]
    out = g.section_pages(secs, {1: {3, 4, 5, 6}})
    assert out[0] == {1: {3, 4}}
    assert out[1] == {1: {5, 6}}
    assert out[2] == {1: {3, 4, 5, 6}}


# ── checks ───────────────────────────────────────────────────────────────────

def test_a_good_chapter_has_no_problems():
    probs, missing = g.chapter_problems(CHAPTER, {1: {1, 2}}, SRC, [], ["s1"])
    assert probs == [] and missing == []


def test_no_overview_is_a_problem_for_a_chapter_not_a_section():
    html = CHAPTER.split("</div>", 1)[1]
    assert "no Overview box" in g.chapter_problems(html, {1: {1, 2}}, SRC, [], ["s1"])[0]
    assert "no Overview box" not in g.chapter_problems(html, {1: {1, 2}}, SRC, [], ["s1"],
                                                       section=True)[0]


def test_a_table_on_the_chapters_pages_must_be_in_it():
    table = {"resource_id": "s1", "page": 2, "element_type": "table",
             "content": "| Overshoot | Settling | Peak |\n|---|---|---|\n| percent | seconds | amplitude |"}
    probs, missing = g.chapter_problems(CHAPTER, {1: {1, 2}}, SRC, [table], ["s1"])
    assert any("table on Lecture 3 p. 2" in p for p in probs)
    assert missing == [{"resource_id": "s1", "page": 2, "text": "Overshoot", "what": "table"}]
    # another chapter's page: not this chapter's business
    other = {**table, "page": 4}
    assert g.chapter_problems(CHAPTER, {1: {1, 2}}, SRC, [other], ["s1"]) == ([], [])
    # the table written into the chapter
    written = CHAPTER + "<table><tr><td>Overshoot</td><td>Settling</td><td>Peak</td></tr>" \
                        "<tr><td>percent</td><td>seconds</td><td>amplitude</td></tr></table>"
    assert g.chapter_problems(written, {1: {1, 2}}, SRC, [table], ["s1"])[1] == []


def test_a_formula_is_found_through_its_latex_and_greek_letters():
    formula = {"resource_id": "s1", "page": 1, "element_type": "formula",
               "content": "ζ = σ / ωn"}
    assert g.chapter_problems(CHAPTER, {1: {1, 2}}, SRC, [formula], ["s1"])[1] == []
    absent = {**formula, "content": "Mp = exp(−π ζ / sqrt(1 − ζ²))"}
    _, missing = g.chapter_problems(CHAPTER, {1: {1, 2}}, SRC, [absent], ["s1"])
    assert missing and missing[0]["what"] == "formula"


def test_a_thin_chapter_is_flagged_on_slide_like_pages():
    long_src = [{"title": "L", "text": "[page 1]\n" + "word " * 200 + "\n[page 2]\n" + "word " * 200}]
    probs, _ = g.chapter_problems(CHAPTER, {1: {1, 2}}, long_src, [], ["s1"])
    assert any(p.startswith(g.THIN) for p in probs)


# ── Write all, Redo, against a fake store ────────────────────────────────────

class Table:
    def __init__(self, store, name):
        self.store, self.name, self.filters, self.op, self.payload = store, name, [], None, None

    def delete(self):
        self.op = "delete"
        return self

    def insert(self, rows):
        self.op, self.payload = "insert", rows
        return self

    def eq(self, k, v):
        self.filters.append((k, v))
        return self

    def execute(self):
        rows = self.store.setdefault(self.name, [])
        if self.op == "delete":
            self.store[self.name] = [r for r in rows
                                     if not all(r.get(k) == v for k, v in self.filters)]
        elif self.op == "insert":
            rows.extend(dict(r) for r in self.payload)
        return type("R", (), {"data": []})()


class DB:
    def __init__(self):
        self.store = {}

    def table(self, name):
        return Table(self.store, name)


@pytest.fixture
def env(monkeypatch):
    db = DB()
    db.store["note_units"] = g.plan_rows("n", "u", OUTLINE, ["s1"])
    rows = db.store["note_units"]

    def load(n, u):
        return sorted(db.store["note_units"], key=lambda r: r["position"])

    def update(n, u, key, fields):
        for r in db.store["note_units"]:
            if r["key"] == key:
                r.update(fields)

    monkeypatch.setattr(g, "_db", lambda: db)
    monkeypatch.setattr(units, "load_rows", load)
    monkeypatch.setattr(units, "update_unit", update)
    monkeypatch.setattr(skill_run, "_blocks_for", lambda n: (SRC, ["s1"]))
    monkeypatch.setattr(g, "load_elements", lambda ids: [])
    monkeypatch.setattr(g, "estimate_write", lambda n, u: {"usd": 0.0})
    calls = []

    def write(n, outline, sources, user_id, has_figures, focus="", extra=""):
        calls.append({"n": n, "extra": extra})
        title = outline["chapters"][n - 1]["title"]
        return CHAPTER.replace("Second-order systems", title), False

    monkeypatch.setattr(chaptered, "_write_chapter", write)
    return {"db": db, "rows": rows, "calls": calls}


def test_write_all_lands_each_chapter_with_its_sections(env):
    events = list(g.write_sync("n", "u"))
    assert events[0]["type"] == "start" and events[0]["keys"] == ["1", "2"]
    landed = [e for e in events if e["type"] == "unit"]
    assert sorted(e["key"] for e in landed) == ["1", "2"]
    assert all(e["source_ids"] == ["s1"] for e in landed)
    one = next(e for e in landed if e["key"] == "1")
    assert 'data-unit="1.1"' in one["html"] and 'data-unit="1.2"' in one["html"]
    assert events[-1]["type"] == "done"
    rows = {r["key"]: r for r in env["db"].store["note_units"]}
    assert rows["1"]["state"] == "written" and rows["2"]["state"] == "written"
    assert rows["1.1"]["parent_key"] == "1" and rows["1.1"]["title"] == "Damping"
    assert rows["1.1"]["rules"] == [{"source": 1, "pages": [1]}]
    assert rows["2.2"]["position"] == 2 * g.STEP + 2


def test_units_solve_hands_a_guide_plan_to_the_guide(env):
    events = list(units.solve_sync("n", "u"))
    assert [e["type"] for e in events][0] == "start"
    assert any(e["type"] == "unit" for e in events)


def test_write_all_skips_written_chapters(env):
    for r in env["db"].store["note_units"]:
        if r["key"] == "1":
            r["state"] = "written"
    events = list(g.write_sync("n", "u"))
    assert events[0]["keys"] == ["2"]
    assert [c["n"] for c in env["calls"]] == [2]


def test_redo_a_chapter_sends_its_current_version_and_waits_for_keep(env):
    list(g.write_sync("n", "u"))
    out = units.redo("n", "u", "1", "<h2>old chapter</h2>", "more examples")
    assert "old chapter" in env["calls"][-1]["extra"]
    assert "more examples" in env["calls"][-1]["extra"]
    rows = {r["key"]: r for r in env["db"].store["note_units"]}
    assert rows["1"]["pending"] is True
    assert rows["1"]["versions"][-1]["html"] == "<h2>old chapter</h2>"
    assert 'data-unit="1.1"' in out["html"]


def test_a_chapter_written_part_by_part_builds_on_the_approved_ones(env):
    # Part by part: chapter 2 is written fresh, given chapter 1 as the student left it.
    approved = ('<h2 data-unit="1">Damping</h2><p>We write <b>zeta</b> for damping, as '
                '<span data-inline-content-type="inlineMath" data-latex="\\zeta">z</span>.</p>')
    out = units.redo("n", "u", "2", "", "", approved)
    extra = env["calls"][-1]["extra"]
    assert "approved" in extra and "$\\zeta$" in extra and "We write zeta for damping" in extra
    assert "<span" not in extra.split("THE CHAPTERS BEFORE")[1]       # text, not HTML
    rows = {r["key"]: r for r in env["db"].store["note_units"]}
    assert rows["2"].get("pending") is not True and not rows["2"].get("versions")
    assert out["key"] == "2"


def test_no_approved_chapters_no_note():
    assert g.approved_digest("") == "" and g.approved_digest("<p> </p>") == ""


def test_approved_digest_gives_every_chapter_its_share():
    html = "".join(f"<h2>Ch {i}</h2><p>{'word ' * 2000}</p>" for i in range(1, 4))
    d = g.approved_digest(html, cap=3000)
    assert len(d) <= 3000 and all(f"## Ch {i}" in d for i in range(1, 4))


def test_redo_a_section_writes_only_it(env, monkeypatch):
    list(g.write_sync("n", "u"))
    seen = {}

    def section(outline, n, title, pages, sources, user_id, focus, extra):
        seen.update(n=n, title=title, pages=pages)
        return '<h3 data-anchor="1:p:1">Damping, again</h3><p>new words about zeta</p>', False

    monkeypatch.setattr(g, "_write_section", section)
    out = units.redo("n", "u", "1.1", "<h3>Damping</h3>", "")
    assert seen == {"n": 1, "title": "Damping", "pages": {1: {1}}}
    assert out["html"].startswith('<h3 data-anchor="1:p:1" data-unit="1.1">')
    rows = {r["key"]: r for r in env["db"].store["note_units"]}
    assert rows["1.1"]["pending"] is True and rows["1.1"]["title"] == "Damping, again"
    assert rows["1.2"]["title"] == "Natural frequency"        # its neighbour untouched


def test_rebind_after_back_rebuilds_the_sections(env):
    list(g.write_sync("n", "u"))
    keys = g.rebind("n", "u", "1", "<h2>A</h2><h3>Only one</h3><h5>c</h5>")
    assert keys == ["1", "1.1", None]
    rows = [r for r in env["db"].store["note_units"] if r["parent_key"] == "1"]
    assert [r["title"] for r in rows] == ["Only one"]


def test_worksheet_only_actions_refuse_a_guide(env):
    with pytest.raises(ValueError, match="study guide"):
        units.not_for_a_guide("n", "u")


# ── when the loop is used ────────────────────────────────────────────────────

def test_guide_map_gate(monkeypatch):
    monkeypatch.setattr(g, "map_result", lambda n, u, f: {"kind": "units", "html": "x"})
    monkeypatch.setattr(g, "estimate_write", lambda n, u: {"usd": 0.0})
    monkeypatch.setattr(units, "load_rows", lambda n, u: [])
    monkeypatch.setattr(skill_run.settings, "study_guide_loop_all", False)
    assert skill_run._guide_map("n", "u", 3, None, "chapters", "") is not None
    assert skill_run._guide_map("n", "u", 1, None, "single", "") is None
    assert skill_run._guide_map("n", "u", 3, "single", "single", "") is None
    monkeypatch.setattr(skill_run.settings, "study_guide_loop_all", True)
    assert skill_run._guide_map("n", "u", 1, None, "single", "") is not None
    # a worksheet plan in the note: the guide is written in one call
    monkeypatch.setattr(units, "load_rows", lambda n, u: [{"key": "", "skill": "solve-worksheet"}])
    assert skill_run._guide_map("n", "u", 3, None, "chapters", "") is None


def test_the_chat_is_told_a_guide_map_is_not_written_yet():
    from services.agent.engine import units_job_reply
    told = units_job_reply({"kind": "units", "guide": True, "found": {"chapters": 4}}, can_solve=False)
    assert "4 chapters" in told and "guide.write" in told and "Nothing is written yet" in told
    assert "click" not in told


def test_a_restored_chat_says_chapters_not_exercises():
    from services.workspace.chat import summarize_result
    line = summarize_result({"kind": "units", "guide": True, "found": {"chapters": 4}})
    assert "planned 4 chapters" in line and "exercise" not in line and "Solve" not in line


def test_what_the_student_changed_is_told_apart_and_sent_first(env):
    ai = "<h2>Intro</h2><p>The agent acts in the environment.</p><p>A long aside on robots.</p>"
    now = ("<h2>Intro</h2><p>My notation: I call the agent \"the learner\".</p>"
           "<p>The agent acts in the environment.</p>")
    ch = g.student_changes(ai, now)
    assert '+ My notation: I call the agent "the learner".' in ch
    assert "- A long aside on robots." in ch
    assert "The agent acts" not in ch                     # unchanged lines are not changes
    assert g.student_changes("", now) == "" and g.student_changes(ai, ai) == ""
    units.redo("n", "u", "2", "", "", now, ai)
    extra = env["calls"][-1]["extra"]
    assert "WHAT THE STUDENT CHANGED" in extra and "the learner" in extra


# ── the source's figures, in the guide ──────────────────────────────────────

FIG3 = {"source": 1, "kind": "p", "pos": 3, "url": "https://s.test/f3.png?t=a&b=c",
        "caption": 'Example 1 – "first-order" (p. 3)'}
FIG5 = {"source": 1, "kind": "p", "pos": 5, "url": "https://s.test/f5.png", "caption": "Ex 2 (p. 5)"}
FIG9 = {"source": 1, "kind": "p", "pos": 9, "url": "https://s.test/f9.png", "caption": "Other (p. 9)"}
CH = ('<h2 data-unit="1">C</h2><h3 data-anchor="1:p:2" data-unit="1.1">A</h3><p>a</p>'
      '<h3 data-anchor="1:p:4" data-unit="1.2">B</h3><p>b</p>')


def test_a_figure_goes_at_the_end_of_the_section_anchored_before_it():
    html, n = g.place_figures(CH, {1: {2, 3, 4, 5}}, [FIG3, FIG5, FIG9])
    assert n == 2                                            # p. 9 is another chapter's
    a, b = html.split('<h3 data-anchor="1:p:4"')
    assert "f3.png" in a and "f5.png" in b and "f9.png" not in html
    assert '<figure><img src="https://s.test/f3.png?t=a&amp;b=c" alt="Example 1 – &quot;first' in a
    assert "<figcaption>Example 1 – \"first-order\" (p. 3)</figcaption>" in a
    again, m = g.place_figures(html, {1: {2, 3, 4, 5}}, [FIG3, FIG5])
    assert m == 0 and again == html                          # a redo never doubles them


def test_a_document_figure_follows_its_section_anchor_within_reach():
    html = '<h3 data-anchor="1:s:4">A</h3><p>a</p>'
    near = {"source": 1, "kind": "s", "pos": 6, "url": "u1", "caption": "c"}
    far = {"source": 1, "kind": "s", "pos": 40, "url": "u2", "caption": "c"}
    out, n = g.place_figures(html, {}, [near, far])
    assert n == 1 and "u1" in out and "u2" not in out


def test_no_anchor_no_figure():
    assert g.place_figures("<h2>C</h2><h3>A</h3>", {1: {3}}, [FIG3]) == ("<h2>C</h2><h3>A</h3>", 0)


def test_a_blank_picture_is_not_put_in_the_guide(monkeypatch):
    """Masked pictures read before 2026-12-02 are stored as black rectangles."""
    import io
    from PIL import Image
    from services.workspace import storage

    def png(flat: bool) -> bytes:
        im = Image.new("RGB", (300, 200), (0, 0, 0))
        if not flat:
            im.paste((255, 255, 255), (0, 0, 150, 200))
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
    monkeypatch.setattr(g, "_flat", {})
    monkeypatch.setattr(storage, "download", lambda p: png(p == "black.png"))
    html, n = g.place_figures(CH, {1: {2, 3, 4, 5}}, [{**FIG3, "path": "black.png"}, {**FIG5, "path": "ok.png"}])
    assert n == 1 and FIG5["url"] in html and FIG3["url"] not in html


# ── code and whole slides are not figures (live 2026-12-03, VHDL weeks 6-7) ──

CODE = "```\nlibrary IEEE;\nuse IEEE.std_logic_1164.all;\nentity gate is\n```"


def test_captions_are_titles_not_numbers_or_code():
    assert g._caption("1. VHDL language. A box labelled VHDL") .startswith("1. VHDL language.")
    assert g._caption(CODE) == "From the source"
    assert g._is_text("29  process (A)\n30  begin\n31    Z <= A;")
    assert g._is_text("case SEL is\n  when \"01\" => Z <= A;\nend case;")
    assert not g._is_text("Architecture. A box with inputs A and B.\nThe output is C; it is on the right.")


def test_code_pictures_never_take_a_figures_place_and_go_only_where_the_code_is_missing():
    codes = [{**FIG3, "url": f"https://s.test/c{i}.png", "text": CODE} for i in range(5)]
    real = {**FIG3, "url": "https://s.test/real.png", "text": ""}
    html, n = g.place_figures(CH, {1: {2, 3}}, codes + [real])
    assert "real.png" in html and n == 1 + g.TEXT_PICTURES_PER_SECTION
    written = CH.replace("<p>a</p>", "<pre>library IEEE; use IEEE.std_logic_1164.all; entity gate is</pre>")
    html, n = g.place_figures(written, {1: {2, 3}}, codes + [real])
    assert n == 1 and "c0.png" not in html


def test_the_same_figure_on_two_slides_is_shown_once(monkeypatch):
    monkeypatch.setattr(g, "is_blank", lambda p: False)
    monkeypatch.setattr(g, "_same_picture", lambda a, b: True)
    _, n = g.place_figures(CH, {1: {2, 3, 4, 5}}, [{**FIG3, "path": "a"}, {**FIG5, "path": "b"}])
    assert n == 1


def test_a_whole_slide_is_left_out_beside_its_own_figures(monkeypatch):
    from services.workspace import storage
    rows = [{"resource_id": "s", "page": p, "order_index": i, "image_path": f"{i}", "description": "A plot.", "bbox": b}
            for i, (p, b) in enumerate([(1, [0, 0, 100, 80]), (2, [0, 0, 100, 80]), (2, [5, 5, 40, 40])])]

    class Q:
        def __init__(self, data): self.data = data
        def __getattr__(self, _): return lambda *a, **k: self
    class DB:
        def table(self, name):
            return Q(rows if name == "resource_elements" else [{"id": "s", "meta": {"page_sizes": [[100, 100]] * 2}}])
    monkeypatch.setattr(g, "_db", lambda: DB())
    monkeypatch.setattr(storage, "signed_urls", lambda paths, ttl: {p: "u" + p for p in paths})
    assert [f["url"] for f in g.load_figures(["s"])] == ["u0", "u2"]
