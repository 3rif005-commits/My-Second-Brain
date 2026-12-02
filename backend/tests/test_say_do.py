"""Saying is checked against doing (docs/WORKSHEET_CHAT_DIAGNOSIS.md §2.1–2.3).

Live 2026-11-29, Qwen3.8-27B in the workspace chat: "Done! I've inserted a live
plot", "I've replaced the heading", "Let me delete them now" ×3 — no tool call
behind any of them; the student found out by looking at the note. A turn ended
on the first reply without a call, a reply cut off at its length limit looked
like a finished one, and the next turn's history held only those claims.
"""
from unittest.mock import patch

import pytest

from models.agent import Tier
from services.agent import engine, note_tools
from services.agent.engine import TurnRecord, _stream_loop, claims_action, units_job_reply
from services.agent.note_tools import NoteOpError, NoteTurn, WorksheetTurn
from tests.test_engine_tool_loop import _Scripted, _provider, call, say
from tests.test_note_tools import OUTLINE, PLAN_ROWS, TURN

WRITE_TOOLS = [{"name": "note.insert"}, {"name": "note.delete"}]


def stop(reason: str) -> list[dict]:
    return [{"type": "stop", "reason": reason}]


class _Sized(_Scripted):
    """Also records the max_tokens each round was given."""

    def __init__(self, rounds):
        super().__init__(rounds)
        self.budgets: list[int] = []

    async def __call__(self, provider, messages, tools=None, max_tokens=2048):
        self.budgets.append(max_tokens)
        async for ev in super().__call__(provider, messages, tools, max_tokens):
            yield ev


async def _run(stream, tools=WRITE_TOOLS, **kw):
    record = kw.pop("record", TurnRecord())
    with patch.object(engine, "stream_agent", stream):
        events = [e async for e in _stream_loop(
            _provider(), messages_payload=[{"role": "user", "content": "draw it"}],
            tool_schemas=tools, tier=Tier.INTERNAL_API, user_id="u1",
            tool_calls_made=0, record=record, **kw)]
    return events, record


def test_what_counts_as_a_claim():
    for text in ("Done! I've inserted a live interactive plot of Exercise 03.",
                 "I've replaced the first Exercise 03 heading with a short pointer.",
                 "Let me delete them now.", "I'll now remove the remaining blocks.",
                 "I'm writing Exercise 03 into the note now.",
                 "Exercise 03 has been added to the plan.", "J'ai ajouté le graphe."):
        assert claims_action(text), text
    for text in ("The damping ratio is about 0.45.", "Let me know if you want a comparison.",
                 "Would you like me to draw it?", "ζ ≈ 0.45 because Mp = 0.205."):
        assert not claims_action(text), text


@pytest.mark.asyncio
async def test_a_claim_with_no_tool_call_is_taken_back_and_sent_back_once():
    stream = _Scripted([say("Done! I've inserted a live interactive plot."),
                        say("I did not insert the plot: nothing was changed.")])
    events, record = await _run(stream)
    assert len(stream.requests) == 2
    retract = next(e for e in events if e["type"] == "retract")
    assert retract["chars"] == len("Done! I've inserted a live interactive plot.")
    nudge = stream.requests[1][-1]
    assert nudge["role"] == "user" and "nothing has changed" in nudge["content"]
    assert record.final_text.startswith("I did not insert") and not record.changed


@pytest.mark.asyncio
async def test_it_is_sent_back_twice_at_most_and_the_receipt_flags_the_claim():
    stream = _Scripted([say("Let me delete them now."), say("I've deleted them."),
                        say("Deleting them now — I'm removing them.")])
    events, record = await _run(stream)
    assert len(stream.requests) == 3                              # no fourth round
    assert record.event()["unbacked_claim"] is True


@pytest.mark.asyncio
async def test_a_plain_answer_or_a_turn_without_write_tools_is_not_checked():
    stream = _Scripted([say("The damping ratio is about 0.45.")])
    await _run(stream)
    assert len(stream.requests) == 1
    stream = _Scripted([say("I've added it.")])
    await _run(stream, tools=[{"name": "brain.search_brain"}])
    assert len(stream.requests) == 1


