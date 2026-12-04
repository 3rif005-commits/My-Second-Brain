"""The agent loop's second half: what happens AFTER a tool runs.

Before this, tool results were streamed to the UI and thrown away — the model
never saw them, so "find the stale note and fix it" could search and then had
to guess. These tests pin the contract that makes multi-step work possible, and
the budgets that stop it running away.
"""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from models.agent import Tier
from services.agent import engine
from services.ai import usage as usage_log
from services.ai.providers import Provider
from services.agent.engine import MAX_TOOL_ROUNDS, _stream_loop


def say(text: str) -> list[dict]:
    return [{"type": "text", "content": text}]


def call(call_id: str, name: str, args: dict) -> list[dict]:
    return [{"type": "tool_call", "id": call_id, "name": name,
             "arguments": json.dumps(args)}]


def usage(input_tokens: int, output_tokens: int = 0) -> list[dict]:
    """A round that reports real usage, expressed as a marker the fake stream
    turns into a usage report — the engine sees only text/tool_call events."""
    return [{"type": "_usage", "input_tokens": input_tokens,
             "output_tokens": output_tokens}]


class _Scripted:
    """One scripted turn per round, recording the history it was handed — the
    only way to prove tool results actually went back to the model."""

    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.requests: list[list[dict]] = []

    async def __call__(self, provider, messages, tools=None, max_tokens=2048, **kw):
        # copy: the engine keeps mutating the same list between rounds
        self.requests.append([dict(m) for m in messages])
        self.tools = getattr(self, "tools", []) + [[t["name"] for t in tools or []]]
        self.forced = getattr(self, "forced", []) + [bool(kw.get("force_tool"))]
        events = self.rounds.pop(0) if self.rounds else say("done")
        for ev in events:
            if ev["type"] == "_usage":
                usage_log.report(input_tokens=ev["input_tokens"],
                                 output_tokens=ev["output_tokens"])
                continue
            yield ev


def _provider():
    return Provider(provider="anthropic", api_key="k",
                    chat_model="claude-haiku-4-5", capabilities={"text"})


async def _collect(stream, provider=None, **kw):
    with patch.object(engine, "stream_agent", stream):
        return [e async for e in _stream_loop(
            provider or _provider(),
            messages_payload=kw.get("messages", []),
            tool_schemas=[], tier=Tier.INTERNAL_API, user_id="u1",
            tool_calls_made=0,
            **{k: v for k, v in kw.items() if k != "messages"})]


@pytest.mark.asyncio
async def test_a_tool_result_goes_back_to_the_model_and_the_turn_continues():
    client = _Scripted([
        call("c1", "brain.search_brain", {"query": "bias"}),
        say("Found it: your Lecture 4 note."),
    ])
    with patch.object(engine, "execute_brain_tool",
                      return_value={"matches": [{"id": "n1"}]}) as run:
        events = await _collect(client, messages=[{"role": "user", "content": "hi"}])

    run.assert_awaited()
    kinds = [e["type"] for e in events]
    assert kinds == ["tool_call", "tool_result", "text"]

    # Round two carried the assistant's tool_calls AND a matching tool reply.
    second = client.requests[1]
    assistant = next(m for m in second if m["role"] == "assistant")
    reply = next(m for m in second if m["role"] == "tool")
    assert assistant["tool_calls"][0]["id"] == "c1"
    assert reply["tool_call_id"] == "c1"
    assert "n1" in reply["content"]


@pytest.mark.asyncio
async def test_a_denial_is_answered_too_so_the_provider_does_not_reject_the_turn():
    """Every tool_call id must get exactly one reply — an unanswered one is a
    400 from the provider, not a quiet skip."""
    client = _Scripted([
        call("c1", "brain.delete_note", {"id": "n1", "confirm": True}),
        say("I'll need you to confirm that."),
    ])
    with patch.object(engine, "execute_brain_tool", return_value={"local_only": False}):
        events = await _collect(client, messages=[{"role": "user", "content": "delete it"}])

    denied = next(e for e in events if e["type"] == "tool_denied")
    assert denied["requires_approval"] is True

    replies = [m for m in client.requests[1] if m["role"] == "tool"]
    assert len(replies) == 1 and replies[0]["tool_call_id"] == "c1"
    # And it must tell the model to stop, or it spends every round retrying.
    assert "not call it again" in replies[0]["content"].lower()


