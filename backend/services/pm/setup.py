"""Make the PM space: 7 ordinary databases, made once per user (v2).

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
# v2 (2026-12-11, AGENTS.md §4): four phase agents. New fields and databases are
# added to existing spaces by `upgrade_space`, in place, with no SQL migration.
FIELDS: dict[str, dict[str, tuple[str, list[str] | None]]] = {
    "Projects": {
        "Goal": ("rich_text", None),
        "Success measure": ("rich_text", None),   # SMART: a number and a date
        "In scope": ("rich_text", None),
        "Out of scope": ("rich_text", None),
        "Phase": ("select", ["Initiate", "Plan", "Execute", "Close"]),
        "Gate": ("rich_text", None),              # unused since v2 (gates are code)
        "Status": ("select", ["Proposed", "Active", "Paused", "Done", "Stopped"]),
        "Start": ("date", None),
        "Target end": ("date", None),
        "Business case": ("rich_text", None),
        "Landing": ("rich_text", None),           # how and when real success is measured
        "Fixed constraint": ("select", ["Time", "Cost", "Scope"]),
        "Method": ("select", ["Waterfall", "Agile", "Hybrid"]),
        "Source page": ("url", None),             # the proposal the project started from
        "Charter page": ("url", None),
        "Plan page": ("url", None),
        "Status page": ("url", None),
        "Closeout page": ("url", None),
        "Result": ("rich_text", None),            # Closing: what was really achieved
        "Workspace": ("url", None),               # v3: the project's workspace (its home note)
    },
    "Work": {
        "Kind": ("select", ["Task", "Milestone", "Deliverable"]),
        "Status": ("select", ["Proposed", "To do", "Doing", "Blocked", "Done", "Dropped"]),
        "Priority": ("select", ["Now", "Soon", "Later"]),
        "Due": ("date", None),
        "Baseline due": ("date", None),           # the due date when the plan was accepted
        "Done when": ("rich_text", None),
        "Evidence": ("url", None),                # proof it is done
        "Notes": ("rich_text", None),
        "Estimate": ("number", None),             # workdays of effort (Planning)
        "Start": ("date", None),                  # computed by pm.schedule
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
        "Type": ("select", ["Question", "Decision", "Issue", "Change", "Lesson", "Assumption"]),
        "Status": ("select", ["Open", "Answered", "Closed"]),
        "Answer": ("rich_text", None),
        "Due": ("date", None),
        "Impact": ("rich_text", None),
        "Step": ("rich_text", None),              # the phase step a validation belongs to
        "Lesson kind": ("select", ["Went well", "To improve", "Got lucky", "Action"]),
    },
    "People": {
        "Role": ("rich_text", None),
        "Organisation": ("rich_text", None),
        "Power": ("number", None),                # 1-5 (power-interest grid)
        "Interest": ("number", None),             # 1-5
        "Next contact": ("date", None),
        "Project role": ("select", ["Sponsor", "Customer", "User", "Team", "Partner", "Vendor", "Other"]),
        "Update every": ("select", ["Weekly", "Every 2 weeks", "Monthly", "At milestones"]),
    },
    "Costs": {
        "Type": ("select", ["People", "Materials", "Services", "Hidden", "Reserve"]),
        "Amount": ("number", None),               # planned
        "Currency": ("select", ["DZD", "USD", "EUR"]),
        "Baseline": ("number", None),             # the amount when the plan was approved
        "Actual": ("number", None),
        "Status": ("select", ["Proposed", "Planned", "Committed", "Paid", "Dropped"]),
        "Source": ("url", None),                  # where the price comes from
        "Notes": ("rich_text", None),
    },
    "Sources": {
        "URL": ("url", None),
        "Excerpt": ("rich_text", None),           # what the page says (search snippet)
        "Query": ("rich_text", None),
        "Topic": ("select", ["Competitors", "Benchmarks", "Prices", "Stakeholders", "Risks",
                             "Regulation", "Other"]),
        "Status": ("select", ["Unreviewed", "Used", "Not relevant"]),
        "Entities": ("rich_text", None),          # names the page mentions, ";"-separated
        "Kind": ("select", ["Direct competitor", "Indirect competitor", "Substitute", "Benchmark",
                            "Price", "Fact", "Other"]),
        "Retrieved": ("date", None),
    },
}

#: the user, as a person in People
ME = "Me"

ICONS = {"Projects": "🗂️", "Work": "✅", "Risks": "⚠️", "Log": "📒", "People": "👥",
         "Costs": "💰", "Sources": "🔎"}
#: layout version; `upgrade_space` brings older spaces up to it
VERSION = 3

# (from database, field name, to database, name shown on the other side)
LINKS: list[tuple[str, str, str, str]] = [
    ("Work", "Project", "Projects", "Work"),
    ("Risks", "Project", "Projects", "Risks"),
    ("Log", "Project", "Projects", "Log"),
    ("Work", "Owner", "People", "Owns"),
    ("Risks", "Owner", "People", "Owns risks"),
    ("Log", "Asked of", "People", "Asked"),
    ("Projects", "Sponsor", "People", "Sponsor of"),
    ("Projects", "Stakeholders", "People", "Stakeholder in"),
    ("Costs", "Project", "Projects", "Costs"),
    ("Costs", "For", "Work", "Costs"),
    ("Sources", "Project", "Projects", "Sources"),
]

# Formulas (calculated by code, shown in the app). Field names, not keys.
FORMULAS: dict[str, dict[str, str]] = {
    "Risks": {"Score": 'prop("Probability") * prop("Impact")'},
}


async def get_layout(conn: asyncpg.Connection, user_id: str) -> dict[str, Any] | None:
    return await conn.fetchval("SELECT layout FROM pm_spaces WHERE user_id = $1", user_id)


async def ensure_space(conn: asyncpg.Connection, user_id: str) -> dict[str, Any]:
    """Return the user's PM layout, making the databases the first time and
    bringing an older space up to VERSION."""
    layout = await get_layout(conn, user_id)
    if layout is not None:
        return await upgrade_space(conn, user_id, layout)
    async with conn.transaction():
        # Two calls at once must not make two spaces.
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('pm_space:' || $1))", user_id)
        layout = await get_layout(conn, user_id)
        if layout is not None:
            return layout
        layout = await _build(conn, user_id)
        layout["Work"]["select_names"] = True
        layout["Projects"]["v"] = VERSION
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


def version(layout: dict[str, Any] | None) -> int:
    return int(((layout or {}).get("Projects") or {}).get("v", 1))


async def upgrade_space(conn: asyncpg.Connection, user_id: str, layout: dict[str, Any]) -> dict[str, Any]:
    """Add what VERSION needs and an older space lacks: databases, fields, choices
    and links. Through the app's own handlers, in place; rows are not touched."""
    if version(layout) >= VERSION:
        return layout
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext('pm_space:' || $1))", user_id)
        layout = await get_layout(conn, user_id) or layout
        if version(layout) >= VERSION:
            return layout
        for name, fields in FIELDS.items():
            if name not in layout:
                layout[name] = await _create_db(conn, user_id, name)
            spec = layout[name]
            spec.setdefault("options", {})
            for field, (ftype, choices) in fields.items():
                if field not in spec["keys"]:
                    await _add_field(conn, user_id, spec, field, ftype, choices)
                elif choices:
                    await _add_choices(conn, user_id, spec, field, choices)
        for src, field, dst, reverse in LINKS:
            if field not in layout[src]["keys"]:
                await _add_link(conn, user_id, layout, src, field, dst, reverse)
        layout["Projects"]["v"] = VERSION
        await conn.execute("UPDATE pm_spaces SET layout = $1, updated_at = now() WHERE user_id = $2",
                           layout, user_id)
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