@pytest.mark.asyncio
async def test_a_claim_after_a_real_change_stands():
    stream = _Scripted([call("c1", "note.delete", {"id": "aaaa1111"}),
                        say("I've removed the Exercise 2 heading.")])
    events, record = await _run(stream, workspace_note="note-1", note_turn=TURN)
    assert len(stream.requests) == 2 and not [e for e in events if e["type"] == "retract"]
    assert record.changed and record.actions[0]["what"] == "Remove the heading “Exercise 2”"
    assert record.event()["unbacked_claim"] is False


@pytest.mark.asyncio
async def test_a_reply_cut_off_at_its_length_limit_is_retried_with_more_room():
    stream = _Sized([say("Let me delete the remaining blocks") + stop("length"),
                     call("c1", "note.delete", {"id": "aaaa1111"}) + stop("tool_calls"),
                     say("Removed the Exercise 2 heading.")])
    events, record = await _run(stream, workspace_note="note-1", note_turn=TURN, max_tokens=2048)
    assert any(e["type"] == "retract" for e in events)
    assert stream.budgets[1] == engine.CUT_RETRY_MAX_TOKENS
    assert "cut off" in stream.requests[1][-1]["content"]
    assert any(e["type"] == "note_op" for e in events) and record.changed


@pytest.mark.asyncio
async def test_a_tool_call_cut_off_half_written_shows_as_a_refused_chip():
    broken = [{"type": "tool_call", "id": "c1", "name": "note.insert_live",
               "arguments": '{"kind": "html", "code": "<canvas'}]
    stream = _Scripted([broken + stop("length"), say("ok")])
    events, _ = await _run(stream, workspace_note="note-1", note_turn=TURN)
    kinds = [(e["type"], e.get("id")) for e in events if e.get("id") == "c1"]
    assert kinds[:2] == [("tool_call", "c1"), ("tool_denied", "c1")]       # chip, then refusal
    reply = next(m for m in stream.requests[1] if m.get("role") == "tool")
    assert "cut off" in reply["content"]


# ── note tools: the note's real shape ────────────────────────────────────────

NESTED = NoteTurn("note-1", [
    {"id": "h2ex2000-0000", "depth": 0, "type": "heading", "level": 2, "text": "Exercise 2"},
    {"id": "h3phys00-0000", "depth": 1, "type": "heading", "level": 3, "text": "Physical interpretation"},
    {"id": "p0000001-0000", "depth": 2, "type": "paragraph", "text": "Answer: T is thermal inertia"},
    {"id": "p0000002-0000", "depth": 2, "type": "bulletListItem", "text": "Sensor lag"},
    {"id": "p0000003-0000", "depth": 2, "type": "paragraph", "text": "Answer: K = 15"},
    {"id": "h3strejc-0000", "depth": 2, "type": "heading", "level": 3, "text": "3.2 · Strejc"},
    {"id": "p0000004-0000", "depth": 2, "type": "paragraph", "text": "Task: use the table"},
    {"id": "h2ex3000-0000", "depth": 0, "type": "heading", "level": 2, "text": "Exercise 03 · Strejc"},
])


def test_a_run_of_blocks_is_one_delete():
    told, op = note_tools.execute("note.delete", {"id": "p0000003", "through": "p0000004"}, NESTED)
    assert op["action"] == "delete" and op["target"] == "p0000003-0000" and op["through"] == "p0000004-0000"
    assert op["summary"].startswith("Remove 3 blocks, from the paragraph “Answer: K = 15”")


def test_a_run_must_stay_at_one_level_in_one_section():
    with pytest.raises(NoteOpError, match="same level"):
        note_tools.execute("note.delete", {"id": "h3phys00", "through": "p0000004"}, NESTED)
    two = NoteTurn("n", [
        {"id": "aaaa0000-1", "depth": 0, "type": "heading", "text": "Exercise 1"},
        {"id": "bbbb0000-1", "depth": 1, "type": "paragraph", "text": "one"},
        {"id": "cccc0000-1", "depth": 0, "type": "heading", "text": "Exercise 2"},
        {"id": "dddd0000-1", "depth": 1, "type": "paragraph", "text": "two"}])
    with pytest.raises(NoteOpError, match="different sections"):
        note_tools.execute("note.delete", {"id": "bbbb0000", "through": "dddd0000"}, two)
    with pytest.raises(NoteOpError, match="after"):
        note_tools.execute("note.delete", {"id": "p0000004", "through": "p0000003"}, NESTED)


