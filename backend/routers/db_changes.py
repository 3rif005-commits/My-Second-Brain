"""What the agent changed in database rows, and undo (services/db/changes.py).

GET  /db/changes                   recent change batches, newest first
POST /db/changes/{batch_id}/undo   take a batch back (all or nothing)
"""
from __future__ import annotations

import uuid

import asyncpg
from fastapi import APIRouter, Depends, HTTPException

from routers.notes import get_user_id
from services.db import changes
from services.db.connection import get_conn

router = APIRouter(prefix="/db/changes", tags=["databases"])


@router.get("")
async def list_changes(
    limit: int = 20,
    user_id: str = Depends(get_user_id),
    conn: asyncpg.Connection = Depends(get_conn),
) -> list[dict]:
    return await changes.list_batches(conn, user_id, max(1, min(limit, 100)))


@router.post("/{batch_id}/undo")
async def undo_change(
    batch_id: str,
    user_id: str = Depends(get_user_id),
    conn: asyncpg.Connection = Depends(get_conn),
) -> dict:
    try:
        uuid.UUID(batch_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="batch_id must be a uuid")
    try:
        res = await changes.undo_batch(conn, user_id, batch_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except changes.UndoConflict as e:
        raise HTTPException(status_code=409, detail={"message": str(e), "rows": e.note_ids})
    return {
        "batch_id": res.batch_id,
        "already_undone": res.already_undone,
        "rows_restored": res.rows_restored,
        "rows_trashed": res.rows_trashed,
        "links_changed": res.links_changed,
    }
