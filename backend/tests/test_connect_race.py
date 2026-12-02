"""Opening a connection to a service that drops some (services/ai/connect.py)."""
import asyncio

import httpcore
import pytest

from services.ai import connect


class _Stream:
    closed = False

    async def aclose(self):
        self.closed = True


class _Inner(httpcore.AsyncNetworkBackend):
    """Each connection as scripted: "drop" never answers, "ok" answers, "refuse" errors."""

    def __init__(self, *script):
        self.script, self.made = list(script), 0

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        what = self.script[min(self.made, len(self.script) - 1)]
        self.made += 1
        if what == "drop":
            await asyncio.sleep(timeout)
            raise httpcore.ConnectTimeout()
        if what == "refuse":
            raise httpcore.ConnectError("refused")
        return _Stream()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(connect, "STAGGER", 0.05)


@pytest.mark.asyncio
async def test_a_dropped_connection_costs_one_step_not_the_whole_wait():
    inner = _Inner("drop", "drop", "ok")
    start = asyncio.get_running_loop().time()
    s = await connect.RacingBackend(inner).connect_tcp("api.example.test", 443, timeout=5)
    assert isinstance(s, _Stream) and inner.made == 3
    assert asyncio.get_running_loop().time() - start < 1


@pytest.mark.asyncio
async def test_a_good_connection_makes_no_second_one():
    inner = _Inner("ok")
    await connect.RacingBackend(inner).connect_tcp("api.example.test", 443, timeout=5)
    assert inner.made == 1


@pytest.mark.asyncio
async def test_all_dropped_is_a_timeout_and_no_more_than_four_tries():
    inner = _Inner("drop")
    with pytest.raises(httpcore.ConnectTimeout):
        await connect.RacingBackend(inner).connect_tcp("api.example.test", 443, timeout=0.8)
    assert 2 <= inner.made <= connect.TRIES


@pytest.mark.asyncio
async def test_refused_is_told_at_once_and_this_machine_is_never_raced():
    with pytest.raises(httpcore.ConnectError):
        await connect.RacingBackend(_Inner("refuse")).connect_tcp("api.example.test", 443, timeout=5)
    inner = _Inner("drop")
    with pytest.raises(httpcore.ConnectTimeout):
        await connect.RacingBackend(inner).connect_tcp("localhost", 8080, timeout=0.2)
    assert inner.made == 1


def test_the_transport_uses_it():
    t = connect.racing_transport()
    assert isinstance(t._pool._network_backend, connect.RacingBackend)
