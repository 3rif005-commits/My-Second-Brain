"""The chat and the open note agree on what happened
(docs/AGENT_RELIABILITY_DIAGNOSIS.md): the page answers every change, a guide is
written by its own writer from the chat, and nothing ends in silence."""
import asyncio
import json
from unittest.mock import patch

import pytest

from models.agent import AgentRequest, Tier
from services.agent import client_calls, engine, note_tools, source_tools
from services.agent.engine import TurnRecord, _stream_loop
from services.agent.note_tools import GuideTurn, NoteOpError, NoteTurn
from tests.test_engine_tool_loop import _Scripted, _provider, call, say

H1, H2, P1, P2, TIP = ("h1aaaaaa-1", "h2bbbbbb-2", "p1cccccc-3", "p2dddddd-4", "tipeeeee-5")
OUTLINE = [
    {"id": H1, "depth": 0, "type": "heading", "level": 2, "text": "First-order systems"},
    {"id": P1, "depth": 0, "type": "paragraph", "text": "Not written yet."},
    {"id": H2, "depth": 0, "type": "heading", "level": 2, "text": "Second-order systems"},
    {"id": P2, "depth": 0, "type": "paragraph", "text": "Damping and overshoot."},
    {"id": TIP, "depth": 0, "type": "callout", "kind": "TIP", "color": "red", "text": "Read it off."},
]
ROWS = [
    {"key": "", "parent_key": None, "kind": "guide", "skill": "study-guide", "title": "Guide", "position": 0},
    {"key": "1", "parent_key": "", "kind": "chapter", "title": "First-order systems", "state": "planned",
     "position": 1000, "block_id": H1, "rules": [{"source": 1, "pages": [1, 2, 3]}]},
    {"key": "2", "parent_key": "", "kind": "chapter", "title": "Second-order systems", "state": "flagged",
     "position": 2000, "block_id": H2, "rules": [], "problems": ["no Overview box"]},
    {"key": "2.1", "parent_key": "2", "kind": "section", "title": "Overshoot", "state": "written",
     "position": 2001, "block_id": "gone"},
    {"key": "3", "parent_key": "", "kind": "chapter", "title": "Delay", "state": "planned",
     "position": 3000, "block_id": "gone-too", "rules": []},
]


def turn(guide: bool = False) -> NoteTurn:
    t = NoteTurn("note-1", [dict(b) for b in OUTLINE], acks=True)
    if guide:
        t.guide = GuideTurn("note-1", [dict(r) for r in ROWS])
    return t


async def run(stream, answers, t=None, **kw):
    """The loop, with a page that answers each change (`answers`: in order)."""
    answers = list(answers)
    record = kw.pop("record", None) or TurnRecord()
    events = []
    with patch.object(engine, "stream_agent", stream), \
         patch.object(engine, "OP_WAIT", 0.3), patch.object(engine, "RUN_WAIT", 0.3):
        async for ev in _stream_loop(
                _provider(), messages_payload=[{"role": "user", "content": "go"}],
                tool_schemas=kw.pop("tool_schemas", [{"name": "note.insert"}]),
                tier=Tier.INTERNAL_API, user_id="u1", tool_calls_made=0,
                workspace_note="note-1", note_turn=t or turn(), record=record, **kw):
            events.append(ev)
            if ev.get("ack") and answers:
                a = answers.pop(0)
                if a is not None:
                    asyncio.get_running_loop().call_soon(
                        client_calls.answer, ev["ack"], "u1", a)
    return events, record


def told(stream, i=1):
    return next(m for m in stream.requests[i] if m.get("role") == "tool")["content"]


@pytest.mark.asyncio
async def test_a_change_is_told_to_the_model_as_the_page_applied_it():
    stream = _Scripted([call("c1", "note.insert", {"after": P2[:8], "html": "<h3>Poles</h3><p>Two.</p>"}),
                        say("Added the section on poles.")])
    after = OUTLINE[:4] + [{"id": "newhead1-x", "depth": 0, "type": "heading", "level": 3, "text": "Poles"},
                           {"id": "newpara1-x", "depth": 0, "type": "paragraph", "text": "Two."}] + OUTLINE[4:]
    t = turn()
    events, record = await run(stream, [{"ok": True, "landed": ["newhead1-x", "newpara1-x"],
                                         "outline": after}], t)
    assert [e["type"] for e in events] == ["tool_call", "note_op", "tool_result", "text"]
    assert "applied in the note" in told(stream) and "[newhead1] h3: Poles" in told(stream)
    assert record.changed and "newpara1-x" in t.ids()          # the next call can aim at it


