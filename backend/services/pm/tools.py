"""The project agents' tools (docs/pm-agent/AGENTS.md §5).

    pm.check     where the project is: phase, every step, the next step, the gate,
                 and (in Execution) the check's findings and today's questions
    pm.status    the numbers for a report, computed by code; builds the status page
    pm.update    change several records at once (one undoable batch)
    pm.ask       record a question for someone (when the agent doesn't know)
    pm.accept    the user validates a step ({step}), or approves the phase (no step):
                 the charter, the plan (baseline saved), the end of execution, the close
    pm.reopen    go back to an earlier phase, in the user's words
    pm.research  search the web; every result is saved (Sources) and reused
    pm.schedule  the critical path and dates, computed by code
    pm.undo      undo the agent's last change

The rules live HERE, as refusals, not in the prompt (the first attempts'
lesson: a written hint doesn't hold, a refusal that names the right tool does).
The main ones:

* The phase: work that belongs to another phase is refused (phases.guard).
* Grounding: a fact must quote the user's words this turn, the proposal the
  project started from, or a saved search result. Code checks the quote, and
  that the numbers and years in the value are in it. What has no source is
  asked (pm.ask) or written down as an Assumption.
* "Done" needs the user's words or a piece of evidence (a link).
* Approvals: only pm.accept, only with the user's own words this turn.
"""
from __future__ import annotations

import asyncio
import re
from contextvars import ContextVar
from datetime import date, timedelta
from typing import Any

import asyncpg

from services.db import changes as db_changes
from services.db import relations
from services.db import rows as rows_service
from services.db.connection import get_pool
from services.pm import check as pm_check
from services.pm import pages as pm_pages
from services.pm import phases as ph
from services.pm import schedule as pm_schedule
from services.pm import setup as pm_setup

MAX_NEW_WORK = 25
MAX_TEXT = 400
#: longer text fields (a search result's excerpt, the names it gives)
LONG_TEXT = {("Sources", "Excerpt"): 1600, ("Sources", "Entities"): 900, ("Projects", "Business case"): 1200,
             ("Projects", "In scope"): 900, ("Projects", "Out of scope"): 900, ("Projects", "Result"): 900}
MAX_QUERIES = 6
RESULTS_PER_QUERY = 8
REVIEW_BATCH = 10

#: fields that state a fact the user must have said (unless the row is a proposal)
GROUNDED = {
    ("Work", "Due"), ("Work", "Owner"),
    ("Risks", "Probability"), ("Risks", "Impact"), ("Risks", "Owner"),
}
#: never written without a source (the user, the proposal, a saved search result)
SOURCED = {("Projects", f) for f in ("Business case", "Goal", "Success measure", "In scope", "Out of scope",
                                      "Landing", "Target end", "Start", "Result")}
DATABASES = ("Projects", "Work", "Risks", "Log", "People", "Costs", "Sources")


class PmRefusal(Exception):
    """The tool refused; the message says why and what to do instead."""


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

_PROJECT = {"type": "string", "description": "Project name (optional when there is only one)."}

PM_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "pm.check",
        "description": "Where the project is, computed by code: its phase, every step of the phase and "
                       "what each still lacks, the next step (with what the user's course notes say it "
                       "needs), and what the phase's gate still needs. In Execution also the check's "
                       "findings and at most 3 questions for today. Call it first, every turn.",
        "input_schema": {"type": "object", "properties": {"project": _PROJECT}},
    },
    {
        "name": "pm.status",
        "description": "The numbers for a status report, computed by code (done, late, milestones against "
                       "the baseline, risks, budget, questions), every row by its exact name, and the "
                       "links to the project's pages. Builds the status page. Write reports only from it.",
        "input_schema": {"type": "object", "properties": {"project": _PROJECT}},
    },
    {
        "name": "pm.update",
        "description": "Create or change project records (Projects, Work, Risks, Log, People, Costs, "
                       "Sources) in one undoable step. Fields by NAME, e.g. {\"in\": \"Work\", \"row\": "
                       "\"Train model\", \"set\": {\"Status\": \"Done\"}}. Leave out \"row\" to create. "
                       "Dates YYYY-MM-DD. Links (Project, Owner, Milestone, Blocked by, Asked of, Sponsor, "
                       "Stakeholders, For) take row names. Each change may carry its own \"quote\": the "
                       "exact words (from the user's message, the project's proposal, or a saved search "
                       "result) its facts come from. A fact without a source is refused: ask with pm.ask, "
                       "or record it in the Log as Type \"Assumption\".",
        "input_schema": {
            "type": "object",
            "properties": {
                "why": {"type": "string", "description": "One short line: why these changes."},
                "quote": {"type": "string",
                          "description": "Exact words these facts come from (for every change without its own)."},
                "project": _PROJECT,
                "source_note": {"type": "string",
                                "description": "The id of the note the project comes from (a proposal, a brief): "
                                               "it becomes the project's source page and quotes may come from "
                                               "it. Give it when creating the project, or once for a project "
                                               "that has no source yet."},
                "changes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "in": {"type": "string", "enum": list(DATABASES)},
                            "row": {"type": "string", "description": "Name of the row to change; omit to create."},
                            "set": {"type": "object", "description": "{field name: value}"},
                            "quote": {"type": "string", "description": "The exact words this change's facts come from."},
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
        "description": "Record a question that must be answered (instead of guessing). Shows on the "
                       "project's page until answered.",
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
        "description": "ONLY when the user says so, in their words this turn (`quote`). With `step` "
                       "(a step key or title from pm.check): the user validates that step; drafts of it "
                       "become agreed. `skip`: true skips an optional step. Without `step`: the user "
                       "approves the whole phase (the charter, the plan, the end of execution, the "
                       "close): refused while pm.check's gate lists anything. `drop` = names of proposals "
                       "the user rejected.",
        "input_schema": {
            "type": "object",
            "properties": {
                "quote": {"type": "string"},
                "step": {"type": "string"},
                "skip": {"type": "boolean"},
                "project": _PROJECT,
                "drop": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["quote"],
        },
    },
    {
        "name": "pm.reopen",
        "description": "Go back to an earlier phase (Initiate, Plan or Execute), only when the user asks, "
                       "in their words (`quote`). Going back to Initiate turns planned work back into "
                       "proposals and clears the baseline.",
        "input_schema": {
            "type": "object",
            "properties": {"phase": {"type": "string", "enum": ["Initiate", "Plan", "Execute"]},
                           "quote": {"type": "string"}, "project": _PROJECT},
            "required": ["phase", "quote"],
        },
    },
    {
        "name": "pm.research",
        "description": "Search the public web for the project: competitors, other ways of solving the "
                       "problem, benchmarks, prices, regulations. Write several short, general queries "
                       "(no personal details). EVERY result is saved in Sources (\"S1 — …\"); a query "
                       "already searched returns its saved results, so the same question gives the same "
                       "evidence. Then review every result with pm.update: Status \"Used\" with Kind and "
                       "every name it mentions in Entities, or Status \"Not relevant\".",
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "enum": ["Competitors", "Benchmarks", "Prices", "Stakeholders",
                                                     "Risks", "Regulation", "Other"]},
                "queries": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_QUERIES},
                "project": _PROJECT,
            },
            "required": ["topic", "queries"],
        },
    },
    {
        "name": "pm.schedule",
        "description": "Planning: compute the schedule by code (critical path method, Sunday-Thursday "
                       "workdays) from the tasks' estimates, the milestones and \"Blocked by\", and write "
                       "every Start and Due. Returns the end date, the buffer before the target end, the "
                       "critical path and what to fix. Never write plan dates by hand.",
        "input_schema": {"type": "object", "properties": {"project": _PROJECT}},
    },
    {
        "name": "pm.undo",
        "description": "Undo the agent's last project change (everything one earlier turn changed), only "
                       "when the user asks to undo. Refuses if the user edited those rows since.",
        "input_schema": {"type": "object", "properties": {}},
    },
]

PM_TOOL_NAMES = {t["name"] for t in PM_TOOL_SCHEMAS}
#: every project agent gets these
SHARED_TOOLS = ["pm.check", "pm.status", "pm.update", "pm.ask", "pm.accept", "pm.reopen", "pm.undo"]


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _norm(s: str) -> str:
    s = str(s).lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace(" ", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip(" \t\n\"'.,!?:;")


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9%²³µ]+", _norm(s))


