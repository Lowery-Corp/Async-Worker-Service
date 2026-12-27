from __future__ import annotations
from typing import Any
from uuid import uuid4
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from api.auth import AuthenticatedActor
from db.models import TaskRecord, TaskStatus
from repositories.tasks import add_task_log, get_task, update_status
from tasks.registry import get_task_definition

def create_task(session: Session, actor: AuthenticatedActor, task_type: str, input_data: dict[str, Any], idempotency_key: str | None) -> TaskRecord:
    definition = get_task_definition(task_type)
    if definition is None:
        raise KeyError(task_type)
    validated = definition.input_model.model_validate(input_data)
    if idempotency_key:
        existing = session.scalar(select(TaskRecord).where(TaskRecord.owner_id == actor.user_id, TaskRecord.idempotency_key == idempotency_key))
        if existing:
            return existing
    task = TaskRecord(id=uuid4(), task_type=task_type, owner_id=actor.user_id, owner_username=actor.username, input_data=validated.model_dump(mode="json"), idempotency_key=idempotency_key, status=TaskStatus.QUEUED)
    try:
        session.add(task)
        session.flush()
        add_task_log(session, task, "created")
        session.commit()
    except IntegrityError:
        session.rollback()
        if idempotency_key:
            existing = session.scalar(select(TaskRecord).where(TaskRecord.owner_id == actor.user_id, TaskRecord.idempotency_key == idempotency_key))
            if existing:
                return existing
        raise
    session.refresh(task)
    return task

def mark_dispatch_failed(session: Session, task: TaskRecord, message: str) -> TaskRecord:
    return update_status(session, task, TaskStatus.DISPATCH_FAILED, error_code="dispatch_failed", error_message=message[:500])
