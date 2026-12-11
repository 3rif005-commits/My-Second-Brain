"""The four project agents in the chat (services/agent/engine.py `_pm_agent`, the
skills in skills/pm-*): which agent takes a turn, and what each may use."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from services.agent import engine
from services.agent.permissions import _TOOL_MIN_TIER, _LEAVES_THE_APP
from services.agent.skills import SkillRegistry
from services.pm import phases as ph
from services.pm import tools as pm_tools

SKILLS = SkillRegistry.load([Path(__file__).resolve().parents[1] / "skills"])
AGENTS = [SKILLS.get(n) for n in ph.AGENT_SKILL.values()]


def _req(query, last=""):
    msgs = [SimpleNamespace(role="assistant", content=last)] if last else []
    msgs.append(SimpleNamespace(role="user", content=query))
    return SimpleNamespace(query=query, messages=msgs)


async def _pick(query, phase, last=""):
    with patch("services.pm.tools.project_phase", AsyncMock(return_value=phase)):
        s = await engine._pm_agent(_req(query, last), [], SKILLS, "u")
    return s.name if s else None


@pytest.mark.asyncio
@pytest.mark.parametrize("query,phase,last,agent", [
    ("Here is my project proposal for a plant care service", None, "", "pm-initiation"),
    ("check-in", "Execute", "", "pm-execution"),
    ("what are the risks?", "Plan", "", "pm-planning"),
    ("yes", "Initiate", "Step 1 of 11 is ready.\n\n— Initiation agent", "pm-initiation"),
    ("yes", "Plan", "Charter approved.\n\n— Initiation agent", "pm-planning"),   # the next phase takes over
    ("let's do the retrospective", "Close", "", "pm-closing"),
    ("let's do the retrospective", None, "", None),                  # no project: not a project turn
    ("move ASAL back to initiate", "Initiate", "", "pm-initiation"),
    ("what is the capital of France?", "Execute", "", None),
    ("check my notes on thermodynamics", "Execute", "", None),        # a common word, not a project turn
    ("what are the risks of caffeine?", None, "", None),             # no project: weak words don't count
])
async def test_the_agent_of_the_projects_phase_takes_the_turn(query, phase, last, agent):
    assert await _pick(query, phase, last) == agent


async def _pick_in_workspace(query, phase, last=""):
    """`phase` is the phase of the workspace's own project; None = not a project."""
    seen = {}

    async def fake(user_id, q="", workspace=None):
        seen["workspace"] = workspace
        return phase
    with patch("services.pm.tools.project_phase", fake):
        s = await engine._pm_agent(_req(query, last), [], SKILLS, "u", workspace="ws-1")
    assert seen.get("workspace") in (None, "ws-1")
    return s.name if s else None


@pytest.mark.asyncio
@pytest.mark.parametrize("query,phase,last,agent", [
    # a workspace that is a project: its phase's agent, on project words
    ("go on with the next step", "Plan", "", "pm-planning"),
    ("what are the risks?", "Initiate", "", "pm-initiation"),
    ("yes", "Initiate", "Draft ready.\n\n— Initiation agent", "pm-initiation"),
    ("summarize page 3 of the PDF", "Plan", "", None),                     # a plain question stays
    # a workspace that is not a project: only a clear ask to start one
    ("Start a project from my proposal", None, "", "pm-initiation"),
    ("turn this into a project", None, "", "pm-initiation"),
    ("explain what a project charter is", None, "", None),                 # studying PM is not a project
    ("what are the risks of caffeine?", None, "", None),
    ("yes", None, "Which customers?\n\n— Initiation agent", "pm-initiation"),
])
async def test_in_a_workspace_only_its_own_project_takes_the_turn(query, phase, last, agent):
    assert await _pick_in_workspace(query, phase, last) == agent


def test_a_project_agent_in_a_workspace_may_only_read_its_sources():
    from services.agent import source_tools
    assert engine.PM_WORKSPACE_READS == source_tools.READS
    assert not any(t.startswith(("note.", "workspace.insert", "workspace.capture")) for t in engine.PM_WORKSPACE_READS)


def test_every_agent_runs_at_temperature_zero_with_the_shared_tools():
    for a in AGENTS:
        assert a is not None and a.temperature == 0.0, a
        assert set(pm_tools.SHARED_TOOLS) <= set(a.tools), a.name
        assert a.references() == ["references/notes.md"]
    assert "pm.research" in SKILLS.get("pm-initiation").tools
    assert "pm.schedule" in SKILLS.get("pm-planning").tools
    assert "pm.schedule" not in SKILLS.get("pm-execution").tools


def test_every_tool_an_agent_names_exists_and_has_a_permission_tier():
    from services.agent.brain_tools import BRAIN_TOOL_SCHEMAS
    known = {t["name"] for t in BRAIN_TOOL_SCHEMAS} | pm_tools.PM_TOOL_NAMES
    for a in AGENTS:
        for t in a.tools:
            assert t in known, (a.name, t)
            assert t in _TOOL_MIN_TIER, (a.name, t)
    assert "pm.research" in _LEAVES_THE_APP


def test_the_old_shortcut_skills_are_gone():
    for old in ("pm-kickoff", "pm-checkin", "pm-weekly"):
        assert SKILLS.get(old) is None


def test_the_footer_names_the_agent():
    assert engine._PM_FOOTER.search("All clear today.\n\n— Execution agent")
    assert not engine._PM_FOOTER.search("an agent — Execution agent of change, said someone. And more.")


def test_the_model_never_sees_the_footer_in_its_history():
    msgs = [SimpleNamespace(role="assistant", content="Step 1 ready.\n\n— Initiation agent\n\n— Initiation agent",
                            private=False),
            SimpleNamespace(role="user", content="yes", private=False)]
    assert engine._history(msgs, on_device=False)[0]["content"] == "Step 1 ready."