@pytest.mark.asyncio
async def test_a_change_the_page_could_not_make_is_not_done():
    stream = _Scripted([call("c1", "note.replace", {"id": P2[:8], "html": "<p>x</p>"}),
                        say("I could not change it: that block is gone.")])
    events, record = await run(stream, [{"ok": False, "error": "That block is no longer in the note."}])
    assert told(stream).startswith("NOT DONE, the note is unchanged: That block is no longer")
    denied = next(e for e in events if e["type"] == "tool_denied")
    assert "no longer" in denied["reason"] and not record.changed


@pytest.mark.asyncio
async def test_a_page_that_says_nothing_is_not_a_success():
    stream = _Scripted([call("c1", "note.delete", {"id": P2[:8]}), say("I can't tell if it went.")])
    _, record = await run(stream, [None])
    assert told(stream).startswith("NOT CONFIRMED") and not record.changed


@pytest.mark.asyncio
async def test_the_model_reads_the_note_as_it_is():
    html = '<div data-type="callout" data-callout-type="TIP">Read it off.</div>'
    stream = _Scripted([call("c1", "note.read", {"id": TIP[:8]}), say("It is a red tip.")])
    events, record = await run(stream, [{"ok": True, "html": html}])
    assert html in json.loads(told(stream))["html"]
    assert not record.actions                                   # reading is not a change


def test_only_the_page_that_asked_is_answered():
    async def go():
        ticket = client_calls.open_call("u1")
        assert not client_calls.answer(ticket, "someone-else", {"ok": True})
        assert await client_calls.wait(ticket, 0.01) is None
        assert client_calls.answer(ticket, "u1", {"ok": True})
        assert (await client_calls.wait(ticket, 1)) == {"ok": True}
        client_calls.close(ticket)
        assert not client_calls.answer(ticket, "u1", {"ok": True})
    asyncio.run(go())


# ── what the model sees, and what it may put in ─────────────────────────────

def test_the_outline_says_what_things_look_like():
    out = note_tools.render_outline(turn())
    assert "callout TIP red: Read it off." in out


def test_source_markers_stay_out_of_the_note():
    html = note_tools.convert("<p>It settles at 5T. [4] The gain is 2 [1][3].</p>"
                              "<pre><code>a = x [1]</code></pre><p>$x [2]$ and v[3]</p>")
    assert "[4]" not in html and "[1][3]" not in html and "gain is 2." in html
    assert "x [1]" in html and "v[3]" in html


def test_a_source_token_in_the_html_becomes_the_item():
    t = turn()
    rec = {"token": "[[src:ab12cd]]", "kind": "figure", "url": "https://x/y.png", "label": "p. 2"}
    t.inserts[rec["token"]] = rec
    _, op = note_tools.execute("note.insert", {"after": P2[:8], "html": "<p>See:</p><p>[[src:ab12cd]]</p>"}, t)
    assert op["inserts"] == [rec] and rec["token"] in t.placed


@pytest.mark.asyncio
async def test_a_figure_goes_straight_into_the_note():
    """Live 2026-12-02: "put the figure after the first paragraph" needed an Insert click,
    which added the whole answer at the end."""
    stream = _Scripted([call("c1", "workspace.insert_figure", {"element_id": "e1", "after": P2[:8]}),
                        say("The figure is after the paragraph on damping.")])
    made = {"token": "[[src:ab12cd]]", "summary": "figure, p. 2", "use": "…",
            "insert": {"token": "[[src:ab12cd]]", "kind": "figure", "url": "u", "label": "p. 2"}}
    with patch.object(source_tools, "execute", return_value=made):
        events, record = await run(stream, [{"ok": True, "landed": ["img-1"], "outline": OUTLINE + [
            {"id": "img-1", "depth": 0, "type": "image", "text": "figure"}]}],
            source_turn=source_tools.SourceTurn(note_ids=["note-1"], user_id="u1"))
    op = next(e for e in events if e["type"] == "note_op")
    assert op["after"] == P2 and op["inserts"][0]["kind"] == "figure"
    assert not [e for e in events if e["type"] == "source_insert"]
    assert events[-1]["content"].startswith("The figure is") and "[[src" not in events[-1]["content"]
    assert record.changed