def test_deleting_a_heading_says_it_takes_its_section():
    _, op = note_tools.execute("note.delete", {"id": "h3phys00"}, NESTED)
    assert op["summary"] == "Remove the heading “Physical interpretation” and the 5 blocks under it"


def test_a_long_outline_folds_but_keeps_every_heading_and_id():
    outline = []
    for ex in range(1, 6):
        outline.append({"id": f"head{ex:04d}-x", "depth": 0, "type": "heading", "level": 2,
                        "text": f"Exercise {ex}"})
        outline += [{"id": f"b{ex}{i:06d}-x", "depth": 1, "type": "paragraph", "text": f"line {i}"}
                    for i in range(60)]
    turn = NoteTurn("n", outline)
    text = note_tools.render_outline(turn, budget=100)
    lines = text.splitlines()
    assert len(lines) <= 100
    assert all(f"Exercise {ex}" in text for ex in range(1, 6))           # every heading
    folded = [ln for ln in lines if "blocks folded" in ln]
    assert len(folded) == 5 and "[b5000059]" in folded[-1]                # last id named
    assert turn.resolve("b5000059") == "b5000059-x"                       # and still usable


def test_a_worksheet_exercise_cannot_be_written_by_hand():
    ws = WorksheetTurn("note-1", PLAN_ROWS)
    with pytest.raises(NoteOpError, match='worksheet.solve with part "2"'):
        note_tools.execute("note.insert", {"after": "end",
                                           "html": "<h2>Exercise 02 · First-order</h2><p>x</p>"},
                           TURN, ws)
    with pytest.raises(NoteOpError, match="not in the worksheet plan yet"):
        note_tools.execute("note.insert", {"after": "end",
                                           "html": "<h2>Exercise 03 · Strejc (S-shaped)</h2>"},
                           TURN, ws)
    # an ordinary heading still goes in; so does anything without a plan
    note_tools.execute("note.insert", {"after": "end", "html": "<h3>Exercise 1 summary</h3>"}, TURN, ws)
    note_tools.execute("note.insert", {"after": "end", "html": "<h2>Exercise 3 · x</h2>"}, TURN)


def test_the_plan_says_when_a_written_part_is_gone_from_the_note():
    rows = [dict(r) for r in PLAN_ROWS]
    by_key = {r["key"]: r for r in rows}
    by_key["1"]["block_id"] = OUTLINE[0]["id"]              # still in the note
    by_key["1.1"]["block_id"] = "gone-block"                # written, its heading removed
    text = note_tools.render_plan(WorksheetTurn("n", rows), set(TURN.ids()))
    assert "1.1: (a) Gain and variables — written — but it is NO LONGER IN THE NOTE" in text
    assert "1: Exercise 01 · Second-order thermal — written\n" in text + "\n"


# ── the worksheet job, told in the names the student sees ────────────────────

def test_the_job_reply_names_the_part_to_solve_not_a_button():
    told = units_job_reply({"kind": "units", "found": {"exercises": 3, "questions": 14},
                            "extended": {"added": 1, "kept": 2, "keys": ["3"]}}, can_solve=True)
    assert 'worksheet.solve with part "3"' in told and "Solve the rest" not in told
    first = units_job_reply({"kind": "units", "found": {"exercises": 1, "questions": 5}}, can_solve=True)
    assert 'worksheet.solve with "all"' in first and "Don't solve it in the chat" in first
    assert "click" not in first and "button" not in first


@pytest.mark.asyncio
async def test_after_the_job_adds_an_exercise_the_same_turn_can_solve_it():
    ws = WorksheetTurn("note-1", [r for r in PLAN_ROWS if not r["key"].startswith("2")])
    result = {"kind": "units", "title": "Solve worksheet", "html": "<h2 data-unit=\"2\">…</h2>",
              "found": {"exercises": 2, "questions": 4},
              "extended": {"added": 1, "kept": 1, "keys": ["2"]}}
    stream = _Scripted([call("c1", "workspace.run_job", {"name": "solve-worksheet", "focus": "exo 2"}),
                        call("c2", "worksheet.solve", {"part": "2"}),
                        say("Exercise 2 is being written in the note.")])
    with patch("services.workspace.skill_run.produce_skill_result", return_value=result), \
            patch("services.workspace.units.load_rows", return_value=PLAN_ROWS):
        events, record = await _run(stream, tools=[{"name": "workspace.run_job"}],
                                    workspace_note="note-1", note_turn=TURN, worksheet_turn=ws)
    assert any(e["type"] == "unit_solve" and e["key"] == "2" for e in events)
    job_reply = next(m for m in stream.requests[1] if m.get("role") == "tool")
    assert 'worksheet.solve with part "2"' in job_reply["content"]
    assert [a["tool"] for a in record.actions] == ["workspace.run_job", "worksheet.solve"]