@pytest.mark.asyncio
async def test_a_failing_tool_reports_the_error_to_the_model():
    client = _Scripted([
        call("c1", "brain.get_note", {"id": "gone"}),
        say("That note doesn't exist."),
    ])
    with patch.object(engine, "execute_brain_tool", side_effect=RuntimeError("404 not found")):
        events = await _collect(client, messages=[])

    assert any(e["type"] == "tool_denied" for e in events)
    reply = next(m for m in client.requests[1] if m["role"] == "tool")
    assert "404 not found" in reply["content"]


@pytest.mark.asyncio
async def test_invalid_json_arguments_teach_the_model_the_right_shape():
    client = _Scripted([
        [{"type": "tool_call", "id": "c1", "name": "brain.search_brain",
          "arguments": "{oops"}],
        say("retrying"),
    ])
    events = await _collect(client, messages=[])
    # The chip first, then its refusal: a refusal with no call before it showed
    # nothing in the chat (live 2026-11-29).
    assert [e["type"] for e in events[:2]] == ["tool_call", "tool_denied"]
    reply = next(m for m in client.requests[1] if m["role"] == "tool")
    assert "JSON" in reply["content"]


@pytest.mark.asyncio
async def test_a_large_tool_result_is_capped_with_an_instruction():
    big = {"matches": [{"id": f"n{i}", "text": "x" * 200} for i in range(200)]}
    client = _Scripted([
        call("c1", "brain.search_brain", {"query": "everything"}),
        say("ok"),
    ])
    with patch.object(engine, "execute_brain_tool", return_value=big):
        await _collect(client, messages=[])

    reply = next(m for m in client.requests[1] if m["role"] == "tool")
    assert len(reply["content"]) < engine.TOOL_RESULT_CHAR_CAP + 400
    assert "Narrow the query" in reply["content"]


@pytest.mark.asyncio
async def test_the_loop_stops_after_the_round_budget_instead_of_running_forever():
    """A model that keeps calling tools must hit a ceiling, and the ceiling
    must be visible rather than a silent truncation."""
    client = _Scripted([call(f"c{i}", "brain.search_brain", {"query": f"x{i}"})
                        for i in range(MAX_TOOL_ROUNDS)] + [say("Found 24 things; the rest is left.")])
    with patch.object(engine, "execute_brain_tool", return_value={"matches": []}):
        events = await _collect(client, messages=[])

    # One last round, with no tools to call, to say what was done and what is left.
    assert len(client.requests) == MAX_TOOL_ROUNDS + 1
    assert client.tools[-1] == []
    assert events[-1] == {"type": "text", "content": "Found 24 things; the rest is left."}


@pytest.mark.asyncio
async def test_the_call_budget_ends_the_work_but_still_answers_every_call():
    client = _Scripted([call(f"c{i}", "brain.search_brain", {"query": f"x{i}"}) for i in range(3)]
                       + [say("Two searches done; one left.")])
    with patch.object(engine, "execute_brain_tool", return_value={"matches": []}), \
         patch.object(engine, "MAX_TOOL_CALLS_PER_TURN", 2):
        events = await _collect(client, messages=[])

    assert events[-1]["content"] == "Two searches done; one left."
    assert client.tools[-1] == []
    for request in client.requests[1:]:
        calls = [m for m in request if m["role"] == "assistant" and m.get("tool_calls")]
        replies = [m for m in request if m["role"] == "tool"]
        assert len(replies) == sum(len(c["tool_calls"]) for c in calls)