def test_pages_are_read_in_order(monkeypatch):
    chunks = [{"chunk_text": f"text of page {n}", "anchor_type": "page", "anchor_start": n,
               "anchor_end": n, "chunk_index": n} for n in range(1, 15)]
    monkeypatch.setattr(source_tools, "_chunks", lambda *a: chunks)
    t = source_tools.SourceTurn(note_ids=["n"], user_id="u1",
                                _sources=[{"id": "s" * 8 + "-1", "title": "Deck", "kind": "pdf"}])
    out = source_tools.read_pages({"source_id": "ssssssss", "from": 9, "to": 11}, t)
    assert "[p. 9] text of page 9" in out["text"] and "page 11" in out["text"] and "page 12" not in out["text"]
    with pytest.raises(source_tools.SourceToolError, match="text from p. 1 to p. 14"):
        source_tools.read_pages({"source_id": "ssssssss", "from": 40}, t)


# ── a study guide, from the chat ────────────────────────────────────────────

def test_a_chapter_is_found_the_way_a_student_names_it():
    g = turn(guide=True).guide
    assert g.resolve("next")["key"] == "1"
    assert g.resolve("chapter two")["key"] == "2" and g.resolve("3")["key"] == "3"
    assert g.resolve("Second-order systems")["key"] == "2" and g.resolve("2.1")["key"] == "2.1"
    with pytest.raises(NoteOpError, match="Its chapters"):
        g.resolve("chapter 9")


def test_the_plan_says_what_is_written_and_what_left_the_note():
    t = turn(guide=True)
    t.outline.append({"id": "other", "depth": 0, "type": "heading", "level": 2, "text": "My own part"})
    text = note_tools.render_guide(t.guide, t)
    assert "Chapter 1: First-order systems (p. 1–3) — not written" in text
    assert "Chapter 2: Second-order systems — written (checks: no Overview box)" in text
    assert "Chapter 3: Delay — not written — NOT IN THE NOTE" in text
    assert "not from this plan: My own part" in text


@pytest.mark.asyncio
async def test_a_chapter_is_written_by_the_guides_writer_and_the_model_hears_how_it_went():
    stream = _Scripted([call("c1", "guide.write", {"part": "next", "note": "short"}),
                        say("Chapter 1 is in the note.")])
    written = [dict(r) for r in ROWS]
    written[1] = {**written[1], "state": "written", "problems": []}
    written.append({"key": "1.1", "parent_key": "1", "kind": "section", "title": "Gain", "position": 1001})

    async def rows(*_):
        return written

    with patch.object(engine, "_plan_rows", rows):
        events, record = await run(stream, [{"ok": True, "outline": OUTLINE}], turn(guide=True))
    run_ev = next(e for e in events if e["type"] == "unit_solve")
    assert run_ev["key"] == "1" and run_ev["note"] == "short" and run_ev["ack"]
    reply = json.loads(told(stream))
    assert reply["status"] == "in the note now" and reply["sections"] == ["Gain"]
    assert reply["next"] == "chapter 3: Delay" and record.changed


@pytest.mark.asyncio
async def test_a_chapter_that_failed_is_reported_with_its_reason():
    stream = _Scripted([call("c1", "guide.write", {"part": "1"}), say("It could not be written: AI Grid is down.")])
    events, record = await run(stream, [{"ok": False, "error": "AI Grid: the connection timed out"}],
                               turn(guide=True))
    assert told(stream).startswith("NOT DONE: AI Grid") and not record.changed
    assert any(e["type"] == "tool_denied" and "timed out" in e["reason"] for e in events)


