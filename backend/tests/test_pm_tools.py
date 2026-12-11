"""The project agents' tools (services/pm/tools.py), on the local pgtest harness.

Each call plays one chat turn: `user_text` is what the user typed. The tools
must refuse invented facts, refuse work that belongs to another phase, and
accept facts the user (or the project's proposal, or a saved search result)
really gave. `test_the_four_agents_hand_over_a_project_end_to_end` walks a
small project (the course's Office Green / Plant Pals case) through all four
phases with nothing but the tools."""
from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from services.db import changes
from services.db import rows as rows_service
from services.pm import check, setup, tools
from services.pm.tools import PmRefusal
from tests.test_brain_tools_db import _fake_pool

pytestmark = pytest.mark.asyncio
TODAY = date(2026, 12, 6)            # a Sunday

PROPOSAL = (
    "Proposal: Plant Pals. Office Green sells plants to offices. Customers keep asking for a plant care "
    "service, and plants that die cost them money and make the office look bad. We propose Plant Pals, a "
    "monthly plant care service for our office customers. Goal: launch the service and sign 20 customers. "
    "Success: 20 paying customers by 2027-06-30 and customer satisfaction above 90%. In scope: plant care "
    "visits for existing office customers in one city. Not in scope: new plant sales; home customers; other "
    "cities. The budget is fixed. Deliverables: a service menu with prices; a training guide for the care "
    "staff; a booking process. Within six months of launch we will survey customers again to check the "
    "service really works. Sponsor: Gilly, head of operations, approves the plan."
)


@pytest_asyncio.fixture
async def pm(db_conn, test_user):
    """Call a pm.* tool as one chat turn (with its own change batch)."""
    with patch("services.pm.tools.get_pool", AsyncMock(return_value=_fake_pool(db_conn))):
        async def call(tool, args, user_text="", today=TODAY):
            token = changes.current_batch.set(changes.new_batch(why=user_text[:50]))
            try:
                return await tools.execute(tool, args, test_user, user_text=user_text, today=today)
            finally:
                changes.current_batch.reset(token)
                await db_conn.execute("SELECT set_config('app.change_batch', '', true)")
        yield call


async def _project(pm, name="Leak PoC"):
    said = f"New project {name}: find leaks from radar."
    return await pm("pm.update", {"why": "new project", "quote": "find leaks from radar", "changes": [
        {"in": "Projects", "set": {"Name": name, "Goal": "Find leaks from radar"}}]}, said)


async def _space(db_conn, test_user):
    return await check.load_space(db_conn, test_user, await setup.get_layout(db_conn, test_user))


async def _force_phase(db_conn, test_user, phase, status="Active", name="Leak PoC"):
    """Test shortcut: put a project straight into a phase (the gates have their own tests)."""
    lay = (await setup.get_layout(db_conn, test_user))["Projects"]
    space = await _space(db_conn, test_user)
    p = next(x for x in space["Projects"] if x.title == name)
    for field, value in (("Phase", phase), ("Status", status)):
        await rows_service.update_row_property_core(db_conn, test_user, lay["data_source_id"], p.id,
                                                    lay["keys"][field], {"type": "select", "select": value})


async def _executing(pm, db_conn, test_user):
    await _project(pm)
    await _force_phase(db_conn, test_user, "Execute")


async def _page_text(db_conn, url):
    nid = url.rsplit("/", 1)[-1]
    return await db_conn.fetchval("SELECT content_text FROM notes WHERE id = $1", nid)


# ---------------------------------------------------------------------------
# Initiation
# ---------------------------------------------------------------------------

async def test_a_new_project_starts_in_initiation_with_its_charter_page(pm, db_conn, test_user):
    res = await _project(pm)
    assert "charter" in res["pages"]
    p = (await _space(db_conn, test_user))["Projects"][0]
    assert p.get("Phase") == "Initiate" and p.get("Status") == "Proposed"
    c = await pm("pm.check", {})
    assert c["phase"] == "Initiate" and c["agent"] == "Initiation"
    assert c["next_step"]["key"] == "I.case" and c["next_step"]["what_the_notes_say"]
    assert not c["gate"]["ready"]
    text = await _page_text(db_conn, c["pages"]["charter"])
    assert "Leak PoC: Charter" in text and "Business case" in text and "missing" in text


async def test_a_new_project_cannot_skip_initiation(pm):
    with pytest.raises(PmRefusal, match="starts in Initiation"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Projects", "set": {"Name": "P", "Phase": "Execute"}}]}, "start P")


async def test_a_charter_fact_without_a_source_is_refused(pm):
    with pytest.raises(PmRefusal, match="Goal needs its source"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Projects", "set": {"Name": "P", "Goal": "Grow sales"}}]}, "start P")


async def test_a_quote_nobody_wrote_is_refused(pm):
    with pytest.raises(PmRefusal, match="not in the user's message, the project's proposal"):
        await pm("pm.update", {"why": "x", "quote": "sales must grow 20%", "changes": [
            {"in": "Projects", "set": {"Name": "P", "Goal": "Grow sales 20%"}}]}, "start P about sales")


async def test_numbers_in_a_success_measure_must_be_in_its_quote(pm):
    await _project(pm)
    said = "success is a precision of 80% on the pilot"
    with pytest.raises(PmRefusal, match="85 is not in the quote"):
        await pm("pm.update", {"why": "x", "quote": "a precision of 80% on the pilot", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"Success measure": "precision ≥ 85% on the pilot"}}]}, said)
    res = await pm("pm.update", {"why": "x", "quote": "a precision of 80% on the pilot", "changes": [
        {"in": "Projects", "row": "Leak PoC", "set": {"Success measure": "precision ≥ 80% on the pilot"}}]}, said)
    assert res["done"]


