"""Two agents that look into an alert: one reads the logs, the other the documents.

services/supervisor.py puts them to work, together with the agents for cause and remediation.

Both are graphs of small steps (LangGraph). After each step an agent decides from what it has
found what to do next. The decisions are rules, no language model is used, and nothing leaves the
server. The agents only read. Texts from logs are shown as evidence but never decide what an agent
does, and they are never part of a question to the documents, except for the name of an exception.
"""

import re
from collections import Counter
from collections.abc import Callable
from functools import cached_property
from statistics import median
from typing import Any, TypedDict

from services.inference import MEASUREMENTS, Analyst, number
from services.knowledge import Knowledge
from services.log_store import LogStore

BEFORE_MS = 10 * 60 * 1000
# Problems of other services this close to the alert may have the same origin.
NEAR_MS = 60 * 1000
EVIDENCE = 3
ADVICE = 6
# Each agent has only a few steps. The limit is a safety net against a mistake in the rules.
STEPS = 25
EXCEPTION = re.compile(r"[A-Z][A-Za-z]{2,60}")

# How each cause reads in a question, and in other words if the first finds nothing.
CAUSES = {
    "latency": ("slow responses", "requests that wait and take too long"),
    "cpu": ("high CPU use", "a busy processor"),
    "memory": ("high memory use", "a memory leak"),
    "database": ("a slow database", "slow queries"),
    "connection": ("a connection failure", "a dependency that cannot be reached"),
    "error": ("application errors", "requests that fail with an exception"),
}
UNKNOWN = ("an alert without a known cause", "a problem in a service")
QUESTIONS = ("What should I check for {}?", "How do I fix {}?")


class Investigation(TypedDict):
    tenant: str
    alert: dict
    end: int
    done: list[str]
    next: str | None
    problems: list[dict]
    # What the root cause agent needs from the findings, in a form that is not text.
    facts: dict
    findings: list[dict]
    steps: list[dict]


class Consultation(TypedDict):
    tenant: str
    cause: str | None
    error: str | None
    wording: int
    questions: list[str]
    advice: list[dict]
    methods: list[str]
    steps: list[dict]


def amount(count: int, thing: str) -> str:
    return f"{count} {thing}" + ("" if count == 1 else "s")


def evidence(logs: list[dict]) -> list[dict]:
    """A few logs that show a finding. Copied, because old logs are deleted."""
    names = ("seq", "service", "level", "message", "trace", "at")
    return [{name: log.get(name) for name in names} for log in logs[:EVIDENCE]]


def middle(logs: list[dict]) -> dict[str, float]:
    """The median of every measurement that the logs contain."""
    found = {}
    for name in MEASUREMENTS:
        values = [v for log in logs if (v := number(log["attributes"], name)) is not None]
        if values:
            found[name] = round(median(values), 1)
    return found


