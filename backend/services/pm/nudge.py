"""The 9:00 check-in reminder (PLAN.md: bell only; Sunday to Thursday, Algeria time).

Plain code, no AI, so it costs nothing. Once a workday, at or after 9:00 Algeria
time, it runs the project check for each user who has a PM space. If there is
something to ask, it rings the app's bell with how many questions are waiting.
The user then opens the chat and says "check-in".

The backend sleeps when nobody uses it (Render free plan), so the bell rings at
the first tick after 9:00 that the backend is awake, still at most once that day.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import asyncpg

from services.db import notifications
from services.pm import check as pm_check

logger = logging.getLogger(__name__)

ALGIERS = ZoneInfo("Africa/Algiers")
NUDGE_HOUR = 9
LINK = "/brain/chat"


async def run_due(conn: asyncpg.Connection, now: datetime | None = None) -> int:
    """Ring the bell for every user who is due today. Returns how many rang."""
    local = (now or datetime.now(timezone.utc)).astimezone(ALGIERS)
    if local.weekday() in pm_check.WEEKEND or local.hour < NUDGE_HOUR:
        return 0
    today = local.date()
    rang = 0
    users = await conn.fetch(
        "SELECT user_id, layout FROM pm_spaces WHERE last_nudge IS NULL OR last_nudge < $1", today)
    for u in users:
        # Claim the day first, so two workers can never ring twice.
        claimed = await conn.fetchval(
            "UPDATE pm_spaces SET last_nudge = $2 WHERE user_id = $1 "
            "AND (last_nudge IS NULL OR last_nudge < $2) RETURNING user_id",
            u["user_id"], today)
        if claimed is None:
            continue
        try:
            message = await _message(conn, str(u["user_id"]), u["layout"], today)
        except Exception:
            logger.exception("pm nudge: check failed for one user")
            continue
        if message:
            await notifications.create_notification(
                conn, str(u["user_id"]), message=message, link=LINK, source="pm:checkin")
            rang += 1
    return rang


async def _message(conn, user_id: str, layout: dict, today) -> str | None:
    space = await pm_check.load_space(conn, user_id, layout)
    parts = []
    for p in space.get("Projects", []):
        if p.get("Status") not in ("Active", "Proposed"):
            continue
        n = len(pm_check.todays_questions(pm_check.run_check(space, today, project_id=p.id)))
        if n:
            parts.append(f"{p.title}: {n}")
    if not parts:
        return None
    total = sum(int(x.rsplit(": ", 1)[1]) for x in parts)
    return (f"Project check-in: {total} question{'s' if total > 1 else ''} today "
            f"({', '.join(parts)}). Open the chat and say \"check-in\".")
