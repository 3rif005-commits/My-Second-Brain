"""What the lab's OpenRouter key has used so far, in dollars (python -m evals.note_edit.spent)."""
import httpx

from evals.note_edit.lab import provider_named

if __name__ == "__main__":
    p = provider_named("router")
    d = httpx.get(p.base_url + "/key", headers={"Authorization": f"Bearer {p.api_key}"}, timeout=20).json()["data"]
    print({k: d.get(k) for k in ("usage", "limit", "limit_remaining")})
