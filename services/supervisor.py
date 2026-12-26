"""The root cause agent, and the supervisor that puts all agents to work on an alert.

The supervisor decides after each agent who comes next. If one agent fails, the others still
report. All decisions are rules, see services/agents.py.
"""

from collections import Counter
from collections.abc import Callable
from functools import cached_property
from typing import Any, TypedDict

from sqlalchemy.exc import SQLAlchemyError

from services.agents import CAUSES, InvestigationAgent, KnowledgeAgent, amount, exception, run
from services.demo_client import DemoUnavailable
from services.inference import MEASUREMENTS, cause_of, number
from services.logs import logger
from services.remediation import Remediations

# Share of the logs that have to agree on a cause before it is named.
MAJORITY = 0.6
# Measurements vary with the load of the computer. If the rule gives another cause after such a
# change, the answer was a close call.
VARIATION = (("cpu_ms", 2), ("cpu_ms", 0.5), ("database_ms", 1.25), ("database_ms", 0.8))


def neighbours(log: dict) -> set[str]:
    """Other causes that slightly different measurements would have given."""
    values = {name: number(log["attributes"], name) for name in MEASUREMENTS}
    if log["symptom"] == "errors" or None in values.values():
        return set()
    changed = (values | {name: values[name] * factor} for name, factor in VARIATION)
    return {cause_of(False, "", other) for other in changed} - {log["cause"]}


class RootCauseAgent:
    """Weighs the findings: which cause fits, how sure is that, and what speaks against it?

    The model that runs for observation is quoted, but it changes neither cause nor confidence.
    """

    name = "root cause"

    def run(self, alert: dict, problems: list[dict], facts: dict) -> dict:
        service = alert["service"]
        causes = Counter(log["cause"] for log in problems if log["cause"])
        if not causes:
            why = "The logs lack the measurements" if problems else "There are no logs left"
            return {
                "cause": None,
                "service": service,
                "confidence": "none",
                "statement": f"The cause of the problem in {service} could not be determined.",
                "support": [],
                "against": [f"{why} that would show a cause."],
            }
        count = max(causes.values())
        tied = [name for name, n in causes.items() if n == count]
        # The newest log decides between causes with equally many logs.
        cause = next(log["cause"] for log in reversed(problems) if log["cause"] in tied)
        rest = [name for name, _ in causes.most_common() if name != cause]
        share = count / len(problems)
        support, against = [], []
        agreeing = f"{count} of {amount(len(problems), 'log')}"
        (support if share >= MAJORITY else against).append(
            f"{agreeing} {'points' if count == 1 else 'point'} to this cause."
        )
        if rest:
            against.append(f"Other logs point to {listed(rest)}.")
        near = [neighbours(log) for log in problems if log["cause"] == cause]
        if all(near):
            against.append(
                "The measurements are close to the limit. Slightly different ones would point to "
                f"{listed(sorted(set().union(*near)))}."
            )
        if facts.get("normal_before"):
            support.append("The service worked normally in the 10 minutes before.")
        else:
            against.append("There is no normal work shortly before to compare with.")
        names = {name for log in problems if log["cause"] == cause and (name := exception(log))}
        if names:
            support.append(f"The logs name the error: {', '.join(sorted(names))}.")
        # Work is logged when it ends, so the first one that failed in a request was called last.
        origin = facts.get("failed_first") or service
        if origin != service:
            support.append(f"In the same request, {origin} went wrong before {service}.")
        elif facts.get("shared"):
            against.append(
                f"{', '.join(facts['shared'])} had the same problem at that time, so the origin "
                "may be something they share."
            )
        seen = alert.get("observed_cause")
        if seen and seen not in ("unknown", cause):
            against.append(f"The observed model suggests {CAUSES.get(seen, (seen,))[0]}.")
        if share < MAJORITY:
            confidence = "low"
        else:
            confidence = "high" if not against else "medium"
        text = f"The most likely cause is {CAUSES[cause][0]} in {service}."
        if len(tied) > 1:
            names = " and ".join(CAUSES[name][0] for name in tied)
            text = f"The logs of {service} point equally to {names}."
        if origin != service:
            text = f"The problem in {service} probably began in {origin}."
        return {
            "cause": cause,
            "service": origin,
            "confidence": confidence,
            "statement": text,
            "support": support,
            "against": against,
        }


