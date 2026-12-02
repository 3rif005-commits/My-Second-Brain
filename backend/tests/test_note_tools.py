"""The workspace chat changes the open note block by block (note_tools.py).

Live 2026-11-28: asked to draw a graph in Exercise 1, the chat could only print
the page for the student to Insert (replace the note or append at its end), it
could not see the note, and the Markdown ate the code's `*`.
"""
import html as _html
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.agent import engine, note_tools
from services.agent.note_tools import NoteOpError, NoteTurn
from tests.test_engine_tool_loop import _Scripted, _collect, call, say

OUTLINE = [
    {"id": "a1b2c3d4-0000-0000-0000-000000000001", "depth": 0, "type": "heading", "level": 2,
     "text": "Exercise 1 · Second-order thermal system"},
    {"id": "e5f6a7b8-0000-0000-0000-000000000002", "depth": 1, "type": "paragraph",
     "text": "Initial temperature 30 °C, final 40 °C, first peak 42.05 °C at 88 s."},
    {"id": "c9d0e1f2-0000-0000-0000-000000000003", "depth": 1, "type": "table",
     "text": "Initial | Final | Peak | Peak time"},
    {"id": "aaaa1111-0000-0000-0000-000000000004", "depth": 0, "type": "heading", "level": 2,
     "text": "Exercise 2"},
]
TURN = NoteTurn("note-1", OUTLINE)
PAGE = "<canvas id=c></canvas>\n<script>\nvar wd=wn*Math.sqrt(1-z*z);\n</script>"


def test_the_outline_shows_ids_types_and_depth():
    text = note_tools.render_outline(TURN)
    assert "[a1b2c3d4] h2: Exercise 1 · Second-order thermal system" in text
    assert "  [c9d0e1f2] table: Initial | Final | Peak | Peak time" in text
    assert note_tools.render_outline(NoteTurn("n", [])) == "(the note is empty)"


def test_ids_are_found_however_the_model_copies_them():
    full = OUTLINE[2]["id"]
    for ref in (full, "c9d0e1f2", "[c9d0e1f2]", "`c9d0e1f2`", "C9D0E1F2"):
        assert TURN.resolve(ref) == full
    assert TURN.resolve("end", allow_ends=True) == "end"
    with pytest.raises(NoteOpError):
        TURN.resolve("ffff9999")
    with pytest.raises(NoteOpError):
        TURN.resolve("start")                       # not a place to rewrite


def test_a_live_page_is_inserted_with_its_code_untouched():
    told, op = note_tools.execute("note.insert_live", {
        "kind": "html", "code": "```html\n" + PAGE + "\n```", "title": "Step response",
        "after": "c9d0e1f2"}, TURN)
    assert op["action"] == "insert" and op["after"] == OUTLINE[2]["id"] and op["note_id"] == "note-1"
    block = json.loads(_html.unescape(op["html"].split('data-sb-blocks="')[1].split('"></div>')[0]))
    assert block[0]["type"] == "interactive" and block[0]["props"]["html"] == PAGE   # every * kept
    assert op["summary"].startswith("Add a live block after the table")
    assert "keeps or undoes" in told["status"]


def test_html_goes_through_the_skills_converter():
    _, op = note_tools.execute("note.replace", {
        "id": "e5f6a7b8", "html": "<p>Overshoot $M_p = 0.205$ so $\\zeta \\approx 0.45$.</p>"}, TURN)
    assert op["action"] == "replace" and 'data-latex="M_p = 0.205"' in op["html"]
    _, op = note_tools.execute("note.insert", {"after": "end", "html": "Just a sentence."}, TURN)
    assert op["html"] == "<p>Just a sentence.</p>"


def test_what_would_land_broken_goes_back_to_the_model():
    with pytest.raises(NoteOpError, match="note.insert_live"):
        note_tools.execute("note.insert", {"after": "end", "html": PAGE}, TURN)
    with pytest.raises(NoteOpError, match="keyword"):
        note_tools.execute("note.insert_live", {"kind": "mermaid", "code": "A --> B"}, TURN)
    with pytest.raises(NoteOpError, match="empty"):
        note_tools.execute("note.insert", {"after": "end", "html": "  "}, TURN)


def test_a_delete_names_what_it_removes():
    _, op = note_tools.execute("note.delete", {"id": "aaaa1111"}, TURN)
    assert op == {"action": "delete", "target": OUTLINE[3]["id"], "note_id": "note-1",
                  "summary": "Remove the heading “Exercise 2”"}


