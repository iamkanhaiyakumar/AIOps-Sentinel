"""The log entry format shared by HTTP ingestion and the Kafka topic."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

Service = Literal["Payments", "Authentication", "Users"]
Level = Literal["debug", "info", "warning", "error", "critical"]
TraceId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


Attributes = Annotated[
    dict[
        Annotated[str, Field(max_length=64)],
        bool
        | int
        | Annotated[float, Field(allow_inf_nan=False)]
        | Annotated[str, Field(max_length=500)]
        | None,
    ],
    Field(max_length=20),
]


class LogEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    workspace: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    service: Service
    level: Level
    message: str = Field(min_length=1, max_length=2000)
    time: AwareDatetime
    trace_id: TraceId | None = None
    attributes: Attributes = {}

    @field_validator("message")
    @classmethod
    def printable(cls, value: str) -> str:
        # PostgreSQL text cannot hold NUL.
        return value.replace("\x00", "\ufffd")

    def row(self) -> dict:
        """The form LogStore.add expects."""
        return {
            "id": self.id,
            "tenant": self.workspace,
            "service": self.service,
            "level": self.level,
            "message": self.message,
            "trace": self.trace_id,
            "attributes": self.attributes,
            "at": round(self.time.timestamp() * 1000),
        }
