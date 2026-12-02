"""What the browser did with a change the chat made to the open note.

The open note lives in the browser's editor, so the chat's changes are applied
there. Until 2026-12-02 the model was told "ok" the moment the server sent a
change, before the editor had it: a change that failed in the browser looked done,
and the ids of the new blocks were never known ("replace ok", nothing changed).

A call now waits here for the browser's answer (POST /notes/{id}/chat/ack):

    ok        applied / written, or not
    error     why not
    landed    ids of the blocks it put in the note
    outline   the note as it is now (the chat's ids stay right within the turn)
    html      what note.read asked for
    data      a job's own report (a chapter's problems, the parts that failed…)

In memory: the API is one process, and the turn waiting is in it.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

_waiting: dict[str, tuple[str, asyncio.Future, asyncio.AbstractEventLoop]] = {}


def open_call(user_id: str) -> str:
    """A ticket the browser answers with. Never the model's own call id: some
    gateways number calls from 0 in every reply."""
    ticket = uuid.uuid4().hex
    loop = asyncio.get_running_loop()
    _waiting[ticket] = (user_id, loop.create_future(), loop)
    return ticket


def answer(ticket: str, user_id: str, payload: dict[str, Any]) -> bool:
    """The browser's answer. False: nobody is waiting (the turn ended, or the
    ticket belongs to someone else). Called from a worker thread or the loop."""
    entry = _waiting.get(ticket)
    if entry is None or entry[0] != user_id:
        return False
    _, fut, loop = entry

    def _set() -> None:
        if not fut.done():
            fut.set_result(payload)

    loop.call_soon_threadsafe(_set)
    return True


async def wait(ticket: str, timeout: float) -> dict[str, Any] | None:
    """The answer, or None when it has not come in time. The ticket is closed
    either way by `close`, not here: a caller waits in slices to say it is alive."""
    entry = _waiting.get(ticket)
    if entry is None:
        return None
    try:
        return await asyncio.wait_for(asyncio.shield(entry[1]), timeout)
    except asyncio.TimeoutError:
        return None


def close(ticket: str) -> None:
    entry = _waiting.pop(ticket, None)
    if entry is not None and not entry[1].done():
        entry[1].cancel()