async def test_initiation_refuses_tasks_milestones_and_dates(pm):
    await _project(pm)
    for kind in ("Task", "Milestone"):
        with pytest.raises(PmRefusal, match="planned in the Planning phase"):
            await pm("pm.update", {"why": "x", "changes": [
                {"in": "Work", "set": {"Name": "Download scenes", "Kind": kind}}]}, "add download scenes")
    said = "the deliverable is an anomaly map"
    res = await pm("pm.update", {"why": "x", "quote": "an anomaly map", "changes": [
        {"in": "Work", "set": {"Name": "Anomaly map", "Kind": "Deliverable"}}]}, said)
    assert any("Anomaly map" in d for d in res["done"])
    with pytest.raises(PmRefusal, match="due dates and estimates come in Planning"):
        await pm("pm.update", {"why": "x", "quote": "map by 20 December", "changes": [
            {"in": "Work", "row": "Anomaly map", "set": {"Due": "2026-12-20"}}]}, "map by 20 December")


async def test_a_deliverable_nobody_named_is_refused(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="A deliverable nobody named is an assumption"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Work", "set": {"Name": "Dashboard", "Kind": "Deliverable"}}]}, "what else do we need?")


async def test_a_long_message_becomes_the_proposal_page_and_can_be_quoted_later(pm, db_conn, test_user):
    res = await pm("pm.update", {"why": "new project from the proposal", "changes": [
        {"in": "Projects", "set": {"Name": "Plant Pals"}}]}, PROPOSAL)
    assert "source" in res["pages"]
    assert "monthly plant care service" in await _page_text(db_conn, res["pages"]["source"])
    # A later turn: the user only says "go on"; the quote comes from the proposal.
    res = await pm("pm.update", {"why": "business case", "changes": [
        {"in": "Projects", "row": "Plant Pals", "quote": "plants that die cost them money and make the office "
         "look bad", "set": {"Business case": "Customers lose money and image when office plants die."}}]}, "go on")
    assert res["done"]
    with pytest.raises(PmRefusal, match="not in the user's message"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Projects", "row": "Plant Pals", "quote": "customers will pay 50 USD a month",
             "set": {"Business case": "x"}}]}, "go on")


async def test_a_step_is_validated_only_when_complete_and_in_the_users_words(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="not complete"):
        await pm("pm.accept", {"step": "Business case", "quote": "ok"}, "ok")
    said = "the business case: leaks waste 30% of the water"
    await pm("pm.update", {"why": "x", "quote": "leaks waste 30% of the water", "changes": [
        {"in": "Projects", "row": "Leak PoC", "set": {"Business case": "Leaks waste 30% of the water"}}]}, said)
    c = await pm("pm.check", {})
    assert c["steps"][0]["state"] == "ready"
    with pytest.raises(PmRefusal, match="Only the user can validate"):
        await pm("pm.accept", {"step": "Business case", "quote": "looks right"}, "what next?")
    res = await pm("pm.accept", {"step": "Business case", "quote": "yes that's right"}, "yes that's right")
    assert res["next_step"] == "Landscape and benchmarks"
    c = await pm("pm.check", {})
    assert c["steps"][0]["state"] == "validated"


async def test_only_optional_steps_can_be_skipped(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="can't be skipped"):
        await pm("pm.accept", {"step": "Goals", "skip": True, "quote": "skip it"}, "skip it")
    await pm("pm.accept", {"step": "Team and roles", "skip": True, "quote": "it's just me"}, "it's just me")
    steps = {s["key"]: s["state"] for s in (await pm("pm.check", {}))["steps"]}
    assert steps["I.team"] == "skipped"


async def test_the_charter_gate_needs_every_required_step(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="charter can't be approved yet: .*Business case"):
        await pm("pm.accept", {"quote": "approve the charter"}, "approve the charter")


async def test_phase_and_baseline_fields_are_written_by_code_only(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="changed only by the gate"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"Phase": "Plan"}}]}, "move to planning")
    with pytest.raises(PmRefusal, match="written by code"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"Charter page": "https://x.org"}}]}, "go")


# ---------------------------------------------------------------------------
# Research: every result saved, reused, reviewed
# ---------------------------------------------------------------------------

RESULTS = {"results": [
    {"title": "PlantCare Co offices", "url": "https://a.example/plantcare",
     "content": "PlantCare Co and GreenDesk offer monthly office plant maintenance from 40 USD per visit."},
    {"title": "Ambius interior landscaping", "url": "https://b.example/ambius",
     "content": "Ambius provides plant rental and care for offices in 15 countries."},
    {"title": "Artificial plants for offices", "url": "https://c.example/fake",
     "content": "Artificial plants need no care at all."},
]}


async def test_research_saves_every_result_and_reuses_it(pm, db_conn, test_user):
    await _project(pm, "Plant Pals")
    search = MagicMock(return_value=RESULTS)
    with patch("services.web_research.enabled", return_value=True), patch("services.web_research.search", search):
        a = await pm("pm.research", {"topic": "Competitors", "queries": ["office plant care service"]}, "research")
        b = await pm("pm.research", {"topic": "Competitors", "queries": ["Office plant care service "]}, "again")
    assert search.call_count == 1                        # the same question gives the same evidence
    assert [r["row"] for r in a["results"]] == [r["row"] for r in b["results"]]
    assert len(a["results"]) == 3 and a["results"][0]["row"].startswith("S1 — ")
    assert "Review all 3" in a["next"]
    steps = {s["key"]: s for s in (await pm("pm.check", {}))["steps"]}
    assert "3 search result(s) not reviewed yet" in steps["I.landscape"]["missing"][0]


