from __future__ import annotations

from uuid import UUID
from datetime import datetime, timezone
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, status

from api.auth import AuthenticatedActor
from api.dependencies import current_actor
from api.schemas import ProgressResponse, TaskCreateRequest, TaskLogResponse, TaskResponse, TaskTypeResponse
from db.models import TaskStatus, TaskRecord
from db.session import get_session
from repositories.tasks import add_task_log, get_task, list_task_logs, requeue_failed_task, update_status
from services.task_service import create_task
from tasks.registry import all_task_definitions
from worker.dispatch import dispatch_task

router = APIRouter(prefix="/api/v1")
logger = logging.getLogger(__name__)


def _dispatch_or_defer(session, task: TaskRecord) -> TaskRecord:
    add_task_log(session, task, "dispatch_attempt")
    session.commit()
    try:
        task.celery_task_id = dispatch_task(task.id)
        add_task_log(session, task, "dispatched")
    except Exception as exc:
        logger.warning("Task dispatch deferred", extra={"task_id": str(task.id), "error_type": type(exc).__name__})
        add_task_log(session, task, "dispatch_deferred", {"error_type": type(exc).__name__})
    task.updated_at = datetime.now(timezone.utc)
    session.commit()
    session.refresh(task)
    return task


def _response(task: TaskRecord) -> TaskResponse:
    return TaskResponse(
        task_id=task.id,
        task_type=task.task_type,
        attempt_count=task.attempt_count,
        status=task.status.value,
        progress=ProgressResponse(
            percent=task.progress_percent,
            message=task.progress_message,
            metadata=task.progress_metadata or {},
        ),
        result=task.result_data,
        error=(
            {"code": task.error_code or "task_failed", "message": task.error_message}
            if task.error_message
            else None
        ),
        created_at=task.created_at,
        updated_at=task.updated_at,
        started_at=task.started_at,
        finished_at=task.finished_at,
    )


@router.get("/task-types", response_model=list[TaskTypeResponse])
def task_types():
    return [
        TaskTypeResponse(
            task_type=definition.task_type,
            description=definition.description,
            input_schema=definition.input_model.model_json_schema(),
        )
        for definition in all_task_definitions()
    ]


@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_202_ACCEPTED)
def submit_task(
    request: TaskCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    actor: AuthenticatedActor = Depends(current_actor),
):
    with get_session() as session:
        try:
            task_input = dict(request.input)
            if request.task_type == "documents.process":
                if str(task_input.get("user_id")) != actor.user_id:
                    raise HTTPException(status_code=403, detail="Document owner does not match authenticated user")
                task_input["auth_token"] = actor.token
            if request.task_type == "messages.send" and not actor.is_admin:
                raise HTTPException(status_code=403, detail="Admin access required to send messages")
            task = create_task(session, actor, request.task_type, task_input, idempotency_key)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Unknown task type: {exc.args[0]}") from exc
        if task.status == TaskStatus.QUEUED and not task.celery_task_id:
            task = _dispatch_or_defer(session, task)
        return _response(task)


@router.get("/tasks/{task_id}", response_model=TaskResponse)
def get_task_status(task_id: UUID, actor: AuthenticatedActor = Depends(current_actor)):
    with get_session() as session:
        task = get_task(session, task_id, actor.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return _response(task)


@router.get("/tasks/{task_id}/logs", response_model=list[TaskLogResponse])
def get_task_logs(task_id: UUID, actor: AuthenticatedActor = Depends(current_actor)):
    with get_session() as session:
        task = get_task(session, task_id, actor.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return [TaskLogResponse.model_validate(log) for log in list_task_logs(session, task_id)]


@router.post("/tasks/{task_id}/retry", response_model=TaskResponse, status_code=status.HTTP_202_ACCEPTED)
def retry_task(task_id: UUID, actor: AuthenticatedActor = Depends(current_actor)):
    with get_session() as session:
        task = get_task(session, task_id, actor.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.task_type == "messages.send" and not actor.is_admin:
            raise HTTPException(status_code=403, detail="Admin access required to retry messages")
        input_data = None
        if task.task_type == "documents.process":
            if str(task.input_data.get("user_id")) != actor.user_id:
                raise HTTPException(status_code=403, detail="Document owner does not match authenticated user")
            input_data = {**task.input_data, "auth_token": actor.token}
        task = requeue_failed_task(session, task_id, input_data=input_data)
        if task is None:
            raise HTTPException(status_code=409, detail="Only failed tasks can be retried")
        return _response(_dispatch_or_defer(session, task))


@router.post("/tasks/{task_id}/cancel", response_model=TaskResponse)
def cancel_task(task_id: UUID, actor: AuthenticatedActor = Depends(current_actor)):
    with get_session() as session:
        task = get_task(session, task_id, actor.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status not in {
            TaskStatus.SUCCEEDED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
            TaskStatus.DISPATCH_FAILED,
        }:
            task = update_status(session, task, TaskStatus.CANCELLATION_REQUESTED)
        return _response(task)
