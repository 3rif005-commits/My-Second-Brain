"""POST /agent — SSE-streaming endpoint that runs the Agent Engine.

Replaces the old POST /chat endpoint. Saves the assistant message to
chat_threads on completion.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, Header
from fastapi.responses import StreamingResponse

from models.agent import AgentRequest, Mode
from routers.ingest import get_user_id  # JWT helper, already exists
from services.agent.engine import run_interactive_turn, run_turn
from services.agent.skills import SkillRegistry
from services.database import get_supabase

router = APIRouter(prefix="/agent", tags=["agent"])


_BUNDLED_SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"


def _get_registry() -> SkillRegistry:
    """Built-ins, then this request's user's own skills (get_user_id set the
    user; services/skill_store.py)."""
    from services.skill_store import user_skills_dir
    return SkillRegistry.load([_BUNDLED_SKILLS_DIR, user_skills_dir()])


@router.post("")
async def agent_endpoint(
    body: AgentRequest,
    authorization: str = Header(),
):
    user_id = get_user_id(authorization)
    registry = _get_registry()

    # A diagram's or a page block's "Ask AI": the block author, no tools, no
    # thread. It went through the chat turn (skills, web search, a thread per
    # request) — live 2026-11-28 Qwen searched the web to check a PLA diagram,
    # and each extra round was another call that could fail.
    if body.surface == "interactive":
        async def block_stream():
            async for ev in run_interactive_turn(body, user_id=user_id, skill_registry=registry):
                yield "data: " + json.dumps(ev) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(block_stream(), media_type="text/event-stream")

    thread_id = body.thread_id or str(uuid.uuid4())
    # Append user message to thread (or create thread). A replay of the same
    # question — an approval, a privacy choice, "Ask again on", a request carrying
    # on past one message's limit — is already there.
    replay = bool(body.approvals or body.release or body.withheld_ok or body.override_of
                  or body.continues or body.retry)
    if not (replay and body.thread_id):
        thread_id = _append_user_message_to_thread(thread_id, user_id, body) or thread_id
        body.thread_id = thread_id      # the engine logs the route against it

    if body.job and body.surface == "workspace" and body.current_note_id:
        return StreamingResponse(_alive(_job_stream(body, user_id, thread_id)),
                                 media_type="text/event-stream")

    async def stream():
        kept = _Kept()
        try:
            async for ev in run_turn(body, user_id=user_id, skill_registry=registry):
                # Override thread_id with our own so the row matches the SSE
                if ev.get("type") == "done":
                    ev = {**ev, "thread_id": thread_id}
                kept.see(ev)
                yield "data: " + json.dumps(ev) + "\n\n"
        except asyncio.CancelledError:
            # Stopped by the student, or the page went away: the thread keeps what was said.
            kept.error = kept.error or "stopped"
            asyncio.get_running_loop().run_in_executor(None, kept.save, thread_id)
            raise
        except Exception as e:                          # noqa: BLE001
            # A bug in the turn used to end the stream with nothing said.
            logger.exception("chat turn failed")
            ev = {"type": "error", "content": f"Something went wrong on the server: "
                                              f"{str(e)[:200] or type(e).__name__}"}
            kept.see(ev)
            yield "data: " + json.dumps(ev) + "\n\n"
            yield "data: " + json.dumps({"type": "done", "thread_id": thread_id}) + "\n\n"
        # Persist assistant message after stream completes
        await asyncio.to_thread(kept.save, thread_id)
        yield "data: [DONE]\n\n"

    return StreamingResponse(_alive(stream()), media_type="text/event-stream")


logger = logging.getLogger(__name__)

#: Seconds without an event before a sign of life is sent: a chapter takes a minute or
#: two to write and a thinking model is quiet for one, and a silent stream gets cut.
PING_SECONDS = 8


async def _alive(source):
    """`source`, with a ping whenever it has been quiet. The source runs in ONE task
    (the turn's privacy scope is a context variable), and is stopped when the reader
    goes away."""
    queue: asyncio.Queue = asyncio.Queue()
    end = object()

    async def pump():
        try:
            async for item in source:
                await queue.put(item)
        finally:
            await queue.put(end)

    task = asyncio.create_task(pump())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), PING_SECONDS)
            except asyncio.TimeoutError:
                yield "data: " + json.dumps({"type": "ping"}) + "\n\n"
                continue
            if item is end:
                break
            yield item
    finally:
        task.cancel()


class _Kept:
    """What the thread keeps of a turn: the words the student is left seeing, the steps
    between them, where it ran, what it really did."""

    def __init__(self) -> None:
        self.parts: list[dict] = []          # {"t": text} | {"tool": …, "summary"/"denied": …}
        self.route: dict | None = None
        self.actions: dict | None = None
        self.error = ""

    def see(self, ev: dict) -> None:
        kind = ev.get("type")
        if kind == "text":
            if self.parts and "t" in self.parts[-1]:
                self.parts[-1]["t"] += ev["content"]
            else:
                self.parts.append({"t": ev["content"]})
        elif kind == "retract":
            # A reply the engine took back (it claimed what it hadn't done, or was cut
            # off): the thread keeps what the student is left seeing.
            n = int(ev.get("chars") or 0)
            for part in reversed(self.parts):
                if n <= 0:
                    break
                if "t" in part:
                    drop = min(n, len(part["t"]))
                    part["t"] = part["t"][:len(part["t"]) - drop]
                    n -= drop
        elif kind == "tool_call":
            self.parts.append({"tool": ev.get("tool"), "id": ev.get("id")})
        elif kind in ("tool_result", "tool_denied"):
            for part in reversed(self.parts):
                if part.get("id") == ev.get("id") and "tool" in part:
                    part["summary" if kind == "tool_result" else "denied"] = str(
                        ev.get("summary") or ev.get("reason") or "")[:200]
                    break
        elif kind == "route":
            self.route = ev
        elif kind == "model" and self.route is not None:
            self.route = {**self.route, "provider": ev.get("provider"), "model": ev.get("model")}
        elif kind == "turn_actions":
            self.actions = ev
        elif kind == "error":
            self.error = str(ev.get("content") or "")

    def text(self) -> str:
        said = "\n\n".join(p["t"].strip() for p in self.parts if p.get("t", "").strip())
        if not said and self.error:
            # Never a question with nothing under it.
            said = f"(No answer: {self.error[:300]})"
        return said

    def save(self, thread_id: str) -> None:
        steps = [p for p in self.parts if "tool" in p or p.get("t", "").strip()]
        _append_assistant_message_to_thread(
            thread_id, self.text(), route=self.route, actions=self.actions,
            steps=[{k: v for k, v in p.items() if k != "id"} for p in steps][:80]
            if any("tool" in p for p in steps) else None)


async def _job_stream(body: AgentRequest, user_id: str, thread_id: str):
    """`/name` in the workspace AI panel: the job runs directly — no model turn
    decides anything — and its result arrives as a card. The thread records
    that it ran (the result itself is not stored; it lives in the note once
    inserted)."""
    from services.workspace.chat import run_skill_in_chat, summarize_result
    said = ""
    plan = await asyncio.to_thread(_standing_plan, body, user_id)
    if plan:
        # The guide's plan is being written from: the job never replaces it unasked.
        yield "data: " + json.dumps({"type": "text", "content": plan["text"]}) + "\n\n"
        yield "data: " + json.dumps({"type": "suggestions", "items": plan["items"]}) + "\n\n"
        await asyncio.to_thread(_append_assistant_message_to_thread, thread_id, plan["text"])
        yield "data: " + json.dumps({"type": "done", "thread_id": thread_id}) + "\n\n"
        yield "data: [DONE]\n\n"
        return
    async for ev in run_skill_in_chat(body.current_note_id, user_id, body.job, body.focus):
        if ev.get("type") == "result":
            said = f"{ev.get('title', body.job)} ready — {summarize_result(ev)}."
        elif ev.get("type") == "error":
            said = f"{body.job} could not run: {ev.get('content', '')}"
        yield "data: " + json.dumps(ev) + "\n\n"
    _append_assistant_message_to_thread(thread_id, said or f"{body.job} finished.")
    items = await asyncio.to_thread(_plan_suggestions, body.current_note_id, user_id)
    if items:
        yield "data: " + json.dumps({"type": "suggestions", "items": items}) + "\n\n"
    yield "data: " + json.dumps({"type": "done", "thread_id": thread_id}) + "\n\n"
    yield "data: [DONE]\n\n"


def _plan(note_id: str | None, user_id: str):
    """(guide, worksheet): the open note's plan, as the chat's tools see it."""
    from services.agent import note_tools
    try:
        from services.workspace import units
        rows = units.load_rows(note_id, user_id)
    except Exception:                                   # noqa: BLE001 (no table, offline)
        return None, None
    if not any(r.get("parent_key") == "" for r in rows):
        return None, None
    if any(r.get("skill") == "study-guide" for r in rows):
        return note_tools.GuideTurn(note_id, rows), None
    return None, note_tools.WorksheetTurn(note_id, rows)


def _plan_suggestions(note_id: str | None, user_id: str) -> list[dict]:
    from services.agent import note_tools
    return note_tools.units_suggestions(*_plan(note_id, user_id))


#: "/study-guide again …": a new plan, asked for in words.
_AGAIN = ("again", "new", "replan", "re-plan", "restart")


def _standing_plan(body: AgentRequest, user_id: str) -> dict | None:
    """`/study-guide` on a note whose guide is being written (a chapter written, its
    heading still bound): say so and offer both, instead of throwing the plan away
    (live 2026-12-02). "/study-guide again" plans anew."""
    if body.job != "study-guide":
        return None
    words = (body.focus or "").strip().split()
    if words and words[0].lower().strip(":,.") in _AGAIN:
        body.focus = " ".join(words[1:])
        return None
    guide, _ = _plan(body.current_note_id, user_id)
    written = [c for c in guide.chapters() if c.get("state") != "planned"] if guide else []
    if not written:
        return None
    total = len(guide.chapters())
    text = (f"This note already has a study guide: {total} chapters planned, {len(written)} written. "
            "I left it as it is. I can go on with it, or plan it again from the start (the written "
            "text stays in the note; the plan is replaced).")
    from services.agent import note_tools
    items = [i for i in note_tools.units_suggestions(guide, None) if "send" in i]
    items.append({"label": "Plan it again", "send": f"/study-guide again {body.focus}".strip()})
    return {"text": text, "items": items}


def _append_user_message_to_thread(
    thread_id: str, user_id: str, body: AgentRequest
) -> str:
    """Either update an existing thread's messages or create a new one.
    Returns the thread's id: a fresh one when the id the client sent belongs
    to someone else. The AI panel keeps its chat tabs in the browser, so after
    signing in to another account it sent that account's thread id; this
    user's lookup found nothing, the insert hit the taken primary key, and
    every message failed with a 500 (live, 2026-10-28). Another user's thread
    is never written to."""
    supabase = get_supabase()
    _res = (
        supabase.table("chat_threads")
        .select("id, messages")
        .eq("id", thread_id)
        .eq("user_id", user_id)
        .maybe_single()
        .execute()
    )
    existing = _res.data if _res is not None else None
    new_message = {"role": "user", "content": body.query}
    if existing:
        messages = existing["messages"] + [new_message]
        supabase.table("chat_threads").update({"messages": messages}).eq(
            "id", thread_id
        ).execute()
        return thread_id
    taken = (supabase.table("chat_threads").select("id").eq("id", thread_id)
             .execute().data)
    if taken:
        thread_id = str(uuid.uuid4())
    supabase.table("chat_threads").insert({
        "id": thread_id,
        "user_id": user_id,
        "messages": [new_message],
        "model_mode": body.mode.value,
        "title": body.query[:60],  # placeholder; replaced after first reply
    }).execute()
    return thread_id


#: What the thread keeps of a route event: enough to redraw the badge.
_ROUTE_KEPT = ("decision_id", "slot", "provider", "model", "decided_by",
               "reason", "on_device")


def _append_assistant_message_to_thread(thread_id: str, content: str,
                                        route: dict | None = None,
                                        actions: dict | None = None,
                                        steps: list[dict] | None = None) -> None:
    if not content:
        return
    supabase = get_supabase()
    _res = (
        supabase.table("chat_threads")
        .select("id, messages, title")
        .eq("id", thread_id)
        .maybe_single()
        .execute()
    )
    existing = _res.data if _res is not None else None
    if not existing:
        return
    message: dict = {"role": "assistant", "content": content}
    if route:
        # `private`: written from private notes — a later cloud turn gets a
        # placeholder instead of this text (engine._history).
        message["private"] = bool(route.get("private_used"))
        message["route"] = {k: route.get(k) for k in _ROUTE_KEPT}
    if actions is not None:
        # What the reply really did (engine.TurnRecord): replayed in the history the
        # next turn reads, so the model sees outcomes, not its own claims.
        message["actions"] = [{"id": a.get("id"), "what": a.get("what")}
                              for a in actions.get("actions") or []][:40]
        message["changed"] = bool(actions.get("changed"))
        if actions.get("final"):
            # The reply without the narration between its steps: what the next turn reads.
            message["final"] = actions["final"]
    if steps:
        message["steps"] = steps
    messages = existing["messages"] + [message]
    update: dict = {"messages": messages}
    # First assistant reply → set a short auto-title if the title was the
    # truncated user query.
    if existing["title"] and len(existing["messages"]) == 1:
        first_user = existing["messages"][0]["content"]
        if existing["title"] == first_user[:60]:
            update["title"] = _auto_title(first_user)
    supabase.table("chat_threads").update(update).eq("id", thread_id).execute()


def _auto_title(first_user_msg: str) -> str:
    """Fast deterministic title from the first user message.

    Phase 1: take the first sentence (or ≤6 words). A small-LLM title is a
    nice-to-have in Phase 2.
    """
    head = first_user_msg.strip().split(".")[0]
    words = head.split()
    return " ".join(words[:6]) + ("…" if len(words) > 6 else "")
