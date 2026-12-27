"""Safe structured lifecycle logs for every Celery task."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from celery.signals import task_failure, task_postrun, task_prerun, task_retry


logger = logging.getLogger("worker.task_events")


def log_event(event: str, task_id: str | None, task_name: str | None, attempt: int | None = None, error_type: str | None = None, state: str | None = None) -> None:
    record = {
        "event": event,
        "task_id": task_id,
        "task_name": task_name,
        "attempt": attempt,
        "at": datetime.now(timezone.utc).isoformat(),
    }
    if error_type:
        record["error_type"] = error_type
    if state:
        record["state"] = state
    logger.info(json.dumps(record, separators=(",", ":")))


@task_prerun.connect
def log_task_start(task_id=None, task=None, **kwargs):
    log_event("started", task_id, getattr(task, "name", None), (getattr(getattr(task, "request", None), "retries", 0) or 0) + 1)


@task_postrun.connect
def log_task_end(task_id=None, task=None, state=None, **kwargs):
    log_event("finished", task_id, getattr(task, "name", None), (getattr(getattr(task, "request", None), "retries", 0) or 0) + 1, state=state)


@task_retry.connect
def log_task_retry(request=None, reason=None, **kwargs):
    log_event("retry", getattr(request, "id", None), getattr(request, "task", None), (getattr(request, "retries", 0) or 0) + 1, type(reason).__name__ if reason else None)


@task_failure.connect
def log_task_failure(task_id=None, sender=None, exception=None, **kwargs):
    log_event("failed", task_id, getattr(sender, "name", None), (getattr(getattr(sender, "request", None), "retries", 0) or 0) + 1, type(exception).__name__ if exception else None)