class InvestigationAgent:
    """Finds out from the logs what happened. It names no root cause of its own."""

    name = "investigation"

    def __init__(self, logs: LogStore, analyst: Analyst):
        self.logs = logs
        self.analyst = analyst
        self.checks: dict[str, Callable[[Investigation], dict]] = {
            "problem": self.problem,
            "errors": self.errors,
            "time": self.time,
            "trace": self.trace,
            "others": self.others,
        }

    @cached_property
    def graph(self) -> Any:
        from langgraph.graph import END, START, StateGraph

        graph = StateGraph(Investigation)
        graph.add_node("decide", self.decide)
        graph.add_edge(START, "decide")
        for name, check in self.checks.items():
            graph.add_node(name, self.step(name, check))
            graph.add_edge(name, "decide")
        graph.add_conditional_edges("decide", lambda s: s["next"] or END, [*self.checks, END])
        return graph.compile()

    def run(self, tenant: str, alert: dict) -> Investigation:
        start: Investigation = {
            "tenant": tenant,
            "alert": alert,
            "end": alert["resolved"] or alert["last_at"],
            "done": [],
            "next": None,
            "problems": [],
            "facts": {},
            "findings": [],
            "steps": [],
        }
        return run(self.graph, start)

    def decide(self, state: Investigation) -> dict:
        """What is worth checking next, given what is known so far."""
        problems = state["problems"]
        if "problem" not in state["done"]:
            return {"next": "problem"}
        wanted = []
        if problems:
            wanted.append("errors" if state["alert"]["symptom"] == "errors" else "time")
            if any(log["trace"] for log in problems):
                wanted.append("trace")
            wanted.append("others")
        return {"next": next((name for name in wanted if name not in state["done"]), None)}

    def step(self, name: str, check: Callable[[Investigation], dict]):
        def node(state: Investigation) -> dict:
            found = check(state)
            finding = {"check": name, "text": found["text"], "logs": evidence(found["logs"])}
            return {
                "done": [*state["done"], name],
                "problems": found.get("problems", state["problems"]),
                "facts": state["facts"] | found.get("facts", {}),
                "findings": [*state["findings"], finding],
                "steps": [*state["steps"], {"agent": self.name, "action": name}],
            }

        return node

    def _judged(self, logs: list[dict]) -> list[dict]:
        """The logs that show a problem, with its symptom and cause."""
        found = []
        for log in logs:
            verdict = self.analyst.judge(log["level"], log["message"], log["attributes"])
            if verdict.symptom:
                found.append(log | {"symptom": verdict.symptom, "cause": verdict.cause})
        return found

    def problem(self, state: Investigation) -> dict:
        """Which logs belong to the alert, and do they agree on the cause?"""
        alert = state["alert"]
        service = alert["service"]
        seen = self.logs.between(state["tenant"], service, alert["first_at"] - 1, state["end"])
        problems = [
            log | {"service": service}
            for log in self._judged(seen)
            if log["symptom"] == alert["symptom"]
        ]
        if not problems:
            text = "The logs of this alert are no longer stored, so there is nothing to check."
            return {"text": text, "logs": [], "problems": []}
        problems.reverse()
        causes = Counter(log["cause"] for log in problems if log["cause"])
        verb = "shows" if len(problems) == 1 else "show"
        text = f"{amount(len(problems), 'log')} of {service} {verb} the problem"
        seconds = (problems[-1]["at"] - problems[0]["at"]) / 1000
        text += f", over {seconds:.0f} seconds." if seconds >= 1 else "."
        if len(causes) > 1:
            shares = ", ".join(f"{cause} {n}" for cause, n in causes.most_common())
            text += f" They point to different causes: {shares}."
        elif causes and len(problems) > 1:
            text += " All with a known cause point to the same one."
        facts = {"normal_before": len(self._before(state))}
        return {"text": text, "logs": problems, "problems": problems, "facts": facts}

    def errors(self, state: Investigation) -> dict:
        """Which errors were logged?"""
        names = Counter(name for log in state["problems"] if (name := exception(log)))
        before = self._before(state)
        text = "The logs do not name the error."
        if names:
            listed = ", ".join(f"{name} ({n})" for name, n in names.most_common(3))
            text = f"Logged errors: {listed}."
        text += (
            f" In the 10 minutes before, {amount(len(before), 'log')} reported normal work."
            if before
            else " There are no logs of normal work in the 10 minutes before."
        )
        return {"text": text, "logs": state["problems"]}

    def time(self, state: Investigation) -> dict:
        """What was the time spent on, compared with normal work before?"""
        slow = max(state["problems"], key=lambda g: number(g["attributes"], "duration_ms") or 0)
        during, before = middle(state["problems"]), middle(self._before(state))
        total = during.get("duration_ms")
        if total is None:
            return {"text": "The logs have no durations.", "logs": [slow]}
        text = f"Work took {total:g} ms (median)"
        if "duration_ms" in before:
            text += f", compared with {before['duration_ms']:g} ms before"
        text += "."
        if "cpu_ms" in during and "database_ms" in during:
            cpu, database = during["cpu_ms"], during["database_ms"]
            waiting = max(total - cpu - database, 0)
            text += (
                f" Of this, {cpu:g} ms were calculation, {database:g} ms database"
                f" and {waiting:g} ms waiting for something else."
            )
        if during.get("memory_mb", 0) > before.get("memory_mb", 0):
            text += f" It held {during['memory_mb']:g} MB of extra memory."
        return {"text": text, "logs": [slow]}

    def trace(self, state: Investigation) -> dict:
        """What else happened in the same request?"""
        log = next(log for log in reversed(state["problems"]) if log["trace"])
        found = self.logs.search(state["tenant"], trace=log["trace"])["logs"]
        others = [entry for entry in found if entry["seq"] != log["seq"]]
        if not others:
            return {"text": "No other log belongs to the latest failing request.", "logs": [log]}
        services = sorted({entry["service"] for entry in others} - {log["service"]})
        text = f"{amount(len(others), 'other log')} belong to the same request"
        text += f", from {', '.join(services)}." if services else ", all from this service."
        bad = [entry for entry in self._judged(others) if entry["service"] != log["service"]]
        if bad:
            names = ", ".join(sorted({entry["service"] for entry in bad}))
            text += f" It also went wrong in {names}."
        first = min([*bad, log], key=lambda entry: (entry["at"], entry["seq"]))
        facts = {"failed_first": first["service"]}
        return {"text": text, "logs": bad or others, "facts": facts}

    def others(self, state: Investigation) -> dict:
        """Did other services have problems at the same time? Then the origin may be shared."""
        alert = state["alert"]
        seen = [
            log
            for log in self.logs.during(
                state["tenant"], alert["first_at"] - NEAR_MS, state["end"] + NEAR_MS
            )
            if log["service"] != alert["service"]
        ]
        if not seen:
            return {"text": "Other services logged nothing at that time.", "logs": []}
        bad = self._judged(seen)
        if not bad:
            names = ", ".join(sorted({log["service"] for log in seen}))
            return {"text": f"No problem at that time in {names}.", "logs": []}
        names = ", ".join(f"{name} ({n})" for name, n in Counter(b["service"] for b in bad).items())
        text = f"Other services had problems too: {names}."
        same = [log for log in bad if log["cause"] and log["cause"] == alert["cause"]]
        if same:
            text += " Some have the same likely cause, so the origin may be something they share."
        else:
            text += " Their likely causes are different."
        facts = {"shared": sorted({log["service"] for log in same})}
        return {"text": text, "logs": same or bad, "facts": facts}

    def _before(self, state: Investigation) -> list[dict]:
        first, service = state["alert"]["first_at"], state["alert"]["service"]
        seen = self.logs.between(state["tenant"], service, first - BEFORE_MS, first - 1)
        return [log for log in seen if self.analyst.healthy(log["level"], log["attributes"])]


