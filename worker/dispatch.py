from __future__ import annotations

from uuid import UUID
from datetime import datetime, timedelta, timezone
import logging

from worker.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(
    name="tasks.dispatch.execute_registered",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=3,
)
def execute_registered(self, task_id: str):
    from db.models import TaskStatus
    from db.session import get_session
    from repositories.tasks import add_task_log, claim_task, get_task, update_progress, update_status
    from tasks.context import TaskCancelled, TaskContext
    from tasks.registry import get_task_definition, register_task
    from tasks.registered.document_processing import definition as document_definition
    from tasks.registered.message_sending import definition as message_definition

    for registered_definition in (document_definition, message_definition):
        if get_task_definition(registered_definition.task_type) is None:
            register_task(registered_definition)
    with get_session() as session:
        task = get_task(session, UUID(task_id))
        if task is None:
            return {"status": "missing"}
        if task.status == TaskStatus.CANCELLATION_REQUESTED:
            if task.started_at is None:
                update_status(session, task, TaskStatus.CANCELLED)
                return {"status": "cancelled"}
            return {"status": "already_claimed"}
        if task.status != TaskStatus.QUEUED:
            return {"status": "already_claimed"}
        definition = get_task_definition(task.task_type)
        if definition is None:
            update_status(
                session,
                task,
                TaskStatus.FAILED,
                error_code="unknown_task_type",
                error_message="Registered task type is unavailable",
            )
            return {"status": "failed"}
        task = claim_task(session, task.id)
        if task is None:
            return {"status": "already_claimed"}

        def report(percent, message=None, metadata=None):
            update_progress(session, task, percent, message, metadata)

        def cancelled():
            session.refresh(task)
            return task.status == TaskStatus.CANCELLATION_REQUESTED

        def record_event(event, details=None):
            add_task_log(session, task, event, details)
            session.commit()

        try:
            result = definition.handler(
                TaskContext(str(task.id), task.owner_id, task.owner_username, report, cancelled, record_event),
                definition.input_model.model_validate(task.input_data),
            )
            session.refresh(task)
            if task.status == TaskStatus.CANCELLATION_REQUESTED and not (
                task.task_type == "messages.send" and result.get("accepted") is True
            ):
                update_status(session, task, TaskStatus.CANCELLED)
            else:
                update_status(session, task, TaskStatus.SUCCEEDED, result=result)
            return result
        except TaskCancelled:
            update_status(session, task, TaskStatus.CANCELLED)
            return {"status": "cancelled"}
        except Exception as exc:
            http_status = getattr(exc, "status_code", None)
            retryable = getattr(exc, "retryable", None)
            if retryable is None:
                retryable = (
                    isinstance(exc, (TimeoutError, ConnectionError))
                    or http_status in (408, 429)
                    or isinstance(http_status, int) and 500 <= http_status < 600
                )
            update_status(
                session,
                task,
                TaskStatus.FAILED,
                error_code="task_failed",
                error_message=str(exc)[:500],
                error_type=type(exc).__name__,
                error_http_status=http_status if isinstance(http_status, int) else None,
                retryable=retryable,
            )
            raise


def dispatch_task(task_id: UUID) -> str:
    result = execute_registered.apply_async(args=(str(task_id),), task_id=str(task_id))
    return result.id


@celery_app.task(name="tasks.dispatch.reconcile_queued")
def reconcile_queued() -> int:
    from sqlalchemy import select
    from db.models import TaskRecord, TaskStatus
    from db.session import get_session
    from repositories.tasks import add_task_log

    cutoff = datetime.now(timezone.utc) - timedelta(minutes=1)
    dispatched = 0
    with get_session() as session:
        task_ids = session.scalars(
            select(TaskRecord.id).where(
                TaskRecord.status == TaskStatus.QUEUED,
                TaskRecord.updated_at < cutoff,
            ).order_by(TaskRecord.created_at).limit(100)
        ).all()
        for task_id in task_ids:
            task = session.get(TaskRecord, task_id)
            if task is None or task.status != TaskStatus.QUEUED:
                continue
            add_task_log(session, task, "dispatch_retry")
            session.commit()
            try:
                task.celery_task_id = dispatch_task(task.id)
                add_task_log(session, task, "dispatched")
                dispatched += 1
            except Exception as exc:
                logger.warning("Could not dispatch queued task", extra={"task_id": str(task_id), "error_type": type(exc).__name__})
                add_task_log(session, task, "dispatch_deferred", {"error_type": type(exc).__name__})
            task.updated_at = datetime.now(timezone.utc)
            session.commit()
    return dispatched
