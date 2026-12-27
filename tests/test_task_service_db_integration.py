"""Run with WORKER_RUN_DB_INTEGRATION=1 against a migrated test worker database."""

import os
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.auth import AuthenticatedActor
from db.models import TaskLog, TaskRecord
from db.session import engine
from services.task_service import create_task


@pytest.mark.skipif(os.getenv("WORKER_RUN_DB_INTEGRATION") != "1", reason="requires a migrated worker database")
def test_new_task_and_created_log_commit_with_foreign_key():
    from api.app import create_app

    create_app()
    actor = AuthenticatedActor(user_id=f"test-{uuid4()}", username="db-regression", is_admin=True)
    key = f"db-regression-{uuid4()}"
    task_id = None
    try:
        with Session(engine) as session:
            task = create_task(
                session,
                actor,
                "messages.send",
                {"destination": {"type": "application", "value": "app"}, "body": "db regression"},
                key,
            )
            task_id = task.id
            logs = list(session.scalars(select(TaskLog).where(TaskLog.task_id == task_id)))
            assert [(log.event, log.attempt, log.details) for log in logs] == [("created", 0, {})]
            same_task = create_task(
                session,
                actor,
                "messages.send",
                {"destination": {"type": "application", "value": "app"}, "body": "db regression"},
                key,
            )
            assert same_task.id == task_id
            assert session.scalar(select(TaskRecord).where(TaskRecord.id == task_id)) is not None
    finally:
        if task_id is not None:
            with Session(engine) as session:
                task = session.get(TaskRecord, task_id)
                if task is not None:
                    session.delete(task)
                    session.commit()
