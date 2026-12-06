"""Make the PM space: 5 ordinary databases, made once per user.

Everything goes through the app's own create handlers (routers/databases.py),
so every check they make still applies. The result (ids, field keys, option
ids) is saved in `pm_spaces` (migration 039). The agent finds the databases by
that saved layout, never by name, so renaming a database or a field is safe.

Kept small on purpose (PLAN.md §3): the course lives in the project check and
in the skills, not in extra fields for the user to fill in.
"""
from __future__ import annotations

from typing import Any

import asyncpg

from models.database import DatabaseCreate, DependencySettingsUpdate, PropertyCreate, RelationCreate
from services.db.keys import mint_key

# Field name -> (type, choices). Choices are in the order shown in the app.
FIELDS: dict[str, dict[str, tuple[str, list[str] | None]]] = {
    "Projects": {
        "Goal": ("rich_text", None),
        "Success measure": ("rich_text", None),   # SMART: a number and a date
        "In scope": ("rich_text", None),
        "Out of scope": ("rich_text", None),
        "Phase": ("select", ["Initiate", "Plan", "Execute", "Close"]),
        "Gate": ("rich_text", None),              # "done when" for the current phase
        "Status": ("select", ["Proposed", "Active", "Paused", "Done", "Stopped"]),
        "Start": ("date", None),
        "Target end": ("date", None),
    },
    "Work": {
        "Kind": ("select", ["Task", "Milestone"]),
        "Status": ("select", ["Proposed", "To do", "Doing", "Blocked", "Done", "Dropped"]),
        "Priority": ("select", ["Now", "Soon", "Later"]),
        "Due": ("date", None),
        "Baseline due": ("date", None),           # the due date when the plan was accepted
        "Done when": ("rich_text", None),
        "Evidence": ("url", None),                # proof it is done
        "Notes": ("rich_text", None),
    },
    "Risks": {
        "Probability": ("number", None),          # 1-5
        "Impact": ("number", None),               # 1-5
        "Response": ("select", ["Avoid", "Reduce", "Transfer", "Accept"]),
        "Status": ("select", ["Proposed", "Open", "Watching", "Closed", "Happened"]),
        "Review by": ("date", None),
        "Plan": ("rich_text", None),
    },
    "Log": {
        "Type": ("select", ["Question", "Decision", "Issue", "Change", "Lesson"]),
        "Status": ("select", ["Open", "Answered", "Closed"]),
        "Answer": ("rich_text", None),
        "Due": ("date", None),
        "Impact": ("rich_text", None),
    },
    "People": {
        "Role": ("rich_text", None),
        "Organisation": ("rich_text", None),
        "Power": ("number", None),                # 1-5 (power-interest grid)
        "Interest": ("number", None),             # 1-5
        "Next contact": ("date", None),
    },
}

#: the user, as a person in People
ME = "Me"

ICONS = {"Projects": "🗂️", "Work": "✅", "Risks": "⚠️", "Log": "📒", "People": "👥"}

# (from database, field name, to database, name shown on the other side)
LINKS: list[tuple[str, str, str, str]] = [
    ("Work", "Project", "Projects", "Work"),
    ("Risks", "Project", "Projects", "Risks"),
    ("Log", "Project", "Projects", "Log"),
    ("Work", "Owner", "People", "Owns"),
    ("Risks", "Owner", "People", "Owns risks"),
    ("Log", "Asked of", "People", "Asked"),
]

# Formulas (calculated by code, shown in the app). Field names, not keys.
FORMULAS: dict[str, dict[str, str]] = {
    "Risks": {"Score": 'prop("Probability") * prop("Impact")'},
}


async def get_layout(conn: asyncpg.Connection, user_id: str) -> dict[str, Any] | None:
    return await conn.fetchval("SELECT layout FROM pm_spaces WHERE user_id = $1", user_id)


async def ensure_space(conn: asyncpg.Connection, user_id: str) -> dict[str, Any]:
    """Return the user's PM layout, making the 5 databases the first time."""
    layout = await get_layout(conn, user_id)
    if layout is not None:
        return layout
    async with conn.transaction():
        # Two calls at once must not make two spaces.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('pm_space:' || $1))", user_id)
        layout = await get_layout(conn, user_id)
        if layout is not None:
            return layout
        layout = await _build(conn, user_id)
        layout["Work"]["select_names"] = True
        await conn.execute(
            "INSERT INTO pm_spaces (user_id, layout) VALUES ($1, $2)", user_id, layout
        )
        # "Me": work the user adds by talking is owned by the user unless they say otherwise.
        from services.db import rows as rows_service
        people = layout["People"]
        await rows_service.create_row_core(
            conn, user_id, people["data_source_id"], title=ME,
            properties={people["keys"]["Name"]: {"type": "title", "title": ME},
                        people["keys"]["Role"]: {"type": "rich_text", "rich_text": "Project lead"}},
            trigger_automations=False,
        )
    return layout