async def test_a_used_result_lists_only_names_it_really_gives(pm):
    await _project(pm, "Plant Pals")
    with patch("services.web_research.enabled", return_value=True), \
            patch("services.web_research.search", MagicMock(return_value=RESULTS)):
        await pm("pm.research", {"topic": "Competitors", "queries": ["office plant care service"]}, "research")
    with pytest.raises(PmRefusal, match="needs \"Entities\""):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Sources", "row": "S1", "set": {"Status": "Used", "Kind": "Direct competitor"}}]}, "go")
    with pytest.raises(PmRefusal, match='not in that search result: "Rentokil"'):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Sources", "row": "S1", "set": {"Status": "Used", "Kind": "Direct competitor",
                                                   "Entities": "PlantCare Co; GreenDesk; Rentokil"}}]}, "go")
    await pm("pm.update", {"why": "review", "changes": [
        {"in": "Sources", "row": "S1", "set": {"Status": "Used", "Kind": "Direct competitor",
                                               "Entities": "PlantCare Co; GreenDesk"}},
        {"in": "Sources", "row": "S2", "set": {"Status": "Used", "Kind": "Direct competitor", "Entities": "Ambius"}},
        {"in": "Sources", "row": "S3", "set": {"Status": "Used", "Kind": "Substitute",
                                               "Entities": "Artificial plants"}}]}, "go")
    c = await pm("pm.check", {})
    steps = {s["key"]: s for s in c["steps"]}
    assert steps["I.landscape"]["state"] == "ready"


async def test_a_price_needs_its_source(pm):
    await _project(pm, "Plant Pals")
    with patch("services.web_research.enabled", return_value=True), \
            patch("services.web_research.search", MagicMock(return_value=RESULTS)):
        await pm("pm.research", {"topic": "Prices", "queries": ["office plant care price"]}, "research")
    with pytest.raises(PmRefusal, match="has no source"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Costs", "set": {"Name": "Care visits", "Type": "Services", "Amount": 55, "Currency": "USD"}}]},
            "how much?")
    res = await pm("pm.update", {"why": "x", "changes": [
        {"in": "Costs", "set": {"Name": "Care visits", "Type": "Services", "Amount": 40, "Currency": "USD",
                                "Source": "https://a.example/plantcare"}}]}, "how much?")
    assert res["done"]


# ---------------------------------------------------------------------------
# The four agents, end to end
# ---------------------------------------------------------------------------

