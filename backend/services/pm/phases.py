"""The four phases, their steps and their gates, in code (docs/pm-agent/AGENTS.md §5).

The life cycle is the user's course (Google PM certificate): Initiate → Plan →
Execute → Close. "Each phase systematically builds upon the last." The AI
never decides where a project is: `where()` does, from the records.

* A **step** is one part of a phase's output (a charter section, a part of the
  plan). `missing()` lists what its records still lack, in plain words. The
  user validates a complete step with pm.accept {step}; that writes a Decision
  row in the Log (Step = the step's key, Status = Closed).
* A **gate** ends the phase: every required step validated, plus the gate's
  own checks. Only pm.accept (no step) passes it, with the user's words.
* `guard()` refuses writes that belong to another phase (tasks and due dates
  before the charter is approved, "Done" before the plan is approved, new work
  after closing starts). Refusals, not prompt text: the rule the first attempts
  taught (notes page "What this round taught me").

Pure: no database, no AI. Unit-tested in tests/test_pm_phases.py.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

from services.pm.check import Item, OPEN_WORK

PHASES = ("Initiate", "Plan", "Execute", "Close")
AGENT_SKILL = {"Initiate": "pm-initiation", "Plan": "pm-planning",
               "Execute": "pm-execution", "Close": "pm-closing"}
AGENT_NAME = {"Initiate": "Initiation", "Plan": "Planning", "Execute": "Execution", "Close": "Closing"}
OUTPUT = {"Initiate": "charter", "Plan": "plan", "Execute": "status report", "Close": "closeout report"}


class View:
    """One project's records, for the step checks."""

    def __init__(self, space: dict[str, list[Item]], project: Item, today: date):
        self.space, self.project, self.today = space, project, today
        self.people = {p.id: p for p in space.get("People", [])}
        self.work_by_id = {w.id: w for w in space.get("Work", [])}

    def mine(self, db: str) -> list[Item]:
        return [i for i in self.space.get(db, []) if self.project.id in i.links.get("Project", [])]

    def work(self, kind: str, *, live: bool = True) -> list[Item]:
        return [w for w in self.mine("Work") if (w.get("Kind") or "Task") == kind
                and not (live and w.get("Status") == "Dropped")]

    def p(self, field: str) -> Any:
        return self.project.get(field)

    def stakeholders(self) -> list[Item]:
        ids = list(dict.fromkeys(self.project.links.get("Stakeholders", [])
                                 + self.project.links.get("Sponsor", [])))
        return [self.people[i] for i in ids if i in self.people]

    def sponsor(self) -> Item | None:
        s = [self.people[i] for i in self.project.links.get("Sponsor", []) if i in self.people]
        return s[0] if s else None

    def decisions(self, step: str) -> list[Item]:
        return [d for d in self.mine("Log") if d.get("Type") == "Decision"
                and (d.get("Step") or "").strip() == step]

    def validated(self, step: str) -> Item | None:
        """The Decision that validated `step` (None if not validated or reopened)."""
        live = [d for d in self.decisions(step) if d.get("Status") == "Closed"]
        return live[-1] if live else None

    def costs(self) -> list[Item]:
        return [c for c in self.mine("Costs") if c.get("Status") != "Dropped"]

    def risks(self) -> list[Item]:
        return [r for r in self.mine("Risks") if r.get("Status") not in ("Closed",)]


def items_in(text: str | None) -> list[str]:
    """A list written in one text field: lines, bullets or ";"-separated."""
    parts = re.split(r"\n|;|•|(?:^|\s)-\s", text or "")
    return [p.strip(" -•\t") for p in parts if p and p.strip(" -•\t")]


def _names(items: list[Item], n: int = 6) -> str:
    out = ", ".join(f'"{i.title}"' for i in items[:n])
    return out + (f" and {len(items) - n} more" if len(items) > n else "")


# ---------------------------------------------------------------------------
# Initiate: the charter (notes: "Fundamentals of project initiation",
# "Defining project goals, scope, and success criteria", "Working effectively
# with stakeholders", "Utilizing resources and tools for project success")
# ---------------------------------------------------------------------------

def _i_case(v: View) -> list[str]:
    return [] if v.p("Business case") else [
        "the business case: what problem this solves, who has it, why now, and why the benefits "
        "outweigh the costs (Projects: Business case)"]


