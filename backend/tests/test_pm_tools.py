"""The agent's project tools (services/pm/tools.py), on the local pgtest harness.

Each test plays one chat turn: `user_text` is what the user typed. The tools
must refuse invented facts and accept facts the user really said."""
from __future__ import annotations

from datetime import date

import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, patch

from services.db import changes
from services.pm import tools
from services.pm.tools import PmRefusal
from tests.test_brain_tools_db import _fake_pool

pytestmark = pytest.mark.asyncio
TODAY = date(2026, 12, 6)


@pytest_asyncio.fixture
async def pm(db_conn, test_user):
    """Call a pm.* tool as one chat turn (with its own change batch)."""
    with patch("services.pm.tools.get_pool", AsyncMock(return_value=_fake_pool(db_conn))):
        async def call(tool, args, user_text=""):
            token = changes.current_batch.set(changes.new_batch(why=user_text[:50]))
            try:
                return await tools.execute(tool, args, test_user, user_text=user_text, today=TODAY)
            finally:
                changes.current_batch.reset(token)
                await db_conn.execute("SELECT set_config('app.change_batch', '', true)")
        yield call


async def _project(pm, name="Leak PoC"):
    return await pm("pm.update", {"why": "new project", "changes": [
        {"in": "Projects", "set": {"Name": name, "Status": "Active", "Goal": "Find leaks from radar"}}]})


async def test_create_project_and_task_owned_by_me(pm):
    await _project(pm)
    res = await pm("pm.update", {"why": "user added a task", "changes": [
        {"in": "Work", "set": {"Name": "Download Sentinel-1 scenes"}}]}, "add a task: download Sentinel-1 scenes")
    assert any("Download Sentinel-1 scenes" in line for line in res["done"])
    assert any("Owner → Me" in line for line in res["done"])
    assert res["change_batch"]


async def test_invented_due_date_is_refused(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="must come from the user"):
        await pm("pm.update", {"why": "plan", "changes": [
            {"in": "Work", "set": {"Name": "Train model", "Due": "2026-12-20"}}]}, "add a task to train the model")


async def test_due_date_with_the_users_words_is_accepted(pm):
    await _project(pm)
    said = "train the model by December 20"
    res = await pm("pm.update", {"why": "plan", "quote": "by December 20", "changes": [
        {"in": "Work", "set": {"Name": "Train model", "Due": "2026-12-20"}}]}, said)
    assert any("Due: 2026-12-20" in line for line in res["done"])


async def test_a_quote_the_user_never_wrote_is_refused(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="not in what they wrote"):
        await pm("pm.update", {"why": "x", "quote": "by Friday", "changes": [
            {"in": "Work", "set": {"Name": "T", "Due": "2026-12-11"}}]}, "add task T")


async def test_proposals_may_carry_dates_and_accept_sets_the_baseline(pm, db_conn, test_user):
    await pm("pm.update", {"why": "kick-off", "changes": [
        {"in": "Projects", "set": {"Name": "Leak PoC", "Status": "Proposed"}}]})
    await pm("pm.update", {"why": "kick-off", "changes": [
        {"in": "Work", "set": {"Name": "Preprocess SAR", "Status": "Proposed", "Due": "2026-12-15"}},
        {"in": "Work", "set": {"Name": "Buy L-band data", "Status": "Proposed", "Due": "2026-12-18"}},
        {"in": "Risks", "set": {"Name": "C-band too shallow", "Status": "Proposed",
                                "Probability": 4, "Impact": 4}}]})
    with pytest.raises(PmRefusal, match="Only the user can accept"):
        await pm("pm.accept", {"quote": "looks good"}, "what do you think?")
    res = await pm("pm.accept", {"quote": "yes, accept it", "drop": ["Buy L-band data"]},
                   "Yes, accept it but drop the data purchase")
    assert "1 dropped" in res["done"][0]
    status = await pm("pm.status", {})
    assert status["tasks"]["To do"] == 1 and status["tasks"]["Proposed"] == 0
    check = await pm("pm.check", {})
    assert check["project"] == "Leak PoC"


