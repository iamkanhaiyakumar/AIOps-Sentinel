"""Numbers about each service, calculated from the logs of one workspace.

Prometheus measures the processes for all workspaces together, so it must not be shown to one of
them. Logs belong to a workspace and carry the duration of every unit of work.
"""

import math
import statistics
import time
from collections import Counter, defaultdict

from services.inference import FAILED, Analyst, number
from services.log_store import LogStore
from services.monitor import SERVICES

BUCKETS = 30


def period(minutes: int, now: int) -> tuple[int, int]:
    """Start and step in milliseconds. Steps begin at round times, so that bars do not move."""
    step = minutes * 60_000 // BUCKETS
    end = (now // step + 1) * step
    return end - BUCKETS * step, step


def percentile(values: list[float], share: float) -> int | None:
    """The smallest value that at least this share of all values does not exceed."""
    if not values:
        return None
    return round(sorted(values)[max(math.ceil(share * len(values)) - 1, 0)])


def summary(work: list[dict], threshold: int) -> dict:
    durations = [log["duration"] for log in work]
    return {
        "count": len(work),
        "failed": sum(log["failed"] for log in work),
        "slow": sum(not log["failed"] and log["duration"] >= threshold for log in work),
        "p50": percentile(durations, 0.5),
        "p95": percentile(durations, 0.95),
    }


class Metrics:
    def __init__(self, logs: LogStore, analyst: Analyst):
        self.logs = logs
        self.analyst = analyst

    def _work(self, tenant: str, start: int, end: int) -> dict[str, list[dict]]:
        """Finished work per service, oldest first. A log without a duration is not work."""
        found: dict[str, list[dict]] = {name: [] for name in SERVICES}
        for log in self.logs.window(tenant, start, end):
            duration = number(log["attributes"], "duration_ms")
            if duration is not None and log["service"] in found:
                extra = {"duration": duration, "failed": log["level"] in FAILED}
                found[log["service"]].append(log | extra)
        return found

    def _state(self, work: list[dict]) -> tuple[str, str | None]:
        """The state after the latest work, and the likely cause of a problem."""
        if not work:
            return "unknown", None
        last = work[-1]
        verdict = self.analyst.judge(last["level"], last["message"], last["attributes"])
        return ("problem" if verdict.symptom else "healthy"), verdict.cause

    def series(self, tenant: str, minutes: int, now: int | None = None) -> dict:
        start, step = period(minutes, round(time.time() * 1000) if now is None else now)
        services = []
        for name, work in self._work(tenant, start, start + BUCKETS * step).items():
            places = defaultdict(list)
            for log in work:
                places[(log["at"] - start) // step].append(log)
            points = [
                {"at": start + place * step, **summary(places[place], self.analyst.threshold)}
                for place in range(BUCKETS)
            ]
            services.append(
                {
                    "name": name,
                    "state": self._state(work)[0],
                    **summary(work, self.analyst.threshold),
                    "points": points,
                }
            )
        return {
            "start": start,
            "step": step,
            "threshold": self.analyst.threshold,
            "complete": self.logs.reaches(tenant, start),
            "services": services,
        }

    def connections(self, tenant: str, minutes: int, now: int | None = None) -> dict:
        """What each service was seen to depend on. Only what logs show, not a full inventory."""
        end = round(time.time() * 1000) if now is None else now
        found = self._work(tenant, end - minutes * 60_000, end + 1)
        services, edges = [], []
        traces: dict[str, set[str]] = defaultdict(set)
        for name, work in found.items():
            state, cause = self._state(work)
            services.append({"name": name, "state": state, **summary(work, self.analyst.threshold)})
            queries, refused = [], 0
            for log in work:
                if log["trace"]:
                    traces[log["trace"]].add(name)
                if spent := number(log["attributes"], "database_ms"):
                    queries.append(spent)
                verdict = self.analyst.judge(log["level"], log["message"], log["attributes"])
                refused += verdict.cause == "connection"
            if queries:
                edges.append(
                    {
                        "source": name,
                        "target": "Database",
                        "count": len(queries),
                        "median_ms": round(statistics.median(queries)),
                        "state": "problem" if cause == "database" else "healthy",
                    }
                )
            if refused:
                edges.append(
                    {
                        "source": name,
                        "target": "Unknown dependency",
                        "count": refused,
                        "median_ms": None,
                        "state": "problem" if cause == "connection" else "healthy",
                    }
                )
        shared: Counter[tuple[str, str]] = Counter()
        for names in traces.values():
            members = sorted(names)
            shared.update((a, b) for i, a in enumerate(members) for b in members[i + 1 :])
        return {
            "services": services,
            "edges": edges,
            "shared": [
                {"services": list(pair), "count": count} for pair, count in sorted(shared.items())
            ],
        }
