"""Who is making the change now: for columns such as folders.createdBy, written far below the route that checked the caller.
Empty outside a request (start-up, the scheduler)."""
from __future__ import annotations

from contextvars import ContextVar

_WHO: ContextVar[str] = ContextVar("who", default="")


def note(name: str) -> None:
    _WHO.set(str(name or "")[:128])


def now() -> str | None:
    return _WHO.get() or None