async def test_risk_status_proposed_needs_the_option(pm):
    # Risks have no "Proposed" status option: the tool says which values exist.
    await _project(pm)
    with pytest.raises(PmRefusal, match="Status can be"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Risks", "set": {"Name": "R", "Status": "Maybe"}}]})


async def test_done_needs_words_or_evidence(pm):
    await _project(pm)
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "Write report"}}]}, "add write report")
    with pytest.raises(PmRefusal, match="needs the user's words"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Work", "row": "Write report", "set": {"Status": "Done"}}]}, "how is it going?")
    res = await pm("pm.update", {"why": "x", "changes": [
        {"in": "Work", "row": "Write report", "set": {"Status": "Done", "Evidence": "https://example.org/r.pdf"}}]})
    assert res["done"]


async def test_scope_change_needs_a_change_entry(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match="changes the project's scope"):
        await pm("pm.update", {"why": "x", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"In scope": "Algiers and Oran"}}]})
    res = await pm("pm.update", {"why": "user widened scope", "changes": [
        {"in": "Projects", "row": "Leak PoC", "set": {"In scope": "Algiers and Oran"}},
        {"in": "Log", "set": {"Name": "Add Oran to the pilot", "Type": "Change", "Status": "Closed"}}]})
    assert len(res["done"]) >= 2


async def test_success_measure_is_never_invented_even_in_a_proposal(pm):
    with pytest.raises(PmRefusal, match="must come from the user"):
        await pm("pm.update", {"why": "kick-off", "changes": [
            {"in": "Projects", "set": {"Name": "P", "Status": "Proposed", "Success measure": "80% detection"}}]})


async def test_too_many_new_tasks_is_refused(pm):
    await _project(pm)
    many = [{"in": "Work", "set": {"Name": f"T{i}", "Status": "Proposed"}} for i in range(16)]
    with pytest.raises(PmRefusal, match="too many"):
        await pm("pm.update", {"why": "x", "changes": many})


async def test_ask_records_a_question_once(pm):
    await _project(pm)
    a = await pm("pm.ask", {"question": "What is the budget for L-band images?", "of": "ASAL supervisor"})
    assert any("ASAL supervisor" in line for line in a["done"])
    b = await pm("pm.ask", {"question": "What is the budget for L-band images?"})
    assert b["done"][0].startswith("Already asked")
    status = await pm("pm.status", {})
    assert status["open_questions"] == ["What is the budget for L-band images?"]


async def test_whole_turn_undoes_in_one_step(pm, db_conn, test_user):
    await _project(pm)
    res = await pm("pm.update", {"why": "x", "changes": [
        {"in": "Work", "set": {"Name": "A"}}, {"in": "Work", "set": {"Name": "B"}}]}, "add A and B")
    undo = await changes.undo_batch(db_conn, test_user, res["change_batch"])
    assert len(undo.rows_trashed) == 2
    status = await pm("pm.status", {})
    assert status["tasks"]["To do"] == 0


async def test_check_without_a_project_says_so(pm):
    assert (await pm("pm.check", {}))["no_project"]


async def test_undo_takes_back_the_last_earlier_turn(pm):
    await _project(pm)
    await pm("pm.update", {"why": "added C", "changes": [{"in": "Work", "set": {"Name": "C"}}]}, "add C")
    res = await pm("pm.undo", {}, "undo that")
    assert res["done"][0].startswith("Undone: add C")
    assert (await pm("pm.status", {}))["tasks"]["To do"] == 0
    # The next undo takes back the turn before (the project itself).
    await pm("pm.undo", {}, "undo again")
    assert (await pm("pm.check", {}))["no_project"]


async def test_wrong_shapes_are_refused_with_the_right_shape(pm):
    with pytest.raises(PmRefusal, match='"in": "Projects", "set": {"Name": "Leak PoC"'):
        await pm("pm.update", {"why": "x", "changes": [{"in": "Projects", "row": "Leak PoC", "set": {}}]}, "go")
    with pytest.raises(PmRefusal, match="Change 1 is not in the right shape"):
        await pm("pm.update", {"why": "x", "changes": ["add a task"]}, "go")


async def test_choices_are_stored_by_name_as_the_app_shows_them(pm, db_conn, test_user):
    await _project(pm)
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "C", "Priority": "now"}}]}, "add C")
    from services.pm import setup
    w = (await setup.get_layout(db_conn, test_user))["Work"]
    props = await db_conn.fetchval(
        "SELECT p.properties FROM db_row_props p JOIN notes n ON n.id = p.note_id "
        "WHERE p.data_source_id = $1 AND n.title = 'C'", w["data_source_id"])
    assert props[w["keys"]["Priority"]]["select"] == "Now"
    assert props[w["keys"]["Status"]]["select"] == "To do"


