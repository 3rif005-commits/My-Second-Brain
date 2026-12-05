"""The PM space (services/pm/setup.py): 5 databases, made once, found by layout.

Runs against the local pgtest harness (migrations up to 039)."""
from __future__ import annotations

import pytest

from services.pm import setup

pytestmark = pytest.mark.asyncio


async def test_makes_five_databases_once(db_conn, test_user):
    layout = await setup.ensure_space(db_conn, test_user)
    assert set(layout) == {"Projects", "Work", "Risks", "Log", "People"}
    again = await setup.ensure_space(db_conn, test_user)
    assert again == layout
    n = await db_conn.fetchval("SELECT count(*) FROM db_databases WHERE user_id = $1", test_user)
    assert n == 5


async def test_fields_links_and_choices(db_conn, test_user):
    layout = await setup.ensure_space(db_conn, test_user)
    work = layout["Work"]
    for field in ("Name", "Status", "Due", "Baseline due", "Owner", "Project",
                  "Milestone", "Tasks", "Blocked by", "Blocking", "Evidence"):
        assert field in work["keys"], field
    assert list(work["options"]["Status"]) == ["Proposed", "To do", "Doing", "Blocked", "Done", "Dropped"]
    assert "Score" in layout["Risks"]["keys"]
    assert "Work" in layout["Projects"]["keys"] and "Owns" in layout["People"]["keys"]
    names = await db_conn.fetch(
        "SELECT name, type FROM db_properties WHERE data_source_id = $1", work["data_source_id"])
    types = {r["name"]: r["type"] for r in names}
    assert types["Name"] == "title" and types["Owner"] == "relation" and types["Due"] == "date"