def grounded_in(quote: str | None, *texts: str | None) -> bool:
    """True when `quote` is really in one of `texts` (normalized; a long quote may
    differ in a few words, as models drop or change small words)."""
    q = _norm(quote or "")
    if len(q) < 2:
        return False
    for t in texts:
        if t and q in _norm(t):
            return True
    qw = _words(q)
    if len(qw) < 8:
        return False
    need = len(qw) * 0.85
    for t in texts:
        if not t:
            continue
        tw = _words(t)
        first = set(qw[:3])
        for i, w in enumerate(tw):
            if w not in first:
                continue
            window = tw[max(0, i - 3): i + len(qw) + 3]
            pool = list(window)
            hit = 0
            for x in qw:
                if x in pool:
                    pool.remove(x)
                    hit += 1
            if hit >= need:
                return True
    return False


def quote_is_users(quote: str | None, user_text: str) -> bool:
    """True when `quote` really is (part of) what the user typed this turn."""
    q = _norm(quote or "")
    return len(q) >= 2 and q in _norm(user_text)


_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def numbers_in(text: Any) -> set[str]:
    return {n.replace(",", ".").rstrip("0").rstrip(".") if "." in n.replace(",", ".") else n
            for n in _NUM.findall(str(text or ""))}


def _parse_date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise PmRefusal(f"{field}: \"{value}\" is not a date. Use YYYY-MM-DD.")


#: the most text read from a workspace for quotes (a 300-page PDF is ~1M characters)
SOURCE_TEXT_MAX = 600_000

#: the workspace this turn runs in (its home note id), set by `execute`
_WORKSPACE: ContextVar[str | None] = ContextVar("pm_workspace", default=None)


def workspace_url(note_id: str) -> str:
    return f"/brain/workspace/{note_id}"


def project_of_workspace(projects: list[pm_check.Item], note_id: str | None) -> pm_check.Item | None:
    """The project whose workspace (home note) this is."""
    if not note_id:
        return None
    return next((p for p in projects if pm_pages.note_id_of(p.get("Workspace")) == note_id), None)


class _Ctx:
    """One tool call's view of the PM space."""

    def __init__(self, conn: asyncpg.Connection, user_id: str, layout: dict[str, Any]):
        self.conn, self.user_id, self.layout = conn, user_id, layout
        self.workspace: str | None = _WORKSPACE.get()
        self.types: dict[str, dict[str, str]] = {}
        self.refs: dict[str, dict[str, relations.RelationRef]] = {}
        self.targets: dict[str, dict[str, str]] = {}
        self.space: dict[str, list[pm_check.Item]] = {}
        self.receipt: list[str] = []
        self._sources: dict[str, str] = {}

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

    def mine(self, db: str, project: pm_check.Item) -> list[pm_check.Item]:
        return [i for i in self.items(db) if project.id in i.links.get("Project", [])]

    def find(self, db: str, name: str, *, project: pm_check.Item | None = None) -> pm_check.Item | None:
        """A row by id or by exact name (case-insensitive). Ambiguous = refusal."""
        for it in self.items(db):
            if it.id == name:
                return it
        hits = [it for it in self.items(db) if _norm(it.title) == _norm(name)]
        if not hits:
            # "M1" for "M1 Pilot area & data acquisition" (live 2026-12-06), "S3" for a source:
            # a short name is fine when exactly one row starts with it.
            hits = [it for it in self.items(db) if _norm(it.title).startswith(_norm(name) + " ")]
            if len(hits) > 1 and project is not None:
                hits = [h for h in hits if project.id in h.links.get("Project", [])] or hits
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
        here = project_of_workspace(projects, self.workspace)
        if here is not None:
            return here                 # in a project's workspace, "the project" is that one
        if self.workspace:
            # live 2026-12-11: "Which project? ASAL…, SAHIL" in a workspace that was about to become one
            raise PmRefusal("This workspace is not a project yet. Make it one: pm.update with "
                            "{\"in\": \"Projects\", \"set\": {\"Name\": ...}} (it becomes this workspace's "
                            "project), or name an existing project to work on it here.")
        live = [p for p in projects if p.get("Status") not in ("Done", "Stopped")]
        if len(live) == 1:
            return live[0]
        if not live:
            raise PmRefusal("There is no project yet. Create one first: pm.update with "
                            "{\"in\": \"Projects\", \"set\": {\"Name\": ...}}.")
        raise PmRefusal("Which project? " + ", ".join(f'"{p.title}"' for p in live) + ".")

    def view(self, project: pm_check.Item, today: date) -> ph.View:
        return ph.View(self.space, project, today)

    async def source_text(self, project: pm_check.Item | None) -> str:
        """What the project's quotes may come from besides the user's words: the
        proposal page, and the project's workspace (its note and the text of every
        source in it: a dropped proposal PDF, a document, a link)."""
        if project is None:
            return ""
        parts = []
        workspace = pm_pages.note_id_of(project.get("Workspace"))
        if workspace is None and self.workspace and \
                project_of_workspace(self.items("Projects"), self.workspace) in (None, project):
            workspace = self.workspace      # made in this workspace a moment ago, linked at the end of the call
        for nid, with_sources in ((pm_pages.note_id_of(project.get("Source page")), False), (workspace, True)):
            if nid and nid not in self._sources:
                self._sources[nid] = await self._note_text(nid, sources=with_sources)
            if nid:
                parts.append(self._sources[nid])
        return "\n".join(p for p in parts if p)

    async def _note_text(self, nid: str, *, sources: bool) -> str:
        row = await self.conn.fetchrow(
            "SELECT content_text, content FROM notes WHERE id = $1 AND user_id = $2", nid, self.user_id)
        text = ""
        if row is not None:
            text = row["content_text"] or ""
            if not text and row["content"]:
                text = " ".join(_block_text(b) for b in row["content"])
        if sources:
            try:
                chunks = await self.conn.fetch(
                    "SELECT c.chunk_text FROM resource_chunks c JOIN note_resources r ON r.id = c.resource_id "
                    "WHERE c.note_id = $1 AND c.user_id = $2 ORDER BY r.order_index, c.chunk_index",
                    nid, self.user_id)
                text = "\n".join([text, *(c["chunk_text"] for c in chunks)])[:SOURCE_TEXT_MAX]
            except asyncpg.UndefinedTableError:
                pass
        return text

    def research_text(self, project: pm_check.Item | None) -> str:
        if project is None:
            return ""
        return "\n".join(f"{s.title}\n{s.get('Excerpt') or ''}" for s in self.mine("Sources", project))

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
            limit = LONG_TEXT.get((db, field), MAX_TEXT)
            if len(text) > limit:
                raise PmRefusal(f"\"{field}\" is too long ({len(text)} characters, limit {limit}). Keep it short.")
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
            if field == "Estimate" and not 0 < n <= 250:
                raise PmRefusal("Estimate is workdays of effort, between 0.5 and 250.")
            return {"type": "number", "number": int(n) if n.is_integer() else n}
        if t == "url":
            return {"type": "url", "url": str(value)}
        raise PmRefusal(f"\"{field}\" can't be set by this tool.")


def _block_text(b: Any) -> str:
    if isinstance(b, dict):
        out = []
        c = b.get("content")
        if isinstance(c, list):
            out += [x.get("text", "") if isinstance(x, dict) else "" for x in c]
            out += [_block_text(x) for x in c if isinstance(x, dict) and x.get("type") == "link"]
        elif isinstance(c, dict):
            for row in c.get("rows", []):
                for cell in row.get("cells", []):
                    out.append(_block_text({"content": cell if isinstance(cell, list) else cell.get("content", [])}))
        out += [_block_text(x) for x in b.get("children") or []]
        return " ".join(x for x in out if x)
    return ""


async def _context(conn: asyncpg.Connection, user_id: str, *, create: bool) -> _Ctx | None:
    layout = await (pm_setup.ensure_space(conn, user_id) if create else pm_setup.get_layout(conn, user_id))
    if layout is None:
        return None
    if pm_setup.version(layout) < pm_setup.VERSION:
        layout = await pm_setup.upgrade_space(conn, user_id, layout)
    if not layout["Work"].get("select_names"):
        layout = await pm_setup.repair_select_codes(conn, user_id, layout)
    ctx = _Ctx(conn, user_id, layout)
    await ctx.load()
    return ctx