@pytest.mark.asyncio
async def test_a_chapter_still_being_written_is_never_called_done():
    stream = _Scripted([call("c1", "guide.write", {"part": "1"}), say("It is being written.")])

    async def rows(*_):
        return []

    with patch.object(engine, "_plan_rows", rows):
        await run(stream, [None], turn(guide=True))
    assert "STARTED, NOT FINISHED" in told(stream)


def test_a_planned_chapter_is_never_written_by_hand():
    t = turn(guide=True)
    with pytest.raises(NoteOpError, match="guide.write"):
        note_tools.execute("note.insert", {"after": "end", "html": "<h2>Chapter 3: Delay</h2><p>…</p>"}, t)
    with pytest.raises(NoteOpError, match="guide.write"):
        note_tools.execute("note.insert", {"after": P1[:8], "html": f"<p>{'words ' * 200}</p>"}, t)
    # A remark under it, or a change to a chapter that is written, is fine.
    note_tools.execute("note.insert", {"after": P1[:8], "html": "<p>Ask about this one.</p>"}, t)
    note_tools.execute("note.insert", {"after": P2[:8], "html": f"<p>{'words ' * 200}</p>"}, t)


@pytest.mark.asyncio
async def test_the_plan_is_not_thrown_away_unasked():
    """Live 2026-12-02: "continue the guide" ran the job again, which deleted the plan."""
    from services.workspace import skill_run
    ran = []
    stream = _Scripted([call("c1", "workspace.run_job", {"name": "study-guide"}), say("I'll go on with it.")])
    with patch.object(skill_run, "produce_skill_result", lambda *a, **k: ran.append(a)):
        events, _ = await run(stream, [], turn(guide=True), user_text="continue the guide")
    assert not ran and "already has a study-guide plan" in told(stream)
    assert engine._REPLAN.search("plan the chapters again please")
    assert engine._REPLAN.search("start over from scratch")
    assert not engine._REPLAN.search("go ahead with chapter two")
    assert not engine._REPLAN.search("write it again with more detail")


@pytest.mark.asyncio
async def test_a_tapped_suggestion_runs_its_step_before_the_model_is_asked():
    stream = _Scripted([say("Chapter 1 is in the note.")])

    async def rows(*_):
        return []

    with patch.object(engine, "_plan_rows", rows):
        events, _ = await run(stream, [{"ok": True, "outline": OUTLINE}], turn(guide=True),
                              first_call={"tool": "guide.write", "args": {"part": "1"}})
    assert [e["type"] for e in events] == ["tool_call", "unit_solve", "tool_result", "text"]
    assert len(stream.requests) == 1 and "in the note now" in stream.requests[0][-1]["content"]


def test_only_a_plans_own_steps_can_be_tapped():
    req = AgentRequest(messages=[], query="x", do={"tool": "brain.delete_note", "args": {"id": "x"}})
    assert engine._first_call(req, turn(guide=True), None) is None
    req = AgentRequest(messages=[], query="x", do={"tool": "guide.write", "args": {"part": "2"}})
    assert engine._first_call(req, turn(guide=True), None)["args"] == {"part": "2"}
    assert engine._first_call(req, turn(), None) is None          # no plan: nothing to run


def test_the_next_step_is_one_message_away():
    t = turn(guide=True)
    items = note_tools.units_suggestions(t.guide, None)
    assert items[0] == {"label": "Write chapter 1", "send": "Write chapter 1.",
                        "do": {"tool": "guide.write", "args": {"part": "1"}}}
    assert items[1]["label"] == "Write all the rest"
    assert note_tools.units_suggestions(None, None) == []


# ── the route and the thread ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_quiet_turn_shows_a_sign_of_life(monkeypatch):
    from routers import agent as router
    monkeypatch.setattr(router, "PING_SECONDS", 0.01)

    async def slow():
        yield "one"
        await asyncio.sleep(0.05)
        yield "two"

    got = [x async for x in router._alive(slow())]
    assert got[0] == "one" and got[-1] == "two" and any("ping" in x for x in got)


