"""The project check: the course's rules, run by code (PLAN.md §4).

The AI never decides whether a project is late or a risk is unscored. This
file does, every day and before every report. The agent's job is to turn the
findings into at most 3 short questions, then change the records with the
answers.

Two parts:
* `load_space`: read the 5 databases into plain Python (`Item`s).
* `run_check`:  pure rules over those items. No database and no AI, so it is
                fully unit-testable.

Workdays are Sunday to Thursday (Algeria). Every rule names the course idea
it comes from.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import asyncpg

from services.db.relations import relation_ref_from_config

#: Algeria: Friday and Saturday are the weekend (Monday=0 ... Sunday=6)
WEEKEND = {4, 5}
#: rolling-wave planning: tasks inside this window must be planned in detail
DETAIL_DAYS = 14
BLOCKED_ESCALATE_WORKDAYS = 5
STALE_WORKDAYS = 7
PROPOSED_WAIT_DAYS = 3
WIP_LIMIT = 3

OPEN_WORK = {"To do", "Doing", "Blocked"}


@dataclass
class Item:
    id: str
    db: str
    title: str
    props: dict[str, Any] = field(default_factory=dict)   # field name -> plain value
    links: dict[str, list[str]] = field(default_factory=dict)
    updated: datetime | None = None

    def get(self, name: str) -> Any:
        return self.props.get(name)


@dataclass
class Finding:
    rule: str          # short id, e.g. "owner"
    level: str         # "red" | "amber" | "info"
    item_id: str
    title: str
    message: str       # what is wrong, in plain words
    ask: str           # the one question that fixes it
    who: str = "you"   # who must answer (owner's name, or "you")
    course: str = ""   # the course idea behind the rule

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def workdays_between(start: date, end: date) -> int:
    """Workdays after `start` up to and including `end` (0 if end <= start)."""
    if end <= start:
        return 0
    n, d = 0, start
    while d < end:
        d += timedelta(days=1)
        if d.weekday() not in WEEKEND:
            n += 1
    return n


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _plain(wrapper: Any, options_by_id: dict[str, str]) -> Any:
    if not isinstance(wrapper, dict):
        return None
    t = wrapper.get("type")
    v = wrapper.get(t)
    if t in ("select", "status"):
        # The app stores a choice by its NAME; old PM rows held the option code.
        return options_by_id.get(v, v) if isinstance(v, str) else None
    if t == "date":
        start = (v or {}).get("start") if isinstance(v, dict) else None
        if not start:
            return None
        return datetime.fromisoformat(start.replace("Z", "+00:00")).date()
    return v


async def load_space(conn: asyncpg.Connection, user_id: str, layout: dict[str, Any]) -> dict[str, list[Item]]:
    """Every live row of the 5 databases, with plain values and links."""
    space: dict[str, list[Item]] = {}
    by_id: dict[str, Item] = {}
    for db, spec in layout.items():
        names_by_key = {k: n for n, k in spec["keys"].items()}
        options_by_id = {oid: oname for opts in spec.get("options", {}).values()
                         for oname, oid in opts.items()}
        rows = await conn.fetch(
            """
            SELECT p.note_id, p.properties, p.updated_at, n.title
            FROM db_row_props p JOIN notes n ON n.id = p.note_id
            WHERE p.data_source_id = $1 AND p.user_id = $2 AND n.deleted_at IS NULL
            ORDER BY p.position, p.created_at
            """,
            spec["data_source_id"], user_id,
        )
        items = []
        for r in rows:
            props = {}
            for key, wrapper in (r["properties"] or {}).items():
                name = names_by_key.get(key)
                if name and name != "Name":
                    props[name] = _plain(wrapper, options_by_id)
            it = Item(id=str(r["note_id"]), db=db, title=r["title"] or "Untitled",
                      props=props, updated=r["updated_at"])
            items.append(it)
            by_id[it.id] = it
        space[db] = items

        # Calculated values (formulas) live in `computed`.
        for r in await conn.fetch(
            "SELECT note_id, computed FROM db_row_props WHERE data_source_id = $1 AND user_id = $2",
            spec["data_source_id"], user_id,
        ):
            it = by_id.get(str(r["note_id"]))
            for key, wrapper in (r["computed"] or {}).items():
                name = names_by_key.get(key)
                if it is not None and name:
                    it.props[name] = _plain(wrapper, options_by_id)

    # Links, read from each relation field's own side.
    for db, spec in layout.items():
        rel_props = await conn.fetch(
            "SELECT key, config FROM db_properties WHERE data_source_id = $1 AND user_id = $2 AND type = 'relation'",
            spec["data_source_id"], user_id,
        )
        names_by_key = {k: n for n, k in spec["keys"].items()}
        for p in rel_props:
            name = names_by_key.get(p["key"])
            ref = relation_ref_from_config(p["config"])
            if not name or ref is None:
                continue
            own, other = ref.own_column, ref.other_column
            for link in await conn.fetch(
                f"SELECT {own} AS own_id, {other} AS other_id FROM db_relation_links "
                "WHERE relation_id = $1 AND user_id = $2 ORDER BY position, id",
                ref.relation_id, user_id,
            ):
                it = by_id.get(str(link["own_id"]))
                if it is not None and it.db == db and str(link["other_id"]) in by_id:
                    it.links.setdefault(name, []).append(str(link["other_id"]))
    return space


# ---------------------------------------------------------------------------
# Rules (pure)
# ---------------------------------------------------------------------------


def run_check(space: dict[str, list[Item]], today: date, project_id: str | None = None) -> list[Finding]:
    """All findings, worst first. `project_id` limits the check to one project."""
    people = {p.id: p for p in space.get("People", [])}
    work_by_id = {w.id: w for w in space.get("Work", [])}

    def in_project(it: Item) -> bool:
        return project_id is None or project_id in it.links.get("Project", [])

    def owner_name(it: Item) -> str:
        owners = it.links.get("Owner", [])
        return people[owners[0]].title if owners and owners[0] in people else "you"

    out: list[Finding] = []
    add = out.append

    # -- Projects --------------------------------------------------------
    for p in space.get("Projects", []):
        if project_id is not None and p.id != project_id:
            continue
        if p.get("Status") in ("Done", "Stopped"):
            continue
        if not p.get("Success measure") or not p.get("Target end"):
            add(Finding("success", "amber", p.id, p.title,
                        "The project has no clear success measure and end date.",
                        f"How will you know \"{p.title}\" succeeded, as a number, and by what date?",
                        course="SMART goals"))

    # -- Work --------------------------------------------------------------
    now_count: dict[str, int] = {}
    for w in space.get("Work", []):
        if not in_project(w):
            continue
        status, due, kind = w.get("Status"), w.get("Due"), w.get("Kind") or "Task"
        is_open = status in OPEN_WORK
        if status == "Proposed" and w.updated and (today - w.updated.date()).days >= PROPOSED_WAIT_DAYS:
            add(Finding("proposed", "info", w.id, w.title,
                        "Still a proposal after 3 days.",
                        f"Keep \"{w.title}\" in the plan, or drop it?", course="Plan approval"))
        if not is_open:
            if kind == "Milestone" and status == "Done":
                undone = [work_by_id[t].title for t in w.links.get("Tasks", [])
                          if t in work_by_id and work_by_id[t].get("Status") not in ("Done", "Dropped")]
                if undone:
                    add(Finding("gate", "red", w.id, w.title,
                                f"Marked done, but {len(undone)} of its tasks are not: {', '.join(undone[:3])}.",
                                f"Is \"{w.title}\" really done? Its tasks say no.",
                                course="Phase gates / quality control"))
            continue

        owners = w.links.get("Owner", [])
        near = due is None or (due - today).days <= DETAIL_DAYS
        if kind == "Task" and near and len(owners) != 1:
            add(Finding("owner", "amber", w.id, w.title,
                        "No owner." if not owners else f"{len(owners)} owners; one must be accountable.",
                        f"Who owns \"{w.title}\"?", course="RACI: exactly one accountable"))
        if due is None:
            add(Finding("due", "amber", w.id, w.title, "No due date.",
                        f"When should \"{w.title}\" be done?", owner_name(w), course="Schedule"))
        elif due < today:
            late = (today - due).days
            add(Finding("overdue", "red", w.id, w.title, f"{late} day(s) late.",
                        f"\"{w.title}\" was due {due.isoformat()}. Done, or what's the new date?",
                        owner_name(w), course="Schedule / tracking"))
        if kind == "Milestone" and not w.get("Done when"):
            add(Finding("done_when", "amber", w.id, w.title, "A milestone without a \"done when\".",
                        f"What must be true for \"{w.title}\" to count as done?",
                        course="Quality: acceptance criteria"))
        last = w.updated.date() if w.updated else today
        if status == "Blocked" and workdays_between(last, today) > BLOCKED_ESCALATE_WORKDAYS:
            add(Finding("escalate", "red", w.id, w.title,
                        f"Blocked for {workdays_between(last, today)} workdays.",
                        f"\"{w.title}\" has been blocked over a week. Escalate, or change the plan?",
                        course="Escalation"))
        elif status == "Doing" and workdays_between(last, today) > STALE_WORKDAYS:
            add(Finding("stale", "amber", w.id, w.title, "No change for over a week.",
                        f"How is \"{w.title}\" going?", owner_name(w), course="Tracking"))
        if w.get("Priority") == "Now":
            key = owners[0] if owners else "you"
            now_count[key] = now_count.get(key, 0) + 1
        due_base = w.get("Baseline due")
        if due and due_base and due > due_base:
            add(Finding("slip", "info", w.id, w.title,
                        f"{(due - due_base).days} day(s) later than first planned.",
                        "", owner_name(w), course="Baseline / variance"))
        for b in w.links.get("Blocked by", []):
            blocker = work_by_id.get(b)
            if blocker and due and blocker.get("Due") and blocker.get("Due") > due \
                    and blocker.get("Status") not in ("Done", "Dropped"):
                add(Finding("order", "red", w.id, w.title,
                            f"Due before \"{blocker.title}\", which it waits for.",
                            f"\"{w.title}\" can't finish before \"{blocker.title}\". Move one of the dates?",
                            course="Dependencies / critical path"))
    for key, n in now_count.items():
        if n > WIP_LIMIT:
            name = people[key].title if key in people else "you"
            add(Finding("wip", "amber", key, name, f"{n} tasks marked \"Now\" (limit {WIP_LIMIT}).",
                        "Which of the \"Now\" tasks really come first?", name, course="Kanban WIP limit"))

    # -- Risks -------------------------------------------------------------
    for r in space.get("Risks", []):
        if not in_project(r) or r.get("Status") in ("Closed", "Happened"):
            continue
        missing = [f for f in ("Probability", "Impact", "Response") if not r.get(f)]
        if not r.links.get("Owner"):
            missing.append("Owner")
        if missing:
            add(Finding("risk_scored", "amber", r.id, r.title, "Missing: " + ", ".join(missing) + ".",
                        f"For the risk \"{r.title}\": " + ", ".join(m.lower() for m in missing) + "?",
                        course="Risk register"))
        rb = r.get("Review by")
        if rb and rb < today:
            add(Finding("risk_review", "amber", r.id, r.title, "Review date passed.",
                        f"Is the risk \"{r.title}\" still the same?", owner_name(r), course="Risk monitoring"))

    # -- Log ---------------------------------------------------------------
    for q in space.get("Log", []):
        if not in_project(q):
            continue
        if q.get("Type") == "Question" and q.get("Status") == "Open" and q.get("Due") and q.get("Due") < today:
            add(Finding("question", "amber", q.id, q.title, "Open question past its date.",
                        q.title, course="Issue / decision log"))

    # -- People ------------------------------------------------------------
    for p in space.get("People", []):
        power = p.get("Power") or 0
        nc = p.get("Next contact")
        if power >= 4 and (nc is None or nc < today):
            add(Finding("contact", "info", p.id, p.title, "Important person with no planned contact.",
                        f"When will you next update {p.title}?", course="Power-interest grid"))

    order = {"red": 0, "amber": 1, "info": 2}
    out.sort(key=lambda f: (order[f.level], f.rule, f.title))
    return out


def health(findings: list[Finding]) -> str:
    """Green / amber / red, from the findings only."""
    levels = {f.level for f in findings}
    return "red" if "red" in levels else "amber" if "amber" in levels else "green"


def todays_questions(findings: list[Finding], limit: int = 3) -> list[Finding]:
    """At most `limit` questions, worst first, one per item."""
    seen: set[str] = set()
    picked: list[Finding] = []
    for f in findings:
        if not f.ask or f.item_id in seen:
            continue
        picked.append(f)
        seen.add(f.item_id)
        if len(picked) == limit:
            break
    return picked
