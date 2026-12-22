from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable

@dataclass
class TaskContext:
    task_id: str
    actor_id: str
    actor_username: str
    report_progress: Callable[[int, str | None, dict[str, Any] | None], None]
    is_cancelled: Callable[[], bool]
