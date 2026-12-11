"""The schedule, computed by code (services/pm/schedule.py). Pure: no database.

Workdays are Sunday to Thursday (Algeria). The course's critical path method:
the longest chain of waiting tasks sets the end; its tasks have zero float."""
from __future__ import annotations

from datetime import date

from services.pm import schedule as s
from services.pm.check import Item

SUN = date(2027, 1, 3)


def _w(id_, kind="Task", est=None, ms=None, after=(), **props):
    links = {"Milestone": [ms] if ms else [], "Blocked by": list(after)}
    return Item(id_, "Work", id_, {"Kind": kind, "Estimate": est, "Status": "Proposed", **props}, links)


def test_workdays_skip_friday_and_saturday():
    assert s.first_workday(date(2027, 1, 1)) == SUN           # Friday → Sunday
    assert s.workday(SUN, 4) == date(2027, 1, 7)               # Thursday
    assert s.workday(SUN, 5) == date(2027, 1, 10)              # next Sunday
    assert s.workday_index(SUN, date(2027, 1, 10)) == 5
    assert s.workday_index(SUN, date(2026, 12, 31)) == -1      # the Thursday before


def test_a_chain_and_a_parallel_task_give_the_critical_path_and_float():
    work = [_w("M1", "Milestone"), _w("menu", est=3, ms="M1"), _w("guide", est=5, ms="M1"),
            _w("booking", est=2, ms="M1", after=["menu"]), _w("M2", "Milestone", est=20, after=["M1"]),
            _w("D1", "Deliverable", ms="M1")]
    work[-1].links["Milestone"] = ["M1"]
    r = s.compute(work, SUN, date(2027, 2, 11))
    assert not r.problems
    assert r.slots["menu"].start == SUN and r.slots["menu"].due == date(2027, 1, 5)
    assert r.slots["booking"].start == date(2027, 1, 6) and r.slots["booking"].due == date(2027, 1, 7)
    assert r.slots["guide"].float_days == 0 and r.slots["menu"].float_days == 0
    assert r.slots["M1"].due == date(2027, 1, 7)
    assert r.slots["M2"].start == date(2027, 1, 10)            # waits for all of M1's tasks
    assert r.end == date(2027, 2, 4)
    assert r.slots["D1"].due == r.slots["M1"].due              # a deliverable is due with its milestone
    assert r.slack_workdays == 5 and "M2" in r.critical_path


def test_float_is_how_long_a_task_can_slip_without_moving_the_end():
    work = [_w("long", est=10), _w("short", est=2), _w("last", est=1, after=["long", "short"])]
    r = s.compute(work, SUN)
    assert r.slots["short"].float_days == 8 and not r.slots["short"].critical
    assert r.critical_path == ["long", "last"]


def test_missing_estimates_and_loops_are_problems_not_guesses():
    r = s.compute([_w("a"), _w("b", est=2)], SUN)
    assert r.problems == ['"a" has no estimate (workdays)']
    r = s.compute([_w("a", est=1, after=["b"]), _w("b", est=1, after=["a"])], SUN)
    assert "loop" in r.problems[0] and r.end is None


def test_late_and_no_buffer_are_warnings():
    r = s.compute([_w("a", est=10)], SUN, date(2027, 1, 7))
    assert r.slack_workdays < 0 and "after the target end" in r.warnings[0]
    r = s.compute([_w("a", est=5)], SUN, date(2027, 1, 7))
    assert r.slack_workdays == 0 and "no buffer" in r.warnings[0]


def test_milestones_that_wait_for_nothing_are_flagged():
    r = s.compute([_w("M1", "Milestone", est=5), _w("M2", "Milestone", est=5)], SUN)
    assert "wait for nothing" in r.warnings[0]


def test_dropped_work_is_not_scheduled():
    r = s.compute([_w("a", est=3), _w("b", est=30, Status="Dropped")], SUN)
    assert set(r.slots) == {"a"} and r.end == date(2027, 1, 5)