async def project_phase(user_id: str, query: str = "", workspace: str | None = None) -> str | None:
    """The phase of the project a message is about (for the engine's choice of
    agent). In a project's workspace: that project. Elsewhere: the project named
    in the message, else the only live one, else the latest."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        layout = await pm_setup.get_layout(conn, user_id)
        if layout is None:
            return None
        space = await pm_check.load_space(conn, user_id, {"Projects": layout["Projects"]})
    if workspace:
        here = project_of_workspace(space.get("Projects", []), workspace)
        return ph.project_phase(here) if here is not None else None
    projects = [p for p in space.get("Projects", []) if p.get("Status") not in ("Done", "Stopped")]
    if not projects:
        return None
    q = _norm(query)
    named = [p for p in projects if _norm(p.title) and _norm(p.title) in q]
    if not named:
        named = [p for p in projects if any(len(w) > 3 and w in q.split() for w in _words(p.title)[:2])]
    pick = named[0] if len(named) == 1 else (projects[0] if len(projects) == 1 else
                                             max(projects, key=lambda p: p.updated or 0))
    return ph.project_phase(pick)


async def project_workspaces(user_id: str) -> list[dict[str, Any]]:
    """Every project that has a workspace: its note, title, phase and status."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        layout = await pm_setup.get_layout(conn, user_id)
        if layout is None:
            return []
        space = await pm_check.load_space(conn, user_id, {"Projects": layout["Projects"]})
    out = []
    for p in space.get("Projects", []):
        nid = pm_pages.note_id_of(p.get("Workspace"))
        if nid:
            out.append({"note_id": nid, "title": p.title, "phase": ph.project_phase(p),
                        "status": p.get("Status"), "updated": p.updated.isoformat() if p.updated else None})
    out.sort(key=lambda x: x["updated"] or "", reverse=True)
    return out


async def workspace_state(user_id: str, note_id: str, today: date | None = None) -> dict[str, Any]:
    """What a workspace shows of its project: the phase, every step of it, the
    next one, and the pages (read-only notes built from the records). Read only:
    nothing is made or upgraded here."""
    today = today or date.today()
    pool = await get_pool()
    async with pool.acquire() as conn:
        layout = await pm_setup.get_layout(conn, user_id)
        if layout is None:
            return {"project": None}
        space = await pm_check.load_space(conn, user_id, layout)
    project = project_of_workspace(space.get("Projects", []), note_id)
    if project is None:
        return {"project": None}
    phase = ph.project_phase(project)
    w = ph.where_for(ph.View(space, project, today), phase)
    nxt = w.get("next_step")
    steps = [{"key": s["key"], "title": s["title"], "required": s["required"], "state": s["state"]}
             for s in w["steps"]]
    if phase == "Execute":
        say = "Say \"check-in\" in the AI panel, or tell it what happened."
    elif nxt is not None:
        say = (f"Ask the AI panel to draft \"{nxt['title']}\"" if nxt["state"] == "missing"
               else f"Read the draft of \"{nxt['title']}\"; say \"yes\" or correct it in your own words")
    elif w["gate"]["ready"]:
        say = f"Every step is done. Say \"approve the {ph.OUTPUT[phase]}\" to move on."
    else:
        say = "; ".join(w["gate"]["missing"][:2])
    if project.get("Status") in ("Done", "Stopped"):
        say = f"This project is {project.get('Status').lower()}."
    pages = {k: pm_pages.note_id_of(project.get(f)) for k, f in pm_pages.PAGE_FIELD.items()
             if pm_pages.note_id_of(project.get(f))}
    return {
        "project": {"id": project.id, "title": project.title, "phase": phase,
                    "status": project.get("Status"), "agent": ph.AGENT_NAME[phase]},
        "phases": list(ph.PHASES),
        "steps": steps,
        "next": ({"key": nxt["key"], "title": nxt["title"], "n": nxt["n"], "of": nxt["of"],
                  "state": nxt["state"]} if nxt else None),
        "gate_ready": w["gate"]["ready"],
        "say": say,
        "pages": pages,
        "records": layout["Projects"].get("database_id"),
    }


# ---------------------------------------------------------------------------
# The tools
# ---------------------------------------------------------------------------

async def execute(tool: str, args: dict[str, Any], user_id: str, *, user_text: str = "",
                  today: date | None = None, workspace: str | None = None) -> dict[str, Any]:
    token = _WORKSPACE.set(workspace)
    try:
        return await _execute(tool, args, user_id, user_text=user_text, today=today)
    finally:
        _WORKSPACE.reset(token)


async def _execute(tool: str, args: dict[str, Any], user_id: str, *, user_text: str,
                   today: date | None) -> dict[str, Any]:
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
        if tool == "pm.reopen":
            return await _reopen(conn, user_id, args, user_text, today)
        if tool == "pm.research":
            return await _research(conn, user_id, args, today)
        if tool == "pm.schedule":
            return await _schedule(conn, user_id, args, today)
        if tool == "pm.undo":
            return await _undo(conn, user_id)
    raise PmRefusal(f"unknown tool {tool}")


def _page_links(project: pm_check.Item) -> dict[str, str]:
    out = {k: project.get(f) for k, f in pm_pages.PAGE_FIELD.items() if project.get(f)}
    if project.get("Workspace"):
        out["workspace"] = project.get("Workspace")
    return out


async def _check(conn, user_id, args, today) -> dict[str, Any]:
    ctx = await _context(conn, user_id, create=False)
    if ctx is None or not ctx.items("Projects"):
        return {"no_project": True, "phase": "Initiate", "agent": "Initiation",
                "next": "No project yet. Start one from the user's proposal or idea: create the Projects row "
                        "(pm.update), then draft the charter steps."}
    project = ctx.project(args.get("project"))
    v = ctx.view(project, today)
    w = ph.where(v)
    out: dict[str, Any] = {"project": project.title, **w, "pages": _page_links(project)}
    questions = []
    if w["phase"] == "Execute":
        findings = pm_check.run_check(ctx.space, today, project_id=project.id)
        out["health"] = pm_check.health(findings)
        out["findings"] = [{"level": f.level, "about": f.title, "problem": f.message} for f in findings[:12]]
        questions = [{"ask": q.ask, "who": q.who, "about": q.title, "why": q.message}
                     for q in pm_check.todays_questions(findings)]
    else:
        nxt = w.get("next_step")
        if nxt:
            questions = [{"ask": f"{w['agent']}: step {nxt['n']} of {nxt['of']} ({nxt['title']})"
                                 + (" is ready for your OK" if nxt["state"] == "ready" else " needs: "
                                    + "; ".join(nxt["missing"][:2])), "who": "you", "about": nxt["title"]}]
        elif w["gate"]["ready"]:
            questions = [{"ask": f"Everything in {w['agent']} is validated: approve the {ph.OUTPUT[w['phase']]}?",
                          "who": "you", "about": project.title}]
    # The results still to review, with what they say: the next turn has no search
    # output in its history (lab 2026-12-11: the model tried to open them as notes).
    todo = [s for s in ctx.mine("Sources", project) if (s.get("Status") or "Unreviewed") == "Unreviewed"]
    if todo:
        out["to_review"] = {
            "how": "One pm.update for these: {\"in\": \"Sources\", \"row\": \"S<n>\", \"set\": {\"Status\": "
                   "\"Used\", \"Kind\": ..., \"Entities\": \"every name it gives; separated by ;\"}} or "
                   "{\"Status\": \"Not relevant\"}.",
            "results": [{"row": s.title, "url": s.get("URL"), "excerpt": (s.get("Excerpt") or "")[:700]}
                        for s in todo[:REVIEW_BATCH]],
            "more_after_these": max(0, len(todo) - REVIEW_BATCH)}
    open_q = [q.title for q in ctx.mine("Log", project) if q.get("Type") == "Question" and q.get("Status") == "Open"]
    out["questions_for_today"] = questions[:3]
    out["open_questions"] = open_q[:15]
    return out