def test_the_thread_never_keeps_a_question_with_nothing_under_it():
    from routers.agent import _Kept
    k = _Kept()
    k.see({"type": "error", "content": "AI Grid: the connection timed out"})
    assert k.text() == "(No answer: AI Grid: the connection timed out)"
    k = _Kept()
    for ev in ({"type": "text", "content": "Let me look. "}, {"type": "tool_call", "id": "a", "tool": "note.read"},
               {"type": "tool_result", "id": "a", "summary": "read it"}, {"type": "text", "content": "Done!"},
               {"type": "retract", "chars": 5}, {"type": "text", "content": "It is a tip."}):
        k.see(ev)
    assert k.text() == "Let me look.\n\nIt is a tip."


def test_old_pages_keep_the_old_way():
    assert AgentRequest(messages=[], query="x").client_acks is False
    t = NoteTurn("note-1", OUTLINE)
    assert "note.read" not in [s["name"] for s in note_tools.schemas(t)]
    with pytest.raises(NoteOpError, match="reload"):
        note_tools.execute("note.read", {"id": P2[:8]}, t)


# ── what the AI writes keeps its form (live 2026-12-02) ─────────────────────

def _page():
    from services.agent import note_tools
    return note_tools.NoteTurn(note_id="n", acks=True, outline=[
        {"id": "aaaa1111", "depth": 0, "type": "quote", "text": "Static gain K"},
        {"id": "bbbb2222", "depth": 0, "type": "heading", "level": 5, "toggle": True, "text": "Worked example"},
        {"id": "cccc3333", "depth": 1, "type": "image", "text": "First-order response"},
        {"id": "dddd4444", "depth": 0, "type": "image", "text": "Effect of damping"},
        {"id": "eeee5555", "depth": 0, "type": "paragraph", "text": "After"}])


def test_a_rewrite_never_drops_a_picture_by_accident():
    from services.agent import note_tools
    t = _page()
    with pytest.raises(note_tools.NoteOpError, match="Effect of damping.*note.insert"):
        note_tools.execute("note.replace", {"id": "dddd4444", "html": "<p>$K=1$</p>"}, t)
    with pytest.raises(note_tools.NoteOpError, match='data-keep="cccc3333"'):
        note_tools.execute("note.replace", {"id": "bbbb2222", "html": "<h5>Example</h5>"}, t)
    _, op = note_tools.execute("note.replace", {
        "id": "bbbb2222", "html": '<details><summary><h5>Example</h5></summary>'
                                  '<div data-keep="cccc3333"></div></details>'}, t)
    assert 'data-keep="cccc3333"' in op["html"]


def test_bare_text_keeps_the_kind_of_block_it_rewrites():
    from services.agent import note_tools
    green = '<span data-style-type="backgroundColor" data-value="green">Static gain K</span>'
    _, op = note_tools.execute("note.replace", {"id": "aaaa1111", "html": green}, _page())
    assert op["html"] == f"<blockquote>{green}</blockquote>"
    _, op = note_tools.execute("note.replace", {"id": "eeee5555", "html": green}, _page())
    assert op["html"] == green


def test_an_empty_box_or_toggle_is_sent_back():
    from services.agent import note_tools
    t = _page()
    for html in ('<div data-type="callout" data-callout-type="FORMULA">📓</div><h5>Formula</h5>',
                 '<div data-type="callout" data-callout-type="TIP"><p></p></div>',
                 '<details open="" data-level="3"><summary><h5>Example</h5></summary></details><p>x</p>'):
        with pytest.raises(note_tools.NoteOpError, match="empty"):
            note_tools.execute("note.insert", {"after": "end", "html": html}, t)
    _, op = note_tools.execute("note.insert", {
        "after": "end", "html": '<div data-type="callout" data-callout-type="FORMULA"><p>$K$</p></div>'
                                '<div data-type="callout" data-callout-type="TIP">Short</div>'}, t)
    assert "Short" in op["html"]


@pytest.mark.asyncio
async def test_the_connection_is_read_to_its_end_so_the_next_round_reuses_it():
    from services.ai import agent_stream
    seen = []

    async def lines():
        for x in ("data: [DONE]", "", "tail"):
            seen.append(x)
            yield x
    it = lines()
    async for _ in it:
        await agent_stream._finish_body(it)
        break
    assert seen == ["data: [DONE]", "", "tail"]


