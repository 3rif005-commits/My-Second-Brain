"""The server's Claude key is not a stand-in while another model serves everyone (2026-12-03)."""
from unittest.mock import patch

from core.config import settings
from services.agent import model
from services.ai.providers import Provider

QWEN = Provider("openai_compatible", api_key="k", base_url="https://grid.test/v1", chat_model="Qwen/Qwen3.8-27B")
SERVER = Provider("anthropic", api_key="server-key")
OWN = Provider("anthropic", api_key="own-key")


def chain(first=True, fallback=False):
    with patch.object(model, "candidates", return_value=[QWEN, SERVER, OWN]), \
            patch("services.ai.providers.custom_first", return_value=first), \
            patch.object(settings, "anthropic_api_key", "server-key"), patch.object(settings, "claude_fallback", fallback):
        return model.usable_providers("u1")


def test_the_servers_claude_key_is_kept_out_of_the_chain():
    assert chain() == [QWEN, OWN]                           # a key of the user's own stays


def test_it_is_back_when_asked_for_or_when_no_custom_model_leads():
    assert chain(fallback=True) == [QWEN, SERVER, OWN]
    assert chain(first=False) == [QWEN, SERVER, OWN]
