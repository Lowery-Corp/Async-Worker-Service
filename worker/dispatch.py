from __future__ import annotations

from uuid import UUID

from worker.celery_app import celery_app


@celery_app.task(
    name="tasks.dispatch.execute_registered",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=3,
)
def execute_registered(self, task_id: str):
    from api.app import create_app
    from db.models import TaskStatus
    from db.session import get_session
    from repositories.tasks import get_task, update_progress, update_status
    from tasks.context import TaskContext
    from tasks.registry import get_task_definition

    # Import-time registration is explicit for worker processes.
    create_app()
    with get_session() as session:
        task = get_task(session, UUID(task_id))
        if task is None:
            return {"status": "missing"}
        if task.status == TaskStatus.CANCELLATION_REQUESTED:
            update_status(session, task, TaskStatus.CANCELLED)
            return {"status": "cancelled"}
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
        update_status(session, task, TaskStatus.RUNNING)

        def report(percent, message=None, metadata=None):
            update_progress(session, task, percent, message, metadata)

        def cancelled():
            session.refresh(task)
            return task.status == TaskStatus.CANCELLATION_REQUESTED

        try:
            result = definition.handler(
                TaskContext(str(task.id), task.owner_id, task.owner_username, report, cancelled),
                definition.input_model.model_validate(task.input_data),
            )
            session.refresh(task)
            if task.status == TaskStatus.CANCELLATION_REQUESTED:
                update_status(session, task, TaskStatus.CANCELLED)
            else:
                update_status(session, task, TaskStatus.SUCCEEDED, result=result)
            return result
        except Exception as exc:
            update_status(
                session,
                task,
                TaskStatus.FAILED,
                error_code="task_failed",
                error_message=str(exc)[:500],
            )
            raise


def dispatch_task(task_id: UUID) -> str:
    result = execute_registered.delay(str(task_id))
    return result.id