LANDSCAPE_KINDS = {"Direct competitor", "Indirect competitor", "Substitute", "Benchmark"}


def _i_landscape(v: View) -> list[str]:
    sources = v.mine("Sources")
    if not sources:
        return ["no research yet: use pm.research to find who already does this (competitors, other "
                "ways of solving the problem) and the numbers to compare against (benchmarks)"]
    out = []
    unreviewed = [s for s in sources if (s.get("Status") or "Unreviewed") == "Unreviewed"]
    if unreviewed:
        out.append(f"{len(unreviewed)} search result(s) not reviewed yet: {_names(unreviewed)}. "
                   "For each one: Status \"Used\" with every name it mentions in Entities and its Kind, "
                   "or Status \"Not relevant\"")
    used = [s for s in sources if s.get("Status") == "Used" and s.get("Kind") in LANDSCAPE_KINDS]
    if not used:
        out.append("no competitor, alternative or benchmark recorded from the research")
    return out


def _i_goals(v: View) -> list[str]:
    out = []
    if not v.p("Goal"):
        out.append("the goal: the outcome the project must reach, in one line (Projects: Goal)")
    sm = v.p("Success measure") or ""
    if not sm:
        out.append("a SMART success measure: a number (with a benchmark if one exists) and a date")
    elif not re.search(r"\d", sm):
        out.append("the success measure has no number, so nobody can tell whether it was met (SMART: Measurable)")
    if not v.p("Target end"):
        out.append("a target end date (a target, not a firm date: firm dates come in Planning)")
    return out


def _i_deliverables(v: View) -> list[str]:
    return [] if v.work("Deliverable") else [
        "the deliverables: what is handed over at the end (tangible or intangible). A deliverable is "
        "not a goal (Work rows with Kind \"Deliverable\")"]


def _i_scope(v: View) -> list[str]:
    out = []
    if not v.p("In scope"):
        out.append("what is in scope (Projects: In scope)")
    oos = items_in(v.p("Out of scope"))
    if len(oos) < 3:
        out.append(f"what is OUT of scope: {len(oos)} item(s), the course asks for at least 3 (the things "
                   "someone will most likely ask for later), separated by \";\"")
    if not v.p("Fixed constraint"):
        out.append("which of time, cost or scope is fixed (triple constraint: Projects: Fixed constraint)")
    return out


def _i_success(v: View) -> list[str]:
    out = []
    if not v.p("Success measure"):
        out.append("the success measure (see Goals)")
    if not v.p("Landing"):
        out.append("the landing: how and when you will check that the result really works after it "
                   "is handed over (Projects: Landing)")
    return out


def _i_stakeholders(v: View) -> list[str]:
    out = []
    if v.sponsor() is None:
        out.append("the sponsor: who approves the charter and releases the resources (Projects: Sponsor)")
    people = v.stakeholders()
    if len(people) < 2:
        out.append("the stakeholders: everyone invested in, affected by or contributing to the project "
                   "(Projects: Stakeholders → People)")
    unrated = [p for p in people if not p.get("Power") or not p.get("Interest")]
    if unrated:
        out.append(f"power and interest (1-5) for {_names(unrated)}")
    return out


def _i_team(v: View) -> list[str]:
    without = [d for d in v.work("Deliverable") if not d.links.get("Owner")]
    return [f"one accountable owner for {_names(without)} (RACI: exactly one A)"] if without else []


def _i_resources(v: View) -> list[str]:
    out = []
    if not v.costs():
        out.append("the resources: people, materials, services and hidden costs (taxes, shipping, fees, "
                   "licences) as Costs rows. The amount may still be unknown: then ask")
    untyped = [c for c in v.costs() if not c.get("Type")]
    if untyped:
        out.append(f"a Type for {_names(untyped)}")
    return out


def _i_risks(v: View) -> list[str]:
    risks = v.risks()
    if not risks:
        return ["the main risks: what could go wrong, written cause → effect"]
    bad = [r for r in risks if not (r.get("Probability") and r.get("Impact") and r.get("Response"))]
    return [f"probability, impact and response for {_names(bad)}"] if bad else []