@pytest.mark.asyncio
async def test_work_cut_by_the_clock_is_carried_on_by_the_page():
    record = engine.TurnRecord()
    client = _Scripted([call("c1", "brain.search_brain", {"query": "x"}), say("never asked")])
    with patch.object(engine, "execute_brain_tool", return_value={"matches": []}), \
         patch.object(engine, "TURN_SECONDS", -1):
        await _collect(client, messages=[], record=record, can_continue=True)
    assert record.unfinished and len(client.requests) == 1
    # A request that has carried on enough times says what is left instead.
    record = engine.TurnRecord()
    client = _Scripted([call("c1", "brain.search_brain", {"query": "x"}), say("One search done.")])
    with patch.object(engine, "execute_brain_tool", return_value={"matches": []}), \
         patch.object(engine, "TURN_SECONDS", -1):
        events = await _collect(client, messages=[], record=record)
    assert not record.unfinished and events[-1]["content"] == "One search done."


class _Flaky(_Scripted):
    """Raises the given errors first, one per request, then plays the script."""

    def __init__(self, errors, rounds):
        super().__init__(rounds)
        self.errors = list(errors)
        self.served: list[str] = []

    async def __call__(self, provider, messages, tools=None, max_tokens=2048, **kw):
        self.served.append(provider.model)
        if self.errors:
            e = self.errors.pop(0)
            if isinstance(e, tuple):                    # cut after some words
                yield {"type": "text", "content": e[0]}
                raise e[1]
            raise e
        async for ev in super().__call__(provider, messages, tools, max_tokens, **kw):
            yield ev


@pytest.fixture
def no_waiting(monkeypatch):
    monkeypatch.setattr(engine, "RETRY_DELAYS", (0, 0, 0))


@pytest.mark.asyncio
async def test_a_dropped_connection_is_tried_again_in_view(no_waiting):
    """Live 2026-12-02: 2 of 4 messages ended in 45 s of silence and an empty error."""
    import httpx
    client = _Flaky([httpx.ConnectTimeout(""), httpx.ConnectTimeout("")], [say("Here it is.")])
    events = await _collect(client, messages=[])
    kinds = [e["type"] for e in events]
    assert kinds == ["status", "status", "text"]
    assert "timed out" in events[0]["content"]


@pytest.mark.asyncio
async def test_a_model_that_never_answers_gives_way_to_the_next(no_waiting):
    import httpx
    other = Provider(provider="openai", api_key="k", chat_model="other", capabilities={"text"})
    client = _Flaky([httpx.ConnectTimeout("")] * 3, [
        call("c1", "brain.search_brain", {"query": "x"}), say("Answered.")])
    with patch.object(engine, "execute_brain_tool", return_value={"matches": []}):
        events = await _collect(client, messages=[], fallbacks=[other])
    assert client.served == ["claude-haiku-4-5"] * 3 + ["other", "other"]   # and it stays
    assert any(e["type"] == "model" and e["model"] == "other" for e in events)
    assert events[-1]["content"] == "Answered."


@pytest.mark.asyncio
async def test_a_turn_that_cannot_run_says_why(no_waiting):
    import httpx
    record = engine.TurnRecord()
    events = await _collect(_Flaky([httpx.ConnectTimeout("")] * 9, []), messages=[], record=record)
    assert events[-1]["type"] == "error" and "timed out" in events[-1]["content"]
    assert record.failed


@pytest.mark.asyncio
async def test_an_answer_cut_half_way_is_taken_back_and_written_again(no_waiting):
    import httpx
    client = _Flaky([("The gain is", httpx.RemoteProtocolError("peer closed"))], [say("The gain is 2.")])
    events = await _collect(client, messages=[])
    assert [e["type"] for e in events] == ["text", "retract", "status", "text"]
    assert events[1]["chars"] == len("The gain is")


@pytest.mark.asyncio
async def test_an_empty_reply_is_asked_for_and_never_left():
    """Live 2026-12-02: five messages of one session had no reply under them at all."""
    client = _Scripted([[], say("The sampling period is 0.1 s.")])
    events = await _collect(client, messages=[{"role": "user", "content": "what is Ts?"}])
    assert events[-1]["content"] == "The sampling period is 0.1 s."
    assert "no reply" in client.requests[1][-1]["content"]
    record = engine.TurnRecord()
    events = await _collect(_Scripted([[], [], []]), messages=[], record=record)
    assert events[-1]["type"] == "error" and record.failed


