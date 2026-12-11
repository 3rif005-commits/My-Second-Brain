"""The project's pages, built by code from the records (AGENTS.md §5).

One page per phase output, as the course names them: the **charter**
(Initiation), the **plan** (Planning), the **status report** (Execution) and
the **closeout report** (Closing). The AI writes short fields in records;
this file lays them out. A page is rebuilt after every change, so it can never
disagree with the records ("every claim points to a record").

Pages are ordinary notes, linked from the project row (Charter page, Plan
page, ...). Hand edits on a page are replaced at the next rebuild; the page
says so at the top.
"""
from __future__ import annotations

import html
import re
from collections import OrderedDict
from datetime import date, timedelta
from typing import Any

import asyncpg

from services.pm import phases as ph
from services.pm import schedule as sched
from services.pm.check import Item, OPEN_WORK

PAGE_FIELD = {"charter": "Charter page", "plan": "Plan page", "status": "Status page",
              "closeout": "Closeout page", "source": "Source page"}
TITLE = {"charter": "Charter", "plan": "Plan", "status": "Status report", "closeout": "Closeout report",
         "source": "Proposal"}
STATE_MARK = {"validated": "✅ validated", "skipped": "⏭️ skipped", "ready": "✏️ draft, waiting for your OK",
              "missing": "⏳ missing"}


