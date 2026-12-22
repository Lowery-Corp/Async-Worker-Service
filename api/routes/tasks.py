from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from api.auth import AuthenticatedActor
from api.dependencies import current_actor
from api.schemas import ProgressResponse, TaskCreateRequest, TaskResponse, TaskTypeResponse
from db.models import TaskStatus
from db.session import get_session
from repositories.tasks import get_task, update_status
from services.task_service import create_task, mark_dispatch_failed
from tasks.registry import all_task_definitions
from worker.dispatch import dispatch_task

router = APIRouter(prefix="/api/v1")


def _response(task) -> TaskResponse:
    return TaskResponse(
        task_id=task.id,
        task_type=task.task_type,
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
                task_input["auth_token"] = actor.token
            task = create_task(session, actor, request.task_type, task_input, idempotency_key)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"Unknown task type: {exc.args[0]}") from exc
        if task.status == TaskStatus.QUEUED and not task.celery_task_id:
            try:
                celery_task_id = dispatch_task(task.id)
                task.celery_task_id = celery_task_id
                session.commit()
                session.refresh(task)
            except Exception as exc:
                task = mark_dispatch_failed(session, task, str(exc))
                raise HTTPException(status_code=503, detail="Task dispatch unavailable") from exc
        return _response(task)


@router.get("/tasks/{task_id}", response_model=TaskResponse)
def get_task_status(task_id: UUID, actor: AuthenticatedActor = Depends(current_actor)):
    with get_session() as session:
        task = get_task(session, task_id, actor.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return _response(task)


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
