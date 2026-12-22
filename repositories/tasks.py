from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.orm import Session
from db.models import TaskRecord, TaskStatus

TERMINAL = {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.DISPATCH_FAILED}

def get_task(session: Session, task_id: UUID, owner_id: str | None = None) -> TaskRecord | None:
    query = select(TaskRecord).where(TaskRecord.id == task_id)
    if owner_id is not None:
        query = query.where(TaskRecord.owner_id == owner_id)
    return session.scalar(query)

def update_status(session: Session, task: TaskRecord, status: TaskStatus, *, error_code: str | None = None, error_message: str | None = None, result: dict[str, Any] | None = None) -> TaskRecord:
    if task.status in TERMINAL:
        return task
    task.status = status
    task.error_code = error_code
    task.error_message = error_message
    if result is not None:
        task.result_data = result
    now = datetime.now(timezone.utc)
    task.updated_at = now
    if status == TaskStatus.RUNNING:
        task.started_at = now
    if status in TERMINAL:
        task.finished_at = now
    session.commit()
    session.refresh(task)
    return task

def update_progress(session: Session, task: TaskRecord, percent: int, message: str | None = None, metadata: dict[str, Any] | None = None) -> TaskRecord:
    if task.status in TERMINAL:
        return task
    if percent < task.progress_percent:
        raise ValueError("Task progress cannot decrease")
    task.progress_percent = min(100, max(0, percent))
    task.progress_message = message
    task.progress_metadata = metadata or {}
    task.updated_at = datetime.now(timezone.utc)
    session.commit()
    session.refresh(task)
    return task