def exception(log: dict) -> str | None:
    """The name of the logged exception. Anything that is not a plain name is ignored."""
    name = log["attributes"].get("error")
    return name if isinstance(name, str) and EXCEPTION.fullmatch(name) else None


class KnowledgeAgent:
    """Finds what the documents of the workspace say about a cause, with sources.

    If nothing fits, it asks once more in other words, and then says that it found nothing.
    """

    name = "knowledge"

    def __init__(self, knowledge: Knowledge):
        self.knowledge = knowledge

    @cached_property
    def graph(self) -> Any:
        from langgraph.graph import END, START, StateGraph

        graph = StateGraph(Consultation)
        graph.add_node("search", self.search)
        graph.add_node("rephrase", self.rephrase)
        graph.add_edge(START, "search")
        graph.add_conditional_edges(
            "search",
            lambda s: END if s["advice"] or s["wording"] else "rephrase",
            ["rephrase", END],
        )
        graph.add_edge("rephrase", "search")
        return graph.compile()

    def run(self, tenant: str, cause: str | None, error: str | None) -> Consultation:
        start: Consultation = {
            "tenant": tenant,
            "cause": cause,
            "error": error,
            "wording": 0,
            "questions": [],
            "advice": [],
            "methods": [],
            "steps": [],
        }
        return run(self.graph, start)

    def rephrase(self, state: Consultation) -> dict:
        return {
            "wording": state["wording"] + 1,
            "steps": [*state["steps"], {"agent": self.name, "action": "rephrase"}],
        }

    def search(self, state: Consultation) -> dict:
        subject = CAUSES.get(state["cause"] or "", UNKNOWN)[state["wording"]]
        if state["error"] and not state["wording"]:
            subject += f" ({state['error']})"
        questions = [question.format(subject) for question in QUESTIONS]
        advice: dict[tuple, dict] = {}
        methods: list[str] = []
        for question in questions:
            found = self.knowledge.search(state["tenant"], question)
            methods = found["methods"]
            for quote in found["answer"]:
                passage = found["passages"][quote["source"] - 1]
                source = {
                    k: passage[k] for k in ("document", "title", "version", "heading", "page")
                }
                advice.setdefault(
                    (source["document"], quote["text"]), {"text": quote["text"], "source": source}
                )
        return {
            "questions": [*state["questions"], *questions],
            "advice": list(advice.values())[:ADVICE],
            "methods": methods,
            "steps": [*state["steps"], {"agent": self.name, "action": "search"}],
        }


def run(graph: Any, start: Any) -> Any:
    # LangGraph can send its steps to LangSmith if an environment variable is set. Never here:
    # they contain logs and documents.
    from langsmith import tracing_context

    with tracing_context(enabled=False):
        return graph.invoke(start, {"recursion_limit": STEPS})