def _i_costbenefit(v: View) -> list[str]:
    missing = [c for c in v.costs() if c.get("Amount") in (None, "")]
    return [f"amounts for {_names(missing)}"] if missing else []


# ---------------------------------------------------------------------------
# Plan (notes: "Beginning the planning phase", "Building a project plan",
# "Managing budgeting and procurement", "Managing risks effectively",
# "Organizing communication and documentation")
# ---------------------------------------------------------------------------

def _p_method(v: View) -> list[str]:
    return [] if v.p("Method") else [
        "the method: Waterfall (fixed requirements, changes costly), Agile (uncertain, feedback-driven) "
        "or Hybrid (Projects: Method)"]


def _p_breakdown(v: View) -> list[str]:
    out = []
    milestones = v.work("Milestone")
    if not milestones:
        out.append("milestones: the big checkpoints, each delivering one or more deliverables")
    orphans = [d for d in v.work("Deliverable") if not d.links.get("Milestone")]
    if orphans:
        out.append(f"a milestone for {_names(orphans)} (set the deliverable's \"Milestone\")")
    if milestones and not v.work("Task"):
        out.append("the tasks of the first milestone(s): small steps that start with a verb, under their "
                   "milestone (\"Milestone\"); later milestones may stay coarse (rolling wave)")
    loose = [t for t in v.work("Task") if not t.links.get("Milestone")]
    if loose:
        out.append(f"a milestone for the tasks {_names(loose)}")
    return out


def _p_estimates(v: View) -> list[str]:
    out = []
    tasks = v.work("Task")
    no_est = [t for t in tasks if not t.get("Estimate")]
    if no_est:
        out.append(f"an estimate in workdays for {_names(no_est)} (ask the person doing it, with open "
                   "questions: \"how long does this usually take? what could go wrong?\")")
    by_ms = {}
    for t in tasks:
        for m in t.links.get("Milestone", []):
            by_ms[m] = True
    coarse = [m for m in v.work("Milestone") if m.id not in by_ms and not m.get("Estimate")]
    if coarse:
        out.append(f"a rough estimate in workdays for the milestones without tasks yet: {_names(coarse)}")
    no_owner = [t for t in tasks if len(t.links.get("Owner", [])) != 1]
    if no_owner:
        out.append(f"exactly one owner for {_names(no_owner)}")
    return out


def _p_schedule(v: View) -> list[str]:
    out = []
    if not v.p("Start"):
        out.append("the project's start date (Projects: Start), from the user")
    unscheduled = [w for w in v.work("Task") + v.work("Milestone") if not (w.get("Start") and w.get("Due"))]
    if unscheduled:
        out.append(f"dates for {_names(unscheduled)}: run pm.schedule (code computes them from the "
                   "estimates and the order)")
    ends = [w.get("Due") for w in v.work("Task") + v.work("Milestone") if w.get("Due")]
    target = v.p("Target end")
    if ends and target and max(ends) > target:
        out.append(f"the schedule ends {max(ends).isoformat()}, after the target end {target.isoformat()}: "
                   "cut scope, add people, or move the target end with the user's words (triple constraint)")
    return out


def _p_budget(v: View) -> list[str]:
    out = []
    costs = v.costs()
    if not costs:
        out.append("the budget lines (Costs), or the user's words that the project needs no money")
    no_amount = [c for c in costs if c.get("Amount") in (None, "")]
    if no_amount:
        out.append(f"an amount and currency for {_names(no_amount)} (the user's words, the proposal, or a "
                   "price found with pm.research)")
    no_cur = [c for c in costs if c.get("Amount") not in (None, "") and not c.get("Currency")]
    if no_cur:
        out.append(f"a currency for {_names(no_cur)}")
    if costs and not any(c.get("Type") == "Reserve" for c in costs):
        out.append("a reserve line (Type \"Reserve\"): contingency for the known risks and a management reserve "
                   "of 5-10% of the total that the sponsor approves. \"A budget without a contingency reserve is "
                   "designed to fail at the first unforeseen event\" (the notes). The user gives the amount")
    return out