@pytest.mark.asyncio
async def test_the_chat_can_add_a_question_the_plan_missed_then_solve_it():
    # AI parity with the sheet's "Add as a question" (CLAUDE.md).
    ws = WorksheetTurn("note-1", PLAN_ROWS)
    added = {"key": "2.3", "title": "(c) Broïda delay", "parent_key": "2", "html": "<h3 data-unit=\"2.3\">…</h3>",
             "after": "2.2"}
    stream = _Scripted([call("c1", "worksheet.add_question", {"passage": "c) Estimate the delay L.", "page": 2}),
                        call("c2", "worksheet.solve", {"part": "2.3"}),
                        say("Added (c) and it is being written in the note.")])
    rows = PLAN_ROWS + [{"key": "2.3", "parent_key": "2", "label": "(c)", "title": "(c) Broïda delay",
                         "state": "planned"}]
    with patch("services.workspace.units.add_question", return_value=added) as add, \
            patch("services.workspace.units.load_rows", return_value=rows):
        events, record = await _run(stream, tools=[{"name": "worksheet.add_question"}],
                                    workspace_note="note-1", note_turn=TURN, worksheet_turn=ws)
    assert add.call_args.args[2:] == ("c) Estimate the delay L.", 2)
    ev = next(e for e in events if e["type"] == "unit_added")
    assert ev["note_id"] == "note-1" and ev["after"] == "2.2" and ev["key"] == "2.3"
    assert any(e["type"] == "unit_solve" and e["key"] == "2.3" for e in events)
    assert [a["tool"] for a in record.actions] == ["worksheet.add_question", "worksheet.solve"]


# ── a reply that forgets its figure (live 2026-11-30) ────────────────────────

def _figure_tool(stream, monkeypatch):
    from services.agent import source_tools
    monkeypatch.setattr(source_tools, "execute", lambda tool, args, turn: {
        "token": "[[src:ab12cd]]", "summary": "figure, p. 3",
        "insert": {"token": "[[src:ab12cd]]", "kind": "figure"}})
    return source_tools


@pytest.mark.asyncio
async def test_an_empty_reply_after_tool_work_is_asked_for_once(monkeypatch):
    # find_elements, insert_figure — then nothing: no figure, no word to the student.
    source_tools = _figure_tool(None, monkeypatch)
    stream = _Scripted([call("c1", "workspace.insert_figure", {"element_id": "e1"}), say(""),
                        say("Here is Figure 4 from page 3:\n\n[[src:ab12cd]]")])
    events, _ = await _run(stream, tools=[{"name": "workspace.insert_figure"}],
                           source_turn=source_tools.SourceTurn(note_ids=["n"], user_id="u1"))
    assert len(stream.requests) == 3
    assert "no reply at all" in stream.requests[2][-1]["content"]
    text = "".join(e["content"] for e in events if e["type"] == "text")
    assert text.count("[[src:ab12cd]]") == 1                       # not added twice


@pytest.mark.asyncio
async def test_a_token_the_reply_leaves_out_is_added_to_it(monkeypatch):
    source_tools = _figure_tool(None, monkeypatch)
    stream = _Scripted([call("c1", "workspace.insert_figure", {"element_id": "e1"}),
                        say("I've added Figure 4 at the end of your answer.")])
    events, record = await _run(stream, tools=[{"name": "workspace.insert_figure"}],
                                source_turn=source_tools.SourceTurn(note_ids=["n"], user_id="u1"))
    text = "".join(e["content"] for e in events if e["type"] == "text")
    assert text.endswith("\n\n[[src:ab12cd]]") and record.final_text.endswith("[[src:ab12cd]]")