async def _create_db(conn: asyncpg.Connection, user_id: str, name: str) -> dict[str, Any]:
    from routers import databases as dbr  # the app's own handlers
    made = await dbr.create_database(
        body=DatabaseCreate(title=name, icon=ICONS[name]), user_id=user_id, conn=conn
    )
    ds = made.data_source.id
    # The default field is called "Title"; "Name" reads better here.
    await conn.execute(
        "UPDATE db_properties SET name = 'Name' WHERE data_source_id = $1 AND type = 'title'", ds
    )
    return {"database_id": made.database.id, "data_source_id": ds,
            "keys": {"Name": made.properties[0].key}, "options": {}}


async def _add_field(conn: asyncpg.Connection, user_id: str, spec: dict[str, Any],
                     field: str, ftype: str, choices: list[str] | None) -> None:
    from routers import databases as dbr
    config: dict[str, Any] = {}
    if choices:
        opts = [{"id": mint_key(), "name": c, "color": "default"} for c in choices]
        config = {"options": opts}
        spec["options"][field] = {o["name"]: o["id"] for o in opts}
    if ftype == "number":
        config = {"format": "number"}
    prop = await dbr.create_property(
        data_source_id=spec["data_source_id"], body=PropertyCreate(name=field, type=ftype, config=config),
        user_id=user_id, conn=conn,
    )
    spec["keys"][field] = prop.key


async def _add_choices(conn: asyncpg.Connection, user_id: str, spec: dict[str, Any],
                       field: str, choices: list[str]) -> None:
    """An existing choice field gets the choices it lacks (Kind + "Deliverable")."""
    have = spec["options"].setdefault(field, {})
    missing = [c for c in choices if c not in have]
    if not missing:
        return
    row = await conn.fetchrow(
        "SELECT id, config FROM db_properties WHERE data_source_id = $1 AND user_id = $2 AND key = $3",
        spec["data_source_id"], user_id, spec["keys"][field],
    )
    if row is None:
        return
    config = dict(row["config"] or {})
    opts = list(config.get("options") or [])
    for c in missing:
        oid = mint_key()
        opts.append({"id": oid, "name": c, "color": "default"})
        have[c] = oid
    config["options"] = opts
    await conn.execute("UPDATE db_properties SET config = $1 WHERE id = $2", config, row["id"])


async def _add_link(conn: asyncpg.Connection, user_id: str, layout: dict[str, Any],
                    src: str, field: str, dst: str, reverse: str) -> None:
    from routers import databases as dbr
    pair = await dbr.create_relation(
        data_source_id=layout[src]["data_source_id"],
        body=RelationCreate(name=field, target_data_source_id=layout[dst]["data_source_id"],
                            two_way=True, reverse_name=reverse),
        user_id=user_id, conn=conn,
    )
    layout[src]["keys"][field] = pair.forward.key
    layout[dst]["keys"][reverse] = pair.reverse.key


async def _build(conn: asyncpg.Connection, user_id: str) -> dict[str, Any]:
    from routers import databases as dbr  # the app's own handlers

    layout: dict[str, Any] = {}
    for name, fields in FIELDS.items():
        spec = layout[name] = await _create_db(conn, user_id, name)
        for field, (ftype, choices) in fields.items():
            await _add_field(conn, user_id, spec, field, ftype, choices)

    for src, field, dst, reverse in LINKS:
        await _add_link(conn, user_id, layout, src, field, dst, reverse)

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
