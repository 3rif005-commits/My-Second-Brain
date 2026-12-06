"""The agent's project tools (PLAN.md §5).

    pm.check   run the project check: findings + at most 3 questions for today
    pm.status  the numbers for a report, computed by code
    pm.update  change several records at once (one undoable batch)
    pm.ask     record a question for someone (when the agent doesn't know)
    pm.accept  the user accepts the proposed plan: proposals become real work,
               and today's due dates become the baseline

The rules live HERE, as refusals, not in the prompt (feedback: refusals beat
hints). A refusal says what is wrong and names the right tool. The main ones:

* No invented facts. A due date, an owner, a probability, an impact, a success
  measure or a target date on real (not proposed) records must come with
  `quote`: the user's own words from this turn, checked against what they
  actually typed. Otherwise: ask with pm.ask.
* "Done" needs the user's words or a piece of evidence (a link).
* Changing a project's scope, gate or success measure after it was accepted
  needs a Change entry in the same call.
* Small: at most 15 new tasks in one call, short text fields, and no long
  write-ups.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import asyncpg

from services.db import changes as db_changes
from services.db import relations
from services.db import rows as rows_service
from services.db.connection import get_pool
from services.pm import check as pm_check
from services.pm import setup as pm_setup

MAX_NEW_WORK = 15
MAX_TEXT = 400

#: fields that state a fact the user must have said (unless the row is a proposal)
GROUNDED = {
    ("Work", "Due"), ("Work", "Owner"),
    ("Risks", "Probability"), ("Risks", "Impact"), ("Risks", "Owner"),
}
#: never invented, not even in a proposal
ALWAYS_GROUNDED = {("Projects", "Success measure"), ("Projects", "Target end")}
#: changing these on an accepted project is a scope change
SCOPE_FIELDS = {"In scope", "Out of scope", "Gate", "Success measure"}
#: set only by pm.accept
ACCEPT_ONLY = {("Work", "Baseline due")}
DATABASES = ("Projects", "Work", "Risks", "Log", "People")


class PmRefusal(Exception):
    """The tool refused; the message says why and what to do instead."""


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

_PROJECT = {"type": "string", "description": "Project name (optional when there is only one)."}

PM_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "pm.check",
        "description": "Run the project check (rules computed by code). Returns the project's "
                       "health (green/amber/red), what is wrong, and at most 3 questions to ask "
                       "the user today. Call this before any check-in or report. Never decide "
                       "health yourself.",
        "input_schema": {"type": "object", "properties": {"project": _PROJECT}},
    },
    {
        "name": "pm.status",
        "description": "The numbers for a status report, computed by code: done, late, "
                       "milestones, top risks, open questions, decisions. Write the report "
                       "only from these numbers.",
        "input_schema": {"type": "object", "properties": {"project": _PROJECT}},
    },
    {
        "name": "pm.update",
        "description": "Create or change project records (Projects, Work, Risks, Log, People) in "
                       "one undoable step. Fields by NAME, e.g. {\"in\": \"Work\", \"row\": "
                       "\"Train model\", \"set\": {\"Status\": \"Done\"}}. Leave out \"row\" to "
                       "create. Dates are YYYY-MM-DD. Links (Project, Owner, Milestone, Blocked "
                       "by, Asked of) take row names. A due date, owner, probability or impact "
                       "on real work needs `quote`: the user's exact words that say it. If the "
                       "user didn't say it, don't guess: use pm.ask.",
        "input_schema": {
            "type": "object",
            "properties": {
                "why": {"type": "string", "description": "One short line: why these changes."},
                "quote": {"type": "string",
                          "description": "The user's exact words this turn that these facts come from."},
                "project": _PROJECT,
                "changes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "in": {"type": "string", "enum": list(DATABASES)},
                            "row": {"type": "string", "description": "Name of the row to change; omit to create."},
                            "set": {"type": "object", "description": "{field name: value}"},
                        },
                        "required": ["in", "set"],
                    },
                },
            },
            "required": ["why", "changes"],
        },
    },
    {
        "name": "pm.ask",
        "description": "Record a question that must be answered (instead of guessing). "
                       "Shows on the project page until answered.",
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "of": {"type": "string", "description": "Who must answer (a person's name); default: the user."},
                "project": _PROJECT,
            },
            "required": ["question"],
        },
    },
    {
        "name": "pm.accept",
        "description": "Only when the user says they accept the proposed plan: proposed work and "
                       "risks become real, the project becomes active, and today's due dates "
                       "become the baseline. `quote` = the user's words accepting it. "
                       "`drop` = names of proposals the user rejected.",
        "input_schema": {
            "type": "object",
            "properties": {
                "quote": {"type": "string"},
                "project": _PROJECT,
                "drop": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["quote"],
        },
    },
]

PM_TOOL_SCHEMAS.append({
    "name": "pm.undo",
    "description": "Undo the agent's last project change (everything one earlier turn changed), "
                   "only when the user asks to undo. Refuses if the user edited those rows since.",
    "input_schema": {"type": "object", "properties": {}},
})

PM_TOOL_NAMES = {t["name"] for t in PM_TOOL_SCHEMAS}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _norm(s: str) -> str:
    s = s.lower().replace("’", "'").replace("“", '"').replace("”", '"')
    s = re.sub(r"\s+", " ", s)
    return s.strip(" \t\n\"'.,!?:;")


def quote_is_users(quote: str | None, user_text: str) -> bool:
    """True when `quote` really is (part of) what the user typed this turn."""
    q = _norm(quote or "")
    return len(q) >= 2 and q in _norm(user_text)


def _parse_date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise PmRefusal(f"{field}: \"{value}\" is not a date. Use YYYY-MM-DD.")


class _Ctx:
    """One tool call's view of the PM space."""

    def __init__(self, conn: asyncpg.Connection, user_id: str, layout: dict[str, Any]):
        self.conn, self.user_id, self.layout = conn, user_id, layout
        self.types: dict[str, dict[str, str]] = {}
        self.refs: dict[str, dict[str, relations.RelationRef]] = {}
        self.targets: dict[str, dict[str, str]] = {}
        self.space: dict[str, list[pm_check.Item]] = {}
        self.receipt: list[str] = []

    async def load(self) -> None:
        for db, spec in self.layout.items():
            rows = await self.conn.fetch(
                "SELECT key, type, config FROM db_properties WHERE data_source_id = $1 AND user_id = $2",
                spec["data_source_id"], self.user_id,
            )
            by_key = {r["key"]: r for r in rows}
            self.types[db], self.refs[db], self.targets[db] = {}, {}, {}
            for name, key in spec["keys"].items():
                r = by_key.get(key)
                if r is None:
                    continue
                self.types[db][name] = r["type"]
                if r["type"] == "relation":
                    ref = relations.relation_ref_from_config(r["config"])
                    target_ds = (r["config"] or {}).get("target_data_source_id")
                    if ref is not None:
                        self.refs[db][name] = ref
                        self.targets[db][name] = next(
                            (d for d, s in self.layout.items() if s["data_source_id"] == target_ds), db)
        self.space = await pm_check.load_space(self.conn, self.user_id, self.layout)

    def items(self, db: str) -> list[pm_check.Item]:
        return self.space.get(db, [])

    def find(self, db: str, name: str, *, project: pm_check.Item | None = None) -> pm_check.Item | None:
        """A row by id or by exact name (case-insensitive). Ambiguous = refusal."""
        for it in self.items(db):
            if it.id == name:
                return it
        hits = [it for it in self.items(db) if _norm(it.title) == _norm(name)]
        if not hits:
            # "M1" for "M1 Pilot area & data acquisition" (live 2026-12-06): a short
            # name is fine when exactly one row starts with it.
            hits = [it for it in self.items(db) if _norm(it.title).startswith(_norm(name) + " ")]
            if len(hits) > 1:
                raise PmRefusal(f"\"{name}\" could be " + ", ".join(f'"{h.title}"' for h in hits[:6])
                                + ". Use the full name.")
        if len(hits) > 1 and project is not None:
            hits = [h for h in hits if project.id in h.links.get("Project", [])] or hits
        if len(hits) > 1:
            raise PmRefusal(f"{len(hits)} rows in {db} are called \"{name}\". Use a more exact name.")
        return hits[0] if hits else None

    def project(self, name: str | None) -> pm_check.Item:
        projects = self.items("Projects")
        if name:
            p = self.find("Projects", name)
            if p is None:
                known = ", ".join(f'"{x.title}"' for x in projects) or "none yet"
                raise PmRefusal(f"No project called \"{name}\". Projects: {known}.")
            return p
        live = [p for p in projects if p.get("Status") not in ("Done", "Stopped")]
        if len(live) == 1:
            return live[0]
        if not live:
            raise PmRefusal("There is no project yet. Create one first: pm.update with "
                            "{\"in\": \"Projects\", \"set\": {\"Name\": ...}}.")
        raise PmRefusal("Which project? " + ", ".join(f'"{p.title}"' for p in live) + ".")

    def wrap(self, db: str, field: str, value: Any) -> Any:
        t = self.types[db].get(field)
        if t is None:
            known = ", ".join(n for n in self.types[db] if self.types[db][n] not in ("formula", "rollup"))
            raise PmRefusal(f"{db} has no field \"{field}\". Fields: {known}.")
        if t in ("formula", "rollup"):
            raise PmRefusal(f"\"{field}\" is calculated by code. It can't be set.")
        if value is None or value == "":
            return None
        if t == "title":
            return {"type": "title", "title": str(value)[:200]}
        if t == "rich_text":
            text = str(value)
            if len(text) > MAX_TEXT:
                raise PmRefusal(f"\"{field}\" is too long ({len(text)} characters). Keep it to one or two lines.")
            return {"type": "rich_text", "rich_text": text}
        if t == "select":
            options = self.layout[db]["options"].get(field, {})
            # Stored by NAME, as the app's own select cells do (SelectCell shows the value as is).
            match = next((oname for oname in options if _norm(oname) == _norm(str(value))), None)
            if match is None:
                raise PmRefusal(f"{field} can be: " + ", ".join(options) + f". Not \"{value}\".")
            return {"type": "select", "select": match}
        if t == "date":
            d = _parse_date(value, field)
            return {"type": "date", "date": {"start": d.isoformat(), "end": None, "time_zone": None}}
        if t == "number":
            try:
                n = float(value)
            except (TypeError, ValueError):
                raise PmRefusal(f"{field} must be a number, not \"{value}\".")
            if field in ("Probability", "Impact", "Power", "Interest") and not 1 <= n <= 5:
                raise PmRefusal(f"{field} is a score from 1 to 5.")
            return {"type": "number", "number": int(n) if n.is_integer() else n}
        if t == "url":
            return {"type": "url", "url": str(value)}
        raise PmRefusal(f"\"{field}\" can't be set by this tool.")