class RemediationAgent:
    """Proposes a predefined action. It cannot run one: that takes a person's approval."""

    name = "remediation"

    def __init__(self, remediations: Remediations):
        self.remediations = remediations

    def run(self, tenant: str, alert: dict, root: dict, user: str) -> dict | None:
        return self.remediations.propose(tenant, alert, root["cause"], root["confidence"], user)


class Case(TypedDict):
    tenant: str
    alert: dict
    user: str
    next: str | None
    done: list[str]
    failed: list[str]
    problems: list[dict]
    facts: dict
    findings: list[dict]
    root: dict | None
    advice: dict
    remediation: int | None
    steps: list[dict]


class Supervisor:
    def __init__(
        self,
        investigator: InvestigationAgent,
        librarian: KnowledgeAgent,
        remediator: RemediationAgent,
    ):
        self.investigator = investigator
        self.analyst = RootCauseAgent()
        self.librarian = librarian
        self.remediator = remediator
        self.agents: dict[str, Callable[[Case], dict]] = {
            investigator.name: self.investigate,
            self.analyst.name: self.explain,
            librarian.name: self.consult,
            remediator.name: self.propose,
        }

    @cached_property
    def graph(self) -> Any:
        from langgraph.graph import END, START, StateGraph

        graph = StateGraph(Case)
        graph.add_node("supervisor", self.decide)
        graph.add_edge(START, "supervisor")
        for name, work in self.agents.items():
            graph.add_node(name, self.guarded(name, work))
            graph.add_edge(name, "supervisor")
        graph.add_conditional_edges("supervisor", lambda s: s["next"] or END, [*self.agents, END])
        return graph.compile()

    def run(self, tenant: str, alert: dict, user: str) -> Case:
        start: Case = {
            "tenant": tenant,
            "alert": alert,
            "user": user,
            "next": None,
            "done": [],
            "failed": [],
            "problems": [],
            "facts": {},
            "findings": [],
            "root": None,
            "advice": {"advice": [], "questions": [], "methods": []},
            "remediation": None,
            "steps": [],
        }
        return run(self.graph, start)

    def decide(self, state: Case) -> dict:
        """Who comes next, given what is known so far."""
        order = [self.investigator.name]
        if self.investigator.name not in state["failed"]:
            order.append(self.analyst.name)
        order.append(self.librarian.name)
        root = state["root"]
        # Without a cause there is no reason to change anything.
        if root and root["confidence"] in ("high", "medium") and not state["alert"]["resolved"]:
            order.append(self.remediator.name)
        return {"next": next((name for name in order if name not in state["done"]), None)}

    def guarded(self, name: str, work: Callable[[Case], dict]):
        def node(state: Case) -> dict:
            done = {"done": [*state["done"], name]}
            try:
                return done | work(state)
            except SQLAlchemyError:
                # Without the database there is no report. The API answers 503.
                raise
            except Exception as exc:
                reason = type(exc).__name__
                logger.warning("agent failed", extra={"fields": {"agent": name, "error": reason}})
                step = {"agent": name, "action": "failed"}
                return done | {
                    "failed": [*state["failed"], name],
                    "steps": [*state["steps"], step],
                }

        return node

    def investigate(self, state: Case) -> dict:
        found = self.investigator.run(state["tenant"], state["alert"])
        return {
            **{name: found[name] for name in ("problems", "facts", "findings")},
            "steps": [*state["steps"], *found["steps"]],
        }

    def explain(self, state: Case) -> dict:
        root = self.analyst.run(state["alert"], state["problems"], state["facts"])
        return {"root": root, "steps": [*state["steps"], step(self.analyst.name, "weigh")]}

    def consult(self, state: Case) -> dict:
        root = state["root"]
        cause = (root and root["cause"]) or state["alert"]["cause"]
        errors = [name for log in state["problems"] if (name := exception(log))]
        found = self.librarian.run(state["tenant"], cause, errors[-1] if errors else None)
        return {
            "advice": {name: found[name] for name in ("advice", "questions", "methods")},
            "steps": [*state["steps"], *found["steps"]],
        }

    def propose(self, state: Case) -> dict:
        try:
            proposal = self.remediator.run(
                state["tenant"], state["alert"], state["root"], state["user"]
            )
        except DemoUnavailable:
            proposal = None
        action = "propose" if proposal else "nothing to propose"
        return {
            "remediation": proposal["id"] if proposal else None,
            "steps": [*state["steps"], step(self.remediator.name, action)],
        }


def listed(causes: list[str]) -> str:
    return ", ".join(CAUSES[name][0] for name in causes)


def step(agent: str, action: str) -> dict:
    return {"agent": agent, "action": action}