# ── through the agent loop ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_note_op_reaches_the_browser_and_the_model_is_told_it_was_proposed():
    stream = _Scripted([
        call("c1", "note.insert_live", {"kind": "mermaid", "code": "flowchart LR\n A --> B",
                                        "after": "a1b2c3d4"}),
        say("Added the diagram under Exercise 1.")])
    events = await _collect(stream, workspace_note="note-1", note_turn=TURN)
    op = next(e for e in events if e["type"] == "note_op")
    assert op["id"] == "c1" and op["action"] == "insert" and op["after"] == OUTLINE[0]["id"]
    reply = next(m for m in stream.requests[1] if m.get("role") == "tool")
    assert "keeps or undoes" in reply["content"]


@pytest.mark.asyncio
async def test_a_broken_op_is_returned_to_the_model_not_sent():
    stream = _Scripted([call("c1", "note.insert", {"after": "end", "html": PAGE}), say("ok")])
    events = await _collect(stream, workspace_note="note-1", note_turn=TURN)
    assert not [e for e in events if e["type"] == "note_op"]
    reply = next(m for m in stream.requests[1] if m.get("role") == "tool")
    assert "NOT DONE" in reply["content"] and "note.insert_live" in reply["content"]


@pytest.mark.asyncio
async def test_without_an_outline_the_note_tools_are_refused():
    stream = _Scripted([call("c1", "note.delete", {"id": "a1b2c3d4"}), say("ok")])
    events = await _collect(stream, workspace_note="note-1")
    assert any(e["type"] == "tool_denied" and e["reason"] == "no open note" for e in events)


@pytest.mark.asyncio
async def test_a_workspace_turn_with_an_outline_offers_the_tools_and_shows_the_note():
    from models.agent import AgentRequest, ChatMessage, Mode
    from services.agent.skills import SkillRegistry
    from services.workspace import chat, skill_run
    seen = {}

    async def fake_loop(provider, messages_payload, tool_schemas, **kw):
        seen["system"] = messages_payload[0]["content"]
        seen["last"] = messages_payload[-1]["content"]
        seen["tools"] = [t["name"] for t in tool_schemas]
        seen["turn"] = kw.get("note_turn")
        yield {"type": "text", "content": "ok"}

    def request(outline):
        return AgentRequest(messages=[ChatMessage(role="user", content="q")], query="q",
                            mode=Mode.API, current_note_id="note-1", surface="workspace",
                            note_outline=outline)

    patches = (patch.object(chat, "workspace_chunks", return_value=([], {})),
               patch.object(skill_run, "chat_skills", return_value=[]),
               patch.object(engine, "get_provider", return_value=MagicMock(provider="anthropic", model="m")),
               patch.object(engine, "_get_mcp_tools_for_user", AsyncMock(return_value=([], []))),
               patch.object(engine, "_stream_loop", fake_loop))
    for p in patches:
        p.start()
    try:
        [e async for e in engine.run_turn(request(OUTLINE), "u1", SkillRegistry({}))]
        assert "note.insert_live" in seen["tools"] and seen["turn"].note_id == "note-1"
        assert "<open_note>" in seen["last"] and "[c9d0e1f2] table" in seen["last"]
        assert "CHANGING THE OPEN NOTE" in seen["system"]
        # An older page sends no outline: no tools it could not apply.
        [e async for e in engine.run_turn(request(None), "u1", SkillRegistry({}))]
        assert "note.insert" not in seen["tools"] and seen["turn"] is None
        assert "<open_note>" not in seen["last"]
    finally:
        for p in patches:
            p.stop()


@pytest.mark.asyncio
async def test_a_call_repeated_with_the_same_arguments_is_not_run_again():
    # Live 2026-11-28: look_at on the same figure three times, then out of rounds.
    from services.agent import source_tools
    runs = []
    stream = _Scripted([
        call("c1", "note.delete", {"id": "aaaa1111"}),
        call("c2", "note.delete", {"id": "aaaa1111"}),
        say("Removed Exercise 2.")])
    real = note_tools.execute

    def counting(tool, args, turn, *rest):
        runs.append(tool)
        return real(tool, args, turn, *rest)
    with patch.object(note_tools, "execute", counting):
        events = await _collect(stream, workspace_note="note-1", note_turn=TURN)
    assert runs == ["note.delete"]                                   # one op, not two
    assert len([e for e in events if e["type"] == "note_op"]) == 1
    reply = [m for m in stream.requests[2] if m.get("role") == "tool"][-1]
    assert "Already done" in reply["content"]


# ── "solve exercise 2" goes to the note's worksheet solver (live 2026-11-28) ──

