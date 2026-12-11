"""The PM space (services/pm/setup.py): 7 databases, made once, found by layout,
and older spaces upgraded in place.

Runs against the local pgtest harness (migrations up to 039)."""
from __future__ import annotations

import pytest

from services.pm import setup

pytestmark = pytest.mark.asyncio


async def test_makes_seven_databases_once(db_conn, test_user):
    layout = await setup.ensure_space(db_conn, test_user)
    assert set(layout) == {"Projects", "Work", "Risks", "Log", "People", "Costs", "Sources"}
    assert setup.version(layout) == setup.VERSION
    again = await setup.ensure_space(db_conn, test_user)
    assert again == layout
    n = await db_conn.fetchval("SELECT count(*) FROM db_databases WHERE user_id = $1", test_user)
    assert n == 7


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


async def test_an_older_space_is_upgraded_in_place(db_conn, test_user):
    """A v1 space (5 databases, no Deliverable kind, no phase fields) gets what v2
    needs, through the app's handlers; its rows are kept."""
    from services.db import rows as rows_service
    layout = await setup.ensure_space(db_conn, test_user)
    work = layout["Work"]
    kept = await rows_service.create_row_core(
        db_conn, test_user, work["data_source_id"], title="Old task",
        properties={work["keys"]["Name"]: {"type": "title", "title": "Old task"}})
    # Make it look like v1: drop the new databases, fields, a choice and a link from the layout.
    for name in ("Costs", "Sources"):
        await db_conn.execute("DELETE FROM db_databases WHERE id = $1", layout.pop(name)["database_id"])
    for db, field in (("Work", "Estimate"), ("Projects", "Business case"), ("Projects", "Sponsor"),
                      ("Log", "Step")):
        key = layout[db]["keys"].pop(field)
        await db_conn.execute("DELETE FROM db_properties WHERE data_source_id = $1 AND key = $2",
                              layout[db]["data_source_id"], key)
    layout["People"]["keys"].pop("Sponsor of", None)
    kind_key = work["keys"]["Kind"]
    cfg = await db_conn.fetchval("SELECT config FROM db_properties WHERE data_source_id = $1 AND key = $2",
                                 work["data_source_id"], kind_key)
    cfg["options"] = [o for o in cfg["options"] if o["name"] != "Deliverable"]
    await db_conn.execute("UPDATE db_properties SET config = $1 WHERE data_source_id = $2 AND key = $3",
                          cfg, work["data_source_id"], kind_key)
    del layout["Work"]["options"]["Kind"]["Deliverable"]
    layout["Projects"]["v"] = 1
    await db_conn.execute("UPDATE pm_spaces SET layout = $1 WHERE user_id = $2", layout, test_user)

    up = await setup.ensure_space(db_conn, test_user)
    assert setup.version(up) == setup.VERSION
    assert {"Costs", "Sources"} <= set(up)
    for db, field in (("Work", "Estimate"), ("Projects", "Business case"), ("Projects", "Sponsor"),
                      ("Log", "Step")):
        assert field in up[db]["keys"], field
    assert "Deliverable" in up["Work"]["options"]["Kind"]
    cfg = await db_conn.fetchval("SELECT config FROM db_properties WHERE data_source_id = $1 AND key = $2",
                                 work["data_source_id"], kind_key)
    assert [o["name"] for o in cfg["options"]] == ["Task", "Milestone", "Deliverable"]
    assert await db_conn.fetchval("SELECT count(*) FROM db_databases WHERE user_id = $1", test_user) == 7
    assert await db_conn.fetchval("SELECT 1 FROM notes WHERE id = $1 AND deleted_at IS NULL", kept.id)
    # Running it again changes nothing.
    assert await setup.ensure_space(db_conn, test_user) == up