async def test_old_rows_with_option_codes_are_repaired_once(pm, db_conn, test_user):
    await _project(pm)
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "C"}}]}, "add C")
    from services.pm import setup
    layout = await setup.get_layout(db_conn, test_user)
    w = layout["Work"]
    code = w["options"]["Status"]["To do"]
    # Make it look like a row written before the fix.
    await db_conn.execute(
        "UPDATE db_row_props SET properties = jsonb_set(properties, $1::text[], to_jsonb($2::text)) "
        "WHERE data_source_id = $3", [w["keys"]["Status"], "select"], code, w["data_source_id"])
    del layout["Work"]["select_names"]
    await db_conn.execute("UPDATE pm_spaces SET layout = $1 WHERE user_id = $2", layout, test_user)
    assert (await pm("pm.status", {}))["tasks"]["To do"] == 1     # read either way, then repaired
    props = await db_conn.fetchval("SELECT properties FROM db_row_props WHERE data_source_id = $1", w["data_source_id"])
    assert props[w["keys"]["Status"]]["select"] == "To do"
    assert (await setup.get_layout(db_conn, test_user))["Work"]["select_names"] is True


async def test_new_rows_in_a_proposed_project_are_proposals(pm, db_conn, test_user):
    await pm("pm.update", {"why": "kick-off", "changes": [
        {"in": "Projects", "set": {"Name": "Leak PoC", "Status": "Proposed"}}]})
    await pm("pm.update", {"why": "kick-off", "changes": [
        {"in": "Work", "set": {"Name": "M1 Data", "Kind": "Milestone"}},
        {"in": "Risks", "set": {"Name": "No L-band data → weak results"}}]})
    from services.pm import check, setup
    space = await check.load_space(db_conn, test_user, await setup.get_layout(db_conn, test_user))
    assert [w.get("Status") for w in space["Work"]] == ["Proposed"]
    assert [r.get("Status") for r in space["Risks"]] == ["Proposed"]


async def test_unknown_field_on_an_existing_row_is_refused_not_crashed(pm):
    await _project(pm)
    with pytest.raises(PmRefusal, match='Projects has no field "End date". Fields: .*Target end'):
        await pm("pm.update", {"why": "x", "quote": "end date 4 February",
                               "changes": [{"in": "Projects", "row": "Leak PoC", "set": {"End date": "2027-02-04"}}]},
                 "end date 4 February")


async def test_a_unique_short_name_finds_its_row(pm):
    await _project(pm)
    await pm("pm.update", {"why": "x", "changes": [
        {"in": "Work", "set": {"Name": "M1 Pilot area & data", "Kind": "Milestone"}},
        {"in": "Work", "set": {"Name": "M2 SAR preprocessing", "Kind": "Milestone"}}]}, "add milestones")
    res = await pm("pm.update", {"why": "x", "quote": "M1 by 24 December 2026", "changes": [
        {"in": "Work", "row": "M1", "set": {"Due": "2026-12-24"}}]}, "M1 by 24 December 2026")
    assert res["done"]
    with pytest.raises(PmRefusal, match='Rows: .*"M2 SAR preprocessing"'):
        await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "row": "M9", "set": {"Notes": "x"}}]}, "go")


async def test_the_user_is_always_me_in_people(pm):
    await _project(pm)
    res = await pm("pm.update", {"why": "x", "quote": "I own it", "changes": [
        {"in": "Work", "set": {"Name": "C", "Owner": "Project Owner (user)"}}]}, "add C, I own it")
    assert not any("Added to People" in d for d in res["done"]), res
    with pytest.raises(PmRefusal):   # no second person was made
        await pm("pm.update", {"why": "x", "changes": [{"in": "People", "row": "Project Owner (user)", "set": {"Role": "x"}}]}, "go")
    from services.pm import tools as t
    assert t._is_the_user("Project Owner (user)") and t._is_the_user("me") and not t._is_the_user("Karim")


async def test_status_lists_rows_by_exact_name_with_owner(pm):
    await _project(pm)
    await pm("pm.update", {"why": "x", "changes": [{"in": "Work", "set": {"Name": "Download scenes"}}]}, "add it")
    rows = (await pm("pm.status", {}))["rows"]["Work"]
    assert rows == [{"name": "Download scenes", "status": "To do", "owner": "Me"}]


async def test_leaving_proposed_needs_pm_accept(pm):
    await pm("pm.update", {"why": "kick-off", "changes": [
        {"in": "Projects", "set": {"Name": "Leak PoC", "Status": "Proposed"}},
        {"in": "Work", "set": {"Name": "Pick city"}}]})
    with pytest.raises(PmRefusal, match="pm.accept"):
        await pm("pm.update", {"why": "x", "quote": "accept", "changes": [
            {"in": "Work", "row": "Pick city", "set": {"Status": "To do"}}]}, "accept")
    with pytest.raises(PmRefusal, match="pm.accept"):
        await pm("pm.update", {"why": "x", "quote": "accept", "changes": [
            {"in": "Projects", "row": "Leak PoC", "set": {"Status": "Active"}}]}, "accept")
