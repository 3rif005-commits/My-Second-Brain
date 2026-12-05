"""Change log + undo for database rows (PM agent plan, step 0: docs/pm-agent/PLAN.md).

The agent changes records by itself and tells the user after. That is only safe
if every change can be seen and taken back exactly. Migration 038 adds triggers
that copy each changed row's old and new typed values into `db_change_log`,
but only while a *batch* is open. A batch is opened by `open_batch` inside the
writer's transaction, with three transaction-local settings:

    app.change_batch  one uuid per agent turn (or per tool call)
    app.change_actor  'agent' (default), 'automation', ...
    app.change_why    one short line saying why

Triggers, not Python, do the copying. One write can move other rows in the
same transaction (dependency date shifts, automations), and the trigger sees
all of them.

Undo (`undo_batch`) puts back the typed values each touched row had before the
batch, re-adds or removes relation links, sends rows the batch created to the
trash (the app's normal soft delete), then recalculates formulas and rollups.
It is all-or-nothing. If any touched row changed after the batch (for example
the user edited it by hand), nothing is undone, and the conflict names the
rows. Undo never overwrites a later edit.

The batch for the current agent turn lives in a ContextVar (`current_batch`).
The engine sets it once per turn, and any writer that sees it calls
`open_batch` on its connection.
"""
from __future__ import annotations

import contextvars
import uuid
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from services.db import recompute


@dataclass(frozen=True)
class Batch:
    id: str
    actor: str = "agent"
    why: str = ""


#: the batch the current agent turn writes into; None = don't log
current_batch: contextvars.ContextVar[Batch | None] = contextvars.ContextVar(
    "db_change_batch", default=None
)


def new_batch(actor: str = "agent", why: str = "") -> Batch:
    return Batch(id=str(uuid.uuid4()), actor=actor, why=why[:300])


async def open_batch(conn: asyncpg.Connection, batch: Batch | None = None) -> Batch | None:
    """Mark the CURRENT transaction as part of `batch` (default: the turn's
    batch). Must be called inside `conn.transaction()`: the settings are
    transaction-local, so they vanish at commit or rollback and can never leak
    to the next user of a pooled connection. Returns the batch used, or None
    when there is none (then nothing is logged)."""
    batch = batch or current_batch.get()
    if batch is None:
        return None
    await conn.execute(
        "SELECT set_config('app.change_batch', $1, true),"
        "       set_config('app.change_actor', $2, true),"
        "       set_config('app.change_why',   $3, true)",
        batch.id, batch.actor, batch.why,
    )
    return batch


class UndoConflict(Exception):
    """Some rows changed after the batch; undoing would overwrite that."""

    def __init__(self, note_ids: list[str]):
        self.note_ids = note_ids
        super().__init__(
            f"{len(note_ids)} row(s) changed after this batch; undo would overwrite that, "
            "so nothing was undone"
        )


@dataclass
class UndoResult:
    batch_id: str
    rows_restored: list[str] = field(default_factory=list)
    rows_trashed: list[str] = field(default_factory=list)
    links_changed: int = 0
    already_undone: bool = False


