"""Opening a connection to an AI service that drops some of them.

AI Grid leaves three new connections in four unanswered from the free server (live
2026-12-02): each message waited 5 to 16 seconds before its first word. A dropped one
never answers and a good one answers in well under a second, so waiting does not help
and another try does: one more is started every second, and the first to answer is used.
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpcore
import httpx

#: One more try every so many seconds, up to this many.
STAGGER = 1.0
TRIES = 4
_LOCAL = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class RacingBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, inner: httpcore.AsyncNetworkBackend) -> None:
        self._inner = inner

    async def connect_unix_socket(self, *a: Any, **kw: Any):
        return await self._inner.connect_unix_socket(*a, **kw)

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)

    async def connect_tcp(self, host: str, port: int, timeout: float | None = None,
                          local_address: str | None = None, socket_options: Any = None):
        def attempt(left: float | None):
            return self._inner.connect_tcp(host, port, timeout=left, local_address=local_address,
                                           socket_options=socket_options)
        if host in _LOCAL or timeout is None:
            return await attempt(timeout)

        loop = asyncio.get_running_loop()
        started = loop.time()
        running: set[asyncio.Task] = set()
        made, last = 0, None
        try:
            while True:
                left = timeout - (loop.time() - started)
                if made < TRIES and left > 0.5 and made <= (loop.time() - started) / STAGGER:
                    running.add(asyncio.ensure_future(attempt(left)))
                    made += 1
                if not running:
                    if made < TRIES and left > 0.5 and not isinstance(last, httpcore.ConnectError):
                        await asyncio.sleep(min(STAGGER, left))
                        continue
                    raise last or httpcore.ConnectTimeout()
                done, running = await asyncio.wait(running, timeout=STAGGER,
                                                   return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    if t.exception() is None:
                        running |= done - {t}
                        return t.result()
                    last = t.exception()
        finally:
            for t in running:
                t.add_done_callback(_drop)
                t.cancel()


def _drop(t: asyncio.Task) -> None:
    """A try that answered after the one in use: closed, not left open."""
    if t.cancelled() or t.exception() is not None:
        return
    asyncio.ensure_future(t.result().aclose())


def racing_transport(**kw: Any) -> httpx.AsyncHTTPTransport:
    """httpx's own transport, opening its connections this way. Best-effort: a version
    of httpx without that place keeps its plain way of connecting."""
    transport = httpx.AsyncHTTPTransport(**kw)
    pool = getattr(transport, "_pool", None)
    inner = getattr(pool, "_network_backend", None)
    if isinstance(inner, httpcore.AsyncNetworkBackend):
        pool._network_backend = RacingBackend(inner)
    return transport
