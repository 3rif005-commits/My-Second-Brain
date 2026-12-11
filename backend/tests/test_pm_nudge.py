"""The 9:00 check-in bell (services/pm/nudge.py), on the local pgtest harness."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from services.db import rows
from services.pm import nudge, setup

pytestmark = pytest.mark.asyncio

# Algeria is UTC+1 all year.
SUNDAY_0930 = datetime(2026, 12, 6, 8, 30, tzinfo=timezone.utc)
SUNDAY_0800 = datetime(2026, 12, 6, 7, 0, tzinfo=timezone.utc)
FRIDAY_1000 = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)


async def _space_with_a_question(conn, user, phase="Execute"):
    layout = await setup.ensure_space(conn, user)
    p = layout["Projects"]
    project = await rows.create_row_core(conn, user, p["data_source_id"], title="Leak PoC", properties={
        p["keys"]["Name"]: {"type": "title", "title": "Leak PoC"},
        p["keys"]["Phase"]: {"type": "select", "select": phase},
        p["keys"]["Status"]: {"type": "select", "select": p["options"]["Status"]["Active"]}})
    return project


async def _bells(conn, user):
    return await conn.fetch("SELECT message, link FROM db_notifications WHERE user_id = $1", user)


async def test_rings_once_on_a_workday_after_nine(db_conn, test_user):
    await _space_with_a_question(db_conn, test_user)
    assert await nudge.run_due(db_conn, SUNDAY_0930) == 1
    bells = await _bells(db_conn, test_user)
    assert len(bells) == 1 and "Leak PoC: 1 question" in bells[0]["message"] and bells[0]["link"] == "/brain/chat"
    assert await nudge.run_due(db_conn, SUNDAY_0930) == 0  # once a day


async def test_quiet_before_nine_and_on_friday(db_conn, test_user):
    await _space_with_a_question(db_conn, test_user)
    assert await nudge.run_due(db_conn, SUNDAY_0800) == 0
    assert await nudge.run_due(db_conn, FRIDAY_1000) == 0
    assert await _bells(db_conn, test_user) == []


async def test_no_bell_when_nothing_to_ask(db_conn, test_user):
    await setup.ensure_space(db_conn, test_user)  # no projects
    assert await nudge.run_due(db_conn, SUNDAY_0930) == 0


async def test_a_project_in_initiation_names_the_step_that_waits(db_conn, test_user):
    await _space_with_a_question(db_conn, test_user, phase="Initiate")
    assert await nudge.run_due(db_conn, SUNDAY_0930) == 1
    msg = (await _bells(db_conn, test_user))[0]["message"]
    assert "Leak PoC: charter step 1 of 11 (Business case) needs you" in msg