def _p_risks(v: View) -> list[str]:
    risks = v.risks()
    if not risks:
        return ["the risk register: at least the risks from the charter"]
    out = []
    for field, label in (("Probability", "probability"), ("Impact", "impact"), ("Response", "a response"),
                         ("Review by", "a review date")):
        bad = [r for r in risks if not r.get(field)]
        if bad:
            out.append(f"{label} for {_names(bad)}")
    no_owner = [r for r in risks if not r.links.get("Owner")]
    if no_owner:
        out.append(f"an owner for {_names(no_owner)}")
    return out


def _p_comms(v: View) -> list[str]:
    key = [p for p in v.stakeholders() if (p.get("Power") or 0) >= 4 or p.get("Project role") == "Sponsor"]
    sponsor = v.sponsor()
    if sponsor and sponsor not in key:
        key.append(sponsor)
    bad = [p for p in key if not p.get("Update every")]
    return [f"how often {_names(bad)} get(s) an update (People: Update every); high-power people need a "
            "planned update"] if bad else []


def _p_quality(v: View) -> list[str]:
    bad = [w for w in v.work("Deliverable") + v.work("Milestone") if not w.get("Done when")]
    return [f"acceptance criteria (\"Done when\": how it will be checked, with target numbers) for "
            f"{_names(bad)}"] if bad else []


# ---------------------------------------------------------------------------
# Close (notes: "Closing a project")
# ---------------------------------------------------------------------------

def _c_work(v: View) -> list[str]:
    open_ = [w for w in v.mine("Work") if w.get("Status") in OPEN_WORK | {"Proposed"}]
    return [f"{len(open_)} work item(s) still open: {_names(open_)}. Each is Done, or Dropped with a "
            "reason (a big new wish becomes a new project)"] if open_ else []


def _c_deliverables(v: View) -> list[str]:
    bad = [d for d in v.work("Deliverable") if d.get("Status") != "Done"]
    return [f"acceptance of {_names(bad)}: Done (with evidence or the receiver's OK), or Dropped by "
            "decision"] if bad else []


def _c_costs(v: View) -> list[str]:
    bad = [c for c in v.costs() if c.get("Actual") in (None, "")]
    return [f"the actual amount paid for {_names(bad)} (invoices paid, contracts closed)"] if bad else []


def _c_retro(v: View) -> list[str]:
    lessons = [x for x in v.mine("Log") if x.get("Type") == "Lesson"]
    out = []
    for kind, words in (("Went well", "what went well"), ("To improve", "what to improve")):
        if not any(x.get("Lesson kind") == kind for x in lessons):
            out.append(f"the retrospective: {words} (Log: Type \"Lesson\", Lesson kind \"{kind}\")")
    return out


def _c_results(v: View) -> list[str]:
    return [] if v.p("Result") else [
        "the result against the success measure (goals vs actuals: the measured number, from the user or "
        "the evidence) in Projects: Result"]


def _c_landing(v: View) -> list[str]:
    if not v.p("Landing"):
        return []
    later = [q for q in v.mine("Log") if q.get("Type") == "Question" and q.get("Due") and q.get("Due") > v.today]
    return [] if later else ["landing check-ins: questions dated after the close (for example 3, 6 and 12 "
                             "months) that check the success measure"]


def _nothing(v: View) -> list[str]:
    return []


@dataclass(frozen=True)
class Step:
    key: str
    phase: str
    title: str
    required: bool
    check: Callable[[View], list[str]]
    card: str           # what the user's notes say this step needs