def e(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def _d(x: date | None) -> str:
    return x.isoformat() if isinstance(x, date) else "—"


def quadrant(power: Any, interest: Any) -> str:
    """The power-interest grid (notes: "Evaluating stakeholders")."""
    if not power or not interest:
        return "—"
    hp, hi = float(power) >= 3, float(interest) >= 3
    return {(True, True): "Key player: manage closely", (True, False): "Meet their needs: keep satisfied",
            (False, True): "Show consideration: keep informed", (False, False): "Monitor"}[(hp, hi)]


def _table(head: list[str], rows: list[list[str]]) -> str:
    if not rows:
        return "<p><em>None yet.</em></p>"
    th = "".join(f"<th>{e(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{body}</table>"


def _link(title: str, url: str | None) -> str:
    return f'<a href="{e(url)}">{e(title)}</a>' if url else e(title)


def _owner(v: ph.View, it: Item) -> str:
    return ", ".join(v.people[i].title for i in it.links.get("Owner", []) if i in v.people) or "—"


def _section(title: str, state: dict | None, body: str) -> str:
    mark = ""
    if state is not None:
        mark = f" <em>({STATE_MARK.get(state['state'], state['state'])})</em>"
        if state["state"] in ("missing", "ready") and state["missing"]:
            body += "<p><strong>Still missing:</strong></p><ul>" + "".join(
                f"<li>{e(m)}</li>" for m in state["missing"]) + "</ul>"
    return f"<h2>{e(title)}{mark}</h2>{body}"


def _header(v: ph.View, kind: str, w: dict) -> str:
    p = v.project
    out = [f"<h1>{e(p.title)}: {TITLE[kind]}</h1>",
           f"<p><strong>Phase:</strong> {e(w['phase'])} · <strong>Status:</strong> {e(p.get('Status') or '—')}"
           f" · <strong>Built:</strong> {_d(v.today)}</p>",
           "<p><em>Built from the project's records by the project agents. Change it through the chat or "
           "the project tables: edits made here are replaced at the next rebuild.</em></p>"]
    return "".join(out)


def _steps_table(w: dict) -> str:
    rows = [[e(s["title"]) + ("" if s["required"] else " <em>(optional)</em>"),
             e(STATE_MARK.get(s["state"], s["state"])), e("; ".join(s["missing"]) or "—")] for s in w["steps"]]
    return _table(["Step", "State", "What is missing"], rows)


def _approval(v: ph.View, gate_step: str, label: str) -> str:
    d = v.validated(gate_step)
    if d is None:
        return f"<p><strong>{e(label)}:</strong> not yet.</p>"
    return (f"<p><strong>{e(label)}:</strong> {_d(d.updated.date() if d.updated else None)}. "
            f"In the user's words: “{e(d.get('Answer'))}”.</p>")


# ---------------------------------------------------------------------------
# Charter
# ---------------------------------------------------------------------------

def landscape(v: ph.View) -> "OrderedDict[str, OrderedDict[str, list[Item]]]":
    """Kind → entity → the sources that name it. Every name from every used result."""
    out: OrderedDict[str, OrderedDict[str, list[Item]]] = OrderedDict()
    for kind in ("Direct competitor", "Indirect competitor", "Substitute", "Benchmark", "Price", "Fact", "Other"):
        out[kind] = OrderedDict()
    canon: dict[str, str] = {}
    for s in v.mine("Sources"):
        if s.get("Status") != "Used":
            continue
        kind = s.get("Kind") or "Other"
        for name in [x.strip() for x in re.split(r";|\n", s.get("Entities") or "") if x.strip()]:
            key = name.lower()
            name = canon.setdefault(key, name)
            out.setdefault(kind, OrderedDict()).setdefault(name, []).append(s)
    return OrderedDict((k, v2) for k, v2 in out.items() if v2)


def charter_html(v: ph.View) -> str:
    w = ph.where(v) if ph.project_phase(v.project) == "Initiate" else ph.where_for(v, "Initiate")
    st = {s["key"]: s for s in w["steps"]}
    p = v.project
    parts = [_header(v, "charter", w)]
    parts.append(_approval(v, "I.gate", "Charter approved"))
    sponsor = v.sponsor()
    parts.append(f"<p><strong>Sponsor / approver:</strong> {e(sponsor.title if sponsor else '—')} · "
                 f"<strong>Project lead:</strong> Me</p>")
    if p.get("Source page"):
        parts.append(f"<p><strong>Started from:</strong> {_link('the proposal', p.get('Source page'))}</p>")

    parts.append(_section("1. Business case", st.get("I.case"), f"<p>{e(p.get('Business case') or '—')}</p>"))

    # Landscape
    land = landscape(v)
    sources = v.mine("Sources")
    counts = {k: sum(1 for s in sources if (s.get("Status") or "Unreviewed") == k)
              for k in ("Used", "Not relevant", "Unreviewed")}
    body = (f"<p>{len(sources)} search results saved: {counts['Used']} used, {counts['Not relevant']} not "
            f"relevant, {counts['Unreviewed']} not reviewed yet. Every name a used result gives is listed.</p>")
    for kind, ents in land.items():
        rows = []
        for name, srcs in ents.items():
            rows.append([f"<strong>{e(name)}</strong>",
                         "<br>".join(e((s.get("Excerpt") or "")[:260]) for s in srcs[:2]),
                         " · ".join(_link(s.title[:60], s.get("URL")) for s in srcs)])
        body += f"<h3>{e(kind)} ({len(ents)})</h3>" + _table(["Name", "What the source says", "Sources"], rows)
    parts.append(_section("2. Landscape and benchmarks", st.get("I.landscape"), body))

    parts.append(_section("3. Goals", st.get("I.goals"),
                          f"<p><strong>Goal:</strong> {e(p.get('Goal') or '—')}</p>"
                          f"<p><strong>Success measure (SMART):</strong> {e(p.get('Success measure') or '—')}</p>"
                          f"<p><strong>Target end:</strong> {_d(p.get('Target end'))} <em>(a target; firm dates "
                          f"come in Planning)</em></p>"))
    dels = v.work("Deliverable")
    parts.append(_section("4. Deliverables", st.get("I.deliverables"),
                          _table(["Deliverable", "Accountable", "Notes"],
                                 [[e(d.title), e(_owner(v, d)), e(d.get("Notes") or "")] for d in dels])))
    oos = ph.items_in(p.get("Out of scope"))
    parts.append(_section("5. Scope and constraints", st.get("I.scope"),
                          f"<p><strong>In scope:</strong> {e(p.get('In scope') or '—')}</p>"
                          "<p><strong>Out of scope:</strong></p>"
                          + ("<ul>" + "".join(f"<li>{e(x)}</li>" for x in oos) + "</ul>" if oos else "<p>—</p>")
                          + f"<p><strong>Fixed constraint:</strong> {e(p.get('Fixed constraint') or '—')} · "
                            "<strong>Change control:</strong> after approval, every change is a Change entry "
                            f"in the Log, approved by {e(sponsor.title if sponsor else 'the sponsor')}.</p>"))
    parts.append(_section("6. Success criteria", st.get("I.success"),
                          f"<p><strong>Launch:</strong> the deliverables above are handed over.</p>"
                          f"<p><strong>Measure:</strong> {e(p.get('Success measure') or '—')}</p>"
                          f"<p><strong>Landing:</strong> {e(p.get('Landing') or '—')}</p>"))
    people = v.stakeholders()
    parts.append(_section("7. Stakeholders", st.get("I.stakeholders"),
                          _table(["Who", "Role", "Organisation", "Power", "Interest", "Strategy"],
                                 [[e(x.title) + (" <em>(sponsor)</em>" if sponsor and x.id == sponsor.id else ""),
                                   e(x.get("Project role") or x.get("Role") or "—"), e(x.get("Organisation") or "—"),
                                   e(x.get("Power") or "—"), e(x.get("Interest") or "—"),
                                   e(quadrant(x.get("Power"), x.get("Interest")))] for x in people])))
    parts.append(_section("8. Team and roles", st.get("I.team"),
                          _table(["Deliverable", "Accountable (A)"], [[e(d.title), e(_owner(v, d))] for d in dels])))
    parts.append(_section("9. Resources", st.get("I.resources"), _costs_table(v, with_actual=False)))
    parts.append(_section("10. Main risks", st.get("I.risks"), _risks_table(v)))
    parts.append(_section("11. Cost-benefit", st.get("I.costbenefit"), _totals(v)))
    log = v.mine("Log")
    assumptions = [x for x in log if x.get("Type") == "Assumption"]
    questions = [x for x in log if x.get("Type") == "Question" and x.get("Status") == "Open"]
    parts.append("<h2>Assumptions (to check)</h2>" + (
        "<ul>" + "".join(f"<li>{e(a.title)}</li>" for a in assumptions) + "</ul>" if assumptions else "<p>—</p>"))
    parts.append("<h2>Open questions</h2>" + (
        "<ul>" + "".join(f"<li>{e(q.title)}" + (f" <em>(asked of {e(_asked(v, q))})</em>" if _asked(v, q) else "")
                         + "</li>" for q in questions) + "</ul>" if questions else "<p>—</p>"))
    parts.append("<h2>Steps</h2>" + _steps_table(w))
    return "".join(parts)


def _asked(v: ph.View, q: Item) -> str:
    return ", ".join(v.people[i].title for i in q.links.get("Asked of", []) if i in v.people)


def _costs_table(v: ph.View, *, with_actual: bool) -> str:
    rows = []
    for c in v.costs():
        r = [e(c.title), e(c.get("Type") or "—"),
             e(_num(c.get("Amount"))) + " " + e(c.get("Currency") or ""),
             _link("source", c.get("Source")) if c.get("Source") else e(c.get("Notes") or "—")]
        if with_actual:
            r[3:3] = [e(_num(c.get("Baseline"))), e(_num(c.get("Actual")))]
        rows.append(r)
    head = ["Item", "Type", "Planned", "Source / notes"]
    if with_actual:
        head[3:3] = ["Baseline", "Actual"]
    return _table(head, rows) + _totals(v)


def _num(x: Any) -> str:
    if x in (None, ""):
        return "?"
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    return f"{f:,.0f}" if f.is_integer() else f"{f:,.2f}"


def totals(v: ph.View) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for c in v.costs():
        cur = c.get("Currency") or "?"
        t = out.setdefault(cur, {"planned": 0.0, "baseline": 0.0, "actual": 0.0, "unknown": 0, "reserve": 0})
        for k, f in (("planned", "Amount"), ("baseline", "Baseline"), ("actual", "Actual")):
            try:
                t[k] += float(c.get(f)) if c.get(f) not in (None, "") else 0.0
            except (TypeError, ValueError):
                pass
        if c.get("Amount") in (None, ""):
            t["unknown"] += 1
        if c.get("Type") == "Reserve":
            t["reserve"] = 1
    return out


def _totals(v: ph.View) -> str:
    t = totals(v)
    if not t:
        return "<p><em>No cost lines yet.</em></p>"
    lines = []
    for cur, x in t.items():
        s = f"{cur}: planned {_num(x['planned'])}"
        if x["baseline"]:
            s += f", baseline {_num(x['baseline'])}"
        if x["actual"]:
            s += f", actual {_num(x['actual'])}"
            if x["baseline"]:
                s += f" (variance {_num(x['baseline'] - x['actual'])})"
        if x["unknown"]:
            s += f"; {int(x['unknown'])} line(s) with no amount yet"
        if x["planned"] and not x.get("reserve"):
            s += (f"; no reserve yet (5-10% of the rest would be {_num(x['planned'] * 0.05)} to "
                  f"{_num(x['planned'] * 0.10)})")
        lines.append(f"<li>{e(s)}</li>")
    return "<p><strong>Totals (computed):</strong></p><ul>" + "".join(lines) + "</ul>"


def _risks_table(v: ph.View) -> str:
    rows = []
    for r in sorted(v.risks(), key=lambda r: -(float(r.get("Probability") or 0) * float(r.get("Impact") or 0))):
        score = (float(r.get("Probability") or 0) * float(r.get("Impact") or 0)) or "—"
        rows.append([e(r.title), e(r.get("Probability") or "—"), e(r.get("Impact") or "—"),
                     e(_num(score) if score != "—" else score), e(r.get("Response") or "—"),
                     e(r.get("Plan") or "—"), e(_owner(v, r)), e(_d(r.get("Review by"))), e(r.get("Status") or "")])
    return _table(["Risk (cause → effect)", "P", "I", "Score", "Response", "Plan", "Owner", "Review by", "Status"],
                  rows)


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def plan_html(v: ph.View, s: sched.Result | None) -> str:
    w = ph.where_for(v, "Plan")
    st = {x["key"]: x for x in w["steps"]}
    p = v.project
    parts = [_header(v, "plan", w), _approval(v, "P.gate", "Plan approved (baseline saved)")]
    if p.get("Charter page"):
        parts.append(f"<p><strong>Built on:</strong> {_link('the approved charter', p.get('Charter page'))}</p>")
    parts.append(_section("1. Method", st.get("P.method"), f"<p>{e(p.get('Method') or '—')}</p>"))

    # Breakdown + schedule
    by_id = v.work_by_id
    rows = []
    for m in v.work("Milestone"):
        slot = s.slots.get(m.id) if s else None
        rows.append([f"<strong>{e(m.title)}</strong>", "Milestone", e(_owner(v, m)), e(m.get("Estimate") or ""),
                     e(_d(m.get("Start"))), e(_d(m.get("Due"))),
                     e("" if not slot else slot.float_days), "★" if slot and slot.critical else "",
                     e(m.get("Done when") or "—")])
        for d in v.work("Deliverable"):
            if m.id in d.links.get("Milestone", []):
                rows.append([f"↳ 📦 {e(d.title)}", "Deliverable", e(_owner(v, d)), "", "", e(_d(d.get("Due"))),
                             "", "", e(d.get("Done when") or "—")])
        for t in v.work("Task"):
            if m.id in t.links.get("Milestone", []):
                slot = s.slots.get(t.id) if s else None
                waits = ", ".join(by_id[b].title for b in t.links.get("Blocked by", []) if b in by_id)
                rows.append([f"↳ {e(t.title)}" + (f" <em>(after {e(waits)})</em>" if waits else ""), "Task",
                             e(_owner(v, t)), e(t.get("Estimate") or "?"), e(_d(t.get("Start"))),
                             e(_d(t.get("Due"))), e("" if not slot else slot.float_days),
                             "★" if slot and slot.critical else "", e(t.get("Done when") or "")])
    loose = [x for x in v.work("Deliverable") + v.work("Task") if not x.links.get("Milestone")]
    for x in loose:
        rows.append([e(x.title) + " <em>(no milestone)</em>", e(x.get("Kind") or "Task"), e(_owner(v, x)),
                     e(x.get("Estimate") or ""), e(_d(x.get("Start"))), e(_d(x.get("Due"))), "", "", ""])
    body = _table(["Item", "Kind", "Owner", "Estimate (workdays)", "Start", "Due", "Float", "Critical",
                   "Done when"], rows)
    parts.append(_section("2. Breakdown (WBS)", st.get("P.breakdown"), body))
    parts.append(_section("3. Estimates and owners", st.get("P.estimates"),
                          "<p>Estimates and owners are in the breakdown above.</p>"))
    if s is not None and s.end:
        sl = s.slack_workdays
        body = (f"<p><strong>Start:</strong> {_d(s.start)} · <strong>Computed end:</strong> {_d(s.end)} · "
                f"<strong>Target end:</strong> {_d(s.target)}"
                + (f" · <strong>Buffer:</strong> {sl} workday(s)" if sl is not None and sl >= 0 else "")
                + (f" · <strong>Late by:</strong> {-sl} workday(s)" if sl is not None and sl < 0 else "") + "</p>"
                + f"<p><strong>Critical path (zero float):</strong> {e(' → '.join(s.critical_path))}</p>"
                "<p><em>Computed by code (critical path method, Sunday–Thursday workdays) from the estimates "
                "and the order. Not guessed.</em></p>")
        if s.warnings:
            body += "<ul>" + "".join(f"<li>⚠️ {e(x)}</li>" for x in s.warnings) + "</ul>"
    else:
        body = "<p>Not computed yet." + (" " + e("; ".join(s.problems)) if s and s.problems else "") + "</p>"
    parts.append(_section("4. Schedule", st.get("P.schedule"), body))
    parts.append(_section("5. Budget", st.get("P.budget"), _costs_table(v, with_actual=False)))
    parts.append(_section("6. Risk register", st.get("P.risks"), _risks_table(v)))
    people = v.stakeholders()
    parts.append(_section("7. Communication plan", st.get("P.comms"),
                          _table(["Who", "Strategy", "Update every"],
                                 [[e(x.title), e(quadrant(x.get("Power"), x.get("Interest"))),
                                   e(x.get("Update every") or "—")] for x in people])))
    parts.append(_section("8. Quality", st.get("P.quality"),
                          _table(["Deliverable / milestone", "Done when (acceptance criteria)"],
                                 [[e(x.title), e(x.get("Done when") or "—")]
                                  for x in v.work("Deliverable") + v.work("Milestone")])))
    parts.append(_section("9. Kick-off meeting (agenda, about 1 hour)", st.get("P.kickoff"), _kickoff(v, s)))
    parts.append("<h2>Steps</h2>" + _steps_table(w))
    return "".join(parts)


def _kickoff(v: ph.View, s: sched.Result | None) -> str:
    """The course's kick-off agenda, filled from the records."""
    p = v.project
    people = ", ".join(x.title for x in v.stakeholders()) or "the team, the stakeholders and the sponsor"
    first = [t for t in v.work("Task") if t.get("Start") and s and s.start and t.get("Start") <= s.start + timedelta(days=14)]
    owners = sorted({_owner(v, t) for t in v.work("Task")} - {"—"})
    oos = ph.items_in(p.get("Out of scope"))
    rows = [
        ["Introductions", "10 min", e(people)],
        ["Background", "5 min", e(p.get("Business case") or "—")],
        ["Goals and scope", "5 min", e(f"Goal: {p.get('Goal') or '—'}. In scope: {p.get('In scope') or '—'}. "
                                       f"Out of scope: {', '.join(oos) or '—'}. Target end: {_d(p.get('Target end'))}. "
                                       f"Milestones: {', '.join(m.title for m in v.work('Milestone')) or '—'}.")],
        ["Roles", "5 min", e(", ".join(owners) or "—")],
        ["How we work together", "10 min", e("; ".join(f"{x.title}: {x.get('Update every')}" for x in v.stakeholders()
                                                     if x.get("Update every")) or "—")],
        ["What comes next", "10 min", e(", ".join(t.title for t in first) or "the first tasks")],
        ["Q&A and confidence poll (1-5)", "15 min", "A low score: ask what would raise it, and do it."],
    ]
    return (_table(["Item", "Time", "From the records"], rows)
            + "<p><em>Send the agenda 1-2 days before; after the meeting, a follow-up with the outcomes and the "
              "action items.</em></p>")


# ---------------------------------------------------------------------------
# Status report (course layout: "The rest of the export" in the digest)
# ---------------------------------------------------------------------------

def status_html(v: ph.View, health: str, findings: list) -> str:
    w = ph.where_for(v, "Execute")
    p = v.project
    week_ago = v.today - timedelta(days=7)
    tasks = v.work("Task")
    colour = {"green": "🟢 Green", "amber": "🟠 Amber", "red": "🔴 Red"}.get(health, health)
    parts = [_header(v, "status", w),
             f"<p><strong>Week of {_d(v.today)} · Health (computed): {e(colour)}</strong></p>"]
    done = [t for t in v.mine("Work") if t.get("Status") == "Done" and t.updated and t.updated.date() >= week_ago]
    nxt = [t for t in tasks if t.get("Status") in ("To do", "Doing") and t.get("Due")
           and v.today <= t.get("Due") <= v.today + timedelta(days=14)]
    late = [t for t in tasks if t.get("Status") in OPEN_WORK and t.get("Due") and t.get("Due") < v.today]
    blocked = [t for t in tasks if t.get("Status") == "Blocked"]
    parts.append("<h2>Milestones</h2>" + _table(
        ["Milestone", "Baseline due", "Due now", "Slip (days)", "Status"],
        [[e(m.title), e(_d(m.get("Baseline due"))), e(_d(m.get("Due"))),
          e((m.get("Due") - m.get("Baseline due")).days if m.get("Due") and m.get("Baseline due") else "—"),
          e(m.get("Status") or "")] for m in v.work("Milestone")]))
    parts.append("<h2>Done this week</h2>" + (
        "<ul>" + "".join(f"<li>{e(t.title)}</li>" for t in done) + "</ul>" if done else "<p>Nothing marked done.</p>"))
    parts.append("<h2>Next 2 weeks</h2>" + (
        "<ul>" + "".join(f"<li>{e(t.title)} (due {_d(t.get('Due'))}, {e(_owner(v, t))})</li>" for t in nxt)
        + "</ul>" if nxt else "<p>—</p>"))
    probs = [f"{t.title}: {(v.today - t.get('Due')).days} day(s) late" for t in late] + \
            [f"{t.title}: blocked" for t in blocked]
    parts.append("<h2>Problems and asks</h2>" + (
        "<ul>" + "".join(f"<li>{e(x)}</li>" for x in probs) + "</ul>" if probs else "<p>None.</p>"))
    qs = [x for x in v.mine("Log") if x.get("Type") == "Question" and x.get("Status") == "Open"]
    parts.append("<h2>Waiting on</h2>" + (
        "<ul>" + "".join(f"<li>{e(q.title)}</li>" for q in qs) + "</ul>" if qs else "<p>—</p>"))
    parts.append("<h2>Risks</h2>" + _risks_table(v))
    parts.append("<h2>Budget</h2>" + _costs_table(v, with_actual=True))
    changes = [x for x in v.mine("Log") if x.get("Type") == "Change"]
    parts.append("<h2>Changes to the plan</h2>" + (
        "<ul>" + "".join(f"<li>{e(c.title)}</li>" for c in changes) + "</ul>" if changes else "<p>None.</p>"))
    parts.append("<h2>What the check found</h2>" + (
        "<ul>" + "".join(f"<li>{e(f.title)}: {e(f.message)}</li>" for f in findings[:15]) + "</ul>"
        if findings else "<p>Nothing.</p>"))
    if w["gate"]["missing"]:
        parts.append("<h2>Before closing</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in w["gate"]["missing"])
                     + "</ul>")
    del p
    return "".join(parts)


# ---------------------------------------------------------------------------
# Closeout report (notes: "Closing a project")
# ---------------------------------------------------------------------------

def closeout_html(v: ph.View) -> str:
    w = ph.where_for(v, "Close")
    st = {x["key"]: x for x in w["steps"]}
    p = v.project
    parts = [_header(v, "closeout", w), _approval(v, "C.gate", "Project closed")]
    links = [_link(TITLE[k], p.get(PAGE_FIELD[k])) for k in ("charter", "plan", "status") if p.get(PAGE_FIELD[k])]
    if links:
        parts.append("<p><strong>Links:</strong> " + " · ".join(links) + "</p>")
    parts.append(_section("Results against the goals", st.get("C.results"),
                          f"<p><strong>Goal:</strong> {e(p.get('Goal') or '—')}</p>"
                          f"<p><strong>Success measure:</strong> {e(p.get('Success measure') or '—')}</p>"
                          f"<p><strong>Result:</strong> {e(p.get('Result') or '—')}</p>"
                          f"<p><strong>Landing:</strong> {e(p.get('Landing') or '—')}</p>"))
    dels = v.work("Deliverable", live=False)
    parts.append(_section("Deliverables", st.get("C.deliverables"), _table(
        ["Deliverable", "Status", "Evidence"],
        [[e(d.title), e(d.get("Status") or ""), _link("evidence", d.get("Evidence")) if d.get("Evidence") else "—"]
         for d in dels])))
    rows = []
    for m in v.work("Milestone"):
        slip = (m.get("Due") - m.get("Baseline due")).days if m.get("Due") and m.get("Baseline due") else None
        rows.append([e(m.title), e(_d(m.get("Baseline due"))), e(_d(m.get("Due"))), e("—" if slip is None else slip)])
    parts.append("<h2>Schedule against the baseline</h2>" + _table(
        ["Milestone", "Baseline due", "Final due", "Slip (days)"], rows))
    parts.append(_section("Budget against the plan", st.get("C.costs"), _costs_table(v, with_actual=True)))
    lessons = [x for x in v.mine("Log") if x.get("Type") == "Lesson"]
    body = ""
    for kind in ("Went well", "To improve", "Got lucky", "Action"):
        ls = [x for x in lessons if x.get("Lesson kind") == kind]
        if ls:
            body += f"<h3>{e(kind)}</h3><ul>" + "".join(f"<li>{e(x.title)}</li>" for x in ls) + "</ul>"
    parts.append(_section("Retrospective and lessons", st.get("C.retro"), body or "<p>—</p>"))
    open_ = [x for x in v.mine("Work") if x.get("Status") in OPEN_WORK | {"Proposed"}]
    parts.append(_section("Open items", st.get("C.work"), (
        "<ul>" + "".join(f"<li>{e(x.title)} ({e(x.get('Status'))})</li>" for x in open_) + "</ul>"
        if open_ else "<p>None.</p>")))
    changes = [x for x in v.mine("Log") if x.get("Type") == "Change"]
    parts.append("<h2>Changes made along the way</h2>" + (
        "<ul>" + "".join(f"<li>{e(c.title)}</li>" for c in changes) + "</ul>" if changes else "<p>None.</p>"))
    parts.append(_section("Sign-off", st.get("C.signoff"), _approval(v, "C.signoff", "Sponsor sign-off")))
    later = [q for q in v.mine("Log") if q.get("Type") == "Question" and q.get("Due") and q.get("Due") > v.today]
    parts.append(_section("Landing check-ins", st.get("C.landing"), (
        "<ul>" + "".join(f"<li>{_d(q.get('Due'))}: {e(q.title)}</li>" for q in later) + "</ul>"
        if later else "<p>—</p>")))
    parts.append("<h2>Steps</h2>" + _steps_table(w))
    return "".join(parts)


# ---------------------------------------------------------------------------
# Saving
# ---------------------------------------------------------------------------

def note_id_of(url: Any) -> str | None:
    m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", str(url or ""))
    return m.group(1) if m else None


def _plain(html_text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", html_text))).strip()


async def save(conn: asyncpg.Connection, user_id: str, project: Item, kind: str, html_text: str) -> tuple[str, bool]:
    """Write the page; returns (url, created). Reuses the linked page, or one with
    the same title (a link lost by an undo must not make a second page)."""
    from services.note_html import html_to_blocks
    title = f"{project.title}: {TITLE[kind]}"
    blocks = html_to_blocks(html_text)
    text = _plain(html_text)[:200_000]
    nid = note_id_of(project.get(PAGE_FIELD[kind]))
    if nid:
        hit = await conn.fetchval("SELECT id FROM notes WHERE id = $1 AND user_id = $2 AND deleted_at IS NULL",
                                  nid, user_id)
        nid = str(hit) if hit else None
    if nid is None:
        hit = await conn.fetchval(
            "SELECT n.id FROM notes n WHERE n.user_id = $1 AND n.title = $2 AND n.deleted_at IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM db_row_props r WHERE r.note_id = n.id) ORDER BY n.created_at LIMIT 1",
            user_id, title)
        nid = str(hit) if hit else None
    if nid is None:
        nid = str(await conn.fetchval(
            "INSERT INTO notes (user_id, title, content, content_text, icon) VALUES ($1, $2, $3, $4, $5) RETURNING id",
            user_id, title, blocks, text, {"charter": "📜", "plan": "🗺️", "status": "📊", "closeout": "🏁",
                                          "source": "📄"}[kind]))
        return f"/brain/{nid}", True
    await conn.execute("UPDATE notes SET title = $1, content = $2, content_text = $3, updated_at = now() "
                       "WHERE id = $4 AND user_id = $5", title, blocks, text, nid, user_id)
    return f"/brain/{nid}", False


def source_html(project_title: str, text: str) -> str:
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    return (f"<h1>{e(project_title)}: proposal</h1><p><em>The text the project started from, saved as it was "
            "given. The agents quote it; it is never rewritten.</em></p>" + "".join(f"<p>{e(x)}</p>" for x in paras))
