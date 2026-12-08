from dataclasses import dataclass
from threading import Lock
from uuid import uuid4


class BudgetExhausted(Exception):
    """The chat has no remaining tool calls."""


@dataclass
class ChatSession:
    remaining: int
    shipment_id: str | None = None


class ChatSessions:
    def __init__(self, limit: int = 10) -> None:
        if limit < 1:
            raise ValueError("session tool limit must be positive")
        self._limit = limit
        self._sessions: dict[str, ChatSession] = {}
        self._lock = Lock()

    def create(self) -> str:
        with self._lock:
            session_id = uuid4().hex
            self._sessions[session_id] = ChatSession(self._limit)
        return session_id

    def remaining(self, session_id: str) -> int:
        with self._lock:
            return self._sessions[session_id].remaining

    def active_shipment(self, session_id: str) -> str | None:
        with self._lock:
            return self._sessions[session_id].shipment_id

    def select_shipment(self, session_id: str, shipment_id: str) -> None:
        with self._lock:
            self._sessions[session_id].shipment_id = shipment_id

    def reserve(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions[session_id]
            if session.remaining == 0:
                raise BudgetExhausted
            session.remaining -= 1
