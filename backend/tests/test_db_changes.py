"""Change log + undo for database rows (services/db/changes.py, migration 038).

Runs against the local pgtest harness (`./scripts/pgtest/up.sh`, migrations up
to 038 applied), inside the always-rolled-back `db_conn` transaction.

Test-only detail: in production each tool call has its own transaction, so the
batch settings end at commit. Here everything shares ONE outer transaction, so
`_close_batch` clears them by hand before a step that must not be logged.
"""
from __future__ import annotations

import pytest

from services.agent.brain_tools import execute_brain_tool
from services.db import changes
from tests.test_brain_tools_db import (  # noqa: F401  (fixture re-export)
    _insert_property,
    _make_data_source,
    _make_row,
    patched_pool,
)

pytestmark = pytest.mark.asyncio


async def _close_batch(conn) -> None:
    await conn.execute("SELECT set_config('app.change_batch', '', true)")


async def _setup(conn, user):
    ds = await _make_data_source(conn, user)
    await _insert_property(conn, user, ds, "name", "Name", "title")
    await _insert_property(conn, user, ds, "status", "Status", "rich_text")
    row = await _make_row(conn, user, ds, title="Old name", properties={
        "name": {"type": "title", "title": "Old name"},
        "status": {"type": "rich_text", "rich_text": "todo"},
    })
    return ds, row


async def _props(conn, row):
    return await conn.fetchval("SELECT properties FROM db_row_props WHERE note_id = $1", row)


async def _run_in_batch(batch, coro_fn):
    token = changes.current_batch.set(batch)
    try:
        return await coro_fn()
    finally:
        changes.current_batch.reset(token)


async def test_no_batch_means_nothing_is_logged(patched_pool, db_conn, test_user):
    ds, row = await _setup(db_conn, test_user)
    await execute_brain_tool("brain.update_row", args={
        "data_source_id": ds, "note_id": row, "property_key": "status", "value": "done"},
        user_id=test_user)
    n = await db_conn.fetchval("SELECT count(*) FROM db_change_log WHERE user_id = $1", test_user)
    assert n == 0


async def test_agent_update_is_logged_and_undo_restores_it_exactly(patched_pool, db_conn, test_user):
    ds, row = await _setup(db_conn, test_user)
    before = await _props(db_conn, row)
    batch = changes.new_batch(why="check-in: user said it's done")

    async def work():
        await execute_brain_tool("brain.update_row", args={
            "data_source_id": ds, "note_id": row, "property_key": "status", "value": "done"},
            user_id=test_user)
        await execute_brain_tool("brain.update_row", args={
            "data_source_id": ds, "note_id": row, "property_key": "name", "value": "New name"},
            user_id=test_user)

    await _run_in_batch(batch, work)
    await _close_batch(db_conn)

    log = await db_conn.fetch(
        "SELECT op, why, actor FROM db_change_log WHERE batch_id = $1 ORDER BY id", batch.id)
    assert [r["op"] for r in log] == ["UPDATE", "UPDATE"]
    assert log[0]["why"] == "check-in: user said it's done" and log[0]["actor"] == "agent"
    assert await db_conn.fetchval("SELECT title FROM notes WHERE id = $1", row) == "New name"

    res = await changes.undo_batch(db_conn, test_user, batch.id)
    assert res.rows_restored == [row]
    assert await _props(db_conn, row) == before
    assert await db_conn.fetchval("SELECT title FROM notes WHERE id = $1", row) == "Old name"

    again = await changes.undo_batch(db_conn, test_user, batch.id)
    assert again.already_undone


async def test_undo_of_a_created_row_sends_it_to_the_trash(patched_pool, db_conn, test_user):
    ds, _ = await _setup(db_conn, test_user)
    batch = changes.new_batch(why="kick-off")
    created = await _run_in_batch(batch, lambda: execute_brain_tool(
        "brain.create_row", args={"data_source_id": ds, "properties": {"name": "Task A"}},
        user_id=test_user))
    await _close_batch(db_conn)
    new_id = created["id"]

    res = await changes.undo_batch(db_conn, test_user, batch.id)
    assert res.rows_trashed == [new_id]
    assert await db_conn.fetchval("SELECT deleted_at IS NOT NULL FROM notes WHERE id = $1", new_id)