def test_one_line_changed_never_costs_the_section():
    t = NoteTurn(note_id="n", acks=True, outline=[
        {"id": "aaaa1111", "depth": 0, "type": "heading", "level": 5, "toggle": True, "text": "Static Gain"},
        *({"id": f"bbbb000{i}", "depth": 1, "type": "paragraph", "text": f"Line {i} " + "x" * 80} for i in range(5))])
    html = "<details><summary><h5>Static Gain</h5></summary><blockquote>K is the gain</blockquote></details>"
    with pytest.raises(NoteOpError, match="(?s)bbbb0003.*shorten"):
        note_tools.execute("note.replace", {"id": "aaaa1111", "html": html}, t)
    _, op = note_tools.execute("note.replace", {"id": "aaaa1111", "html": html, "shorten": True}, t)
    assert op["action"] == "replace"
    note_tools.execute("note.replace", {"id": "bbbb0003", "html": "<p>Shorter</p>"}, t)


def test_an_undo_tells_what_came_back():
    t = turn()
    told = note_tools.applied({"action": "undo", "summary": "Take back the last change"},
                              {"ok": True, "outline": [{"id": "p9", "depth": 0, "type": "paragraph",
                                                        "text": "Static gain K", "color": "green"}]}, t)
    assert told["back_in_the_note"] == ["[p9] paragraph green: Static gain K"]


# ── a part still being written when the message's time is up (live 2026-12-02) ──

@pytest.mark.asyncio
async def test_a_run_past_the_time_is_waited_for_not_called_done_or_started_again():
    stream = _Scripted([call("c1", "guide.write", {"part": "all"}), say("All four chapters are written.")])
    record = TurnRecord()
    with patch.object(engine, "_plan_rows", return_value=[dict(r) for r in ROWS]):
        events, _ = await run(stream, [None], turn(guide=True), record=record, can_continue=True,
                           tool_schemas=[{"name": "guide.write"}])
    assert record.unfinished and not any(e["type"] == "text" for e in events)
    step = record.still_running
    assert step["tool"] == "guide.write" and step["args"]["resume"] == "c1"
    assert step["args"]["run"]["key"] == "*" and step["args"]["run"]["action"] == "all"


@pytest.mark.asyncio
async def test_the_next_message_waits_for_that_very_run():
    stream = _Scripted([say("Chapters 1 and 3 are in the note.")])
    step = {"tool": "guide.write", "args": {"part": "ignored", "resume": "c1", "run": {
        "key": "*", "action": "all", "summary": "Write the 2 chapters left"}}}
    written = [{**r, "state": "written" if r["kind"] == "chapter" else r.get("state")} for r in ROWS]

    async def rows(*_a, **_k):
        return written
    with patch.object(engine, "_plan_rows", rows):
        events, _ = await run(stream, [{"ok": True, "outline": OUTLINE, "data": {"written": 2}}], turn(guide=True),
                           first_call=step, tool_schemas=[{"name": "guide.write"}])
    asked = next(e for e in events if e["type"] == "unit_solve")
    assert asked["resume"] == "c1" and asked["key"] == "*" and asked["action"] == "all"
    assert events[-1]["content"].startswith("Chapters 1 and 3")


def test_only_a_run_still_going_is_taken_up_when_carrying_on():
    step = {"tool": "guide.write", "args": {"resume": "c1", "run": {"key": "2"}}}
    fresh = {"tool": "guide.write", "args": {"part": "2"}}
    ask = lambda do, n: engine._first_call(AgentRequest(query="x", messages=[], do=do, continues=n), turn(guide=True), None)  # noqa: E731
    assert ask(step, 1) and ask(fresh, 0)
    assert ask(step, 0) is None and ask(fresh, 1) is None


# ── a job is run, not imitated; the open note is where it goes (live 2026-12-02) ──

