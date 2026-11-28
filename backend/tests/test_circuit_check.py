"""A logic circuit drawn in Mermaid, checked against the question by code
(services/workspace/circuit_check.py), and the diagram's Ask AI built on it.

Live 2026-11-28 (ESD 2 Tutorial 3): "I think the diagram is wrong, can you check
it" turned a right PLA diagram into a wrong one. These pin the exact diagrams."""
import asyncio
from pathlib import Path
from unittest.mock import patch

from models.agent import AgentRequest, ChatMessage, Mode
from services.agent.skills import Skill, SkillRegistry
from services.ai.providers import Provider
from services.workspace import circuit_check as C

Q = (r"Design a PLA circuit that produces $F_1 = x_1 x_2 + x_1 \overline{x_3} + x_1 \overline{x_2}$ "
     r"and $F_2 = x_1 x_2 + \overline{x_1} x_3 + x_1 x_3$.")

# What the diagram's AI wrote (live): F1 = x1x2, F2 = x3 + x2, "AND: x₂x₃" fed by x₂ only.
WRONG = '''flowchart LR
  classDef nodeClass fill:#60a5fa,stroke:#3b82f6,stroke-width:2px;
  X1[x₁]:::nodeClass --> AND2["AND: x₁x₂"]:::gateClass
  X2[x₂]:::nodeClass --> AND2
  AND2 --> OR1["OR: F₁"]:::gateClass
  OR1 --> F1((F₁)):::outClass

  X3[x₃]:::nodeClass --> AND3["AND: x₃"]:::gateClass
  X2 --> AND4["AND: x₂x₃"]:::gateClass
  AND3 --> OR2["OR: F₂"]:::gateClass
  AND4 --> OR2
  OR2 --> F2((F₂)):::outClass'''

# What the worksheet solver drew (live): right.
RIGHT = '''flowchart LR
  X1[x₁] --> AND1["AND: x₁"]
  X1 --> AND2["AND: x₁x₂"]
  X2[x₂] --> AND2
  X3[x₃] --> AND3["AND: x₃"]
  AND1 --> OR1["OR: F₁"]
  AND2 --> OR2["OR: F₂"]
  AND3 --> OR2
  OR1 --> F1((F₁))
  OR2 --> F2((F₂))'''


def test_the_live_wrong_diagram_is_caught_with_what_is_wrong():
    c = C.check(Q, WRONG)
    assert c is not None and not c["ok"]
    text = " | ".join(c["lines"])
    assert 'the gate "AND: x2x3" is wired to x2 only' in text
    assert "F1 as drawn computes x1x2" in text and "it should be F1 = x1" in text
    assert "F2 as drawn computes" in text and "F2 = x3 + x1x2" in text


def test_the_right_diagram_passes():
    c = C.check(Q, RIGHT)
    assert c == {"ok": True, "lines": [], "computed": c["computed"],
                 "right": {"F1": "x1", "F2": "x3 + x1x2"}}


def test_not_gates_negated_inputs_and_minterm_questions():
    q = "Implement $F(A,B,C) = \\sum(0,1,2,4)$."           # = A'B' + A'C' + B'C'
    code = '''graph LR
  A --> NA[NOT]
  B --> NB[NOT]
  C --> NC[NOT]
  NA & NB --> G1[AND]
  NA & NC --> G2[AND]
  NB & NC --> G3[AND]
  G1 & G2 & G3 --> O[OR] --> F((F))'''
    assert C.check(q, code)["ok"] is True
    assert C.check(q, code.replace("NB & NC --> G3[AND]", "NB --> G3[AND]"))["ok"] is False
    # a negated input written on the node
    assert C.circuit_functions("flowchart LR\n  A[x̄₁] --> F((F))")[0] == {"F": "(x1)'"}


def test_what_is_not_a_circuit_is_never_flagged():
    assert C.check(Q, "flowchart LR\n  Start --> Think --> Done") is None
    assert C.check(Q, "sequenceDiagram\n  A->>B: hi") is None
    assert C.check("Explain what a PLA is.", RIGHT) is None


# ── the diagram's Ask AI ───────────────────────────────────────────────────

def _registry():
    return SkillRegistry({"interactive-block-author": Skill(
        name="interactive-block-author", description="blocks", body="Output only the code.",
        tools=None, priority=5, source_path=Path("/fake"))})


def _run(code, replies, ask="i think the diagram is wrong can you check it"):
    """Run the block author with a fake model answering `replies` in turn."""
    calls = []

    def stream(provider, messages, tools=None, max_tokens=2048, think=None):
        calls.append({"messages": messages, "think": think})
        reply = replies[len(calls) - 1]

        async def gen():
            yield {"type": "text", "content": reply}
        return gen()

    from services.agent.engine import run_interactive_turn
    req = AgentRequest(messages=[ChatMessage(role="user", content=ask)], query=ask,
                       mode=Mode.API, surface="interactive", block_code=code,
                       note_context="Exercise 1. " + Q)
    prov = Provider(provider="openai_compatible", api_key="k", base_url="https://x/v1",
                    chat_model="Qwen/Qwen3.8-27B", label="AI Grid", capabilities={"text"})
    with patch("services.agent.engine.get_provider", return_value=prov), \
         patch("services.agent.engine.stream_agent", side_effect=stream):
        events = asyncio.run(_collect(run_interactive_turn(req, user_id="u", skill_registry=_registry())))
    text = "".join(e["content"] for e in events if e["type"] == "text")
    check = next((e for e in events if e["type"] == "check"), None)
    return text, check, calls


