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
from services.pm import phases as ph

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
    """One line per live project: in Execution, how many questions the check has;
    in the other phases, the step that waits for the user (docs/pm-agent/AGENTS.md)."""
    space = await pm_check.load_space(conn, user_id, layout)
    parts, total = [], 0
    for p in space.get("Projects", []):
        if p.get("Status") not in ("Active", "Proposed"):
            continue
        phase = ph.project_phase(p)
        if phase == "Execute":
            n = len(pm_check.todays_questions(pm_check.run_check(space, today, project_id=p.id)))
            if n:
                parts.append(f"{p.title}: {n} question{'s' if n > 1 else ''}")
                total += n
            continue
        w = ph.where(ph.View(space, p, today))
        step = w.get("next_step")
        if step:
            what = "ready for your OK" if step["state"] == "ready" else "needs you"
            parts.append(f"{p.title}: {ph.OUTPUT[phase]} step {step['n']} of {step['of']} "
                         f"({step['title']}) {what}")
        elif w["gate"]["ready"]:
            parts.append(f"{p.title}: the {ph.OUTPUT[phase]} is ready for your approval")
        else:
            continue
        total += 1
    if not parts:
        return None
    return (f"Project check-in ({total}): " + "; ".join(parts)
            + ". Open the chat and say \"check-in\".")