async def _status(conn, user_id, args, today) -> dict[str, Any]:
    ctx = await _context(conn, user_id, create=False)
    if ctx is None or not ctx.items("Projects"):
        return {"no_project": True}
    project = ctx.project(args.get("project"))

    def mine(db):
        return ctx.mine(db, project)

    work = mine("Work")
    tasks = [w for w in work if (w.get("Kind") or "Task") == "Task"]
    week_ago = today - timedelta(days=7)
    by_id = {w.id: w for w in ctx.items("Work")}
    findings = pm_check.run_check(ctx.space, today, project_id=project.id)
    milestones = []
    for m in (w for w in work if w.get("Kind") == "Milestone"):
        kids = [by_id[k] for k in m.links.get("Tasks", []) if k in by_id and by_id[k].get("Kind") != "Deliverable"]
        milestones.append({"name": m.title, "due": m.get("Due") and m.get("Due").isoformat(),
                           "baseline_due": m.get("Baseline due") and m.get("Baseline due").isoformat(),
                           "status": m.get("Status"),
                           "tasks_done": sum(1 for k in kids if k.get("Status") == "Done"),
                           "tasks": len(kids)})
    risks = sorted((r for r in mine("Risks") if r.get("Status") in ("Open", "Watching", "Proposed")),
                   key=lambda r: -(r.get("Score") or 0))
    log = mine("Log")
    v = ctx.view(project, today)
    out = {
        "project": project.title,
        "phase": ph.project_phase(project),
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
        "top_risks": [{"risk": r.title, "score": r.get("Score"), "response": r.get("Response"),
                       "status": r.get("Status")} for r in risks[:5]],
        "budget": pm_pages.totals(v),
        "open_questions": [q.title for q in log if q.get("Type") == "Question" and q.get("Status") == "Open"],
        "decisions_this_week": [d.title for d in log if d.get("Type") == "Decision"
                                and d.updated and d.updated.date() >= week_ago],
        "days_slipped": sum(max(0, (t.get("Due") - t.get("Baseline due")).days) for t in work
                            if t.get("Due") and t.get("Baseline due")),
        # Every row by its exact name (live 2026-12-06: with counts only, the model
        # guessed task and risk names to set owners and missed).
        "rows": {"Work": [_row_line(ctx, w) for w in work[:ROWS_SHOWN]],
                 "Risks": [_row_line(ctx, r) for r in mine("Risks")[:ROWS_SHOWN]],
                 "Costs": [_row_line(ctx, c) for c in mine("Costs")[:ROWS_SHOWN]],
                 "People": [p.title for p in v.stakeholders()]},
    }
    if out["phase"] in ("Execute", "Close"):
        async with conn.transaction():
            await _build_pages(ctx, project, today, kinds=("status",))
    out["pages"] = _page_links(project)
    return out


ROWS_SHOWN = 40


def _row_line(ctx: _Ctx, it: pm_check.Item) -> dict[str, Any]:
    people = {p.id: p.title for p in ctx.items("People")}
    work = {w.id: w.title for w in ctx.items("Work")}
    out: dict[str, Any] = {"name": it.title, "status": it.get("Status")}
    for f in ("Kind", "Estimate", "Amount", "Currency"):
        if it.get(f) not in (None, ""):
            out[f.lower()] = it.get(f)
    for f in ("Start", "Due", "Baseline due"):
        if it.get(f):
            out[f.lower().replace(" ", "_")] = it.get(f).isoformat()
    owners = [people[i] for i in it.links.get("Owner", []) if i in people]
    if owners:
        out["owner"] = ", ".join(owners)
    ms = [work[i] for i in it.links.get("Milestone", []) if i in work]
    if ms:
        out["milestone"] = ms[0]
    waits = [work[i] for i in it.links.get("Blocked by", []) if i in work]
    if waits:
        out["blocked_by"] = waits
    return out


SHAPE = ('Each change is an object: {"in": "Work", "set": {"Name": "Write the survey", "Kind": "Deliverable"}} '
         'to add a row, or {"in": "Work", "row": "Write the survey", "set": {"Status": "Done"}} to change one.')


def _project_of(ctx: _Ctx, db: str, row: pm_check.Item | None, values: dict[str, Any],
                default_project: pm_check.Item | None) -> pm_check.Item | None:
    if db == "Projects":
        return row or default_project
    if row is not None:
        pid = (row.links.get("Project") or [None])[0]
        hit = next((p for p in ctx.items("Projects") if p.id == pid), None)
        if hit is not None:
            return hit
    pn = values.get("Project")
    if isinstance(pn, str) and pn:
        return ctx.find("Projects", pn) or default_project
    return default_project


