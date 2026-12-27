from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable


class TaskCancelled(Exception):
    """Raised when a running task reaches a cooperative cancellation checkpoint."""

@dataclass
class TaskContext:
    task_id: str
    actor_id: str
    actor_username: str
    report_progress: Callable[[int, str | None, dict[str, Any] | None], None]
    is_cancelled: Callable[[], bool]
    record_event: Callable[[str, dict[str, Any] | None], None]
