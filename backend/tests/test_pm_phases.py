"""The four phases in code (services/pm/phases.py). Pure: no database, no AI.

Each test names the course idea it checks (the user's notes)."""
from __future__ import annotations

from datetime import date, datetime, timezone

from services.pm import phases as ph
from services.pm.check import Item

TODAY = date(2026, 12, 11)


def _space(project_props=None, work=(), people=(), log=(), costs=(), sources=(), risks=(), sponsor=None,
           stakeholders=()):
    p = Item("p", "Projects", "Plant Pals", {"Phase": "Initiate", "Status": "Proposed", **(project_props or {})},
             {"Sponsor": [sponsor] if sponsor else [], "Stakeholders": list(stakeholders)})
    def mine(items):
        for i in items:
            i.links.setdefault("Project", ["p"])
        return list(items)
    space = {"Projects": [p], "Work": mine(work), "People": list(people), "Log": mine(log),
             "Costs": mine(costs), "Sources": mine(sources), "Risks": mine(risks)}
    return ph.View(space, p, TODAY)


def _decision(step, answer="yes", status="Closed"):
    return Item(f"d-{step}", "Log", f"{step} validated", {"Type": "Decision", "Step": step, "Status": status,
                                                         "Answer": answer}, updated=datetime.now(timezone.utc))


def test_an_empty_project_starts_at_the_business_case_with_what_the_notes_say():
    w = ph.where(_space())
    assert w["phase"] == "Initiate" and w["agent"] == "Initiation"
    assert w["next_step"]["key"] == "I.case" and w["next_step"]["n"] == 1
    assert "problem" in w["next_step"]["what_the_notes_say"]
    assert not w["gate"]["ready"] and w["gate"]["passes_to"] == "Plan"


def test_smart_goal_needs_a_number_and_a_target_date():
    """Notes: SMART: Measurable (a number), Time-bound."""
    v = _space({"Goal": "Launch the service", "Success measure": "happy customers"})
    missing = ph.STEP_BY_KEY["I.goals"].check(v)
    assert any("no number" in m for m in missing) and any("target end" in m for m in missing)
    v = _space({"Goal": "Launch", "Success measure": "20 customers", "Target end": date(2027, 6, 30)})
    assert ph.STEP_BY_KEY["I.goals"].check(v) == []


def test_scope_needs_three_out_of_scope_items_and_the_fixed_constraint():
    """Notes: out of scope = what someone will likely ask for later; the triple constraint."""
    v = _space({"In scope": "visits", "Out of scope": "home customers; other cities"})
    missing = ph.STEP_BY_KEY["I.scope"].check(v)
    assert any("2 item(s)" in m for m in missing) and any("fixed" in m for m in missing)
    v = _space({"In scope": "visits", "Out of scope": "- sales\n- homes\n- other cities", "Fixed constraint": "Cost"})
    assert ph.STEP_BY_KEY["I.scope"].check(v) == []


def test_stakeholders_need_a_sponsor_and_power_interest():
    """Notes: the sponsor signs the charter; power-interest grid."""
    gilly = Item("g", "People", "Gilly", {"Power": 5})
    v = _space(people=[gilly], sponsor="g", stakeholders=["g"])
    missing = ph.STEP_BY_KEY["I.stakeholders"].check(v)
    assert any("stakeholders" in m for m in missing) and any('power and interest (1-5) for "Gilly"' in m
                                                            for m in missing)


def test_landscape_counts_every_unreviewed_result():
    """No shortlist: every saved result is reviewed, used or not relevant."""
    srcs = [Item(f"s{i}", "Sources", f"S{i} — r", {"Status": "Unreviewed"}) for i in range(1, 12)]
    missing = ph.STEP_BY_KEY["I.landscape"].check(_space(sources=srcs))
    assert missing[0].startswith("11 search result(s) not reviewed yet") and "and 5 more" in missing[0]
    used = [Item("s1", "Sources", "S1", {"Status": "Used", "Kind": "Direct competitor"})]
    assert ph.STEP_BY_KEY["I.landscape"].check(_space(sources=used)) == []


def test_a_step_is_validated_by_a_closed_decision_and_reopened_by_an_open_one():
    v = _space({"Business case": "x"}, log=[_decision("I.case")])
    assert ph.where(v)["steps"][0]["state"] == "validated"
    v = _space({"Business case": "x"}, log=[_decision("I.case", status="Open")])
    assert ph.where(v)["steps"][0]["state"] == "ready"
    v = _space(log=[_decision("I.team", answer="Skipped: just me")])
    assert {s["key"]: s["state"] for s in ph.where(v)["steps"]}["I.team"] == "skipped"