async def _update(conn, user_id, args, user_text, today, *, asking: bool = False) -> dict[str, Any]:
    change_list = args.get("changes") or []
    if not isinstance(change_list, list) or not change_list:
        raise PmRefusal("Nothing to change: `changes` is empty. " + SHAPE)
    for i, c in enumerate(change_list, 1):
        if not isinstance(c, dict) or not isinstance(c.get("set") or {}, dict):
            raise PmRefusal(f"Change {i} is not in the right shape. " + SHAPE)
    call_quote = args.get("quote")

    async with conn.transaction():
        await db_changes.open_batch(conn)
        ctx = await _context(conn, user_id, create=True)
        creates_project = any(c.get("in") == "Projects" and not c.get("row") for c in change_list)
        if creates_project and ctx.workspace:
            here = project_of_workspace(ctx.items("Projects"), ctx.workspace)
            if here is not None:
                raise PmRefusal(f"This workspace is already the project \"{here.title}\". A new project "
                                "needs its own workspace; change this one with {\"row\": \"" + here.title + "\"}.")
        default_project = None
        if not creates_project:
            try:
                default_project = ctx.project(args.get("project"))
            except PmRefusal:
                if any(c.get("in") in ("Work", "Risks", "Log", "Costs", "Sources") for c in change_list):
                    raise

        if default_project is not None and args.get("source_note") and not default_project.get("Source page"):
            # an existing project gets the proposal it came from (quotes may then come from it)
            await _attach_source(ctx, default_project, args["source_note"], "")
            if not default_project.get("Source page"):
                raise PmRefusal("source_note: no note with that id. Use the id brain.search_brain gave.")

        new_work = sum(1 for c in change_list if c.get("in") == "Work" and not c.get("row"))
        if new_work > MAX_NEW_WORK:
            raise PmRefusal(f"{new_work} new work items at once is too many (limit {MAX_NEW_WORK}). "
                            "Detail only the next 2 to 4 weeks; later work stays as milestones.")
        logs_change = any(c.get("in") == "Log" and _norm(str((c.get("set") or {}).get("Type", ""))) == "change"
                          for c in change_list)
        touched: list[pm_check.Item] = []

        for c in change_list:
            db, values = c.get("in"), dict(c.get("set") or {})
            if db not in DATABASES:
                raise PmRefusal(f"\"in\" must be one of {', '.join(DATABASES)}.")
            if db == "Work" and "Part of" in values:
                values["Milestone"] = values.pop("Part of")
            if db == "Projects" and not c.get("row"):
                # a new project always starts in Initiation, as a proposal
                if _norm(str(values.get("Phase") or "initiate")) != "initiate":
                    raise PmRefusal("A new project starts in Initiation; its phase moves only through the gates.")
                values.pop("Phase", None)
                values.pop("Status", None)
            row = ctx.find(db, c["row"], project=default_project) if c.get("row") else None
            if c.get("row") and row is None:
                raise PmRefusal(
                    f"No row called \"{c['row']}\" in {db}. Rows: "
                    + ", ".join(f'"{x.title}"' for x in ctx.items(db)[:12]) + ". "
                    f"\"row\" only names a row that already exists. "
                    f"To ADD it, leave out \"row\" and put the name in \"set\": "
                    f"{{\"in\": \"{db}\", \"set\": {{\"Name\": \"{c['row']}\", ...}}}}")
            for field in list(values):
                if field != "Name" and field not in ctx.types[db]:
                    ctx.wrap(db, field, values[field])      # refuses, listing the real fields
            target = _project_of(ctx, db, row, values, default_project)
            phase = ph.project_phase(target) if target is not None else "Initiate"
            refusal = ph.guard(phase, db, row, values, logs_change=logs_change)
            if refusal:
                raise PmRefusal(refusal)

            # New rows in a project that is not approved yet are drafts.
            if row is None and db in ("Work", "Risks", "Costs") and "Status" not in values and target is not None:
                if phase in ("Initiate", "Plan") or target.get("Status") == "Proposed":
                    values["Status"] = "Proposed"
            if row is None and db == "Work" and "Status" not in values:
                values["Status"] = "To do"
            if row is None and db == "Costs" and "Status" not in values:
                values["Status"] = "Planned"
            status_after = values.get("Status", row.get("Status") if row else None)
            # a draft the user hasn't agreed yet (a project row is never a "draft" of a fact)
            proposal = db in ("Work", "Risks", "Costs") and _norm(str(status_after or "")) == "proposed"

            if row is not None and row.get("Status") == "Proposed" and "Status" in values \
                    and _norm(str(values["Status"])) not in ("proposed", "dropped") and db in ("Work", "Risks"):
                raise PmRefusal("This is still a proposal. Only pm.accept makes it real (with the user's words): "
                                "a step's drafts with pm.accept {step}, the plan's tasks at the plan's approval.")
            if db == "Projects" and "Status" in values and row is not None \
                    and _norm(str(values["Status"])) in ("active", "done"):
                raise PmRefusal("A project becomes Active when the plan is approved and Done when it is closed: "
                                "pm.accept with no step, in the user's words.")

            # -- grounding -------------------------------------------------
            quote = c.get("quote") or call_quote
            by_user = quote_is_users(quote, user_text)
            source = await ctx.source_text(target)
            if quote and db == "Sources":
                quote = None          # a review is checked against the result itself (_source_review)
            if quote and not by_user and not grounded_in(quote, user_text, source, ctx.research_text(target)):
                raise PmRefusal(f"{db} \"{values.get('Name') or (row and row.title) or '?'}\": the quote is not in "
                                "the user's message, the project's proposal or a saved search result. Quote "
                                "the exact words, or ask with pm.ask.")
            label = values.get("Name") or (row and row.title) or "?"
            for field in list(values):
                v = values[field]
                if v in (None, ""):
                    continue
                needs = (db, field) in SOURCED or ((db, field) in GROUNDED and not proposal)
                if (db, field) in GROUNDED and not proposal and not by_user:
                    raise PmRefusal(f"{db} \"{label}\": {field} must come from the user. Put their exact words "
                                    "in `quote`, or ask them with pm.ask. Never guess.")
                if needs and not quote:
                    raise PmRefusal(f"{db} \"{label}\": {field} needs its source. Add \"quote\": the exact words "
                                    "from the user's message or the project's proposal. If nobody said it, ask "
                                    "with pm.ask, or record it in the Log as Type \"Assumption\".")
                if (needs or (db, field) in GROUNDED) and field in ("Success measure", "Result", "Target end", "Due",
                                                                    "Start") \
                        and quote and not proposal:
                    _numbers_from(quote, v, f"{db} \"{label}\": {field}",
                                  date_field=field in ("Target end", "Due", "Start"))
            if db == "Work" and row is None and values.get("Kind") == "Deliverable" and not quote:
                raise PmRefusal(f"Deliverable \"{label}\": add \"quote\", the words from the user or the proposal "
                                "that name it. A deliverable nobody named is an assumption: ask with pm.ask.")
            if db == "Work" and phase == "Plan" and ("Due" in values or "Start" in values) and not by_user:
                raise PmRefusal("In Planning the dates are computed by pm.schedule from the estimates and the "
                                "order. Set a date by hand only when the user gives it (their words in `quote`).")
            if db == "Costs" and values.get("Amount") not in (None, ""):
                _amount_grounded(ctx, target, values, row, quote, user_text, source)
            if db == "Sources":
                _source_review(row, values)
            if db == "Work" and _norm(str(values.get("Status", ""))) == "done" and not by_user \
                    and not (values.get("Evidence") or (row and row.get("Evidence"))):
                raise PmRefusal("\"Done\" needs the user's words in `quote` or a link in Evidence.")

            links = {f: values.pop(f) for f in list(values) if ctx.types[db].get(f) == "relation"}
            if db in ("Work", "Risks", "Log", "Costs", "Sources") and "Project" not in links and row is None \
                    and default_project:
                links["Project"] = default_project.title
            if db == "Work" and row is None and (values.get("Kind") or "Task") == "Task" \
                    and "Owner" not in links and not proposal:
                links["Owner"] = pm_setup.ME
            if db == "Projects" and "Stakeholders" in links and row is not None:
                # additive: naming one more stakeholder never removes the others
                have = [p.title for p in ctx.items("People") if p.id in row.links.get("Stakeholders", [])]
                new = links["Stakeholders"] if isinstance(links["Stakeholders"], list) else [links["Stakeholders"]]
                links["Stakeholders"] = list(dict.fromkeys(have + [str(x) for x in new]))

            if row is None:
                name = values.pop("Name", None)
                if not name:
                    raise PmRefusal(f"A new {db} row needs a \"Name\" inside \"set\": "
                                    f"{{\"in\": \"{db}\", \"set\": {{\"Name\": \"...\", ...}}}}")
                same = ctx.find(db, str(name), project=target) if db != "Projects" else ctx.find(db, str(name))
                if same is not None and (db in ("Projects", "People") or target is None
                                         or target.id in same.links.get("Project", [])):
                    if asking and db == "Log" and same.get("Status") == "Open":
                        return {"done": [f'Already asked: "{same.title}"'], "change_batch": None}
                    # A rerun names the same thing again: change it instead of adding a twin.
                    row = same
                    if same.get("Status") != "Proposed":
                        values.pop("Status", None)
                    for f, val in values.items():
                        await _put(ctx, db, row, f, val)
                    if values:
                        ctx.receipt.append(f'{db} "{row.title}" (already there):' + _summary(values, lead=""))
                else:
                    props = {ctx.layout[db]["keys"]["Name"]: ctx.wrap(db, "Name", name)}
                    for f, val in values.items():
                        wv = ctx.wrap(db, f, val)
                        if wv is not None:
                            props[ctx.layout[db]["keys"][f]] = wv
                    made = await rows_service.create_row_core(
                        conn, user_id, ctx.layout[db]["data_source_id"], title=str(name)[:200], properties=props)
                    row = pm_check.Item(made.id, db, str(name))
                    for f in values:
                        wv = props.get(ctx.layout[db]["keys"][f])
                        if isinstance(wv, dict) and wv.get("type") == "select":
                            row.props[f] = wv["select"]
                        elif isinstance(wv, dict) and wv.get("type") == "date":
                            row.props[f] = _parse_date(wv["date"]["start"], f)
                        elif isinstance(wv, dict):
                            row.props[f] = wv.get(wv.get("type"))
                    ctx.space.setdefault(db, []).append(row)
                    if db == "Projects" and default_project is None:
                        default_project = row          # the rest of this call belongs to it
                        if "Phase" not in values:
                            await _put(ctx, "Projects", row, "Phase", "Initiate")
                            row.props["Phase"] = "Initiate"
                        if "Status" not in values:
                            await _put(ctx, "Projects", row, "Status", "Proposed")
                            row.props["Status"] = "Proposed"
                        await _attach_source(ctx, row, args.get("source_note"), user_text)
                    ctx.receipt.append(f'Added to {db}: "{name}"' + _summary(values))
            else:
                for f, val in values.items():
                    await _put(ctx, db, row, f, val)
                if values:
                    ctx.receipt.append(f'{db} "{row.title}":' + _summary(values, lead=""))
            await _set_links(ctx, db, row, links)
            touched.append(target or row)

        project = default_project or next((t for t in touched if t is not None and t.db == "Projects"), None)
        if project is not None:
            project = await _rebuild(ctx, project, today)
        batch = db_changes.current_batch.get()
    out = {"done": ctx.receipt, "change_batch": batch.id if batch else None,
           "undo": "The user can undo all of this in one step." if batch else ""}
    if project is not None:
        out["pages"] = _page_links(project)
    return out


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]
_RELATIVE = re.compile(r"\b(today|tomorrow|tonight|next|this|coming|week|weeks|month|months|days?|end of|"
                       r"sunday|monday|tuesday|wednesday|thursday|friday|saturday|eod|eow|in \d+)\b")