async def test_the_four_agents_hand_over_a_project_end_to_end(pm, db_conn, test_user):
    # --- Initiation: from the proposal to an approved charter --------------
    await pm("pm.update", {"why": "new project from the proposal", "changes": [
        {"in": "Projects", "set": {"Name": "Plant Pals"}}]}, PROPOSAL)
    q = {
        "Business case": ("Customers keep asking for a plant care service, and plants that die cost them money",
                          "Office customers ask for plant care; dead plants cost them money."),
        "Goal": ("launch the service and sign 20 customers", "Launch the service and sign 20 customers"),
        "Success measure": ("20 paying customers by 2027-06-30 and customer satisfaction above 90%",
                            "20 paying customers by 2027-06-30; satisfaction above 90%"),
        "Target end": ("20 paying customers by 2027-06-30", "2027-06-30"),
        "In scope": ("plant care visits for existing office customers in one city",
                     "Plant care visits for existing office customers in one city"),
        "Out of scope": ("Not in scope: new plant sales; home customers; other cities",
                         "New plant sales; home customers; other cities"),
        "Landing": ("Within six months of launch we will survey customers again",
                    "Survey customers again within six months of launch"),
    }
    await pm("pm.update", {"why": "charter from the proposal", "changes": [
        {"in": "Projects", "row": "Plant Pals", "quote": quote, "set": {field: value}}
        for field, (quote, value) in q.items()] + [
        {"in": "Projects", "row": "Plant Pals", "quote": "The budget is fixed", "set": {"Fixed constraint": "Cost"}},
        {"in": "Projects", "row": "Plant Pals", "quote": "Sponsor: Gilly, head of operations",
         "set": {"Sponsor": "Gilly", "Stakeholders": ["Gilly", "Office customers"]}},
        {"in": "People", "row": "Gilly", "set": {"Power": 5, "Interest": 4, "Project role": "Sponsor"}},
        {"in": "People", "row": "Office customers", "set": {"Power": 2, "Interest": 5, "Project role": "Customer"}},
    ] + [{"in": "Work", "quote": d, "set": {"Name": d.capitalize(), "Kind": "Deliverable"}}
         for d in ("a service menu with prices", "a training guide for the care staff", "a booking process")]
    + [{"in": "Costs", "set": {"Name": "Care staff time", "Type": "People"}},
       {"in": "Costs", "set": {"Name": "Tools and plant food", "Type": "Materials"}},
       {"in": "Costs", "set": {"Name": "Taxes and transport", "Type": "Hidden"}},
       {"in": "Risks", "set": {"Name": "Staff shortage → missed visits", "Probability": 3, "Impact": 4,
                               "Response": "Reduce"}}]}, "go on")
    with patch("services.web_research.enabled", return_value=True), \
            patch("services.web_research.search", MagicMock(return_value=RESULTS)):
        await pm("pm.research", {"topic": "Competitors", "queries": ["office plant care service"]}, "research")
    await pm("pm.update", {"why": "review", "changes": [
        {"in": "Sources", "row": "S1", "set": {"Status": "Used", "Kind": "Direct competitor",
                                               "Entities": "PlantCare Co; GreenDesk"}},
        {"in": "Sources", "row": "S2", "set": {"Status": "Used", "Kind": "Direct competitor", "Entities": "Ambius"}},
        {"in": "Sources", "row": "S3", "set": {"Status": "Used", "Kind": "Substitute",
                                               "Entities": "Artificial plants"}}]}, "go")
    c = await pm("pm.check", {})
    not_ready = {s["key"]: s["missing"] for s in c["steps"] if s["required"] and s["state"] != "ready"}
    assert not_ready == {}, not_ready
    for step in ("I.case", "I.landscape", "I.goals", "I.deliverables", "I.scope", "I.success",
                 "I.stakeholders", "I.resources", "I.risks"):
        await pm("pm.accept", {"step": step, "quote": "yes, validated"}, "yes, validated")
    await pm("pm.accept", {"step": "I.team", "skip": True, "quote": "skip, it's only me"}, "skip, it's only me")
    await pm("pm.accept", {"step": "I.costbenefit", "skip": True, "quote": "skip that"}, "skip that")
    res = await pm("pm.accept", {"quote": "I approve the charter"}, "I approve the charter")
    assert res["phase"] == "Plan"
    space = await _space(db_conn, test_user)
    assert {d.get("Status") for d in space["Work"]} == {"To do"}          # deliverables agreed
    assert {r.get("Status") for r in space["Risks"]} == {"Open"}
    charter = await _page_text(db_conn, res["pages"]["charter"])
    for name in ("PlantCare Co", "GreenDesk", "Ambius", "Artificial plants", "Key player: manage closely",
                 "New plant sales", "Charter approved"):
        assert name in charter, name

    # --- Planning: the charter becomes a plan with computed dates -----------
    with pytest.raises(PmRefusal, match="charter is approved: changing Goal"):
        await pm("pm.update", {"why": "x", "quote": "sign 25 customers", "changes": [
            {"in": "Projects", "row": "Plant Pals", "set": {"Goal": "Sign 25 customers"}}]}, "sign 25 customers")
    said = ("Hybrid. Start on 2027-01-03. M1 Service designed, then M2 Pilot. Menu 3 days, guide 5 days, "
            "booking 2 days, the pilot about 20 days. I own all of it. Staff 3000 USD, tools 400 USD, "
            "taxes 150 USD, a reserve of 300 USD. Gilly gets an update every 2 weeks. Review the risk by "
            "2027-01-31.")
    await pm("pm.update", {"why": "plan", "changes": [
        {"in": "Projects", "row": "Plant Pals", "quote": "Hybrid", "set": {"Method": "Hybrid"}},
        {"in": "Projects", "row": "Plant Pals", "quote": "Start on 2027-01-03", "set": {"Start": "2027-01-03"}},
        {"in": "Work", "set": {"Name": "M1 Service designed", "Kind": "Milestone",
                               "Done when": "Menu, guide and booking reviewed by Gilly"}},
        {"in": "Work", "set": {"Name": "M2 Pilot", "Kind": "Milestone", "Estimate": 20,
                               "Blocked by": "M1 Service designed", "Done when": "10 customers served once"}},
        {"in": "Work", "set": {"Name": "Write the service menu", "Milestone": "M1 Service designed", "Estimate": 3,
                               "Owner": "Me"}},
        {"in": "Work", "set": {"Name": "Write the training guide", "Milestone": "M1 Service designed",
                               "Estimate": 5, "Owner": "Me"}},
        {"in": "Work", "set": {"Name": "Set up booking", "Milestone": "M1 Service designed", "Estimate": 2,
                               "Owner": "Me", "Blocked by": "Write the service menu"}},
    ] + [{"in": "Work", "row": d, "set": {"Milestone": "M1 Service designed", "Done when": "Gilly signs it off"}}
         for d in ("A service menu with prices", "A training guide for the care staff", "A booking process")]
    + [{"in": "Costs", "row": n, "quote": qq, "set": {"Amount": a, "Currency": "USD"}}
       for n, qq, a in (("Care staff time", "Staff 3000 USD", 3000), ("Tools and plant food", "tools 400 USD", 400),
                        ("Taxes and transport", "taxes 150 USD", 150))]
    + [{"in": "Costs", "quote": "a reserve of 300 USD", "set": {"Name": "Reserve", "Type": "Reserve", "Amount": 300,
                                                               "Currency": "USD"}}]
    + [{"in": "Risks", "row": "Staff shortage → missed visits", "quote": "Review the risk by 2027-01-31",
        "set": {"Review by": "2027-01-31", "Owner": "Me"}},
       {"in": "People", "row": "Gilly", "set": {"Update every": "Every 2 weeks"}}]}, said)
    with pytest.raises(PmRefusal, match="computed by pm.schedule"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Work", "row": "Write the service menu", "set": {"Due": "2027-01-05"}}]}, "go")
    s = await pm("pm.schedule", {}, "schedule it")
    assert s["start"] == "2027-01-03"            # a Sunday: a workday in Algeria
    # menu (3) → booking (2) = 5, guide = 5 in parallel; then the pilot (20): 25 workdays.
    assert s["end"] == "2027-02-04"
    assert "M2 Pilot" in s["critical_path"]
    c = await pm("pm.check", {})
    not_ready = {x["key"]: x["missing"] for x in c["steps"] if x["state"] != "ready"}
    assert not_ready == {}, not_ready
    for step in ("P.method", "P.breakdown", "P.estimates", "P.schedule", "P.budget", "P.risks", "P.comms",
                 "P.quality"):
        await pm("pm.accept", {"step": step, "quote": "validated"}, "validated")
    await pm("pm.accept", {"step": "Kick-off meeting", "skip": True, "quote": "no kick-off"}, "no kick-off")
    res = await pm("pm.accept", {"quote": "the plan is approved"}, "the plan is approved")
    assert res["phase"] == "Execute"
    space = await _space(db_conn, test_user)
    p = space["Projects"][0]
    assert p.get("Status") == "Active"
    menu = next(w for w in space["Work"] if w.title == "Write the service menu")
    assert menu.get("Status") == "To do" and menu.get("Baseline due") == menu.get("Due") == date(2027, 1, 5)
    assert {c.get("Baseline") for c in space["Costs"]} == {3000, 400, 150, 300}
    plan = await _page_text(db_conn, res["pages"]["plan"])
    assert "Critical path" in plan and "Plan approved" in plan

    # --- Execution: work gets done; a new deliverable is a change ----------
    with pytest.raises(PmRefusal, match="changes the approved scope"):
        await pm("pm.update", {"why": "x", "quote": "add a mobile app", "changes": [
            {"in": "Work", "set": {"Name": "Mobile app", "Kind": "Deliverable"}}]}, "add a mobile app")
    names = [w.title for w in space["Work"]]
    await pm("pm.update", {"why": "done", "quote": "all of it is done", "changes": [
        {"in": "Work", "row": n, "set": {"Status": "Done"}} for n in names]}, "all of it is done", date(2027, 2, 4))
    st = await pm("pm.status", {}, "status", date(2027, 2, 4))
    assert st["tasks"]["Done"] == 3 and "status" in st["pages"]
    res = await pm("pm.accept", {"quote": "every deliverable is accepted"}, "every deliverable is accepted",
                   date(2027, 2, 4))
    assert res["phase"] == "Close"

    # --- Closing: no new work; actuals, lessons, sign-off --------------------
    with pytest.raises(PmRefusal, match="no new work"):
        await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "One more thing"}}]}, "go")
    said = ("staff cost 3200, tools 380, taxes 150, reserve unused. We signed 22 paying customers. Training early "
            "went well; booking forms need work. Gilly says it's done.")
    await pm("pm.update", {"why": "close", "changes": [
        {"in": "Costs", "row": "Care staff time", "quote": "staff cost 3200", "set": {"Actual": 3200}},
        {"in": "Costs", "row": "Tools and plant food", "quote": "tools 380", "set": {"Actual": 380}},
        {"in": "Costs", "row": "Taxes and transport", "quote": "taxes 150", "set": {"Actual": 150}},
        {"in": "Costs", "row": "Reserve", "quote": "reserve unused", "set": {"Status": "Dropped"}},
        {"in": "Projects", "row": "Plant Pals", "quote": "We signed 22 paying customers",
         "set": {"Result": "22 paying customers signed"}},
        {"in": "Log", "set": {"Name": "Training early", "Type": "Lesson", "Lesson kind": "Went well"}},
        {"in": "Log", "set": {"Name": "Booking forms", "Type": "Lesson", "Lesson kind": "To improve"}}]}, said)
    for step in ("C.work", "C.deliverables", "C.costs", "C.results", "C.retro"):
        await pm("pm.accept", {"step": step, "quote": "ok"}, "ok")
    await pm("pm.accept", {"step": "C.signoff", "quote": "Gilly says it's done"}, said)
    await pm("pm.accept", {"step": "C.landing", "skip": True, "quote": "skip"}, "skip")
    res = await pm("pm.accept", {"quote": "close it"}, "close it")
    p = (await _space(db_conn, test_user))["Projects"][0]
    assert p.get("Status") == "Done"
    closeout = await _page_text(db_conn, res["pages"]["closeout"])
    assert "Training early" in closeout and "3,200" in closeout and "22 paying customers" in closeout


