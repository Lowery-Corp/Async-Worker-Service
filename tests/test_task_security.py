from unittest.mock import MagicMock, patch
from uuid import uuid4
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from api.auth import AuthenticatedActor
from api.routes.tasks import get_task_logs, retry_task, submit_task
from api.schemas import TaskCreateRequest
from api.routes.health import ready
from db.base import Base
from db.models import TaskRecord, TaskStatus
from repositories.tasks import claim_task, list_task_logs, requeue_failed_task, update_progress, update_status
from services.task_service import create_task
from worker.dispatch import reconcile_queued
from worker.dispatch import execute_registered


def test_document_submission_rejects_mismatched_owner():
    request = TaskCreateRequest(task_type="documents.process", input={"user_id": "other"})
    actor = AuthenticatedActor(user_id="owner", username="owner", token="token")
    with (
        patch("api.routes.tasks.get_session", return_value=MagicMock()),
        patch("api.routes.tasks.create_task") as create,
    ):
        with pytest.raises(HTTPException) as exc:
            submit_task(request, idempotency_key=None, actor=actor)

    assert exc.value.status_code == 403
    create.assert_not_called()


def test_readiness_returns_503_when_database_is_unavailable():
    with patch("api.routes.health.get_session", side_effect=RuntimeError("database down")):
        with pytest.raises(HTTPException) as exc:
            ready()
    assert exc.value.status_code == 503


def test_task_can_only_be_claimed_once():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    task_id = uuid4()
    with Session(engine) as session:
        session.add(TaskRecord(
            id=task_id, task_type="documents.process", owner_id="owner",
            owner_username="owner", status=TaskStatus.QUEUED,
            input_data={}, progress_metadata={},
        ))
        session.commit()
        assert claim_task(session, task_id).status == TaskStatus.RUNNING
        assert claim_task(session, task_id) is None


def test_new_task_records_created_event_without_input_data():
    from api.app import create_app

    create_app()
    engine = create_engine("sqlite+pysqlite:///:memory:")
    @event.listens_for(engine, "connect")
    def enforce_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        task = create_task(
            session,
            AuthenticatedActor(user_id="admin", username="admin", is_admin=True),
            "messages.send",
            {"destination": {"type": "application", "value": "app"}, "body": "private message"},
            None,
        )
        logs = list_task_logs(session, task.id)
    assert [(log.event, log.attempt, log.details) for log in logs] == [("created", 0, {})]


def test_task_log_tracks_attempts_and_supports_retry():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    task_id = uuid4()
    with Session(engine) as session:
        session.add(TaskRecord(
            id=task_id, task_type="messages.send", owner_id="admin",
            owner_username="admin", status=TaskStatus.QUEUED,
            input_data={"body": "private message"}, progress_metadata={},
        ))
        session.commit()
        task = claim_task(session, task_id)
        update_progress(session, task, 10, "Sending", {"private": "not logged"})
        update_status(session, task, TaskStatus.FAILED, error_code="task_failed", error_type="TimeoutError")
        assert requeue_failed_task(session, task_id).status == TaskStatus.QUEUED
        assert claim_task(session, task_id).attempt_count == 2
        logs = list_task_logs(session, task_id)

    assert [(log.event, log.attempt) for log in logs] == [
        ("started", 1), ("progress", 1), ("failed", 1),
        ("retry_requested", 1), ("started", 2),
    ]
    assert logs[2].details == {"error_code": "task_failed", "error_type": "TimeoutError"}
    assert all("private" not in str(log.details) for log in logs)


def test_retry_endpoint_preserves_task_id_and_checks_owner():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    task_id = uuid4()
    with Session(engine) as session:
        session.add(TaskRecord(
            id=task_id, task_type="messages.send", owner_id="admin",
            owner_username="admin", status=TaskStatus.FAILED,
            input_data={"destination": {"type": "email", "value": "person@example.com"}, "body": "Hello"},
            progress_metadata={},
        ))
        session.commit()

    with (
        patch("api.routes.tasks.get_session", side_effect=lambda: Session(engine)),
        patch("api.routes.tasks.dispatch_task", return_value=str(task_id)),
    ):
        actor = AuthenticatedActor(user_id="admin", username="admin", is_admin=True)
        response = retry_task(task_id, actor=actor)
        assert response.task_id == task_id
        assert response.status == "queued"
        logs = get_task_logs(task_id, actor=actor)
        assert [log.event for log in logs] == ["retry_requested", "dispatch_attempt", "dispatched"]
        assert "Hello" not in str([log.model_dump() for log in logs])
        with pytest.raises(HTTPException) as conflict:
            retry_task(task_id, actor=actor)
        assert conflict.value.status_code == 409
        with pytest.raises(HTTPException) as missing:
            get_task_logs(task_id, actor=AuthenticatedActor(user_id="other", username="other"))
        assert missing.value.status_code == 404

    with Session(engine) as session:
        assert [log.event for log in list_task_logs(session, task_id)] == [
            "retry_requested", "dispatch_attempt", "dispatched",
        ]