@pytest.mark.asyncio
async def test_a_claim_with_no_call_must_call_next():
    client = _Scripted([say("Done! I've added the table."),
                        call("c1", "turn.answer_only", {"why": "no note is open"}),
                        say("I did not add the table: no note is open.")])
    with patch.object(engine, "stream_agent", client):
        events = [e async for e in _stream_loop(
            _provider(), messages_payload=[{"role": "user", "content": "add a table"}],
            tool_schemas=[{"name": "note.insert"}], tier=Tier.INTERNAL_API, user_id="u1",
            tool_calls_made=0)]
    assert client.forced == [False, True, False]
    assert "turn.answer_only" in client.tools[1] and "turn.answer_only" not in client.tools[0]
    # The way out is not a step the student sees.
    assert not [e for e in events if e["type"] == "tool_call"]
    assert events[-1]["content"].startswith("I did not add")


@pytest.mark.asyncio
async def test_a_call_written_as_words_is_taken_back_and_made():
    # Live with Qwen 2026-12-03: "make all the paragraphs gray" answered "[tool: undefined]".
    client = _Scripted([say("[tool: undefined]"), say("All three are gray.")])
    with patch.object(engine, "stream_agent", client):
        events = [e async for e in _stream_loop(
            _provider(), messages_payload=[{"role": "user", "content": "make them gray"}],
            tool_schemas=[{"name": "note.format"}], tier=Tier.INTERNAL_API, user_id="u1",
            tool_calls_made=0)]
    assert client.forced == [False, True]
    assert [e["chars"] for e in events if e["type"] == "retract"] == [len("[tool: undefined]")]
    assert engine.written_call('{"name": "note.read", "arguments": {}}')
    assert not engine.written_call("Done: [tool: undefined] is gone.")


def test_a_change_claimed_in_other_words_is_still_a_claim():
    for said in ("The glossary bullets are now sorted alphabetically: **Alias**, **Cutoff**, **Gain**.", "Sorted the glossary.",
                 "All four titles are now blue.", "The quote is now an exam callout.", "The list is now in alphabetical order.",
                 "Les deux changements sont déjà faits : le premier titre est en vert.", "Le dernier tableau a été supprimé.",
                 "All done:\n- **Table:** \"Glucose\" → \"G3P\", the column deleted.", "Step 2: changed to \"Reduction of 3-PGA\".",
                 "All four changes are undone — the note is back to how it was before that last batch."):
        assert engine.claims_action(said), said
    for said in ("The TLB is in the Paging section.", "A queue is sorted by arrival time.", "Nothing was changed: there is no such paragraph.",
                 "Data centers are now the biggest buyers."):
        assert not engine.claims_action(said), said


def test_an_announced_step_is_told_from_an_offer():
    assert engine.announces_step("The figure is in. Now I'll make the sentence a red quote.")
    assert engine.announces_step("Let me check the source pages for the third style.")
    assert not engine.announces_step("If you like, I'll add a table too.")
    assert not engine.announces_step("Chapter 1 is in the note. Say the word and I'll write the next.")
    assert not engine.announces_step("Shall I add it?")


@pytest.mark.asyncio
async def test_a_plain_answer_makes_exactly_one_request():
    client = _Scripted([say("No tools needed.")])
    events = await _collect(client, messages=[])
    assert len(client.requests) == 1
    assert [e["type"] for e in events] == ["text"]


# ── the run log ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_each_round_writes_its_own_run_row(monkeypatch):
    """A turn that took two model calls cost two model calls, and the log has
    to be able to say so — otherwise per-turn spend is guesswork."""
    from services.ai import usage as usage_log

    rows: list[dict] = []
    monkeypatch.setattr(usage_log, "RECENT", usage_log.RECENT.__class__(maxlen=50))
    monkeypatch.setattr("services.database.get_supabase",
                        lambda: (_ for _ in ()).throw(RuntimeError("no db in tests")))

    client = _Scripted([
        call("c1", "brain.search_brain", {"query": "bias"}),
        say("done") + usage(1200, 90),
    ])
    with patch.object(engine, "execute_brain_tool", return_value={"matches": []}):
        with usage_log.annotate(surface="chat", job="agent", user_id="u1"):
            await _collect(client, messages=[])

    rows = list(usage_log.RECENT)
    assert len(rows) == 2                      # one per round
    assert all(r["surface"] == "chat" and r["job"] == "agent" for r in rows)
    # Round two reported real usage; round one had none and is marked estimated.
    assert rows[1]["input_tokens"] == 1200 and rows[1]["usage_reported"] is True
    assert rows[0]["usage_reported"] is False


