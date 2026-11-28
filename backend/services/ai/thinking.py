"""Hybrid thinking models on OpenAI-compatible gateways (Qwen3 on vLLM / SGLang).

They think before they answer, by default, into a separate `reasoning`
(`reasoning_content`) field that the app never shows — but the thinking still
spends `max_tokens`. On a small budget the answer never came: live 2026-11-28,
AI Grid's Qwen3.8-27B, a diagram's Ask AI (2,048 tokens) thought for a minute
and returned nothing.

Same rule as Token Factory's Nemotron (services/nebius.py), for any Qwen3:
- a short one-shot call or a pure generation (no tools: an interactive block)
  asks the model not to think (`chat_template_kwargs.enable_thinking`, the
  documented vLLM / SGLang switch);
- a chat round keeps its thinking but gets room to answer after it;
- a long write (a worksheet exercise) keeps its thinking and its own budget.
"""
from __future__ import annotations

import re

#: Qwen3 and its point releases ("Qwen/Qwen3.8-27B", "qwen3-32b", "Qwen3-Coder").
_HYBRID = re.compile(r"qwen-?3", re.I)
#: At or under this a one-shot call can't afford thinking.
SMALL_BUDGET = 2048
#: Room for a chat round that thinks first.
CHAT_MAX_TOKENS = 6144

NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}


def hybrid(model: str | None) -> bool:
    return bool(model and _HYBRID.search(model))


def one_shot_extras(model: str | None, max_tokens: int) -> dict:
    """Extra request fields for client.complete."""
    if hybrid(model) and max_tokens <= SMALL_BUDGET:
        return dict(NO_THINKING)
    return {}


def agent_extras(model: str | None, max_tokens: int, tools: list | None,
                 think: bool | None = None) -> dict:
    """Extra request fields for an agent round (agent_stream). `think` overrides
    the default: True for a turn that must reason (checking a circuit), False
    for one that must not."""
    if not hybrid(model):
        return {}
    if think is True:
        return {"max_tokens": max(max_tokens, CHAT_MAX_TOKENS)}
    if think is False or not tools:
        # A pure generation (the interactive-block author): the code is the answer.
        return dict(NO_THINKING)
    return {"max_tokens": max(max_tokens, CHAT_MAX_TOKENS)}


class ThoughtOnly(RuntimeError):
    """The model spent the whole budget thinking and wrote no answer."""

    def __init__(self) -> None:
        super().__init__("The model used its whole answer thinking and wrote nothing. "
                         "Try again, or ask for something smaller.")