PLAN_ROWS = [
    {"key": "", "parent_key": None, "label": "", "title": "Exercise Series 01", "state": "planned"},
    {"key": "1", "parent_key": "", "label": "Exercise 01", "title": "Exercise 01 · Second-order thermal", "state": "written"},
    {"key": "1.1", "parent_key": "1", "label": "(a)", "title": "(a) Gain and variables", "state": "written"},
    {"key": "2", "parent_key": "", "label": "Exercise 02", "title": "Exercise 02 · First-order with delay", "state": "planned"},
    {"key": "2.1", "parent_key": "2", "label": "(a)", "title": "(a) Step and gain", "state": "planned"},
    {"key": "2.2", "parent_key": "2", "label": "(b)", "title": "(b) Broïda levels", "state": "planned"},
    {"key": "revision", "parent_key": None, "label": "", "title": "Revision sheet", "state": "planned"},
]
WS = note_tools.WorksheetTurn("note-1", PLAN_ROWS)


def test_a_part_is_found_however_the_student_names_it():
    for ref in ("2", "Exercise 2", "exo 2", "Ex. 02", "exercise 2"):
        assert WS.resolve(ref)["key"] == "2"
    assert WS.resolve("2.2")["key"] == "2.2"
    assert WS.resolve("exercise 2 (b)")["key"] == "2.2"
    assert WS.resolve("Broïda")["key"] == "2.2"
    with pytest.raises(NoteOpError, match="solve-worksheet job"):
        WS.resolve("exercise 7")


def test_the_plan_the_chat_reads():
    text = note_tools.render_plan(WS)
    assert "1: Exercise 01 · Second-order thermal — written" in text
    assert "2: Exercise 02 · First-order with delay — not solved" in text
    assert "  2.2: (b) Broïda levels — not solved" in text and "revision" not in text


@pytest.mark.asyncio
async def test_solving_an_exercise_is_handed_to_the_note():
    stream = _Scripted([call("c1", "worksheet.solve", {"part": "exo 2"}),
                        say("Exercise 2 is being written in the note.")])
    events = await _collect(stream, workspace_note="note-1", note_turn=TURN, worksheet_turn=WS)
    run = next(e for e in events if e["type"] == "unit_solve")
    assert run == {"type": "unit_solve", "id": "c1", "note_id": "note-1", "key": "2", "note": "",
                   "redo": False, "action": "write",
                   "summary": "Write Exercise 02 · First-order with delay in the note"}
    _, op = note_tools.solve_op({"part": "1", "note": "use the course's notation"}, WS)
    assert op["redo"] is True and op["note"] == "use the course's notation"


@pytest.mark.asyncio
async def test_without_a_plan_the_solve_is_refused():
    stream = _Scripted([call("c1", "worksheet.solve", {"part": "2"}), say("ok")])
    events = await _collect(stream, workspace_note="note-1", note_turn=TURN)
    assert any(e["type"] == "tool_denied" and "no worksheet plan" in e["reason"] for e in events)


# ── code blocks (live 2026-12-01: code came out as paragraphs or as a live page) ──

def test_a_fenced_snippet_becomes_a_code_block_not_paragraphs():
    out = note_tools.convert("```python\ndef f(a, b):\n    return a*b\n```")
    assert out == '<pre><code class="language-python">def f(a, b):\n    return a*b</code></pre>'


def test_html_code_to_read_is_kept_as_code_not_refused_or_run():
    out = note_tools.convert('<p>The page:</p><pre><code class="language-html">'
                             '<style>a{}</style><button>Go</button><script>go()</script>'
                             '</code></pre>')
    assert "&lt;script&gt;go()&lt;/script&gt;" in out and "<script>" not in out
    assert "interactive" not in out


def test_a_whole_page_in_one_html_fence_is_code():
    out = note_tools.convert("```html\n<!doctype html>\n<style>p{}</style>\n<p>x</p>\n```")
    assert out.startswith('<pre><code class="language-html">&lt;!doctype html&gt;')


def test_app_html_wrapped_in_a_fence_is_still_unwrapped():
    out = note_tools.convert("```html\n<h2>T</h2><p>hi</p>\n```")
    assert out == "<h2>T</h2><p>hi</p>"


def test_dollars_in_code_are_not_taken_for_broken_maths():
    out = note_tools.convert("```bash\necho $HOME and $PATH\n```")
    assert "echo $HOME and $PATH" in out


def test_a_script_outside_code_is_still_refused():
    with pytest.raises(NoteOpError):
        note_tools.convert("<p>x</p><script>alert(1)</script>")


def test_the_notice_names_code_blocks():
    assert '<pre><code class="language-python">' in note_tools.NOTICE
