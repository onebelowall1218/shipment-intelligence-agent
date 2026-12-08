from threading import Lock
from uuid import uuid4


class BudgetExhausted(Exception):
    """The chat has no remaining tool calls."""


class SessionBudgets:
    def __init__(self, limit: int = 10) -> None:
        if limit < 1:
            raise ValueError("session tool limit must be positive")
        self._limit = limit
        self._remaining = {}
        self._lock = Lock()

    def create(self) -> str:
        with self._lock:
            session_id = uuid4().hex
            self._remaining[session_id] = self._limit
        return session_id

    def remaining(self, session_id: str) -> int:
        with self._lock:
            return self._remaining[session_id]

    def reserve(self, session_id: str) -> None:
        with self._lock:
            if self._remaining[session_id] == 0:
                raise BudgetExhausted
            self._remaining[session_id] -= 1
