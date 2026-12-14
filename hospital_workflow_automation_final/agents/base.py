from typing import Protocol

from core.events import AgentResult, Event


class Agent(Protocol):
    name: str
    accepted_events: frozenset[str]

    def handle(self, event: Event, context: dict) -> AgentResult:
        """Return effects; never commit SQL, call external APIs or start a worker.

        Raise AgentError for a known failure. Worker atomically applies supported
        state changes, output events, action and audit log. Context is a snapshot.
        """
        ...
