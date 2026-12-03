"""One case: the real engine and tools, the real editor (frontend/evals), a real model."""
from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import AsyncMock, patch

from evals.note_edit.note import FIXTURES, Note

NOTE_ID = "00000000-0000-4000-8000-00000000lab0"
USER = "lab-user"
PORT = int(os.environ.get("NOTE_LAB_PORT", 8799))
OLD_TOOLS = False


def post(payload: dict) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}", json.dumps(payload).encode(), method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


@dataclass
class Turn:
    said: str = ""
    calls: list = field(default_factory=list)      # (tool, args)
    refused: list = field(default_factory=list)    # (tool, reason)
    rounds: int = 0
    seconds: float = 0.0
    errors: list = field(default_factory=list)


@dataclass
class Run:
    before: Note
    after: Note
    turns: list[Turn]
    states: list[Note] = field(default_factory=list)   # the note after each message

    @property
    def said(self) -> str:
        return self.turns[-1].said

    @property
    def calls(self) -> list:
        return [c for t in self.turns for c in t.calls]


def _patches(provider):
    from services import memory, privacy, skill_store
    from services.agent import engine
    from services.agent import source_tools
    from services.ai import usage
    from services.routing import log as routing_log, policy as routing_policy, switchboard
    from services.workspace import chat, skill_run, units

    async def route(*a, **k):
        return switchboard.Route(slot="fast", provider=provider, decided_by="user", reason="lab")
    return [
        patch.object(chat, "workspace_chunks", lambda *a, **k: ([], {})),
        patch.object(skill_run, "chat_skills", lambda *a, **k: []),
        patch.object(units, "load_rows", lambda *a, **k: []),
        patch.object(source_tools, "roster", lambda *a, **k: ""),
        patch.object(memory, "available", lambda *a, **k: None),
        patch.object(privacy, "fetch_levels", lambda ids, u: {i: {"level": "normal", "title": "Lab"} for i in ids}),
        patch.object(privacy, "filter_rows", lambda rows, *a, **k: rows),
        patch.object(privacy, "check_provider", lambda *a, **k: None),
        patch.object(routing_policy, "load", lambda u: routing_policy.default_policy("")),
        patch.object(routing_log, "record", lambda *a, **k: None),
        patch.object(switchboard, "route", route),
        patch.object(skill_store, "touch", lambda *a, **k: None),
        patch.object(usage, "_write_row", lambda *a, **k: None),
        patch.object(engine, "_fallbacks", lambda *a, **k: []),
        patch.object(engine, "_get_mcp_tools_for_user", AsyncMock(return_value=([], []))),
    ]


async def run_case(case: dict, provider, registry, *, show: bool = False) -> Run:
    from models.agent import AgentRequest, ChatMessage, Mode
    from services.agent import client_calls, engine

    st = post({"cmd": "load", "html": FIXTURES[case.get("note", "os")], "title": "Lab note"})
    before = Note(st["doc"], st.get("title", ""))
    if case.get("select"):
        post({"cmd": "select", **case["select"]})
    history: list[ChatMessage] = []
    receipt = ""
    turns: list[Turn] = []
    states: list[Note] = []
    ps = _patches(provider)
    for p in ps:
        p.start()
    try:
        for message in case["say"]:
            now = post({"cmd": "doc"})
            user = ChatMessage(role="user", content=f"{receipt}\n\n{message}" if receipt else message)
            c = now.get("context") or {}
            extra = {"note_ops_version": 0 if OLD_TOOLS else 2, "note_title": c.get("title") or "",
                     "note_selection": c.get("selection"), "note_changes": c.get("changes") or []}
            request = AgentRequest(messages=[*history, user], query=message, mode=Mode.API, surface="workspace",
                                   current_note_id=NOTE_ID, note_outline=now["outline"], client_acks=True, **extra)
            t = Turn()
            started = time.monotonic()
            actions: list = []
            final = ""
            rounds: set[int] = set()
            last_result = False
            async for ev in engine.run_turn(request, USER, registry):
                kind = ev["type"]
                if kind == "tool_call":
                    t.calls.append((ev["tool"], ev["args"]))
                    if last_result or not t.calls[:-1]:
                        t.rounds += 1
                    last_result = False
                elif kind in ("tool_result", "tool_denied"):
                    last_result = True
                    if kind == "tool_denied":
                        t.refused.append((ev["tool"], ev["reason"]))
                elif kind == "note_op":
                    ticket = ev.get("ack")
                    op = {k: v for k, v in ev.items() if k not in ("type", "ack")}
                    res = await asyncio.to_thread(post, {"cmd": "apply", "op": op})
                    if ticket:
                        client_calls.answer(ticket, USER, res)
                elif kind == "text":
                    t.said += ev["content"]
                elif kind == "retract":
                    t.said = t.said[:len(t.said) - int(ev["chars"])]
                elif kind == "error":
                    t.errors.append(str(ev["content"])[:300])
                elif kind == "turn_actions":
                    actions, final = ev["actions"], ev["final"]
            t.rounds += 1
            t.seconds = time.monotonic() - started
            turns.append(t)
            history += [user, ChatMessage(role="assistant", content=final or t.said or "…")]
            receipt = ("[App note, not the student: your previous reply changed nothing.]" if not actions else
                       "[App note, not the student: your previous reply did: "
                       + "; ".join(a["what"] for a in actions) + ".]")
            s = post({"cmd": "doc"})
            states.append(Note(s["doc"], s.get("title", "")))
    finally:
        for p in ps:
            p.stop()
    return Run(before, states[-1], turns, states)


def provider_named(name: str):
    from services.ai.providers import Provider, _env_providers
    env = _env_providers()
    if name == "qwen":                      # the app's own model: CUSTOM_LLM_* in backend/.env
        p = next((x for x in env if "ai-grid" in (x.base_url or "")), None)
        if p is None:
            raise SystemExit("CUSTOM_LLM_BASE_URL / _API_KEY / _MODEL are not set in backend/.env")
        return p
    if name == "router":                    # the same model through OpenRouter
        p = next(x for x in env if "openrouter" in (x.base_url or ""))
        return Provider("openai_compatible", api_key=p.api_key, base_url=p.base_url,
                        chat_model="qwen/qwen3.8-27b", label="lab", capabilities={"text"})
    if name == "free":
        return next(x for x in env if "openrouter" in (x.base_url or ""))
    if name.startswith(("gemini", "gemma")):           # free tier; each model has its own daily allowance
        p = next(x for x in env if x.provider == "gemini")
        return Provider("openai_compatible", api_key=p.api_key, label="lab", capabilities={"text"},
                        base_url="https://generativelanguage.googleapis.com/v1beta/openai", chat_model=name)
    if name == "haiku":                     # PAID, the user's credit: only when they ask for it
        return next(x for x in env if x.provider == "anthropic")
    if name == "nano":
        p = next(x for x in env if "nebius" in (x.base_url or ""))
        return p
    raise SystemExit(f"no provider {name}")


def registry():
    from services.agent.skills import SkillRegistry
    return SkillRegistry.load([Path(__file__).resolve().parents[2] / "skills"])