def date_in_quote(value: Any, quote: str) -> bool:
    """The quote really gives this date: the ISO date, or its day and month
    ("20 December", "Dec 20", "20/12"), or relative words ("next Friday", "in 2
    weeks") the model resolved. A year in the quote must be the date's year."""
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        return False
    q = _norm(quote)
    years = set(re.findall(r"\b(19\d\d|20\d\d)\b", q))
    if years and str(d.year) not in years:
        return False
    if d.isoformat() in q:
        return True
    nums = set(re.findall(r"\d+", q))
    month = _MONTHS[d.month - 1]
    has_month = month in q or re.search(rf"\b{month[:3]}\b", q) or str(d.month) in nums or f"{d.month:02d}" in nums
    if str(d.day) in {n.lstrip("0") for n in nums} and has_month:
        return True
    if years and has_month and d.day == 1:
        return True            # "in March 2027"
    return bool(_RELATIVE.search(q))


def _numbers_from(quote: str, value: Any, label: str, *, date_field: bool) -> None:
    """The numbers in a fact must be in its quote (a real quote can't carry an
    invented number); a date must be the one the quote gives."""
    if date_field:
        if not date_in_quote(value, quote):
            raise PmRefusal(f"{label}: {value} is not the date in the quote. Quote the words that give it, "
                            "or ask with pm.ask.")
        return
    text = str(value)
    for iso in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text):
        if not date_in_quote(iso, quote):
            raise PmRefusal(f"{label}: the date {iso} is not in the quote.")
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text)
    q = str(quote)
    missing = numbers_in(text) - (numbers_in(q) | numbers_in(q.replace(",", "")))
    if missing:
        raise PmRefusal(f"{label}: {', '.join(sorted(missing))} is not in the quote. Every number must come from "
                        "the quoted words; ask the user for a number nobody gave.")


def _amount_grounded(ctx: _Ctx, project, values, row, quote, user_text, source) -> None:
    amount = values.get("Amount")
    nums = numbers_in(amount)
    url = values.get("Source") or (row.get("Source") if row else None)
    if url:
        hits = [s for s in ctx.items("Sources") if s.get("URL") == url]
        if any(nums <= numbers_in((s.get("Excerpt") or "").replace(",", "")) | numbers_in(s.get("Excerpt") or "")
               for s in hits):
            return
    if quote and nums <= (numbers_in(quote) | numbers_in(str(quote).replace(",", ""))):
        return
    raise PmRefusal(f"Costs \"{values.get('Name') or (row and row.title)}\": the amount {amount} has no source. "
                    "Use the user's words or the proposal (`quote` with the number in it), or a saved search "
                    "result that states the price (its URL in \"Source\"). Otherwise leave Amount empty and ask.")


def _source_review(row, values) -> None:
    status = values.get("Status")
    if status and _norm(status) == "used":
        ents = values.get("Entities") or (row.get("Entities") if row else "")
        names = [x.strip() for x in re.split(r";|\n", str(ents or "")) if x.strip()]
        if not names:
            raise PmRefusal("A used source needs \"Entities\": every company, product, method or number it "
                            "names, separated by \";\". All of them, not a selection.")
        if not (values.get("Kind") or (row.get("Kind") if row else None)):
            raise PmRefusal("A used source needs a \"Kind\" (Direct competitor, Indirect competitor, Substitute, "
                            "Benchmark, Price, Fact or Other).")
        text = _norm(((row.title if row else "") + " " + str((row.get("Excerpt") if row else "") or "")))
        absent = [n for n in names if _norm(n) not in text
                  and not all(w in text for w in _words(n))]
        if absent:
            raise PmRefusal("These names are not in that search result: " + ", ".join(f'"{a}"' for a in absent)
                            + ". List only what the result itself says.")


async def _put(ctx: _Ctx, db: str, it: pm_check.Item, field: str, value: Any) -> None:
    await rows_service.update_row_property_core(
        ctx.conn, ctx.user_id, ctx.layout[db]["data_source_id"], it.id, ctx.layout[db]["keys"][field],
        ctx.wrap(db, field, value))
    if value in (None, ""):
        it.props[field] = None
    elif ctx.types[db].get(field) == "date":
        it.props[field] = _parse_date(value, field)
    elif ctx.types[db].get(field) == "select":
        it.props[field] = ctx.wrap(db, field, value)["select"]
    else:
        it.props[field] = value


async def _attach_source(ctx: _Ctx, project: pm_check.Item, source_note: str | None, user_text: str) -> None:
    """The proposal a project starts from becomes its Source page: a long message
    is saved as a page; a note the agent read is linked."""
    if source_note and pm_pages.note_id_of(source_note):
        nid = pm_pages.note_id_of(source_note)
        ok = await ctx.conn.fetchval("SELECT 1 FROM notes WHERE id = $1 AND user_id = $2", nid, ctx.user_id)
        if ok:
            await _put(ctx, "Projects", project, "Source page", f"/brain/{nid}")
            return
    if len(user_text or "") >= 600:
        url, _ = await pm_pages.save(ctx.conn, ctx.user_id, project, "source",
                                     pm_pages.source_html(project.title, user_text))
        await _put(ctx, "Projects", project, "Source page", url)


async def _rebuild(ctx: _Ctx, project: pm_check.Item, today: date) -> pm_check.Item:
    """Reload the records and rebuild the project's pages for its phase. Returns
    the project as it is now (with its page links)."""
    pid = project.id
    await ctx.load()
    project = next((p for p in ctx.items("Projects") if p.id == pid), project)
    await _ensure_workspace(ctx, project)
    phase = ph.project_phase(project)
    kinds = {"Initiate": ("charter",), "Plan": ("charter", "plan"), "Execute": ("status",),
             "Close": ("status", "closeout")}[phase]
    await _build_pages(ctx, project, today, kinds=kinds)
    return project


async def _ensure_workspace(ctx: _Ctx, project: pm_check.Item) -> None:
    """A project is a workspace: the one this turn runs in when the project was
    started there, else a new empty note named after the project."""
    nid = pm_pages.note_id_of(project.get("Workspace"))
    if nid and await ctx.conn.fetchval(
            "SELECT 1 FROM notes WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL", nid, ctx.user_id):
        return
    nid = None
    if ctx.workspace and project_of_workspace(ctx.items("Projects"), ctx.workspace) is None:
        if await ctx.conn.fetchval("SELECT 1 FROM notes WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL",
                                   ctx.workspace, ctx.user_id):
            nid = ctx.workspace
    if nid is None:
        nid = str(await ctx.conn.fetchval(
            "INSERT INTO notes (user_id, title, content, content_text, icon) "
            "VALUES ($1, $2, '[]'::jsonb, '', $3) RETURNING id",
            ctx.user_id, project.title[:200], "🗂️"))
    await _put(ctx, "Projects", project, "Workspace", workspace_url(nid))
    project.props["Workspace"] = workspace_url(nid)


async def _build_pages(ctx: _Ctx, project: pm_check.Item, today: date, *, kinds: tuple[str, ...]) -> None:
    v = ctx.view(project, today)
    for kind in kinds:
        if kind == "charter":
            body = pm_pages.charter_html(v)
        elif kind == "plan":
            start = project.get("Start")
            s = pm_schedule.compute(v.mine("Work"), start, project.get("Target end")) if start else None
            body = pm_pages.plan_html(v, s)
        elif kind == "status":
            findings = pm_check.run_check(ctx.space, today, project_id=project.id)
            body = pm_pages.status_html(v, pm_check.health(findings), findings)
        else:
            body = pm_pages.closeout_html(v)
        url, created = await pm_pages.save(ctx.conn, ctx.user_id, project, kind, body)
        field = pm_pages.PAGE_FIELD[kind]
        if project.get(field) != url:
            await _put(ctx, "Projects", project, field, url)


def _summary(values: dict[str, Any], lead: str = " — ") -> str:
    if not values:
        return ""
    return lead + ", ".join(f"{k}: {str(v)[:80]}" for k, v in values.items() if k != "Name")