async def list_batches(conn: asyncpg.Connection, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """Most recent batches first: what changed, why, when, and whether it was undone."""
    rows = await conn.fetch(
        """
        SELECT batch_id, min(actor) AS actor, min(why) AS why,
               min(created_at) AS at, count(*) AS changes,
               count(DISTINCT note_id) AS rows_touched,
               bool_and(undone_at IS NOT NULL) AS undone
        FROM db_change_log WHERE user_id = $1
        GROUP BY batch_id ORDER BY min(created_at) DESC LIMIT $2
        """,
        user_id, limit,
    )
    return [
        {"batch_id": str(r["batch_id"]), "actor": r["actor"], "why": r["why"],
         "at": r["at"].isoformat(), "changes": r["changes"],
         "rows_touched": r["rows_touched"], "undone": r["undone"]}
        for r in rows
    ]


async def undo_batch(conn: asyncpg.Connection, user_id: str, batch_id: str) -> UndoResult:
    """Take back everything batch `batch_id` changed, or nothing (see module doc)."""
    result = UndoResult(batch_id=batch_id)
    async with conn.transaction():
        entries = await conn.fetch(
            "SELECT id, kind, op, note_id, data_source_id, old, new, undone_at "
            "FROM db_change_log WHERE user_id = $1 AND batch_id = $2 ORDER BY id FOR UPDATE",
            user_id, batch_id,
        )
        if not entries:
            raise LookupError(f"no changes found for batch {batch_id}")
        if all(e["undone_at"] is not None for e in entries):
            result.already_undone = True
            return result

        props = [e for e in entries if e["kind"] == "props"]
        links = [e for e in entries if e["kind"] == "link"]

        # Per row: the state before its FIRST change, and after its LAST one.
        first: dict[str, asyncpg.Record] = {}
        last: dict[str, asyncpg.Record] = {}
        for e in props:
            key = str(e["note_id"])
            first.setdefault(key, e)
            last[key] = e

        # Conflict check first: nothing is touched until every row is still
        # exactly what the batch left behind.
        conflicts: list[str] = []
        current: dict[str, Any] = {}
        for key, e in last.items():
            row = await conn.fetchrow(
                "SELECT properties FROM db_row_props WHERE note_id = $1 AND user_id = $2",
                key, user_id,
            )
            now_props = row["properties"] if row else None
            current[key] = now_props
            if now_props != e["new"]:
                conflicts.append(key)
        for e in links:
            link = e["new"] if e["op"] == "INSERT" else e["old"]
            exists = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM db_relation_links WHERE id = $1 AND user_id = $2)",
                link["id"], user_id,
            )
            if e["op"] == "INSERT" and not exists:
                conflicts.append(str(e["note_id"]))
        if conflicts:
            raise UndoConflict(sorted(set(conflicts)))

        # Links: newest first, so a link added then removed comes back right.
        for e in reversed(links):
            if e["op"] == "INSERT":
                await conn.execute(
                    "DELETE FROM db_relation_links WHERE id = $1 AND user_id = $2",
                    e["new"]["id"], user_id,
                )
            elif e["op"] == "DELETE":
                o = e["old"]
                await conn.execute(
                    "INSERT INTO db_relation_links (id, user_id, relation_id, from_row_id, to_row_id, position, created_at) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (id) DO NOTHING",
                    o["id"], user_id, o["relation_id"], o["from_row_id"], o["to_row_id"],
                    o["position"], o["created_at"],
                )
            else:  # UPDATE (position only, in practice)
                await conn.execute(
                    "UPDATE db_relation_links SET position = $1 WHERE id = $2 AND user_id = $3",
                    e["old"]["position"], e["old"]["id"], user_id,
                )
            result.links_changed += 1

        touched_sources: dict[str, str] = {}
        for key, e in first.items():
            ds = str(e["data_source_id"])
            if e["op"] == "INSERT":
                # The batch created this row: undo = trash it (the app's normal
                # soft delete; it can still be restored from the trash).
                await conn.execute(
                    "UPDATE notes SET deleted_at = now() WHERE id = $1 AND user_id = $2",
                    key, user_id,
                )
                result.rows_trashed.append(key)
                continue
            await conn.execute(
                "UPDATE db_row_props SET properties = $1, updated_at = now() "
                "WHERE note_id = $2 AND user_id = $3",
                e["old"], key, user_id,
            )
            await _sync_title(conn, user_id, ds, key, e["old"])
            result.rows_restored.append(key)
            touched_sources[key] = ds

        for key, ds in touched_sources.items():
            await recompute.recompute_row(conn, user_id, ds, key)

        await conn.execute(
            "UPDATE db_change_log SET undone_at = now() WHERE user_id = $1 AND batch_id = $2",
            user_id, batch_id,
        )
    return result


async def _sync_title(conn: asyncpg.Connection, user_id: str, data_source_id: str,
                      note_id: str, properties: dict[str, Any] | None) -> None:
    """A row's name lives in its title property AND in notes.title. Keep them
    equal after a restore, the same way rows.update_row_property_core does."""
    key = await conn.fetchval(
        "SELECT key FROM db_properties WHERE data_source_id = $1 AND user_id = $2 AND type = 'title'",
        data_source_id, user_id,
    )
    if key is None:
        return
    title = ((properties or {}).get(key) or {}).get("title") or "Untitled"
    await conn.execute(
        "UPDATE notes SET title = $1, updated_at = now() WHERE id = $2 AND user_id = $3",
        title, note_id, user_id,
    )
