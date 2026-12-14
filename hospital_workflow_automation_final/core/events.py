"""Version-one event contract. Timestamps are timezone-aware ISO 8601."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID, uuid4


def utcnow():
    return datetime.now(UTC).isoformat()


class EventStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True)
class Event:
    event_id: str
    patient_id: str
    encounter_id: str
    event_type: str
    source_agent: str
    occurred_at: str
    received_at: str
    correlation_id: str
    payload: dict
    processing_status: EventStatus = EventStatus.PENDING
    retry_count: int = 0
    causation_id: str | None = None

    def __post_init__(self):
        for value in (self.event_id, self.correlation_id):
            UUID(value)
        if self.causation_id is not None:
            UUID(self.causation_id)
        for value in (self.patient_id, self.encounter_id, self.event_type, self.source_agent):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Event identifiers and type must be nonempty strings")
        for value in (self.occurred_at, self.received_at):
            if datetime.fromisoformat(value).utcoffset() is None:
                raise ValueError("Event timestamps require a timezone")
        if not isinstance(self.payload, dict):
            raise TypeError("Payload must be a JSON object")
        json.dumps(self.payload, allow_nan=False)
        EventStatus(self.processing_status)
        if type(self.retry_count) is not int or self.retry_count < 0:
            raise ValueError("retry_count must be a nonnegative integer")

    @classmethod
    def new(
        cls, patient_id, encounter_id, event_type, source_agent, payload, event_id=None, correlation_id=None
    ):
        identity = event_id or str(uuid4())
        now = utcnow()
        return cls(
            identity,
            patient_id,
            encounter_id,
            event_type,
            source_agent,
            now,
            now,
            correlation_id or identity,
            payload,
        )


@dataclass(frozen=True)
class StateChange:
    entity: str
    entity_id: str
    field: str
    previous: str
    value: str


@dataclass(frozen=True)
class AgentResult:
    action: str
    reason: str
    state_changes: tuple[StateChange, ...] = ()
    output_events: tuple[Event, ...] = ()
    logs: tuple[str, ...] = field(default_factory=tuple)
    records: tuple[dict, ...] = ()


class AgentError(Exception):
    """A handled failure; safe details are persisted, never treated as success."""