def _is_the_user(name: str) -> bool:
    """The user, however the model names them (live 2026-12-06: "Project Owner (user)"
    became a second person next to "Me")."""
    n = re.sub(r"[^a-z ]", " ", name.lower())
    n = " ".join(n.split())
    return n in {"me", "i", "myself", "user", "the user", "you", "project owner", "project lead",
                 "project owner user", "owner", "self", "project manager"} or n.endswith(" user")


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
                known = ", ".join(f'"{x.title}"' for x in ctx.items(target)[:12])
                raise PmRefusal(f"{field}: nothing in {target} is called \"{n}\". {target}: {known}.")
            if hit.id == row.id:
                raise PmRefusal(f"\"{row.title}\" can't be linked to itself.")
            ids.append(hit.id)
        await relations.set_links(ctx.conn, ctx.user_id, ctx.refs[db][field], row.id, ids)
        row.links[field] = ids
        if names:
            ctx.receipt.append(f'{db} "{row.title}": {field} → ' + ", ".join(map(str, names)))


async def _decision(ctx: _Ctx, project: pm_check.Item, name: str, step: str, answer: str) -> None:
    lay = ctx.layout["Log"]
    props = {lay["keys"]["Name"]: ctx.wrap("Log", "Name", name[:200]),
             lay["keys"]["Type"]: ctx.wrap("Log", "Type", "Decision"),
             lay["keys"]["Status"]: ctx.wrap("Log", "Status", "Closed"),
             lay["keys"]["Step"]: ctx.wrap("Log", "Step", step),
             lay["keys"]["Answer"]: ctx.wrap("Log", "Answer", answer[:MAX_TEXT])}
    made = await rows_service.create_row_core(ctx.conn, ctx.user_id, lay["data_source_id"], title=name[:200],
                                              properties=props)
    await relations.set_links(ctx.conn, ctx.user_id, ctx.refs["Log"]["Project"], made.id, [project.id])
    ctx.receipt.append(f'Log: "{name}"')


#: what a step's validation makes real (drafts → agreed)
STEP_PROMOTES = {
    "I.deliverables": [("Work", "Deliverable", "To do")],
    "I.risks": [("Risks", None, "Open")],
    "P.risks": [("Risks", None, "Open")],
    "I.resources": [("Costs", None, "Planned")],
    "P.budget": [("Costs", None, "Planned")],
}


async def _accept(conn, user_id, args, user_text, today) -> dict[str, Any]:
    if not quote_is_users(args.get("quote"), user_text):
        raise PmRefusal("Only the user can validate or approve. `quote` must be their words saying so, from this "
                        "message. If they haven't said yes, show them what is ready and ask.")
    async with conn.transaction():
        await db_changes.open_batch(conn)
        ctx = await _context(conn, user_id, create=False)
        if ctx is None or not ctx.items("Projects"):
            raise PmRefusal("There is no project yet.")
        project = ctx.project(args.get("project"))
        v = ctx.view(project, today)
        phase = ph.project_phase(project)
        quote = str(args["quote"])

        for name in args.get("drop") or []:
            it = next((x for db in ("Work", "Risks", "Costs") for x in ctx.mine(db, project)
                       if _norm(x.title) == _norm(name)), None)
            if it is None:
                raise PmRefusal(f"Nothing in this project is called \"{name}\".")
            await _put(ctx, it.db, it, "Status", "Closed" if it.db == "Risks" else "Dropped")
            ctx.receipt.append(f'Dropped: "{it.title}"')

        if args.get("step"):
            step = ph.find_step(phase, str(args["step"]))
            if step is None:
                raise PmRefusal(f"The {ph.AGENT_NAME[phase]} phase has no step \"{args['step']}\". Steps: "
                                + ", ".join(f'{s.key} ({s.title})' for s in ph.steps_of(phase)) + ".")
            if args.get("skip"):
                if step.required:
                    raise PmRefusal(f"\"{step.title}\" can't be skipped: the course requires it for the "
                                    f"{ph.OUTPUT[phase]}. Only optional steps can be skipped.")
                await _decision(ctx, project, f"{ph.AGENT_NAME[phase]}: {step.title} skipped", step.key,
                                "Skipped: " + quote)
            else:
                missing = step.check(v)
                if missing:
                    raise PmRefusal(f"\"{step.title}\" is not complete, so it can't be validated yet. Missing: "
                                    + "; ".join(missing) + ".")
                for db, kind, real in STEP_PROMOTES.get(step.key, []):
                    for it in ctx.mine(db, project):
                        if it.get("Status") == "Proposed" and (kind is None or it.get("Kind") == kind):
                            await _put(ctx, db, it, "Status", real)
                await _decision(ctx, project, f"{ph.AGENT_NAME[phase]}: {step.title} validated", step.key, quote)
        else:
            missing = ph.gate_check(v, phase)
            if missing:
                raise PmRefusal(f"The {ph.OUTPUT[phase]} can't be approved yet: " + "; ".join(missing) + ".")
            await _pass_gate(ctx, project, phase, quote, today)
        project = await _rebuild(ctx, project, today)
        batch = db_changes.current_batch.get()
    project = next((p for p in ctx.items("Projects") if p.id == project.id), project)
    v = ctx.view(project, today)
    w = ph.where(v)
    return {"done": ctx.receipt, "change_batch": batch.id if batch else None, "phase": w["phase"],
            "next_step": w.get("next_step", {}).get("title"), "gate_ready": w["gate"]["ready"],
            "pages": _page_links(project)}


async def _pass_gate(ctx: _Ctx, project: pm_check.Item, phase: str, quote: str, today: date) -> None:
    gate = ph.GATE_STEP[phase]
    if phase == "Initiate":
        await _decision(ctx, project, "Charter approved", gate, quote)
        await _put(ctx, "Projects", project, "Phase", "Plan")
        ctx.receipt.append(f'"{project.title}" moves to Planning: the Planning agent takes over from the charter.')
    elif phase == "Plan":
        n = 0
        for it in ctx.mine("Work", project):
            if it.get("Status") == "Proposed":
                await _put(ctx, "Work", it, "Status", "To do")
                n += 1
            if it.get("Due") and it.get("Status") != "Dropped":
                await _put(ctx, "Work", it, "Baseline due", it.get("Due").isoformat())
        for r in ctx.mine("Risks", project):
            if r.get("Status") == "Proposed":
                await _put(ctx, "Risks", r, "Status", "Open")
        for c in ctx.mine("Costs", project):
            if c.get("Status") == "Proposed":
                await _put(ctx, "Costs", c, "Status", "Planned")
            if c.get("Amount") not in (None, "") and c.get("Status") != "Dropped":
                await _put(ctx, "Costs", c, "Baseline", c.get("Amount"))
        await _decision(ctx, project, "Plan approved", gate, quote)
        await _put(ctx, "Projects", project, "Phase", "Execute")
        await _put(ctx, "Projects", project, "Status", "Active")
        ctx.receipt.append(f"Plan approved: {n} item(s) are now real work; dates and amounts saved as the "
                           "baseline. The Execution agent takes over.")
    elif phase == "Execute":
        await _decision(ctx, project, "Execution finished: closing starts", gate, quote)
        await _put(ctx, "Projects", project, "Phase", "Close")
        ctx.receipt.append("Every deliverable is accepted. The Closing agent takes over.")
    else:
        await _decision(ctx, project, "Project closed", gate, quote)
        await _put(ctx, "Projects", project, "Status", "Done")
        ctx.receipt.append(f'"{project.title}" is closed.')