async def test_planning_dates_come_from_the_schedule_and_need_estimates(pm, db_conn, test_user):
    await _project(pm)
    await _force_phase(db_conn, test_user, "Plan", "Proposed")
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "Get data", "Owner": "Me"}}]},
             "add get data")
    with pytest.raises(PmRefusal, match="no Start date"):
        await pm("pm.schedule", {}, "schedule")
    await pm("pm.update", {"why": "x", "quote": "we start 2027-01-03", "changes": [
        {"in": "Projects", "row": "Leak PoC", "set": {"Start": "2027-01-03"}}]}, "we start 2027-01-03")
    with pytest.raises(PmRefusal, match='"Get data" has no estimate'):
        await pm("pm.schedule", {}, "schedule")


async def test_reopen_sends_a_project_back_to_initiation(pm, db_conn, test_user):
    await _project(pm)
    await _force_phase(db_conn, test_user, "Plan", "Proposed")
    await pm("pm.update", {"why": "x", "changes": [
        {"in": "Work", "set": {"Name": "M1 Data", "Kind": "Milestone", "Estimate": 5}}]}, "add M1")
    await _force_phase(db_conn, test_user, "Execute", "Active")
    lay = (await setup.get_layout(db_conn, test_user))["Work"]
    m1 = next(w for w in (await _space(db_conn, test_user))["Work"] if w.title == "M1 Data")
    for f, v in (("Status", {"type": "select", "select": "To do"}),
                 ("Baseline due", {"type": "date", "date": {"start": "2026-12-24", "end": None, "time_zone": None}})):
        await rows_service.update_row_property_core(db_conn, test_user, lay["data_source_id"], m1.id,
                                                    lay["keys"][f], v)
    with pytest.raises(PmRefusal, match="Only the user can send"):
        await pm("pm.reopen", {"phase": "Initiate", "quote": "go back"}, "what now?")
    res = await pm("pm.reopen", {"phase": "Initiate", "quote": "move it back to initiate"},
                   "move it back to initiate")
    assert res["phase"] == "Initiate"
    space = await _space(db_conn, test_user)
    p, m1 = space["Projects"][0], space["Work"][0]
    assert p.get("Phase") == "Initiate" and p.get("Status") == "Proposed"
    assert m1.get("Status") == "Proposed" and m1.get("Baseline due") is None
    with pytest.raises(PmRefusal, match="only goes back"):
        await pm("pm.reopen", {"phase": "Plan", "quote": "go to plan"}, "go to plan")


# ---------------------------------------------------------------------------
# Execution (and the rules kept from the first version)
# ---------------------------------------------------------------------------