async def _context(conn: asyncpg.Connection, user_id: str, *, create: bool) -> _Ctx | None:
    layout = await (pm_setup.ensure_space(conn, user_id) if create else pm_setup.get_layout(conn, user_id))
    if layout is None:
        return None
    if not layout["Work"].get("select_names"):
        layout = await pm_setup.repair_select_codes(conn, user_id, layout)
    ctx = _Ctx(conn, user_id, layout)
    await ctx.load()
    return ctx


# ---------------------------------------------------------------------------
# The tools
# ---------------------------------------------------------------------------

async def execute(tool: str, args: dict[str, Any], user_id: str, *, user_text: str = "",
                  today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    pool = await get_pool()
    async with pool.acquire() as conn:
        if tool == "pm.check":
            return await _check(conn, user_id, args, today)
        if tool == "pm.status":
            return await _status(conn, user_id, args, today)
        if tool == "pm.update":
            return await _update(conn, user_id, args, user_text, today)
        if tool == "pm.ask":
            return await _update(conn, user_id, {
                "why": "question recorded",
                "project": args.get("project"),
                "changes": [{"in": "Log", "set": {
                    "Name": args.get("question", ""), "Type": "Question", "Status": "Open",
                    **({"Asked of": args["of"]} if args.get("of") else {}),
                }}],
            }, user_text, today, asking=True)
        if tool == "pm.accept":
            return await _accept(conn, user_id, args, user_text, today)
        if tool == "pm.undo":
            return await _undo(conn, user_id)
    raise PmRefusal(f"unknown tool {tool}")


async def _check(conn, user_id, args, today) -> dict[str, Any]:
    ctx = await _context(conn, user_id, create=False)
    if ctx is None or not ctx.items("Projects"):
        return {"no_project": True,
                "next": "No project yet. To start one, use the kick-off (ask the user what the project is)."}
    project = ctx.project(args.get("project"))
    findings = pm_check.run_check(ctx.space, today, project_id=project.id)
    questions = pm_check.todays_questions(findings)
    return {
        "project": project.title,
        "health": pm_check.health(findings),
        "counts": {lvl: sum(1 for f in findings if f.level == lvl) for lvl in ("red", "amber", "info")},
        "questions_for_today": [{"ask": q.ask, "who": q.who, "about": q.title, "why": q.message}
                                for q in questions],
        "findings": [{"level": f.level, "about": f.title, "problem": f.message} for f in findings[:12]],
    }


async def _status(conn, user_id, args, today) -> dict[str, Any]:
    ctx = await _context(conn, user_id, create=False)
    if ctx is None or not ctx.items("Projects"):
        return {"no_project": True}
    project = ctx.project(args.get("project"))

    def mine(db):
        return [i for i in ctx.items(db) if project.id in i.links.get("Project", [])]

    work = mine("Work")
    tasks = [w for w in work if (w.get("Kind") or "Task") == "Task"]
    week_ago = today - timedelta(days=7)
    by_id = {w.id: w for w in ctx.items("Work")}
    findings = pm_check.run_check(ctx.space, today, project_id=project.id)
    milestones = []
    for m in (w for w in work if w.get("Kind") == "Milestone"):
        kids = [by_id[k] for k in m.links.get("Tasks", []) if k in by_id]
        milestones.append({"name": m.title, "due": m.get("Due") and m.get("Due").isoformat(),
                           "status": m.get("Status"),
                           "tasks_done": sum(1 for k in kids if k.get("Status") == "Done"),
                           "tasks": len(kids)})
    risks = sorted((r for r in mine("Risks") if r.get("Status") in ("Open", "Watching")),
                   key=lambda r: -(r.get("Score") or 0))
    log = mine("Log")
    return {
        "project": project.title,
        "health": pm_check.health(findings),
        "tasks": {s: sum(1 for t in tasks if t.get("Status") == s)
                  for s in ("Proposed", "To do", "Doing", "Blocked", "Done")},
        "done_this_week": [t.title for t in tasks if t.get("Status") == "Done"
                           and t.updated and t.updated.date() >= week_ago],
        "late": [{"task": t.title, "days": (today - t.get("Due")).days} for t in tasks
                 if t.get("Status") in pm_check.OPEN_WORK and t.get("Due") and t.get("Due") < today],
        "blocked": [t.title for t in tasks if t.get("Status") == "Blocked"],
        "next_two_weeks": [t.title for t in tasks if t.get("Status") in ("To do", "Doing")
                           and t.get("Due") and today <= t.get("Due") <= today + timedelta(days=14)],
        "milestones": milestones,
        "top_risks": [{"risk": r.title, "score": r.get("Score"), "response": r.get("Response")}
                      for r in risks[:3]],
        "open_questions": [q.title for q in log if q.get("Type") == "Question" and q.get("Status") == "Open"],
        "decisions_this_week": [d.title for d in log if d.get("Type") == "Decision"
                                and d.updated and d.updated.date() >= week_ago],
        "days_slipped": sum(max(0, (t.get("Due") - t.get("Baseline due")).days) for t in tasks
                            if t.get("Due") and t.get("Baseline due")),
        # Every row by its exact name (live 2026-12-06: with counts only, the model
        # guessed task and risk names to set owners and missed).
        "rows": {"Work": [_row_line(ctx, w) for w in work[:ROWS_SHOWN]],
                 "Risks": [_row_line(ctx, r) for r in mine("Risks")[:ROWS_SHOWN]]},
    }


ROWS_SHOWN = 40


def _row_line(ctx: _Ctx, it: pm_check.Item) -> dict[str, Any]:
    people = {p.id: p.title for p in ctx.items("People")}
    out: dict[str, Any] = {"name": it.title, "status": it.get("Status")}
    if it.get("Kind") == "Milestone":
        out["kind"] = "Milestone"
    if it.get("Due"):
        out["due"] = it.get("Due").isoformat()
    owners = [people[i] for i in it.links.get("Owner", []) if i in people]
    out["owner"] = ", ".join(owners) or None
    return out


SHAPE = ('Each change is an object: {"in": "Work", "set": {"Name": "Write the survey", "Due": "2026-12-20"}} '
         'to add a row, or {"in": "Work", "row": "Write the survey", "set": {"Status": "Done"}} to change one.')


async def _update(conn, user_id, args, user_text, today, *, asking: bool = False) -> dict[str, Any]:
    change_list = args.get("changes") or []
    if not isinstance(change_list, list) or not change_list:
        raise PmRefusal("Nothing to change: `changes` is empty. " + SHAPE)
    for i, c in enumerate(change_list, 1):
        if not isinstance(c, dict) or not isinstance(c.get("set") or {}, dict):
            raise PmRefusal(f"Change {i} is not in the right shape. " + SHAPE)
    grounded_ok = quote_is_users(args.get("quote"), user_text)
    if args.get("quote") and not grounded_ok:
        raise PmRefusal("`quote` must be the user's exact words from this message. "
                        "Those words are not in what they wrote.")

    async with conn.transaction():
        await db_changes.open_batch(conn)
        ctx = await _context(conn, user_id, create=True)
        creates_project = any(c.get("in") == "Projects" and not c.get("row") for c in change_list)
        default_project = None
        if not creates_project:
            try:
                default_project = ctx.project(args.get("project"))
            except PmRefusal:
                if any(c.get("in") in ("Work", "Risks", "Log") for c in change_list):
                    raise

        new_work = sum(1 for c in change_list if c.get("in") == "Work" and not c.get("row"))
        if new_work > MAX_NEW_WORK:
            raise PmRefusal(f"{new_work} new tasks at once is too many (limit {MAX_NEW_WORK}). "
                            "Plan only the next 2 to 4 weeks in detail; later work stays as milestones.")
        logs_change = any(c.get("in") == "Log" and _norm(str((c.get("set") or {}).get("Type", ""))) == "change"
                          for c in change_list)

        for c in change_list:
            db, values = c.get("in"), dict(c.get("set") or {})
            if db not in DATABASES:
                raise PmRefusal(f"\"in\" must be one of {', '.join(DATABASES)}.")
            row = ctx.find(db, c["row"], project=default_project) if c.get("row") else None
            if c.get("row") and row is None:
                raise PmRefusal(
                    f"No row called \"{c['row']}\" in {db}. Rows: "
                    + ", ".join(f'"{x.title}"' for x in ctx.items(db)[:12]) + ". "
                    f"\"row\" only names a row that already exists. "
                    f"To ADD it, leave out \"row\" and put the name in \"set\": "
                    f"{{\"in\": \"{db}\", \"set\": {{\"Name\": \"{c['row']}\", ...}}}}")
            # Anything new in a project that is still a proposal is a proposal too
            # (live 2026-12-06: milestones landed as "To do" and skipped pm.accept).
            if row is None and db in ("Work", "Risks") and "Status" not in values:
                pn = values.get("Project")
                target = ctx.find("Projects", pn) if isinstance(pn, str) and pn else default_project
                if target is not None and target.get("Status") == "Proposed":
                    values["Status"] = "Proposed"
            status_after = values.get("Status", row.get("Status") if row else None)
            if row is None and db == "Work" and "Status" not in values:
                status_after = values["Status"] = "To do"
            proposal = _norm(str(status_after or "")) == "proposed"

            if row is not None and row.get("Status") == "Proposed" and "Status" in values \
                    and _norm(str(values["Status"])) not in ("proposed", "dropped"):
                raise PmRefusal("This is still a proposal. Only pm.accept makes the plan real "
                                "(it also saves the baseline dates): call pm.accept with the user's words.")
            if db == "Projects" and row is not None and row.get("Status") == "Proposed" \
                    and _norm(str(values.get("Status", ""))) == "active":
                raise PmRefusal("This project is still a proposal. Call pm.accept with the user's words "
                                "to make it Active; it also accepts its work and risks.")
            for field in list(values):
                if field != "Name" and field not in ctx.types[db]:
                    ctx.wrap(db, field, values[field])      # refuses, listing the real fields
                if (db, field) in ACCEPT_ONLY:
                    raise PmRefusal(f"\"{field}\" is set by pm.accept when the user accepts the plan.")
                needs_words = (db, field) in ALWAYS_GROUNDED or ((db, field) in GROUNDED and not proposal)
                if needs_words and values[field] not in (None, "") and not grounded_ok:
                    raise PmRefusal(
                        f"{db} \"{values.get('Name') or (row and row.title) or '?'}\": {field} must come from "
                        f"the user. Put their exact words in `quote`, or ask them with pm.ask. Never guess.")
            if db == "Work" and _norm(str(values.get("Status", ""))) == "done" and not grounded_ok \
                    and not (values.get("Evidence") or (row and row.get("Evidence"))):
                raise PmRefusal("\"Done\" needs the user's words in `quote` or a link in Evidence.")
            if db == "Projects" and row is not None and row.get("Status") != "Proposed" \
                    and SCOPE_FIELDS & set(values) and not logs_change:
                raise PmRefusal("That changes the project's scope. Add a Log entry with Type \"Change\" "
                                "(what changes and why) in the same pm.update.")

            links = {f: values.pop(f) for f in list(values) if ctx.types[db].get(f) == "relation"}
            if db in ("Work", "Risks", "Log") and "Project" not in links and row is None and default_project:
                links["Project"] = default_project.title
            if db == "Work" and row is None and (values.get("Kind") or "Task") == "Task" \
                    and "Owner" not in links and not proposal:
                links["Owner"] = pm_setup.ME

            if row is None:
                name = values.pop("Name", None)
                if not name:
                    raise PmRefusal(f"A new {db} row needs a \"Name\" inside \"set\": "
                                    f"{{\"in\": \"{db}\", \"set\": {{\"Name\": \"...\", ...}}}}")
                if asking:
                    dup = next((q for q in ctx.items("Log") if _norm(q.title) == _norm(str(name))
                                and q.get("Status") == "Open"), None)
                    if dup is not None:
                        return {"done": [f'Already asked: "{dup.title}"'], "change_batch": None}
                props = {ctx.layout[db]["keys"]["Name"]: ctx.wrap(db, "Name", name)}
                for f, v in values.items():
                    w = ctx.wrap(db, f, v)
                    if w is not None:
                        props[ctx.layout[db]["keys"][f]] = w
                made = await rows_service.create_row_core(
                    conn, user_id, ctx.layout[db]["data_source_id"], title=str(name)[:200], properties=props)
                row = pm_check.Item(made.id, db, str(name))
                # Its choices, so later changes in the same call see them (a new
                # project's "Proposed" makes its new work proposals too).
                for f in values:
                    w = props.get(ctx.layout[db]["keys"][f])
                    if isinstance(w, dict) and w.get("type") == "select":
                        row.props[f] = w["select"]
                ctx.space.setdefault(db, []).append(row)
                if db == "Projects" and default_project is None:
                    default_project = row          # the rest of this call belongs to it
                ctx.receipt.append(f'Added to {db}: "{name}"' + _summary(values))
            else:
                for f, v in values.items():
                    await rows_service.update_row_property_core(
                        conn, user_id, ctx.layout[db]["data_source_id"], row.id,
                        ctx.layout[db]["keys"][f], ctx.wrap(db, f, v))
                if values:
                    ctx.receipt.append(f'{db} "{row.title}":' + _summary(values, lead=""))
            await _set_links(ctx, db, row, links)

        batch = db_changes.current_batch.get()
    return {"done": ctx.receipt, "change_batch": batch.id if batch else None,
            "undo": "The user can undo all of this in one step." if batch else ""}


def _summary(values: dict[str, Any], lead: str = " — ") -> str:
    if not values:
        return ""
    return lead + ", ".join(f"{k}: {v}" for k, v in values.items() if k != "Name")


def _is_the_user(name: str) -> bool:
    """The user, however the model names them (live 2026-12-06: "Project Owner (user)"
    became a second person next to "Me")."""
    n = re.sub(r"[^a-z ]", " ", name.lower())
    n = " ".join(n.split())
    return n in {"me", "i", "myself", "user", "the user", "you", "project owner", "project lead",
                 "project owner user", "owner", "self"} or n.endswith(" user")


async def _set_links(ctx: _Ctx, db: str, row: pm_check.Item, links: dict[str, Any]) -> None:
    for field, value in links.items():
        names = value if isinstance(value, list) else [value] if value not in (None, "") else []
        target = ctx.targets[db][field]
        ids = []
        for n in names:
            if target == "People" and _is_the_user(str(n)):
                n = pm_setup.ME
            hit = ctx.find(target, str(n))
            if hit is None and target == "People":
                person = await rows_service.create_row_core(
                    ctx.conn, ctx.user_id, ctx.layout["People"]["data_source_id"], title=str(n)[:120],
                    properties={ctx.layout["People"]["keys"]["Name"]: {"type": "title", "title": str(n)[:120]}})
                hit = pm_check.Item(person.id, "People", str(n))
                ctx.space["People"].append(hit)
                ctx.receipt.append(f'Added to People: "{n}"')
            if hit is None:
                raise PmRefusal(f"{field}: nothing in {target} is called \"{n}\".")
            if hit.id == row.id:
                raise PmRefusal(f"\"{row.title}\" can't be linked to itself.")
            ids.append(hit.id)
        await relations.set_links(ctx.conn, ctx.user_id, ctx.refs[db][field], row.id, ids)
        row.links[field] = ids
        if names:
            ctx.receipt.append(f'{db} "{row.title}": {field} → ' + ", ".join(map(str, names)))


async def _accept(conn, user_id, args, user_text, today) -> dict[str, Any]:
    if not quote_is_users(args.get("quote"), user_text):
        raise PmRefusal("Only the user can accept the plan. `quote` must be their words accepting it, "
                        "from this message. If they haven't said yes, show them the plan and ask.")
    async with conn.transaction():
        await db_changes.open_batch(conn)
        ctx = await _context(conn, user_id, create=False)
        if ctx is None:
            raise PmRefusal("There is no project yet.")
        project = ctx.project(args.get("project"))
        drop = {_norm(d) for d in args.get("drop") or []}
        lay = ctx.layout
        counts = {"accepted": 0, "dropped": 0}

        async def put(db, it, field, wrapper):
            await rows_service.update_row_property_core(
                conn, user_id, lay[db]["data_source_id"], it.id, lay[db]["keys"][field], wrapper)

        for db, real in (("Work", "To do"), ("Risks", "Open")):
            for it in ctx.items(db):
                if project.id not in it.links.get("Project", []) or it.get("Status") != "Proposed":
                    continue
                if _norm(it.title) in drop:
                    await put(db, it, "Status", ctx.wrap(db, "Status", "Dropped" if db == "Work" else "Closed"))
                    counts["dropped"] += 1
                    continue
                await put(db, it, "Status", ctx.wrap(db, "Status", real))
                if db == "Work" and it.get("Due"):
                    await put(db, it, "Baseline due", ctx.wrap(db, "Baseline due", it.get("Due").isoformat()))
                counts["accepted"] += 1
        if project.get("Status") == "Proposed":
            await put("Projects", project, "Status", ctx.wrap("Projects", "Status", "Active"))
        batch = db_changes.current_batch.get()
    return {"done": [f'Plan for "{project.title}" accepted: {counts["accepted"]} items are now real, '
                     f'{counts["dropped"]} dropped. Due dates saved as the baseline.'],
            "change_batch": batch.id if batch else None}


async def _undo(conn, user_id) -> dict[str, Any]:
    """Undo the newest agent batch from an EARLIER turn that is not undone yet."""
    this_turn = db_changes.current_batch.get()
    for b in await db_changes.list_batches(conn, user_id, limit=20):
        if b["undone"] or b["actor"] != "agent" or (this_turn and b["batch_id"] == this_turn.id):
            continue
        try:
            res = await db_changes.undo_batch(conn, user_id, b["batch_id"])
        except db_changes.UndoConflict as e:
            raise PmRefusal(f"Not undone: {e}. Tell the user which change they made by hand since.")
        n = len(res.rows_restored) + len(res.rows_trashed)
        return {"done": [f"Undone: {b['why'] or 'the last change'} ({n} row(s) put back)."]}
    raise PmRefusal("There is no agent change left to undo.")
