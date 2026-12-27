from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
from uuid import UUID
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from db.models import TaskLog, TaskRecord, TaskStatus

TERMINAL = {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.DISPATCH_FAILED}

def get_task(session: Session, task_id: UUID, owner_id: str | None = None) -> TaskRecord | None:
    query = select(TaskRecord).where(TaskRecord.id == task_id)
    if owner_id is not None:
        query = query.where(TaskRecord.owner_id == owner_id)
    return session.scalar(query)


def add_task_log(session: Session, task: TaskRecord, event: str, details: dict[str, Any] | None = None) -> None:
    session.add(TaskLog(
        task_id=task.id,
        attempt=task.attempt_count or 0,
        event=event,
        details=details or {},
    ))


def list_task_logs(session: Session, task_id: UUID) -> list[TaskLog]:
    return list(session.scalars(
        select(TaskLog).where(TaskLog.task_id == task_id).order_by(TaskLog.id)
    ))


def claim_task(session: Session, task_id: UUID) -> TaskRecord | None:
    claimed = session.execute(
        update(TaskRecord)
        .where(TaskRecord.id == task_id, TaskRecord.status == TaskStatus.QUEUED)
        .values(
            status=TaskStatus.RUNNING,
            started_at=datetime.now(timezone.utc),
            attempt_count=TaskRecord.attempt_count + 1,
        )
        .returning(TaskRecord.id, TaskRecord.attempt_count)
    ).one_or_none()
    if claimed is not None:
        session.add(TaskLog(task_id=claimed.id, attempt=claimed.attempt_count, event="started", details={}))
    session.commit()
    if claimed is None:
        return None
    return get_task(session, claimed.id)

def update_status(session: Session, task: TaskRecord, status: TaskStatus, *, error_code: str | None = None, error_message: str | None = None, error_type: str | None = None, error_http_status: int | None = None, retryable: bool | None = None, result: dict[str, Any] | None = None) -> TaskRecord:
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
    details = {key: value for key, value in {
        "error_code": error_code,
        "error_type": error_type,
        "http_status": error_http_status,
        "retryable": retryable,
    }.items() if value is not None}
    add_task_log(session, task, status.value, details)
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
    add_task_log(session, task, "progress", {"percent": task.progress_percent})
    session.commit()
    session.refresh(task)
    return task


def requeue_failed_task(session: Session, task_id: UUID, *, input_data: dict[str, Any] | None = None) -> TaskRecord | None:
    now = datetime.now(timezone.utc)
    values: dict[str, Any] = {
        "status": TaskStatus.QUEUED,
        "error_code": None,
        "error_message": None,
        "result_data": None,
        "progress_percent": 0,
        "progress_message": None,
        "progress_metadata": {},
        "celery_task_id": None,
        "started_at": None,
        "finished_at": None,
        "queued_at": now,
        "updated_at": now,
    }
    if input_data is not None:
        values["input_data"] = input_data
    requeued_id = session.scalar(
        update(TaskRecord)
        .where(TaskRecord.id == task_id, TaskRecord.status.in_({TaskStatus.FAILED, TaskStatus.DISPATCH_FAILED}))
        .values(**values)
        .returning(TaskRecord.id)
    )
    if requeued_id is not None:
        task = get_task(session, requeued_id)
        add_task_log(session, task, "retry_requested")
    session.commit()
    return get_task(session, requeued_id) if requeued_id is not None else None