async def test_execution_task_owned_by_me(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    res = await pm("pm.update", {"why": "user added a task", "changes": [
        {"in": "Work", "set": {"Name": "Download Sentinel-1 scenes"}}]}, "add a task: download Sentinel-1 scenes")
    assert any("Owner → Me" in line for line in res["done"])
    assert (await pm("pm.status", {}))["rows"]["Work"] == [
        {"name": "Download Sentinel-1 scenes", "status": "To do", "owner": "Me"}]


async def test_invented_due_date_is_refused(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    with pytest.raises(PmRefusal, match="must come from the user"):
        await pm("pm.update", {"why": "plan", "changes": [
            {"in": "Work", "set": {"Name": "Train model", "Due": "2026-12-20"}}]}, "add a task to train the model")
    with pytest.raises(PmRefusal, match="not the date in the quote"):
        await pm("pm.update", {"why": "plan", "quote": "by December 20", "changes": [
            {"in": "Work", "set": {"Name": "Train model", "Due": "2026-12-21"}}]}, "train the model by December 20")
    res = await pm("pm.update", {"why": "plan", "quote": "by December 20", "changes": [
        {"in": "Work", "set": {"Name": "Train model", "Due": "2026-12-20"}}]}, "train the model by December 20")
    assert any("Due: 2026-12-20" in line for line in res["done"])


async def test_done_needs_words_or_evidence(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "Write report"}}]}, "add write report")
    with pytest.raises(PmRefusal, match="needs the user's words"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Work", "row": "Write report", "set": {"Status": "Done"}}]}, "how is it going?")
    res = await pm("pm.update", {"why": "x", "changes": [
        {"in": "Work", "row": "Write report", "set": {"Status": "Done", "Evidence": "https://example.org/r.pdf"}}]})
    assert res["done"]


async def test_scope_change_needs_a_change_entry(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    said = "widen the scope to Algiers and Oran"
    with pytest.raises(PmRefusal, match="changes the approved charter"):
        await pm("pm.update", {"why": "x", "quote": "Algiers and Oran", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"In scope": "Algiers and Oran"}}]}, said)
    res = await pm("pm.update", {"why": "user widened scope", "quote": "Algiers and Oran", "changes": [
        {"in": "Projects", "row": "Leak PoC", "set": {"In scope": "Algiers and Oran"}},
        {"in": "Log", "set": {"Name": "Add Oran to the pilot", "Type": "Change", "Status": "Closed"}}]}, said)
    assert len(res["done"]) >= 2


async def test_too_many_new_tasks_is_refused(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    many = [{"in": "Work", "set": {"Name": f"T{i}"}} for i in range(tools.MAX_NEW_WORK + 1)]
    with pytest.raises(PmRefusal, match="too many"):
        await pm("pm.update", {"why": "x", "changes": many})


async def test_ask_records_a_question_once(pm):
    await _project(pm)
    a = await pm("pm.ask", {"question": "What is the budget for L-band images?", "of": "ASAL supervisor"})
    assert any("ASAL supervisor" in line for line in a["done"])
    b = await pm("pm.ask", {"question": "What is the budget for L-band images?"})
    assert b["done"][0].startswith("Already asked")
    assert (await pm("pm.check", {}))["open_questions"] == ["What is the budget for L-band images?"]


async def test_whole_turn_undoes_in_one_step(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    res = await pm("pm.update", {"why": "x", "changes": [
        {"in": "Work", "set": {"Name": "A"}}, {"in": "Work", "set": {"Name": "B"}}]}, "add A and B")
    undo = await changes.undo_batch(db_conn, test_user, res["change_batch"])
    assert len(undo.rows_trashed) == 2
    assert (await pm("pm.status", {}))["tasks"]["To do"] == 0


async def test_check_without_a_project_says_so(pm):
    c = await pm("pm.check", {})
    assert c["no_project"] and c["agent"] == "Initiation"


async def test_undo_takes_back_the_last_earlier_turn(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    await pm("pm.update", {"why": "added C", "changes": [{"in": "Work", "set": {"Name": "C"}}]}, "add C")
    res = await pm("pm.undo", {}, "undo that")
    assert res["done"][0].startswith("Undone: add C")
    assert (await pm("pm.status", {}))["tasks"]["To do"] == 0


async def test_wrong_shapes_are_refused_with_the_right_shape(pm):
    with pytest.raises(PmRefusal, match='"in": "Projects", "set": {"Name": "Leak PoC"'):
        await pm("pm.update", {"why": "x", "changes": [{"in": "Projects", "row": "Leak PoC", "set": {}}]}, "go")
    with pytest.raises(PmRefusal, match="Change 1 is not in the right shape"):
        await pm("pm.update", {"why": "x", "changes": ["add a task"]}, "go")


async def test_choices_are_stored_by_name_as_the_app_shows_them(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "C", "Priority": "now"}}]}, "add C")
    w = (await setup.get_layout(db_conn, test_user))["Work"]
    props = await db_conn.fetchval(
        "SELECT p.properties FROM db_row_props p JOIN notes n ON n.id = p.note_id "
        "WHERE p.data_source_id = $1 AND n.title = 'C'", w["data_source_id"])
    assert props[w["keys"]["Priority"]]["select"] == "Now"
    assert props[w["keys"]["Status"]]["select"] == "To do"


async def test_old_rows_with_option_codes_are_repaired_once(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "C"}}]}, "add C")
    layout = await setup.get_layout(db_conn, test_user)
    w = layout["Work"]
    code = w["options"]["Status"]["To do"]
    await db_conn.execute(
        "UPDATE db_row_props SET properties = jsonb_set(properties, $1::text[], to_jsonb($2::text)) "
        "WHERE data_source_id = $3", [w["keys"]["Status"], "select"], code, w["data_source_id"])
    del layout["Work"]["select_names"]
    await db_conn.execute("UPDATE pm_spaces SET layout = $1 WHERE user_id = $2", layout, test_user)
    assert (await pm("pm.status", {}))["tasks"]["To do"] == 1     # read either way, then repaired
    props = await db_conn.fetchval("SELECT properties FROM db_row_props WHERE data_source_id = $1", w["data_source_id"])
    assert props[w["keys"]["Status"]]["select"] == "To do"
    assert (await setup.get_layout(db_conn, test_user))["Work"]["select_names"] is True


