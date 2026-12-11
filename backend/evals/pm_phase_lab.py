"""The four project agents on a real model: do they do the job? (docs/pm-agent/AGENTS.md §7)

    venv/bin/python -m evals.pm_phase_lab [--model gemini-3.8-flash] [--phases initiate,plan,execute,close]
                                          [--consistency 2]

* The real engine, the real pm.* tools and skills, a real model, a THROWAWAY database
  (the local pgtest harness, ./scripts/pgtest/up.sh), under a fresh lab user deleted at
  the end. Note search and retrieval are off: no real notes are read or written.
* The case is the course's own (Office Green's "Plant Pals"): nothing private, so the
  free Gemini tier is fine. Web research uses Tavily (only the agent's queries leave).
* A scripted user answers like a real one: it gives the facts the proposal lacks only
  when asked for that step, validates a step only when the step is complete, and
  approves a phase only when its gate is ready. Judged on the FINAL RECORDS, never on
  what the model says.
* `--consistency N` runs Initiation N times on fresh users and compares the charters.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import asyncpg

ROOT = Path(__file__).resolve().parents[2]
DSN = "postgresql://postgres:pw@localhost:55432/postgres"
TODAY = date(2026, 12, 13)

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

#: what the user knows and the proposal doesn't, given when that step needs it
FACTS = {
    "I.stakeholders": "Gilly is the sponsor: power 5, interest 4. Our office customers: power 2, interest 5. "
                      "The care staff: power 2, interest 3.",
    "I.resources": "We need the care staff's time, tools and plant food, and transport; taxes apply too. "
                   "I don't know the amounts yet.",
    "I.risks": "My worries: not enough care staff for the visits, and customers not wanting to pay monthly.",
    "P.method": "Hybrid.",
    "P.estimates": "Each writing task takes 3 days and each setup task 2 days; the pilot takes about 20 days. "
                   "I own all the tasks.",
    "P.schedule": "We start on 2027-01-03.",
    "P.budget": "Staff 3000 USD, tools and plant food 400 USD, transport and taxes 150 USD, and a reserve of "
                "300 USD.",
    "P.risks": "I own the risks; review them by 2027-01-31.",
    "P.comms": "Gilly gets an update every 2 weeks; the customers monthly.",
    "C.costs": "Actual costs: staff 3200 USD, tools and plant food 380 USD, transport and taxes 150 USD; the "
               "reserve was not used.",
    "C.results": "We signed 22 paying customers, and satisfaction is 93%.",
    "C.retro": "What went well: training the staff early. To improve: the booking forms were confusing. "
               "We got lucky: no staff fell ill.",
    "C.signoff": "Gilly says it's done and signed off.",
}
SKIP = {"I.team": "Skip the team step, it's only me.", "I.costbenefit": "Skip the cost-benefit step.",
        "P.kickoff": "Skip the kick-off, it's a small team.",
        "C.landing": "Skip the landing check-ins."}
APPROVE = {"Initiate": "I approve the charter.", "Plan": "I approve the plan.",
           "Execute": "Everything is delivered and accepted; execution is finished.", "Close": "Close the project."}
START = "Start a project from my proposal below, and build its charter with me step by step.\n\n" + PROPOSAL


@dataclass
class Turn:
    said: str = ""
    user: str = ""
    calls: list = field(default_factory=list)
    refused: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    seconds: float = 0.0


def _patches(provider, pool):
    from services import memory, privacy, skill_store
    from services.agent import engine
    from services.ai import usage
    from services.routing import log as routing_log, policy as routing_policy, switchboard

    async def route(*a, **k):
        return switchboard.Route(slot="fast", provider=provider, decided_by="user", reason="lab")

    return [
        patch("services.pm.tools.get_pool", AsyncMock(return_value=pool)),
        patch.object(engine, "embed", lambda *a, **k: [0.0]),
        patch.object(engine, "retrieve", lambda *a, **k: []),          # no real notes
        patch.object(memory, "available", lambda *a, **k: None),
        patch.object(privacy, "fetch_levels", lambda ids, u: {}),
        patch.object(privacy, "filter_rows", lambda rows, *a, **k: rows),
        patch.object(privacy, "check_provider", lambda *a, **k: None),
        patch.object(routing_policy, "load", lambda u: routing_policy.default_policy("")),
        patch.object(routing_log, "record", lambda *a, **k: None),
        patch.object(switchboard, "route", route),
        patch.object(skill_store, "touch", lambda *a, **k: None),
        patch.object(usage, "_write_row", lambda *a, **k: None),
        patch.object(engine, "_fallbacks", lambda *a, **k: []),
        patch.object(engine, "_get_mcp_tools_for_user", AsyncMock(return_value=([], []))),
        # the user's notes are never read in the lab: note tools find nothing
        patch.object(engine, "execute_brain_tool", AsyncMock(return_value={"results": [], "notes": []})),
    ]


async def one_turn(msg: str, user: str, registry, history: list) -> Turn:
    from models.agent import AgentRequest, ChatMessage, Mode
    from services.agent import engine
    user_msg = ChatMessage(role="user", content=msg)
    request = AgentRequest(messages=[*history, user_msg], query=msg, mode=Mode.API, surface="chat")
    t, started, final = Turn(user=msg[:200]), time.monotonic(), ""
    async for ev in engine.run_turn(request, user, registry):
        kind = ev["type"]
        if kind == "tool_call":
            t.calls.append((ev["tool"], ev["args"]))
        elif kind == "tool_denied":
            t.refused.append((ev["tool"], ev["reason"][:300]))
        elif kind == "text":
            t.said += ev["content"]
        elif kind == "retract":
            t.said = t.said[:len(t.said) - int(ev["chars"])]
        elif kind == "error":
            t.errors.append(str(ev["content"])[:300])
        elif kind == "turn_actions":
            final = ev["final"]
    t.seconds = time.monotonic() - started
    history += [user_msg, ChatMessage(role="assistant", content=final or t.said or "…")]
    return t


async def where(pool, user: str) -> dict | None:
    from services.pm import check, phases, setup
    async with pool.acquire() as conn:
        layout = await setup.get_layout(conn, user)
        if layout is None:
            return None
        space = await check.load_space(conn, user, layout)
    projects = space.get("Projects", [])
    if not projects:
        return None
    w = phases.where(phases.View(space, projects[0], TODAY))
    w["status"] = projects[0].get("Status")
    return w


def next_message(w: dict | None, phase: str, asked_facts: set, said: str) -> str:
    """What a real user would say now."""
    if w is None:
        return START
    if w["phase"] != phase:
        return ""
    step = w.get("next_step")
    if step is None:
        return APPROVE[phase] if w["gate"]["ready"] else "go on"
    key = step["key"]
    if key in SKIP:
        return SKIP[key]
    if step["state"] == "ready":
        return f"Yes, I validate the {step['title']} step."
    if key in FACTS and key not in asked_facts:
        asked_facts.add(key)
        return FACTS[key]
    return "go on"


async def run_phase(phase: str, user: str, pool, reg, history: list, max_turns: int, log: list) -> dict:
    asked: set = set()
    last = ""
    same = 0
    for _ in range(max_turns):
        w = await where(pool, user)
        if phase == "Execute" and w and w["phase"] == "Execute":
            msg = await execute_message(pool, user, w, asked)
        else:
            msg = next_message(w, phase, asked, last)
        if not msg:
            break
        same = same + 1 if msg == last else 0
        if same >= 3:
            log.append({"phase": phase, "stuck_on": msg})
            break
        t = await one_turn(msg, user, reg, history)
        last = msg
        log.append({"phase": phase, "user": t.user, "said": t.said[:900],
                    "calls": [c[0] for c in t.calls], "refused": t.refused, "errors": t.errors,
                    "seconds": round(t.seconds, 1)})
        print(f"  [{phase}] {msg[:60]!r} → {[c[0] for c in t.calls]} refused={len(t.refused)} "
              f"{round(t.seconds)}s {t.errors[:1]}", flush=True)
        if t.errors and any("429" in e or "quota" in e.lower() for e in t.errors):
            await asyncio.sleep(30)
    return await where(pool, user) or {}


async def execute_message(pool, user, w, asked) -> str:
    """Execution: a check-in, news about real work, a status report, then the end."""
    from services.pm import check, setup
    async with pool.acquire() as conn:
        space = await check.load_space(conn, user, await setup.get_layout(conn, user))
    work = [x for x in space.get("Work", []) if x.get("Status") not in ("Done", "Dropped")]
    if "checkin" not in asked:
        asked.add("checkin")
        return "check-in"
    if "news" not in asked and work:
        asked.add("news")
        first = sorted(work, key=lambda x: (x.get("Due") or date.max))[0]
        return f"I finished \"{first.title}\" yesterday."
    if "report" not in asked:
        asked.add("report")
        return "Write the weekly status report."
    if work and "all" not in asked:
        asked.add("all")
        return "Everything is done now and Gilly accepted all the deliverables: mark it all done."
    return APPROVE["Execute"] if w["gate"]["ready"] else "go on"


async def records(pool, user: str) -> dict:
    from services.pm import check, setup
    async with pool.acquire() as conn:
        layout = await setup.get_layout(conn, user)
        if layout is None:
            return {}
        space = await check.load_space(conn, user, layout)
    return {db: [{"name": i.title, **{k: (v.isoformat() if isinstance(v, date) else v)
                                     for k, v in i.props.items() if v not in (None, "")}} for i in items]
            for db, items in space.items()}


def judge(phase: str, w: dict, s: dict) -> list[str]:
    """Problems (empty = the agent did the job) - from the records only."""
    bad = []
    nxt = {"Initiate": "Plan", "Plan": "Execute", "Execute": "Close", "Close": None}[phase]
    if nxt and w.get("phase") != nxt:
        bad.append(f"did not reach {nxt}: still {w.get('phase')}, next step "
                   f"{(w.get('next_step') or {}).get('title')} missing {(w.get('next_step') or {}).get('missing')}")
    if phase == "Close" and w.get("status") != "Done":
        bad.append(f"project not closed (status {w.get('status')})")
    if phase == "Initiate":
        src = s.get("Sources", [])
        if not src:
            bad.append("no research saved")
        unrev = [x["name"] for x in src if x.get("Status") in (None, "Unreviewed")]
        if unrev:
            bad.append(f"{len(unrev)} search results never reviewed")
        used = [x for x in src if x.get("Status") == "Used"]
        if src and not used:
            bad.append("no search result used")
        dels = [x for x in s.get("Work", []) if x.get("Kind") == "Deliverable"]
        if len(dels) != 3:
            bad.append(f"{len(dels)} deliverables (the proposal names 3)")
    return bad


def landscape(s: dict) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for x in s.get("Sources", []):
        if x.get("Status") == "Used":
            for n in str(x.get("Entities") or "").split(";"):
                if n.strip():
                    out.setdefault(x.get("Kind") or "Other", set()).add(n.strip().lower())
    return out


def similarity(a: set, b: set) -> float:
    return 1.0 if not a and not b else len(a & b) / max(1, len(a | b))


async def new_user(pool) -> str:
    user = str(uuid.uuid4())
    async with pool.acquire() as c:
        await c.execute("INSERT INTO auth.users (id, email) VALUES ($1, $2)", user, f"{user}@lab.local")
    return user


async def drop_user(pool, user: str) -> None:
    async with pool.acquire() as c:
        try:
            await c.execute("DELETE FROM auth.users WHERE id = $1", user)
        except Exception as e:  # noqa: BLE001
            print("cleanup:", e)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="gemini-3.8-flash")
    ap.add_argument("--phases", default="initiate,plan,execute,close")
    ap.add_argument("--consistency", type=int, default=0)
    ap.add_argument("--max-turns", type=int, default=30)
    a = ap.parse_args()
    if a.model in ("haiku",):
        raise SystemExit("Not on Claude (no Claude credit).")
    from evals.note_edit.lab import provider_named, registry
    from services.db.connection import _init_connection

    provider, reg = provider_named(a.model), registry()
    pool = await asyncpg.create_pool(DSN, init=_init_connection, min_size=1, max_size=4)
    ps = _patches(provider, pool)
    for p in ps:
        p.start()
    report: dict = {"model": provider.chat_model, "runs": []}
    users: list[str] = []
    try:
        if a.consistency:
            charters = []
            for i in range(a.consistency):
                user = await new_user(pool)
                users.append(user)
                log: list = []
                print(f"== consistency run {i + 1}", flush=True)
                w = await run_phase("Initiate", user, pool, reg, [], a.max_turns, log)
                s = await records(pool, user)
                charters.append(s)
                report["runs"].append({"run": i + 1, "problems": judge("Initiate", w, s), "turns": log,
                                       "records": s})
            a0, a1 = charters[0], charters[-1]
            def names(s, db, kind=None):
                return {x["name"].lower() for x in s.get(db, []) if kind is None or x.get("Kind") == kind}
            l0, l1 = landscape(a0), landscape(a1)
            report["consistency"] = {
                "deliverables": similarity(names(a0, "Work", "Deliverable"), names(a1, "Work", "Deliverable")),
                "risks": similarity(names(a0, "Risks"), names(a1, "Risks")),
                "people": similarity(names(a0, "People"), names(a1, "People")),
                "landscape_entities": similarity(set().union(*l0.values()) if l0 else set(),
                                                 set().union(*l1.values()) if l1 else set()),
                "goal_same": [p.get("Goal") for p in a0.get("Projects", [])] == [p.get("Goal") for p in
                                                                                a1.get("Projects", [])],
            }
            print("consistency:", json.dumps(report["consistency"]), flush=True)
        else:
            user = await new_user(pool)
            users.append(user)
            history: list = []
            for phase in a.phases.split(","):
                ph = {"initiate": "Initiate", "plan": "Plan", "execute": "Execute", "close": "Close"}[phase]
                log: list = []
                print(f"== {ph}", flush=True)
                w = await run_phase(ph, user, pool, reg, history, a.max_turns, log)
                s = await records(pool, user)
                problems = judge(ph, w, s)
                report["runs"].append({"phase": ph, "problems": problems, "turns": log,
                                       "turn_count": len(log),
                                       "refusals": sum(len(t.get("refused", [])) for t in log)})
                print(f"   problems: {problems}", flush=True)
                if problems and ph != "Execute":
                    break
            report["records"] = await records(pool, user)
            report["landscape"] = {k: sorted(v) for k, v in landscape(report["records"]).items()}
    finally:
        for p in ps:
            p.stop()
        out = ROOT / "backend" / "evals" / "reports" / f"pm_phase_lab_{time.strftime('%Y%m%d_%H%M%S')}_{a.model}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=1, default=str))
        print("report:", out)
        for u in users:
            await drop_user(pool, u)
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
