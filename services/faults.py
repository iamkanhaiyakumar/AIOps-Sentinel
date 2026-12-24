"""The faults the simulator can inject. Shared by the API and the demo services."""

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, StrictBool

Fault = Literal["latency", "cpu", "memory", "database", "connection", "error"]
FAULTS: tuple[str, ...] = get_args(Fault)

# How long one unit of work takes in milliseconds. All are above the highest incident threshold.
SLOW_FAULTS = {"latency": 1820, "cpu": 1700, "memory": 1600, "database": 1900}
# These make work fail instead of slowing it down.
FAILING_FAULTS = ("connection", "error")


class FaultChange(BaseModel):
    """`true` means the original latency fault and `false` means healthy."""

    model_config = ConfigDict(extra="forbid")
    fault: StrictBool | Fault

    @property
    def kind(self) -> str | None:
        if isinstance(self.fault, bool):
            return "latency" if self.fault else None
        return self.fault