async def test_undo_refuses_when_the_user_changed_the_row_after(patched_pool, db_conn, test_user):
    ds, row = await _setup(db_conn, test_user)
    batch = changes.new_batch()
    await _run_in_batch(batch, lambda: execute_brain_tool("brain.update_row", args={
        "data_source_id": ds, "note_id": row, "property_key": "status", "value": "done"},
        user_id=test_user))
    await _close_batch(db_conn)

    # The user edits the same row by hand afterwards (no batch -> not logged).
    await execute_brain_tool("brain.update_row", args={
        "data_source_id": ds, "note_id": row, "property_key": "status", "value": "blocked"},
        user_id=test_user)
    after_user_edit = await _props(db_conn, row)

    with pytest.raises(changes.UndoConflict) as exc:
        await changes.undo_batch(db_conn, test_user, batch.id)
    assert exc.value.note_ids == [row]
    assert await _props(db_conn, row) == after_user_edit  # nothing was overwritten


async def test_list_batches_shows_newest_first(patched_pool, db_conn, test_user):
    ds, row = await _setup(db_conn, test_user)
    for why in ("first", "second"):
        b = changes.new_batch(why=why)
        await _run_in_batch(b, lambda: execute_brain_tool("brain.update_row", args={
            "data_source_id": ds, "note_id": row, "property_key": "status", "value": why},
            user_id=test_user))
        await _close_batch(db_conn)
    listed = await changes.list_batches(db_conn, test_user)
    assert [b["why"] for b in listed][:2] in (["second", "first"], ["first", "second"])
    assert all(b["rows_touched"] == 1 and not b["undone"] for b in listed)


async def test_unknown_batch_is_a_lookup_error(db_conn, test_user):
    with pytest.raises(LookupError):
        await changes.undo_batch(db_conn, test_user, "00000000-0000-4000-8000-000000000000")


# ---- the HTTP endpoints (routers/db_changes.py) ----

from tests.test_databases_router import client  # noqa: E402,F401  (fixture re-export)


async def test_http_list_and_undo(client, patched_pool, db_conn, test_user):
    ds, row = await _setup(db_conn, test_user)
    before = await _props(db_conn, row)
    batch = changes.new_batch(why="from the chat")
    await _run_in_batch(batch, lambda: execute_brain_tool("brain.update_row", args={
        "data_source_id": ds, "note_id": row, "property_key": "status", "value": "done"},
        user_id=test_user))
    await _close_batch(db_conn)

    listed = (await client.get("/db/changes")).json()
    assert listed[0]["batch_id"] == batch.id and listed[0]["why"] == "from the chat"

    res = await client.post(f"/db/changes/{batch.id}/undo")
    assert res.status_code == 200 and res.json()["rows_restored"] == [row]
    assert await _props(db_conn, row) == before

    assert (await client.post("/db/changes/not-a-uuid/undo")).status_code == 422
    missing = "00000000-0000-4000-8000-000000000000"
    assert (await client.post(f"/db/changes/{missing}/undo")).status_code == 404


async def test_http_undo_conflict_is_409(client, patched_pool, db_conn, test_user):
    ds, row = await _setup(db_conn, test_user)
    batch = changes.new_batch()
    await _run_in_batch(batch, lambda: execute_brain_tool("brain.update_row", args={
        "data_source_id": ds, "note_id": row, "property_key": "status", "value": "done"},
        user_id=test_user))
    await _close_batch(db_conn)
    await execute_brain_tool("brain.update_row", args={
        "data_source_id": ds, "note_id": row, "property_key": "status", "value": "later"},
        user_id=test_user)
    res = await client.post(f"/db/changes/{batch.id}/undo")
    assert res.status_code == 409 and res.json()["detail"]["rows"] == [row]