async def _collect(ait):
    return [x async for x in ait]


def test_checking_a_right_diagram_needs_no_model():
    text, check, calls = _run(RIGHT, [])
    assert text == RIGHT and check["ok"] is True and calls == []
    assert check["content"].startswith("Checked on every input: the diagram is right")


def test_a_right_diagram_is_never_replaced_by_a_wrong_one():
    text, check, calls = _run(RIGHT, [WRONG, WRONG], ask="make the gates bigger")
    assert text == RIGHT and check["ok"] is True
    assert "kept as it was" in check["content"]
    brief = calls[0]["messages"][0]["content"]
    assert "it is RIGHT" in brief and "Exercise 1." in brief  # the note and the verdict reach the model
    assert calls[0]["think"] is True and len(calls) == 2      # it reasons, then one repair pass


def test_a_wrong_diagram_is_fixed_and_says_what_was_wrong():
    text, check, calls = _run(WRONG, ["```mermaid\n" + RIGHT + "\n```"])
    assert text == RIGHT and check["ok"] is True and check["content"].startswith("Fixed")
    assert "is WRONG" in calls[0]["messages"][0]["content"]
    assert "it should be F1 = x1" in calls[0]["messages"][0]["content"]
    assert len(calls) == 1


def test_a_failed_fix_gets_one_repair_with_the_computed_problems():
    text, check, calls = _run(WRONG, [WRONG, RIGHT])
    assert text == RIGHT and check["ok"] is True and len(calls) == 2
    assert "still wrong" in calls[1]["messages"][-1]["content"]


def test_other_blocks_stream_as_before_without_a_check():
    text, check, calls = _run("<p>quiz</p>", ["<p>new quiz</p>"])
    assert text == "<p>new quiz</p>" and check is None and calls[0]["think"] is None


def test_a_provider_that_fails_before_writing_hands_over_to_the_next():
    # Live 2026-11-28: AI Grid's gateway could not reach its own model server (500).
    from services.agent.engine import run_interactive_turn
    grid = Provider(provider="openai_compatible", api_key="k", base_url="https://grid/v1",
                    chat_model="Qwen/Qwen3.8-27B", label="AI Grid", capabilities={"text"})
    other = Provider(provider="openai_compatible", api_key="k", base_url="https://other/v1",
                     chat_model="other-model", label="Other", capabilities={"text"})
    used = []

    def stream(provider, messages, tools=None, max_tokens=2048, think=None):
        used.append(provider.label)

        async def gen():
            if provider is grid:
                raise RuntimeError("LLM error 500: Cannot connect to host")
            yield {"type": "text", "content": RIGHT}
        return gen()

    req = AgentRequest(messages=[ChatMessage(role="user", content="check it")], query="check it",
                       mode=Mode.API, surface="interactive", block_code=WRONG, note_context=Q)
    with patch("services.agent.engine.get_provider", return_value=grid), \
         patch("services.agent.model.usable_providers", return_value=[grid, other]), \
         patch("services.agent.engine.stream_agent", side_effect=stream):
        events = asyncio.run(_collect(run_interactive_turn(req, user_id="u", skill_registry=_registry())))
    assert used == ["AI Grid", "Other"]
    assert "".join(e["content"] for e in events if e["type"] == "text") == RIGHT
    assert not [e for e in events if e["type"] == "error"]


def test_when_every_provider_fails_each_one_is_named():
    from services.agent.engine import run_interactive_turn
    grid = Provider(provider="openai_compatible", api_key="k", base_url="https://grid/v1",
                    chat_model="Qwen/Qwen3.8-27B", label="AI Grid", capabilities={"text"})

    def stream(provider, messages, tools=None, max_tokens=2048, think=None):
        async def gen():
            raise RuntimeError("LLM error 500")
            yield {}
        return gen()

    req = AgentRequest(messages=[ChatMessage(role="user", content="a quiz")], query="a quiz",
                       mode=Mode.API, surface="interactive")
    with patch("services.agent.engine.get_provider", return_value=grid), \
         patch("services.agent.model.usable_providers", return_value=[grid]), \
         patch("services.agent.engine.stream_agent", side_effect=stream):
        events = asyncio.run(_collect(run_interactive_turn(req, user_id="u", skill_registry=_registry())))
    errors = [e["content"] for e in events if e["type"] == "error"]
    assert errors == ["AI Grid (Qwen/Qwen3.8-27B): LLM error 500"]


def test_what_counts_as_only_a_check():
    from services.agent.engine import _only_a_check
    assert _only_a_check("i think yhr digram is wrong can you chek it")       # "wrong" is enough
    assert _only_a_check("is this right?")
    assert not _only_a_check("make the labels bigger")
    assert not _only_a_check("check it and add NOT gates")