async def _reopen(conn, user_id, args, user_text, today) -> dict[str, Any]:
    if not quote_is_users(args.get("quote"), user_text):
        raise PmRefusal("Only the user can send a project back to an earlier phase: `quote` must be their words "
                        "asking for it, from this message.")
    target = args.get("phase")
    if target not in ("Initiate", "Plan", "Execute"):
        raise PmRefusal("phase must be Initiate, Plan or Execute.")
    async with conn.transaction():
        await db_changes.open_batch(conn)
        ctx = await _context(conn, user_id, create=False)
        if ctx is None or not ctx.items("Projects"):
            raise PmRefusal("There is no project yet.")
        project = ctx.project(args.get("project"))
        now = ph.project_phase(project)
        # A project marked Active with no recorded approvals is really further along than
        # its Phase field says (projects started before the phases existed).
        at = now
        if project.get("Status") == "Active" and not ctx.view(project, today).validated("P.gate"):
            at = "Execute"
        if ph.PHASES.index(target) >= ph.PHASES.index(at):
            raise PmRefusal(f"\"{project.title}\" is in {now}; pm.reopen only goes back to an earlier phase. "
                            "Moving forward is pm.accept (the gate).")
        later = ph.PHASES[ph.PHASES.index(target):]
        for d in ctx.mine("Log", project):
            if d.get("Type") == "Decision" and d.get("Status") == "Closed" and \
                    (d.get("Step") or "") in {ph.GATE_STEP[x] for x in later}:
                await _put(ctx, "Log", d, "Status", "Open")
        demoted = 0
        if target in ("Initiate", "Plan"):
            for it in ctx.mine("Work", project):
                kind = it.get("Kind") or "Task"
                if it.get("Status") == "To do" and (kind != "Deliverable" or target == "Initiate"):
                    await _put(ctx, "Work", it, "Status", "Proposed")
                    demoted += 1
                if target == "Initiate" and it.get("Baseline due"):
                    await _put(ctx, "Work", it, "Baseline due", None)
            if target == "Initiate":
                for r in ctx.mine("Risks", project):
                    if r.get("Status") == "Open":
                        await _put(ctx, "Risks", r, "Status", "Proposed")
                for c in ctx.mine("Costs", project):
                    if c.get("Baseline") not in (None, ""):
                        await _put(ctx, "Costs", c, "Baseline", None)
            await _put(ctx, "Projects", project, "Status", "Proposed")
        await _put(ctx, "Projects", project, "Phase", target)
        await _decision(ctx, project, f"Back to {ph.AGENT_NAME[target]}", "reopen", str(args["quote"]))
        ctx.receipt.append(f'"{project.title}" is back in {ph.AGENT_NAME[target]}: {demoted} work item(s) are '
                           "proposals again" + (", the baseline is cleared." if target == "Initiate" else "."))
        project = await _rebuild(ctx, project, today)
        batch = db_changes.current_batch.get()
    return {"done": ctx.receipt, "change_batch": batch.id if batch else None, "phase": target,
            "pages": _page_links(project)}


async def _research(conn, user_id, args, today) -> dict[str, Any]:
    from services import web_research
    queries = [q for q in (args.get("queries") or []) if isinstance(q, str) and q.strip()]
    if not queries:
        raise PmRefusal("Give `queries`: several short, general web searches (no names of people).")
    if len(queries) > MAX_QUERIES:
        raise PmRefusal(f"At most {MAX_QUERIES} queries in one call; call again for more.")
    topic = args.get("topic") or "Other"
    async with conn.transaction():
        await db_changes.open_batch(conn)
        ctx = await _context(conn, user_id, create=False)
        if ctx is None or not ctx.items("Projects"):
            raise PmRefusal("Create the project first (pm.update), then research it.")
        project = ctx.project(args.get("project"))
        if ph.project_phase(project) == "Close":
            raise PmRefusal("The project is closing; research belongs to Initiation and Planning.")
        saved = ctx.mine("Sources", project)
        by_url = {s.get("URL"): s for s in saved if s.get("URL")}
        n = len(saved)
        lay = ctx.layout["Sources"]
        results, searched, reused = [], 0, 0
        for q in queries:
            prior = [s for s in saved if _norm(s.get("Query") or "") == _norm(q)]
            if prior:
                reused += 1
                results += prior
                continue
            if not web_research.enabled():
                raise PmRefusal("Web search is not set up on this server (TAVILY_API_KEY). Tell the user; "
                                "record what the proposal itself says about competitors and benchmarks instead.")
            try:
                found = await asyncio.to_thread(web_research.search, {"query": q, "max_results": RESULTS_PER_QUERY},
                                                depth="advanced", limit=RESULTS_PER_QUERY)
            except web_research.WebSearchFailed as e:
                raise PmRefusal(f"The search did not run: {e}.")
            searched += 1
            for r in found["results"]:
                if r["url"] in by_url:
                    results.append(by_url[r["url"]])
                    continue
                n += 1
                name = f"S{n} — {r['title'] or r['url']}"[:180]
                props = {lay["keys"]["Name"]: ctx.wrap("Sources", "Name", name),
                         lay["keys"]["URL"]: ctx.wrap("Sources", "URL", r["url"]),
                         lay["keys"]["Excerpt"]: ctx.wrap("Sources", "Excerpt", r["content"][:1600]),
                         lay["keys"]["Query"]: ctx.wrap("Sources", "Query", q[:MAX_TEXT]),
                         lay["keys"]["Topic"]: ctx.wrap("Sources", "Topic", topic),
                         lay["keys"]["Status"]: ctx.wrap("Sources", "Status", "Unreviewed"),
                         lay["keys"]["Retrieved"]: ctx.wrap("Sources", "Retrieved", today.isoformat())}
                made = await rows_service.create_row_core(conn, user_id, lay["data_source_id"], title=name,
                                                          properties=props)
                await relations.set_links(conn, user_id, ctx.refs["Sources"]["Project"], made.id, [project.id])
                it = pm_check.Item(made.id, "Sources", name, props={"URL": r["url"], "Excerpt": r["content"],
                                                                     "Query": q, "Status": "Unreviewed"})
                by_url[r["url"]] = it
                results.append(it)
        ctx.receipt.append(f"{len(results)} result(s) for {len(queries)} search(es): {searched} new, "
                           f"{reused} already saved (reused, not searched again).")
        project = await _rebuild(ctx, project, today)
        batch = db_changes.current_batch.get()
    seen, out = set(), []
    for r in results:
        if r.id in seen:
            continue
        seen.add(r.id)
        out.append({"row": r.title, "url": r.get("URL"), "status": r.get("Status") or "Unreviewed",
                    "excerpt": (r.get("Excerpt") or "")[:1200]})
    unreviewed = sum(1 for r in out if r["status"] == "Unreviewed")
    return {"done": ctx.receipt, "change_batch": batch.id if batch else None, "results": out,
            "next": (f"Review all {unreviewed} unreviewed result(s) in one pm.update: for each, {{\"in\": "
                     "\"Sources\", \"row\": \"S<n>\", \"set\": {\"Status\": \"Used\", \"Kind\": ..., \"Entities\": "
                     "\"every name it gives; separated by ;\"}} or {\"Status\": \"Not relevant\"}. Keep every "
                     "name a result gives: no shortlist.") if unreviewed else "Every result is reviewed."}


async def _schedule(conn, user_id, args, today) -> dict[str, Any]:
    async with conn.transaction():
        await db_changes.open_batch(conn)
        ctx = await _context(conn, user_id, create=False)
        if ctx is None or not ctx.items("Projects"):
            raise PmRefusal("There is no project yet.")
        project = ctx.project(args.get("project"))
        if ph.project_phase(project) != "Plan":
            raise PmRefusal("The schedule is computed in Planning. In Execution, moving dates is a change "
                            "(a Log entry with Type \"Change\"), or pm.reopen to Plan to re-plan.")
        start = project.get("Start")
        if not start:
            raise PmRefusal("The project has no Start date. Ask the user when the work starts, then set "
                            "Projects: Start with their words.")
        res = pm_schedule.compute(ctx.mine("Work", project), start, project.get("Target end"))
        if res.problems:
            raise PmRefusal("The schedule can't be computed yet: " + "; ".join(res.problems) + ".")
        moved = 0
        by_id = {w.id: w for w in ctx.mine("Work", project)}
        for wid, slot in res.slots.items():
            it = by_id.get(wid)
            if it is None:
                continue
            for field, val in (("Start", slot.start), ("Due", slot.due)):
                if val is not None and it.get(field) != val:
                    await _put(ctx, "Work", it, field, val.isoformat())
                    moved += 1
        ctx.receipt.append(f"Schedule computed: {len(res.slots)} item(s), {moved} date(s) written; ends "
                           f"{res.end.isoformat()}.")
        project = await _rebuild(ctx, project, today)
        batch = db_changes.current_batch.get()
    return {"done": ctx.receipt, "change_batch": batch.id if batch else None,
            "start": res.start.isoformat(), "end": res.end.isoformat(),
            "target_end": res.target.isoformat() if res.target else None,
            "buffer_workdays": res.slack_workdays, "critical_path": res.critical_path,
            "warnings": res.warnings, "pages": _page_links(project)}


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
