"""The project check (services/pm/check.py).

Most tests are pure: hand-made items, a fixed "today". The last one runs on the
local pgtest harness to prove `load_space` reads real rows, values and links.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from services.pm import check
from services.pm.check import Item

TODAY = date(2026, 12, 6)  # a Sunday: a workday in Algeria


def _ago(days: int) -> datetime:
    return datetime.combine(TODAY - timedelta(days=days), datetime.min.time(), tzinfo=timezone.utc)


def _space(work=(), risks=(), people=(), projects=(), log=()):
    return {"Projects": list(projects), "Work": list(work), "Risks": list(risks),
            "Log": list(log), "People": list(people)}


def _rules(findings):
    return sorted({f.rule for f in findings})


ANA = Item("p1", "People", "Ana")


def _task(id_, **props):
    links = props.pop("links", {"Owner": ["p1"]})
    updated = props.pop("updated", _ago(0))
    props.setdefault("Status", "To do")
    props.setdefault("Due", TODAY + timedelta(days=3))
    return Item(id_, "Work", props.pop("title", id_), props, links, updated)


def test_workdays_skip_friday_and_saturday():
    thu = date(2026, 12, 3)
    assert check.workdays_between(thu, thu + timedelta(days=3)) == 1  # Fri, Sat skipped; Sun counts
    assert check.workdays_between(thu, thu) == 0


def test_a_healthy_task_gives_no_findings():
    assert check.run_check(_space(work=[_task("t1")], people=[ANA]), TODAY) == []


def test_owner_and_due_are_required_for_near_work():
    f = check.run_check(_space(work=[_task("t1", links={}, Due=None)]), TODAY)
    assert _rules(f) == ["due", "owner"]


def test_far_work_needs_no_owner_yet_rolling_wave():
    f = check.run_check(_space(work=[_task("t1", links={}, Due=TODAY + timedelta(days=40))]), TODAY)
    assert f == []


def test_overdue_is_red_and_names_the_owner():
    f = check.run_check(_space(work=[_task("t1", Due=TODAY - timedelta(days=2))], people=[ANA]), TODAY)
    assert [(x.rule, x.level, x.who) for x in f] == [("overdue", "red", "Ana")]
    assert check.health(f) == "red"


def test_blocked_over_five_workdays_asks_to_escalate():
    f = check.run_check(_space(work=[_task("t1", Status="Blocked", updated=_ago(10))], people=[ANA]), TODAY)
    assert "escalate" in _rules(f)


def test_wip_limit_counts_now_per_owner():
    tasks = [_task(f"t{i}", Priority="Now") for i in range(4)]
    f = check.run_check(_space(work=tasks, people=[ANA]), TODAY)
    assert _rules(f) == ["wip"]


def test_done_milestone_with_open_tasks_breaks_the_gate():
    open_task = _task("t1")
    ms = Item("m1", "Work", "Proof of concept", {"Kind": "Milestone", "Status": "Done"}, {"Tasks": ["t1"]})
    f = check.run_check(_space(work=[open_task, ms], people=[ANA]), TODAY)
    assert [x.rule for x in f] == ["gate"]


def test_task_due_before_its_blocker_is_flagged():
    blocker = _task("b", title="Get L-band data", Due=TODAY + timedelta(days=10))
    t = _task("t", title="Train model", Due=TODAY + timedelta(days=5), links={"Owner": ["p1"], "Blocked by": ["b"]})
    f = check.run_check(_space(work=[blocker, t], people=[ANA]), TODAY)
    assert [x.rule for x in f] == ["order"]


def test_unscored_risk_lists_what_is_missing():
    r = Item("r1", "Risks", "C-band too shallow", {"Status": "Open", "Probability": 3})
    f = check.run_check(_space(risks=[r]), TODAY)
    assert f[0].rule == "risk_scored"
    assert f[0].message == "Missing: Impact, Response, Owner."


def test_project_needs_a_success_measure():
    p = Item("pr", "Projects", "Leak PoC", {"Status": "Active"})
    assert _rules(check.run_check(_space(projects=[p]), TODAY)) == ["success"]


def test_slip_against_baseline_is_info_only():
    t = _task("t1", Due=TODAY + timedelta(days=9), **{"Baseline due": TODAY + timedelta(days=4)})
    f = check.run_check(_space(work=[t], people=[ANA]), TODAY)
    assert [(x.rule, x.level) for x in f] == [("slip", "info")]
    assert check.health(f) == "green"


def test_todays_questions_max_three_one_per_item_worst_first():
    tasks = [_task(f"t{i}", links={}, Due=TODAY - timedelta(days=1)) for i in range(5)]
    q = check.todays_questions(check.run_check(_space(work=tasks), TODAY))
    assert len(q) == 3 and all(x.rule == "overdue" for x in q)
    assert len({x.item_id for x in q}) == 3


def test_project_filter_keeps_only_that_projects_items():
    mine = _task("a", links={"Project": ["P"]}, Due=None)
    other = _task("b", links={"Project": ["Q"]}, Due=None)
    f = check.run_check(_space(work=[mine, other]), TODAY, project_id="P")
    assert {x.item_id for x in f} == {"a"}


# ---- real rows on the pgtest harness ----

@pytest.mark.asyncio
async def test_load_space_reads_values_links_and_formulas(db_conn, test_user):
    from services.db import relations, rows
    from services.pm import setup

    layout = await setup.ensure_space(db_conn, test_user)
    work, people, risks = layout["Work"], layout["People"], layout["Risks"]

    def w(spec, field, value, typ):
        return {spec["keys"][field]: {"type": typ, typ: value}}

    ana = await rows.create_row_core(db_conn, test_user, people["data_source_id"], title="Ana",
                                     properties=w(people, "Name", "Ana", "title"))
    props = {**w(work, "Name", "Get data", "title"),
             **w(work, "Status", work["options"]["Status"]["Blocked"], "select"),
             **w(work, "Due", {"start": "2026-12-01", "end": None, "time_zone": None}, "date")}
    task = await rows.create_row_core(db_conn, test_user, work["data_source_id"], title="Get data",
                                      properties=props)
    owner_cfg = await db_conn.fetchval("SELECT config FROM db_properties WHERE key = $1 AND data_source_id = $2",
                                       work["keys"]["Owner"], work["data_source_id"])
    await relations.link(db_conn, test_user, relations.relation_ref_from_config(owner_cfg), task.id, ana.id)
    risk = await rows.create_row_core(db_conn, test_user, risks["data_source_id"], title="Shallow radar",
                                      properties={**w(risks, "Probability", 3, "number"),
                                                  **w(risks, "Impact", 4, "number")})

    space = await check.load_space(db_conn, test_user, layout)
    t = next(i for i in space["Work"] if i.id == task.id)
    assert t.title == "Get data" and t.get("Status") == "Blocked" and t.get("Due") == date(2026, 12, 1)
    assert t.links["Owner"] == [ana.id]
    a = next(i for i in space["People"] if i.id == ana.id)
    assert a.links["Owns"] == [task.id]
    r = next(i for i in space["Risks"] if i.id == risk.id)
    assert r.get("Score") == 12

    found = check.run_check(space, TODAY)
    assert {"overdue", "risk_scored"} <= {f.rule for f in found}
    assert next(f for f in found if f.rule == "overdue").who == "Ana"