def test_a_jobs_instructions_are_not_handed_over_before_it_ran():
    from types import SimpleNamespace as NS
    job = engine.workspace_job_tool([{"skill": "study-guide", "description": "x"}])
    guide = NS(name="study-guide")
    told: set = set()
    first = engine._job_not_by_hand(guide, [job], told, None, None)
    assert "workspace.run_job" in first
    assert engine._job_not_by_hand(guide, [job], told, None, None) == ""        # asked again: for its format
    assert engine._job_not_by_hand(guide, [job], set(), object(), None) == ""   # the plan is there
    assert engine._job_not_by_hand(guide, [], set(), None, None) == ""          # no job to run
    assert engine._job_not_by_hand(NS(name="note-author"), [job], set(), None, None) == ""


@pytest.mark.parametrize("words,asked", [
    ("make me a study guide of this lecture", False),
    ("write a summary of page 5", False),
    ("add a note about the delay", True),
    ("put it in a new note", True),
    ("create a note called FPGA basics", True),
    ("make this a separate page", True)])
def test_another_note_only_when_asked_for(words, asked):
    assert bool(engine._NEW_NOTE.search(words)) is asked


@pytest.mark.asyncio
async def test_a_new_note_nobody_asked_for_is_refused():
    stream = _Scripted([call("c1", "brain.create_note", {"title": "Guide", "html": "<p>x</p>"}),
                        say("I put nothing in a new note.")])
    events, _ = await run(stream, [], user_text="make me a study guide of this lecture",
                          tool_schemas=[{"name": "brain.create_note"}])
    assert any(e["type"] == "tool_denied" and "open note" in e["reason"] for e in events)


# ── pictures: one for another, and no made-up tokens (live 2026-12-02) ──

def test_a_figure_takes_a_blank_pictures_place():
    t = _page()
    op = note_tools.place_token(t, None, {"token": "[[src:abc123]]", "kind": "figure", "label": "p. 10"},
                                replace="dddd4444")
    assert op["action"] == "replace" and op["target"] == "dddd4444"
    assert op["summary"].startswith("Put the figure (p. 10) in place of the image")
    with pytest.raises(NoteOpError, match="one block"):
        note_tools.place_token(t, None, {"token": "[[src:abc123]]"}, replace="bbbb2222")
    t.inserts["[[src:abc123]]"] = {"token": "[[src:abc123]]"}
    _, op = note_tools.execute("note.replace", {"id": "dddd4444", "html": "<p>[[src:abc123]]</p>"}, t)
    assert op["inserts"]


def test_a_made_up_token_is_refused():
    with pytest.raises(NoteOpError, match="not a token"):
        note_tools.execute("note.insert", {"after": "end",
                                           "html": "<p>[[src:48f19fd2-53ac-48d9]]</p>"}, _page())


def test_a_blank_picture_is_marked_in_the_outline():
    t = NoteTurn("n", [{"id": "aaaa1111", "depth": 0, "type": "image", "kind": "BLANK", "text": "Slide 11"}], acks=True)
    assert note_tools.render_outline(t) == "[aaaa1111] image BLANK: Slide 11"


def test_an_exercise_number_never_means_a_part_of_another():
    w = note_tools.WorksheetTurn("n", [
        {"key": "1", "parent_key": "", "label": "Exercise 1", "title": "Exercise 1 · First-order", "state": "written"},
        {"key": "1.1", "parent_key": "1", "label": "1.", "title": "Static gain", "state": "written"},
        {"key": "1.2", "parent_key": "1", "label": "2.", "title": "Time constant", "state": "written"}])
    for asked in ("2", "Exercise 2", "exercise 02", "2."):
        with pytest.raises(NoteOpError, match="solve-worksheet"):
            note_tools.solve_op({"part": asked}, w)
    assert w.resolve("1.2")["key"] == "1.2" and w.resolve("1 (b)")["key"] == "1.2"
    assert w.resolve("time constant")["key"] == "1.2" and w.resolve("Exercise 1")["key"] == "1"


def test_a_chapter_number_is_never_text_to_look_for():
    g = GuideTurn("n", [{"key": "1", "kind": "chapter", "title": "The 7 rules", "position": 1},
                        {"key": "2", "kind": "chapter", "title": "Delay", "position": 2}])
    with pytest.raises(NoteOpError, match="No chapter"):
        g.resolve("chapter 7")
    assert g.resolve("delay")["key"] == "2" and g.resolve("chapter two")["key"] == "2"