STEPS: list[Step] = [
    Step("I.case", "Initiate", "Business case", True, _i_case,
         "Why the project should happen at all: the problem or opportunity, who has it, why now, the value "
         "it creates. Taken from the proposal with quotes; what the proposal doesn't say is asked."),
    Step("I.landscape", "Initiate", "Landscape and benchmarks", True, _i_landscape,
         "Who already does this (direct competitors), who solves the same problem another way (indirect), "
         "what else people use (substitutes), and the numbers to compare against (benchmarks make a goal "
         "realistic). Search, then review EVERY result: keep every name each one gives, with its source."),
    Step("I.goals", "Initiate", "Goals", True, _i_goals,
         "SMART: Specific, Measurable (a number), Achievable (checked against a benchmark), Relevant, "
         "Time-bound (a target date). Goal = the outcome (why); a deliverable is the thing made (what)."),
    Step("I.deliverables", "Initiate", "Deliverables", True, _i_deliverables,
         "The products, services or results handed over, tangible or intangible. Each one named as a thing "
         "(\"a georeferenced anomaly map\"), never as a goal."),
    Step("I.scope", "Initiate", "Scope and constraints", True, _i_scope,
         "In scope; out of scope (at least 3: what someone will likely ask for later); which of time, "
         "cost or scope is fixed; who approves changes (change control)."),
    Step("I.success", "Initiate", "Success criteria", True, _i_success,
         "Launch (handed over) vs landing (it really works, measured later). Metrics from quality, "
         "adoption, engagement, happiness, efficiency that fit."),
    Step("I.stakeholders", "Initiate", "Stakeholders", True, _i_stakeholders,
         "Everyone invested, impacted or contributing. Sponsor (signs the charter, releases resources), "
         "customer, users, team, partners. Power and interest 1-5 give the strategy: manage closely, "
         "keep satisfied, keep informed, monitor."),
    Step("I.team", "Initiate", "Team and roles", False, _i_team,
         "Who does what: exactly one accountable owner per deliverable (RACI). Skip for a one-person "
         "project."),
    Step("I.resources", "Initiate", "Resources", True, _i_resources,
         "Budget (team, services, materials), people (internal, external), materials (tangible, "
         "intangible), and hidden costs: taxes, shipping, fees, licences, installation."),
    Step("I.risks", "Initiate", "Main risks", True, _i_risks,
         "What could go wrong, cause → effect, with probability and impact 1-5 and a response: avoid, "
         "reduce, transfer, accept."),
    Step("I.costbenefit", "Initiate", "Cost-benefit", False, _i_costbenefit,
         "Benefits (value, savings, experience) vs costs (time, one-time, ongoing). ROI = (gains − costs) "
         "/ costs × 100; above 10% is strong. Computed by code."),

    Step("P.method", "Plan", "Method", True, _p_method,
         "Waterfall when requirements are fixed and change is costly; Agile when uncertain and feedback "
         "drives it; Hybrid is common (milestones for the sponsor, iterations inside)."),
    Step("P.breakdown", "Plan", "Breakdown", True, _p_breakdown,
         "Work breakdown: milestones (big checkpoints, each delivering deliverables) → tasks (small, start "
         "with a verb). Detail the next 2-4 weeks; later milestones stay coarse (rolling wave). Mistakes: "
         "too many milestones, a task dressed as a milestone."),
    Step("P.estimates", "Plan", "Estimates and owners", True, _p_estimates,
         "Duration in workdays per task (time from start to finish, waiting included, not only the active "
         "effort), asked with open questions (never \"can you do it in a week?\"): \"how long does this "
         "usually take? what could go wrong?\". One owner each; real capacity after meetings, other work and "
         "leave. Beware the planning fallacy: optimistic estimates are the usual cause of late projects."),
    Step("P.schedule", "Plan", "Schedule", True, _p_schedule,
         "Which task waits for which; the critical path (the longest chain, zero float) sets the shortest "
         "length; one buffer at the end. Dates are computed by pm.schedule, never guessed."),
    Step("P.budget", "Plan", "Budget", True, _p_budget,
         "Itemised budget by line and milestone, real market prices, contingency for known risks, a "
         "5-10% management reserve the sponsor approves. Approved budget = baseline."),
    Step("P.risks", "Plan", "Risk register", True, _p_risks,
         "Identify, analyse, evaluate, treat, monitor. Look at time, budget and scope risks, internal and "
         "external ones, single points of failure (one person or supplier everything depends on), and "
         "opportunities. Every risk: probability × impact, a response (avoid, reduce, transfer, accept: "
         "ignoring a risk is not a response), an owner and a review date."),
    Step("P.comms", "Plan", "Communication plan", True, _p_comms,
         "What, who, when, how: the sponsor and every high-power person get a planned update cadence."),
    Step("P.quality", "Plan", "Quality", True, _p_quality,
         "How each deliverable and milestone will be checked: acceptance criteria with target numbers."),

    Step("P.kickoff", "Plan", "Kick-off meeting", False, _nothing,
         "The formal start of the plan with the team, the stakeholders and the sponsor (from the RACI): "
         "introductions, background, goals and scope (in and out), roles, how you will work together, what "
         "comes next (action items), Q&A with a confidence poll 1-5. The agenda is on the plan page; send "
         "it 1-2 days before and a follow-up with the action items after. Skip for a one-person project."),

    Step("C.work", "Close", "Work closed", True, _c_work,
         "All requested outcomes and tasks, including ones added along the way, are done. Check twice."),
    Step("C.deliverables", "Close", "Deliverables accepted", True, _c_deliverables,
         "The people receiving each deliverable confirm it is acceptable."),
    Step("C.costs", "Close", "Costs settled", True, _c_costs,
         "Invoices paid, contracts and NDAs closed, resources returned."),
    Step("C.results", "Close", "Results against the goals", True, _c_results,
         "Impact: the goals and the success measure against what was really achieved, in numbers (KPIs), "
         "with the schedule and the budget against the baseline (computed). This is what proves the value."),
    Step("C.retro", "Close", "Retrospective", True, _c_retro,
         "No blame. What went well, what to improve, where we got lucky (a risk for future projects), and "
         "actions with an owner."),
    Step("C.signoff", "Close", "Sign-off", True, _nothing,
         "The sponsor's written \"it's done\": the user records it in their words."),
    Step("C.landing", "Close", "Landing check-ins", False, _c_landing,
         "Dated questions after the close that check the success measure really landed."),
]
STEP_BY_KEY = {s.key: s for s in STEPS}