def test_the_charter_gate_needs_every_required_step_and_a_sponsor():
    required = [s.key for s in ph.steps_of("Initiate") if s.required]
    v = _space(log=[_decision(k) for k in required])
    assert ph.gate_check(v, "Initiate") == ["no sponsor: someone must approve the charter"]
    gilly = Item("g", "People", "Gilly", {})
    v = _space(log=[_decision(k) for k in required], people=[gilly], sponsor="g")
    assert ph.gate_check(v, "Initiate") == []


def test_execution_ends_only_when_every_deliverable_is_accepted():
    d = Item("d", "Work", "Menu", {"Kind": "Deliverable", "Status": "Doing"})
    v = _space({"Phase": "Execute"}, work=[d])
    assert "deliverables not accepted yet" in ph.gate_check(v, "Execute")[0]
    d.props["Status"] = "Done"
    assert ph.gate_check(v, "Execute") == []


def test_planning_breakdown_wants_tasks_under_milestones_and_estimates():
    """Notes: milestones → tasks; rolling wave; one owner each; estimates from the doer."""
    m = Item("m", "Work", "M1", {"Kind": "Milestone"})
    t = Item("t", "Work", "Write menu", {"Kind": "Task"}, {"Milestone": ["m"]})
    loose = Item("l", "Work", "Loose", {"Kind": "Task"})
    v = _space({"Phase": "Plan"}, work=[m, t, loose])
    assert any('milestone for the tasks "Loose"' in x for x in ph.STEP_BY_KEY["P.breakdown"].check(v))
    est = ph.STEP_BY_KEY["P.estimates"].check(v)
    assert any("estimate in workdays" in x for x in est) and any("exactly one owner" in x for x in est)


def test_the_schedule_must_fit_the_target_end():
    t = Item("t", "Work", "T", {"Kind": "Task", "Start": date(2027, 1, 3), "Due": date(2027, 3, 1)})
    v = _space({"Phase": "Plan", "Start": date(2027, 1, 3), "Target end": date(2027, 2, 1)}, work=[t])
    assert any("after the target end" in x for x in ph.STEP_BY_KEY["P.schedule"].check(v))


def test_closing_needs_lessons_both_ways():
    """Notes: retrospective, no blame: what went well and what to improve."""
    v = _space({"Phase": "Close"}, log=[Item("l", "Log", "Early training", {"Type": "Lesson",
                                                                           "Lesson kind": "Went well"})])
    missing = ph.STEP_BY_KEY["C.retro"].check(v)
    assert len(missing) == 1 and "what to improve" in missing[0]


def test_guard_keeps_each_kind_of_work_in_its_phase():
    assert "Planning phase" in ph.guard("Initiate", "Work", None, {"Name": "T"}, logs_change=False)
    assert ph.guard("Initiate", "Work", None, {"Name": "D", "Kind": "Deliverable"}, logs_change=False) is None
    assert "come in Planning" in ph.guard("Initiate", "Work", Item("d", "Work", "D", {"Kind": "Deliverable"}),
                                          {"Due": "2027-01-01"}, logs_change=False)
    assert "after the plan is approved" in ph.guard("Plan", "Work", None, {"Status": "Done"}, logs_change=False)
    p = Item("p", "Projects", "P", {})
    assert "Change" in ph.guard("Plan", "Projects", p, {"Goal": "x"}, logs_change=False)
    assert ph.guard("Plan", "Projects", p, {"Goal": "x"}, logs_change=True) is None
    m = Item("m", "Work", "M1", {"Kind": "Milestone", "Baseline due": date(2027, 1, 1)})
    assert "baseline stays" in ph.guard("Execute", "Work", m, {"Due": "2027-01-09"}, logs_change=False)
    assert ph.guard("Execute", "Work", None, {"Name": "small task"}, logs_change=False) is None
    assert "no new work" in ph.guard("Close", "Work", None, {"Name": "x"}, logs_change=False)
    for phase in ph.PHASES:
        assert "only by the gate" in ph.guard(phase, "Projects", p, {"Phase": "Close"}, logs_change=True)


def test_find_step_by_key_short_key_or_title():
    assert ph.find_step("Initiate", "I.goals").key == "I.goals"
    assert ph.find_step("Initiate", "goals").key == "I.goals"
    assert ph.find_step("Initiate", "Scope and constraints").key == "I.scope"
    assert ph.find_step("Initiate", "P.method") is None
    assert ph.find_step("Plan", "risk register").key == "P.risks"


def test_items_in_reads_lines_bullets_and_semicolons():
    assert ph.items_in("a; b\n- c\n• d") == ["a", "b", "c", "d"]
    assert ph.items_in("") == []


def test_every_phase_has_an_agent_and_an_output():
    for phase in ph.PHASES:
        assert phase in ph.AGENT_SKILL and phase in ph.OUTPUT and phase in ph.GATE_STEP
    assert [s.key for s in ph.steps_of("Execute")] == []          # execution is the check's daily loop