async def test_new_rows_before_the_plan_is_approved_are_drafts(pm, db_conn, test_user):
    await _project(pm)
    await _force_phase(db_conn, test_user, "Plan", "Proposed")
    await pm("pm.update", {"why": "plan", "changes": [
        {"in": "Work", "set": {"Name": "M1 Data", "Kind": "Milestone"}},
        {"in": "Risks", "set": {"Name": "No L-band data → weak results"}}]}, "plan it")
    space = await _space(db_conn, test_user)
    assert [w.get("Status") for w in space["Work"]] == ["Proposed"]
    assert [r.get("Status") for r in space["Risks"]] == ["Proposed"]
    with pytest.raises(PmRefusal, match="Only pm.accept makes it real"):
        await pm("pm.update", {"why": "x", "quote": "accept", "changes": [
            {"in": "Work", "row": "M1 Data", "set": {"Status": "To do"}}]}, "accept")
    with pytest.raises(PmRefusal, match="pm.accept with no step"):
        await pm("pm.update", {"why": "x", "quote": "accept", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"Status": "Active"}}]}, "accept")


async def test_unknown_field_on_an_existing_row_is_refused_not_crashed(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match='Projects has no field "End date". Fields: .*Target end'):
        await pm("pm.update", {"why": "x", "quote": "end date 4 February",
                               "changes": [{"in": "Projects", "row": "Leak PoC", "set": {"End date": "2027-02-04"}}]},
                 "end date 4 February")


async def test_a_unique_short_name_finds_its_row(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    log = "add the change: milestones M1 and M2"
    await pm("pm.update", {"why": "x", "changes": [
        {"in": "Work", "set": {"Name": "M1 Pilot area & data", "Kind": "Milestone"}},
        {"in": "Work", "set": {"Name": "M2 SAR preprocessing", "Kind": "Milestone"}},
        {"in": "Log", "set": {"Name": "Add M1 and M2", "Type": "Change", "Status": "Closed"}}]}, log)
    res = await pm("pm.update", {"why": "x", "quote": "M1 by 24 December 2026", "changes": [
        {"in": "Work", "row": "M1", "set": {"Due": "2026-12-24"}}]}, "M1 by 24 December 2026")
    assert res["done"]
    with pytest.raises(PmRefusal, match='Rows: .*"M2 SAR preprocessing"'):
        await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "row": "M9", "set": {"Notes": "x"}}]}, "go")


async def test_the_user_is_always_me_in_people(pm, db_conn, test_user):
    await _executing(pm, db_conn, test_user)
    res = await pm("pm.update", {"why": "x", "quote": "I own it", "changes": [
        {"in": "Work", "set": {"Name": "C", "Owner": "Project Owner (user)"}}]}, "add C, I own it")
    assert not any("Added to People" in d for d in res["done"]), res
    with pytest.raises(PmRefusal):   # no second person was made
        await pm("pm.update", {"why": "x", "changes": [{"in": "People", "row": "Project Owner (user)", "set": {"Role": "x"}}]}, "go")
    assert tools._is_the_user("Project Owner (user)") and tools._is_the_user("me") and not tools._is_the_user("Karim")


async def test_rerunning_the_same_draft_changes_it_instead_of_adding_a_twin(pm, db_conn, test_user):
    await _project(pm)
    for _ in range(2):
        await pm("pm.update", {"why": "x", "quote": "an anomaly map", "changes": [
            {"in": "Work", "set": {"Name": "Anomaly map", "Kind": "Deliverable", "Notes": "georeferenced"}}]},
            "the deliverable is an anomaly map")
    assert [w.title for w in (await _space(db_conn, test_user))["Work"]] == ["Anomaly map"]


async def test_quotes_may_differ_in_a_few_small_words_but_not_in_substance():
    src = "Within six months of launch we will survey customers again to check the service really works."
    assert tools.grounded_in("within six months of the launch we will survey the customers again", src)
    assert not tools.grounded_in("within six months of launch we will double the number of customers", src)
    assert not tools.grounded_in("survey", "")


async def test_an_existing_project_gets_its_proposal_note_as_source(pm, db_conn, test_user):
    await _project(pm)
    nid = await db_conn.fetchval(
        "INSERT INTO notes (user_id, title, content_text) VALUES ($1, 'Leak proposal', $2) RETURNING id",
        test_user, "The pilot covers 50 to 100 km2 of the city network and ends in February 2027.")
    with pytest.raises(PmRefusal, match="no note with that id"):
        await pm("pm.update", {"why": "x", "source_note": "00000000-0000-0000-0000-000000000000",
                               "quote": "50 to 100 km2", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"In scope": "50 to 100 km2"}}]}, "go on")
    res = await pm("pm.update", {"why": "scope from the proposal", "source_note": str(nid),
                                 "quote": "The pilot covers 50 to 100 km2 of the city network", "changes": [
        {"in": "Projects", "row": "Leak PoC", "set": {"In scope": "50 to 100 km2 of the city network"}}]}, "go on")
    assert res["pages"]["source"] == f"/brain/{nid}"


async def test_check_hands_over_the_results_still_to_review(pm):
    await _project(pm, "Plant Pals")
    with patch("services.web_research.enabled", return_value=True), \
            patch("services.web_research.search", MagicMock(return_value=RESULTS)):
        await pm("pm.research", {"topic": "Competitors", "queries": ["office plant care service"]}, "research")
    todo = (await pm("pm.check", {}))["to_review"]
    assert [r["row"][:2] for r in todo["results"]] == ["S1", "S2", "S3"]
    assert "GreenDesk" in todo["results"][0]["excerpt"] and todo["more_after_these"] == 0