def steps_of(phase: str) -> list[Step]:
    return [s for s in STEPS if s.phase == phase]


def find_step(phase: str, name: str) -> Step | None:
    """A step by key ("I.goals", "goals") or title ("Goals"), within the phase."""
    def norm(x: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", (x or "").lower()).strip()
    n = norm(name)
    for s in steps_of(phase):
        if n in (norm(s.key), norm(s.title), norm(s.key.split(".", 1)[1])):
            return s
    hits = [s for s in steps_of(phase) if n and n in norm(s.title)]
    return hits[0] if len(hits) == 1 else None


def project_phase(project: Item) -> str:
    ph = project.get("Phase")
    return ph if ph in PHASES else "Initiate"


def where(v: View) -> dict[str, Any]:
    """The phase, every step's state, the next step and the gate: computed."""
    return where_for(v, project_phase(v.project))


#: the Decision step that records each phase's approval
GATE_STEP = {"Initiate": "I.gate", "Plan": "P.gate", "Execute": "E.gate", "Close": "C.gate"}


def where_for(v: View, phase: str) -> dict[str, Any]:
    steps = []
    nxt = None
    for s in steps_of(phase):
        missing = s.check(v)
        done = v.validated(s.key)
        if done is not None:
            state = "skipped" if (done.get("Answer") or "").startswith("Skipped") else "validated"
        else:
            state = "ready" if not missing else "missing"
        steps.append({"key": s.key, "title": s.title, "required": s.required, "state": state,
                      "missing": missing})
        if nxt is None and state in ("missing", "ready"):
            nxt = (s, missing, state)
    gate_missing = gate_check(v, phase)
    out: dict[str, Any] = {
        "phase": phase, "agent": AGENT_NAME[phase],
        "steps": steps,
        "gate": {"ready": not gate_missing, "missing": gate_missing,
                 "passes_to": PHASES[PHASES.index(phase) + 1] if phase != "Close" else "Done"},
    }
    if nxt is not None:
        s, missing, state = nxt
        n = [x["key"] for x in steps].index(s.key) + 1
        out["next_step"] = {"key": s.key, "title": s.title, "n": n, "of": len(steps), "required": s.required,
                            "state": state, "missing": missing, "what_the_notes_say": s.card}
    return out


def gate_check(v: View, phase: str) -> list[str]:
    """What still stops the phase's gate (empty = it can be approved)."""
    out = []
    for s in steps_of(phase):
        if s.required and not v.validated(s.key):
            out.append(f"step \"{s.title}\" is not validated by the user yet")
    if phase == "Initiate" and v.sponsor() is None:
        out.append("no sponsor: someone must approve the charter")
    if phase == "Execute":
        bad = [d for d in v.work("Deliverable") if d.get("Status") not in ("Done", "Dropped")]
        if bad:
            out.append(f"deliverables not accepted yet: {_names(bad)}")
        if not v.work("Deliverable"):
            out.append("the project has no deliverables")
    return out


# ---------------------------------------------------------------------------
# Writes that belong to another phase
# ---------------------------------------------------------------------------

#: charter fields: after the charter is approved, a change needs a Change entry
CHARTER_FIELDS = {"Business case", "Goal", "Success measure", "In scope", "Out of scope",
                  "Fixed constraint", "Landing", "Target end"}
#: set by code only
CODE_ONLY = {("Projects", "Phase"), ("Work", "Baseline due"), ("Costs", "Baseline"),
             ("Projects", "Charter page"), ("Projects", "Plan page"), ("Projects", "Status page"),
             ("Projects", "Closeout page"), ("Projects", "Source page")}
_REAL_WORK_STATUS = {"To do", "Doing", "Blocked", "Done"}


def guard(phase: str, db: str, row: Item | None, values: dict[str, Any], *, logs_change: bool) -> str | None:
    """A refusal (str) when this write belongs to another phase, else None."""
    agent = AGENT_NAME[phase]
    for field in values:
        if (db, field) in CODE_ONLY:
            if field == "Phase":
                return ("The phase is changed only by the gate: pm.accept with no step, in the user's words, "
                        "once every step is validated (or pm.reopen to go back).")
            return f"\"{field}\" is written by code (at the gate, or when the page is built). It can't be set."
    kind = values.get("Kind") or (row.get("Kind") if row else None) or "Task"
    status = values.get("Status")
    if phase == "Initiate":
        if db == "Work" and kind in ("Task", "Milestone") and row is None:
            return (f"The project is in Initiation: {kind.lower()}s are planned in the Planning phase, after "
                    "the charter is approved (the course: \"avoid committing to firm dates during "
                    "initiation\"). Record what is handed over as a Deliverable (Kind \"Deliverable\"), or a "
                    "worry as a Risk.")
        if db == "Work" and any(f in values for f in ("Due", "Start", "Estimate")):
            return ("The project is in Initiation: due dates and estimates come in Planning. Only the "
                    "project's Target end (a target, not a firm date) is set now.")
        if db == "Work" and status in _REAL_WORK_STATUS:
            return ("The project is in Initiation: work can't start or finish before the plan is approved. "
                    "Validate the charter steps with pm.accept {step}.")
    if phase == "Plan":
        if db == "Work" and status in ("Doing", "Blocked", "Done"):
            return ("The project is in Planning: work starts after the plan is approved (pm.accept with no "
                    "step, the user's words). Until then, tasks stay \"Proposed\".")
        if db == "Projects" and row is not None and CHARTER_FIELDS & set(values) and not logs_change:
            return ("The charter is approved: changing " + ", ".join(sorted(CHARTER_FIELDS & set(values)))
                    + " is a change to it. Add a Log entry with Type \"Change\" (what changes and why, in the "
                    "user's words) in the same pm.update.")
    if phase == "Execute":
        if db == "Work" and row is None and kind in ("Milestone", "Deliverable") and not logs_change:
            return (f"A new {kind.lower()} during Execution changes the approved scope. Add a Log entry with "
                    "Type \"Change\" (what, why, the impact on time, cost and scope) in the same pm.update.")
        if db == "Work" and row is not None and row.get("Kind") in ("Milestone", "Deliverable") \
                and "Due" in values and row.get("Baseline due") and not logs_change:
            return ("Moving a milestone or deliverable date changes the approved plan (its baseline stays). Add "
                    "a Log entry with Type \"Change\" in the same pm.update.")
        if db == "Costs" and row is not None and "Amount" in values and row.get("Baseline") not in (None, "") \
                and not logs_change:
            return ("Changing a planned amount changes the approved budget. Add a Log entry with Type "
                    "\"Change\" in the same pm.update.")
        if db == "Projects" and row is not None and CHARTER_FIELDS & set(values) and not logs_change:
            return ("That changes the approved charter. Add a Log entry with Type \"Change\" in the same "
                    "pm.update.")
    if phase == "Close":
        if db == "Work" and row is None:
            return ("The project is closing: no new work. A big new wish becomes a new project (the "
                    "\"never-ending project\" trap).")
    del agent
    return None