def test_document_retry_refreshes_auth_token_without_logging_it():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    task_id = uuid4()
    with Session(engine) as session:
        session.add(TaskRecord(
            id=task_id, task_type="documents.process", owner_id="owner",
            owner_username="owner", status=TaskStatus.FAILED,
            input_data={"user_id": "owner", "auth_token": "expired-token"},
            progress_metadata={},
        ))
        session.commit()

    with (
        patch("api.routes.tasks.get_session", side_effect=lambda: Session(engine)),
        patch("api.routes.tasks.dispatch_task", return_value=str(task_id)),
    ):
        response = retry_task(task_id, actor=AuthenticatedActor(
            user_id="owner", username="owner", token="fresh-token",
        ))
        logs = get_task_logs(task_id, actor=AuthenticatedActor(user_id="owner", username="owner"))

    assert response.status == "queued"
    with Session(engine) as session:
        assert session.get(TaskRecord, task_id).input_data["auth_token"] == "fresh-token"
    assert "fresh-token" not in str([log.model_dump() for log in logs])
    assert "expired-token" not in str([log.model_dump() for log in logs])


def test_reconciler_republishes_stale_queued_task():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    task_id = uuid4()
    old = datetime.now(timezone.utc) - timedelta(minutes=2)
    with Session(engine) as session:
        session.add(TaskRecord(
            id=task_id, task_type="documents.process", owner_id="owner",
            owner_username="owner", status=TaskStatus.QUEUED,
            input_data={}, progress_metadata={}, created_at=old, updated_at=old,
        ))
        session.commit()

    with (
        patch("db.session.get_session", side_effect=lambda: Session(engine)),
        patch("worker.dispatch.dispatch_task", return_value=str(task_id)) as publish,
    ):
        assert reconcile_queued() == 1

    publish.assert_called_once_with(task_id)
    with Session(engine) as session:
        assert session.get(TaskRecord, task_id).celery_task_id == str(task_id)


def test_accepted_message_succeeds_if_cancellation_arrives_during_webhook(monkeypatch):
    import httpx

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    task_id = uuid4()
    with Session(engine) as session:
        session.add(TaskRecord(
            id=task_id, task_type="messages.send", owner_id="admin",
            owner_username="admin", status=TaskStatus.QUEUED,
            input_data={
                "destination": {"type": "application", "value": "app"},
                "body": "Hello",
            },
            progress_metadata={},
        ))
        session.commit()

    def accept_and_cancel(*args, **kwargs):
        with Session(engine) as session:
            task = session.get(TaskRecord, task_id)
            task.status = TaskStatus.CANCELLATION_REQUESTED
            session.commit()
        return httpx.Response(202)

    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    with (
        patch("db.session.get_session", side_effect=lambda: Session(engine)),
        patch("tasks.registered.message_sending.httpx.post", side_effect=accept_and_cancel),
    ):
        assert execute_registered.run(str(task_id)) == {"accepted": True}

    with Session(engine) as session:
        task = session.get(TaskRecord, task_id)
        assert task.status == TaskStatus.SUCCEEDED
        assert task.result_data == {"accepted": True}


def test_failed_message_log_records_retry_diagnostics_without_content(monkeypatch):
    import httpx
    from tasks.registered.message_sending import MessageWebhookError

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    task_id = uuid4()
    with Session(engine) as session:
        session.add(TaskRecord(
            id=task_id, task_type="messages.send", owner_id="admin",
            owner_username="admin", status=TaskStatus.QUEUED,
            input_data={
                "destination": {"type": "email", "value": "private@example.com"},
                "body": "private message",
            },
            progress_metadata={},
        ))
        session.commit()

    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    with (
        patch("db.session.get_session", side_effect=lambda: Session(engine)),
        patch("tasks.registered.message_sending.httpx.post", return_value=httpx.Response(503)),
        patch("tasks.registered.message_sending.time.sleep"),
    ):
        with pytest.raises(MessageWebhookError):
            execute_registered.run(str(task_id))

    with Session(engine) as session:
        task = session.get(TaskRecord, task_id)
        logs = list_task_logs(session, task_id)
        assert task.status == TaskStatus.FAILED
        assert task.attempt_count == 1
        assert [(log.event, log.details) for log in logs if log.event.startswith("webhook_")] == [
            ("webhook_attempt", {"request_attempt": 1}),
            ("webhook_response", {"request_attempt": 1, "http_status": 503, "retryable": True}),
            ("webhook_attempt", {"request_attempt": 2}),
            ("webhook_response", {"request_attempt": 2, "http_status": 503, "retryable": True}),
            ("webhook_attempt", {"request_attempt": 3}),
            ("webhook_response", {"request_attempt": 3, "http_status": 503, "retryable": True}),
        ]
        assert logs[-1].details == {
            "error_code": "task_failed", "error_type": "MessageWebhookError",
            "http_status": 503, "retryable": True,
        }
        assert "private message" not in str([log.details for log in logs])
        assert "private@example.com" not in str([log.details for log in logs])