@pytest.mark.asyncio
async def test_a_turn_stops_when_its_budget_is_spent(monkeypatch):
    """Checked between rounds, never during one: a call already paid for is
    left to finish, because killing it wastes the spend without saving it."""
    from services.ai import budget as budget_guard

    monkeypatch.setattr("services.database.get_supabase",
                        lambda: (_ for _ in ()).throw(RuntimeError("no db")))
    client = _Scripted([
        call("c1", "brain.search_brain", {}) + usage(400_000),
        say("should never be reached"),
    ])

    with patch.object(engine, "execute_brain_tool", return_value={"matches": []}):
        with budget_guard.limit(0.10) as spend:          # $0.40 of input > cap
            events = await _collect(client)

    assert len(client.requests) == 1                     # round two never ran
    assert events[-1]["type"] == "error"
    assert "$0.40" in events[-1]["content"]              # what it spent
    assert "$0.10" in events[-1]["content"]              # and the ceiling
    assert spend.exceeded is True


def test_a_skill_says_where_its_result_goes_and_the_chat_edits_there():
    """Any skill with an output that changes part of a note works through the note tools: no code per skill."""
    from services.agent import engine
    from services.agent.note_tools import NoteTurn
    t = NoteTurn("n1", [{"id": "000000a1", "type": "paragraph", "text": "x", "depth": 0}], acks=True, version=2,
                 selection={"ids": ["000000a1"]})
    assert "AFTER" in engine._placed("insert_below", t) and "selection" in engine._placed("insert_below", t)
    t.selection = {}
    assert "ask which part" in engine._placed("rewrite_selection", t)
    assert engine._placed("draft_note", t) == "" and engine._placed("insert_below", None) == ""


def test_a_selection_skill_is_listed_for_the_chat_when_a_note_is_open():
    from services.agent import engine
    from services.workspace.skill_run import registry
    reg = registry()
    assert "define-terms" not in engine._skill_catalogue(reg, False, False)
    assert "define-terms" in engine._skill_catalogue(reg, False, True)


def test_a_skill_name_with_a_slip_is_still_found():
    from services.workspace.skill_run import registry
    reg = registry()
    for name in ("define-terms", "Define Terms", "define_terms", "/define-terms"):
        assert reg.get(name) is not None and reg.get(name).name == "define-terms"
    assert reg.get("no-such-skill") is None


def test_a_jobs_page_goes_into_the_open_note_as_one_change():
    import asyncio
    from services.agent import engine
    from services.agent.note_tools import NoteTurn
    t = NoteTurn("n1", [{"id": "000000a1", "type": "paragraph", "text": "mine", "depth": 0}], acks=True, version=2)
    out = asyncio.run(engine._place_job({"html": "<h2>Flashcards</h2><p>Q: what? A: that.</p>"}, t, "u1", "call1"))
    assert out["op"]["action"] == "insert" and out["op"]["after"] == "end"
    assert out["event"]["type"] == "note_op" and out["event"]["id"] == "call1"
    assert asyncio.run(engine._place_job({"html": ""}, t, "u1", "call2")) is None


def test_a_failed_search_is_a_quiet_line_not_an_error():
    from services.agent import engine
    ev = engine._search_failed(RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429}}"))
    assert ev["type"] == "status" and "limit" in ev["content"] and "{" not in ev["content"]
    assert "did not work" in engine._search_failed(RuntimeError("timeout"))["content"]


def test_a_block_id_is_told_from_dates_and_words():
    for said in ("The table is [a0a48e0a]. I need to colour it.", "Block 3f2a9c01-1111-4222-8333-444455556666 next."):
        assert engine.BLOCK_REF.search(said), said
    for said in ("On 20261204 the deadbeef test passed.", "Photosynthesis makes ATP."):
        assert not engine.BLOCK_REF.search(said), said