async def repair_select_codes(conn: asyncpg.Connection, user_id: str, layout: dict[str, Any]) -> dict[str, Any]:
    """Rows written before 2026-12-06 held a choice's option CODE; the app shows
    and filters choices by NAME. Rewrite those values to names, in the rows and
    in the change log (so undo still sees the rows as the agent left them).
    Runs once per user; the layout remembers it."""
    code_to_name: dict[str, dict[str, str]] = {}      # property key -> {code: name}
    sources = []
    for db, spec in layout.items():
        if not isinstance(spec, dict) or "data_source_id" not in spec:
            continue
        sources.append(spec["data_source_id"])
        for field, opts in spec.get("options", {}).items():
            code_to_name[spec["keys"][field]] = {oid: oname for oname, oid in opts.items()}

    def fix(props: Any) -> tuple[Any, bool]:
        if not isinstance(props, dict):
            return props, False
        changed = False
        out = dict(props)
        for key, codes in code_to_name.items():
            w = out.get(key)
            if isinstance(w, dict) and w.get("select") in codes:
                out[key] = {**w, "select": codes[w["select"]]}
                changed = True
        return out, changed

    async with conn.transaction():
        for r in await conn.fetch(
            "SELECT note_id, properties FROM db_row_props WHERE user_id = $1 AND data_source_id = ANY($2::uuid[])",
            user_id, sources,
        ):
            new, changed = fix(r["properties"])
            if changed:
                await conn.execute("UPDATE db_row_props SET properties = $1 WHERE note_id = $2 AND user_id = $3",
                                   new, r["note_id"], user_id)
        for r in await conn.fetch(
            "SELECT id, old, new FROM db_change_log WHERE user_id = $1 AND kind = 'props' "
            "AND data_source_id = ANY($2::uuid[])", user_id, sources,
        ):
            old, a = fix(r["old"])
            new, b = fix(r["new"])
            if a or b:
                await conn.execute("UPDATE db_change_log SET old = $1, new = $2 WHERE id = $3", old, new, r["id"])
        layout = {**layout, "Work": {**layout["Work"], "select_names": True}}
        await conn.execute("UPDATE pm_spaces SET layout = $1, updated_at = now() WHERE user_id = $2", layout, user_id)
    return layout


async def _build(conn: asyncpg.Connection, user_id: str) -> dict[str, Any]:
    from routers import databases as dbr  # the app's own handlers

    layout: dict[str, Any] = {}
    for name, fields in FIELDS.items():
        made = await dbr.create_database(
            body=DatabaseCreate(title=name, icon=ICONS[name]), user_id=user_id, conn=conn
        )
        ds = made.data_source.id
        keys = {"Name": made.properties[0].key}
        # The default field is called "Title"; "Name" reads better here.
        await conn.execute(
            "UPDATE db_properties SET name = 'Name' WHERE data_source_id = $1 AND type = 'title'", ds
        )
        options: dict[str, dict[str, str]] = {}
        for field, (ftype, choices) in fields.items():
            config: dict[str, Any] = {}
            if choices:
                opts = [{"id": mint_key(), "name": c, "color": "default"} for c in choices]
                config = {"options": opts}
                options[field] = {o["name"]: o["id"] for o in opts}
            if ftype == "number":
                config = {"format": "number"}
            prop = await dbr.create_property(
                data_source_id=ds, body=PropertyCreate(name=field, type=ftype, config=config),
                user_id=user_id, conn=conn,
            )
            keys[field] = prop.key
        layout[name] = {"database_id": made.database.id, "data_source_id": ds,
                        "keys": keys, "options": options}

    for src, field, dst, reverse in LINKS:
        pair = await dbr.create_relation(
            data_source_id=layout[src]["data_source_id"],
            body=RelationCreate(name=field, target_data_source_id=layout[dst]["data_source_id"],
                                two_way=True, reverse_name=reverse),
            user_id=user_id, conn=conn,
        )
        layout[src]["keys"][field] = pair.forward.key
        layout[dst]["keys"][reverse] = pair.reverse.key

    # Work: milestones hold their tasks (sub-items), and tasks can block each other.
    work = layout["Work"]
    sub = await dbr.enable_sub_items(data_source_id=work["data_source_id"], user_id=user_id, conn=conn)
    work["keys"]["Tasks"] = sub.forward.key           # a milestone's tasks
    work["keys"]["Milestone"] = sub.reverse.key       # a task's milestone
    dep = await dbr.enable_dependencies(data_source_id=work["data_source_id"], user_id=user_id, conn=conn)
    work["keys"]["Blocked by"] = _blocked_by_key(dep)
    work["keys"]["Blocking"] = dep.forward.key if work["keys"]["Blocked by"] != dep.forward.key else dep.reverse.key
    # Dependencies follow "Due". Weekends are NOT skipped: the app's weekend is
    # Sat-Sun and Algeria's is Fri-Sat, so skipping would be wrong (PLAN.md gap 12).
    await dbr.update_dependency_settings(
        relation_id=dep.forward.config["relation_id"],
        body=DependencySettingsUpdate(date_property_key=work["keys"]["Due"]),
        user_id=user_id, conn=conn,
    )

    for name, formulas in FORMULAS.items():
        for field, expression in formulas.items():
            prop = await dbr.create_property(
                data_source_id=layout[name]["data_source_id"],
                body=PropertyCreate(name=field, type="formula", config={"expression": expression}),
                user_id=user_id, conn=conn,
            )
            layout[name]["keys"][field] = prop.key
    return layout


def _blocked_by_key(dep) -> str:
    """The dependency pair is named "Blocking" / "Blocked by"; return the key
    of the "Blocked by" side, whichever side the app made it."""
    for side in (dep.forward, dep.reverse):
        if side.name == "Blocked by":
            return side.key
    return dep.reverse.key
