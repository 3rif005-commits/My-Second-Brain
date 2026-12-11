"""The schedule, computed by code (notes: "Building a project plan").

The course's critical-path method, step by step: every must-do task, which task
waits on which, each task's time, the longest chain. That chain sets the
shortest possible project length; its tasks have zero float. The AI gives the
structure and the user gives the estimates; dates come from here, never from a
guess.

* Units are workdays, Sunday to Thursday (Algeria). Holidays are not known.
* Nodes are tasks, plus milestones that have no tasks yet (rolling wave: a
  coarse estimate for later work). A milestone with tasks spans its tasks.
* "Blocked by" is finish → start. A link to or from a milestone that has tasks
  means all of its tasks.

Pure: no database. Unit-tested in tests/test_pm_schedule.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

from services.pm.check import WEEKEND, Item


def first_workday(d: date) -> date:
    while d.weekday() in WEEKEND:
        d += timedelta(days=1)
    return d


def workday(start: date, index: int) -> date:
    """The date of workday number `index` (0 = the first workday on or after start)."""
    d = first_workday(start)
    n = 0
    while n < index:
        d += timedelta(days=1)
        if d.weekday() not in WEEKEND:
            n += 1
    return d


def workday_index(start: date, d: date) -> int:
    """How many workdays after the project's first workday `d` falls (can be negative)."""
    s = first_workday(start)
    if d >= s:
        n, x = 0, s
        while x < d:
            x += timedelta(days=1)
            if x.weekday() not in WEEKEND:
                n += 1
        return n
    n, x = 0, s
    while x > d:
        x -= timedelta(days=1)
        if x.weekday() not in WEEKEND:
            n -= 1
    return n


@dataclass
class Slot:
    id: str
    title: str
    kind: str
    start: date | None = None
    due: date | None = None
    float_days: int | None = None
    critical: bool = False


@dataclass
class Result:
    start: date
    end: date | None
    target: date | None
    slots: dict[str, Slot] = field(default_factory=dict)
    critical_path: list[str] = field(default_factory=list)      # titles, in order
    problems: list[str] = field(default_factory=list)            # blocks the schedule
    warnings: list[str] = field(default_factory=list)            # worth a question

    @property
    def slack_workdays(self) -> int | None:
        """Workdays between the computed end and the target end (negative = late)."""
        if self.end is None or self.target is None:
            return None
        return workday_index(self.start, self.target) - workday_index(self.start, self.end)


def compute(work: list[Item], start: date, target: date | None = None) -> Result:
    res = Result(start=first_workday(start), end=None, target=target)
    live = [w for w in work if w.get("Status") != "Dropped"]
    by_id = {w.id: w for w in live}
    kind = {w.id: (w.get("Kind") or "Task") for w in live}
    tasks_of: dict[str, list[str]] = {}
    for w in live:
        if kind[w.id] == "Task":
            for m in w.links.get("Milestone", []):
                if m in by_id and kind[m] == "Milestone":
                    tasks_of.setdefault(m, []).append(w.id)
    nodes = [w.id for w in live if kind[w.id] == "Task"
             or (kind[w.id] == "Milestone" and w.id not in tasks_of)]

    dur: dict[str, int] = {}
    for n in nodes:
        est = by_id[n].get("Estimate")
        try:
            d = math.ceil(float(est)) if est not in (None, "") else 0
        except (TypeError, ValueError):
            d = 0
        if d <= 0:
            res.problems.append(f'"{by_id[n].title}" has no estimate (workdays)')
        dur[n] = max(d, 1)

    def expand(x: str) -> list[str]:
        return tasks_of.get(x, [x]) if x in by_id else []

    preds: dict[str, set[str]] = {n: set() for n in nodes}
    for w in live:
        targets = expand(w.id)
        for b in w.links.get("Blocked by", []):
            for p in expand(b):
                for t in targets:
                    if p != t and t in preds and p in preds:
                        preds[t].add(p)
    # A task inside a milestone that waits for another milestone waits for that
    # milestone's predecessors too (handled by expand on the milestone's own links).

    # Topological order (Kahn); a cycle is a problem, not a crash.
    order, indeg = [], {n: len(preds[n]) for n in nodes}
    succs: dict[str, set[str]] = {n: set() for n in nodes}
    for n, ps in preds.items():
        for p in ps:
            succs[p].add(n)
    ready = sorted([n for n in nodes if indeg[n] == 0], key=lambda n: by_id[n].title)
    while ready:
        n = ready.pop(0)
        order.append(n)
        for s in sorted(succs[n], key=lambda n: by_id[n].title):
            indeg[s] -= 1
            if indeg[s] == 0:
                ready.append(s)
    if len(order) < len(nodes):
        loop = [by_id[n].title for n in nodes if n not in order]
        res.problems.append("these wait for each other in a loop: " + ", ".join(f'"{t}"' for t in loop[:6]))
        return res
    if not nodes:
        res.problems.append("no tasks or milestones to schedule")
        return res

    es, ef = {}, {}
    for n in order:
        es[n] = max((ef[p] for p in preds[n]), default=0)
        ef[n] = es[n] + dur[n]
    end = max(ef.values())
    lf, ls = {}, {}
    for n in reversed(order):
        lf[n] = min((ls[s] for s in succs[n]), default=end)
        ls[n] = lf[n] - dur[n]

    for n in nodes:
        w = by_id[n]
        res.slots[n] = Slot(n, w.title, kind[n], workday(res.start, es[n]), workday(res.start, ef[n] - 1),
                            ls[n] - es[n], ls[n] == es[n])
    for m, kids in tasks_of.items():
        ks = [res.slots[k] for k in kids if k in res.slots]
        if ks:
            res.slots[m] = Slot(m, by_id[m].title, "Milestone", min(k.start for k in ks), max(k.due for k in ks),
                                min(k.float_days for k in ks), any(k.critical for k in ks))
    for w in live:
        if kind[w.id] == "Deliverable":
            ms = [res.slots[m] for m in w.links.get("Milestone", []) if m in res.slots]
            if ms:
                res.slots[w.id] = Slot(w.id, w.title, "Deliverable", None, max(m.due for m in ms),
                                       min(m.float_days for m in ms), any(m.critical for m in ms))
    res.end = workday(res.start, end - 1)
    # the critical chain, in order
    res.critical_path = [by_id[n].title for n in order if ls[n] == es[n]]
    starters = [n for n in nodes if not preds[n] and kind[n] == "Milestone"]
    if len(starters) > 1:
        res.warnings.append("these milestones wait for nothing, so they are scheduled to start on day 1: "
                            + ", ".join(f'"{by_id[n].title}"' for n in starters)
                            + ". If one waits for another, set its \"Blocked by\".")
    if res.slack_workdays is not None:
        if res.slack_workdays < 0:
            res.warnings.append(f"the schedule ends {res.end.isoformat()}, {-res.slack_workdays} workday(s) after "
                                f"the target end {target.isoformat()}")
        elif res.slack_workdays < 2:
            res.warnings.append("no buffer before the target end: the course advises one project buffer of "
                                "2-3 days at the end")
    return res