# ---------------------------------------------------------------------------
# A project is a workspace (2026-12-11): the home note, its sources, the pages
# ---------------------------------------------------------------------------

async def _note(db_conn, user_id, title="Plant Pals work", text=""):
    return str(await db_conn.fetchval(
        "INSERT INTO notes (user_id, title, content, content_text) VALUES ($1, $2, '[]'::jsonb, $3) RETURNING id",
        user_id, title, text))


async def _source(db_conn, user_id, note_id, text, title="Proposal.pdf"):
    rid = await db_conn.fetchval(
        "INSERT INTO note_resources (note_id, user_id, kind, title, status) VALUES ($1, $2, 'pdf', $3, 'ready') "
        "RETURNING id", note_id, user_id, title)
    await db_conn.execute(
        "INSERT INTO resource_chunks (resource_id, note_id, user_id, chunk_index, chunk_text, anchor_type) "
        "VALUES ($1, $2, $3, 0, $4, 'page')", rid, note_id, user_id, text)


@pytest_asyncio.fixture
async def pm_in(db_conn, test_user):
    """A pm.* call made from the AI panel of a workspace (its home note id)."""
    with patch("services.pm.tools.get_pool", AsyncMock(return_value=_fake_pool(db_conn))):
        async def call(workspace, tool, args, user_text="", today=TODAY):
            token = changes.current_batch.set(changes.new_batch(why=user_text[:50]))
            try:
                return await tools.execute(tool, args, test_user, user_text=user_text, today=today,
                                           workspace=workspace)
            finally:
                changes.current_batch.reset(token)
                await db_conn.execute("SELECT set_config('app.change_batch', '', true)")
        yield call


async def test_a_project_started_in_a_workspace_is_that_workspace(pm_in, db_conn, test_user):
    ws = await _note(db_conn, test_user)
    await _source(db_conn, test_user, ws, PROPOSAL)
    # another live project, made in the chat (no workspace)
    await pm_in(None, "pm.update", {"why": "new", "quote": "find leaks from radar", "changes": [
        {"in": "Projects", "set": {"Name": "Leak PoC", "Goal": "Find leaks from radar"}}]},
        "New project Leak PoC: find leaks from radar.")
    # a workspace that is not a project yet says so (not "which project?")
    with pytest.raises(PmRefusal, match="not a project yet"):
        await pm_in(ws, "pm.check", {})
    # made and given a fact from the workspace's PDF in one call
    res = await pm_in(ws, "pm.update", {"why": "new project", "changes": [
        {"in": "Projects", "set": {"Name": "Plant Pals"}},
        {"in": "Projects", "row": "Plant Pals", "quote": "a monthly plant care service for our office customers",
         "set": {"Goal": "A monthly plant care service for office customers"}}]},
        "Start a project from the proposal in this workspace.")
    assert res["pages"]["workspace"] == f"/brain/workspace/{ws}"
    # "the project" in this workspace is that one, even with another live project around
    out = await pm_in(ws, "pm.check", {})
    assert out["project"] == "Plant Pals"
    # the proposal PDF in the workspace is a source quotes may come from
    q = "plants that die cost them money and make the office look bad"
    await pm_in(ws, "pm.update", {"why": "case", "changes": [
        {"in": "Projects", "row": "Plant Pals", "quote": q, "set": {"Business case": "Dead plants cost offices money."}}]},
        "go on")
    # one workspace, one project
    with pytest.raises(PmRefusal, match="already the project"):
        await pm_in(ws, "pm.update", {"why": "again", "changes": [{"in": "Projects", "set": {"Name": "Second"}}]},
                    "start another project")


async def test_a_project_started_in_chat_gets_its_own_workspace_note(pm, db_conn, test_user):
    res = await _project(pm)
    nid = res["pages"]["workspace"].rsplit("/", 1)[-1]
    title = await db_conn.fetchval("SELECT title FROM notes WHERE id = $1 AND user_id = $2", nid, test_user)
    assert title == "Leak PoC"
    # rebuilt pages never overwrite it, and a second write keeps the same one
    await pm("pm.update", {"why": "goal", "quote": "find leaks from radar", "changes": [
        {"in": "Projects", "row": "Leak PoC", "set": {"Goal": "Find leaks from radar data"}}]},
        "The goal: find leaks from radar")
    p = (await _space(db_conn, test_user))["Projects"][0]
    assert p.get("Workspace") == res["pages"]["workspace"]
    assert await db_conn.fetchval("SELECT content_text FROM notes WHERE id = $1", nid) == ""


async def test_workspace_state_shows_the_phase_the_steps_and_the_pages(db_conn, test_user, pm_in):
    ws = await _note(db_conn, test_user)
    with patch("services.pm.tools.get_pool", AsyncMock(return_value=_fake_pool(db_conn))):
        assert (await tools.workspace_state(test_user, ws, TODAY)) == {"project": None}
        await pm_in(ws, "pm.update", {"why": "new", "changes": [{"in": "Projects", "set": {"Name": "Plant Pals"}}]},
                    "start a project")
        st = await tools.workspace_state(test_user, ws, TODAY)
        assert st["project"]["title"] == "Plant Pals" and st["project"]["phase"] == "Initiate"
        assert st["next"]["key"] == "I.case" and st["next"]["n"] == 1 and st["next"]["of"] == len(st["steps"])
        assert "charter" in st["pages"] and "Business case" in st["say"]
        assert await tools.project_phase(test_user, "go on", workspace=ws) == "Initiate"
        assert await tools.project_phase(test_user, "go on", workspace=await _note(db_conn, test_user)) is None
        listed = await tools.project_workspaces(test_user)
        assert [x["note_id"] for x in listed] == [ws] and listed[0]["phase"] == "Initiate"
