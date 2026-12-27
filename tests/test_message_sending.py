from unittest.mock import patch

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.auth import AuthenticatedActor
from api.routes.tasks import submit_task
from api.schemas import TaskCreateRequest
from tasks.context import TaskCancelled
from tasks.registered.message_sending import (
    MessageSendInput,
    MessageWebhookError,
    handle_message_send,
)
from tasks.registry import get_task_definition


class Context:
    task_id = "message-id"
    actor_id = "admin-id"
    actor_username = "admin"

    def __init__(self, cancelled=False):
        self.cancelled = cancelled
        self.progress = []
        self.events = []

    def is_cancelled(self):
        return self.cancelled

    def report_progress(self, percent, message, metadata):
        self.progress.append((percent, message, metadata))

    def record_event(self, event, details=None):
        self.events.append((event, details))


def message_input(destination_type="email", value="person@example.com"):
    return MessageSendInput(
        destination={"type": destination_type, "value": value},
        body="Hello there",
        subject="Greeting",
    )


@pytest.mark.parametrize("destination_type,value", [
    ("phone", "+14155552671"),
    ("application", "app-123"),
    ("email", "person@example.com"),
])
def test_accepts_typed_destinations(destination_type, value):
    assert message_input(destination_type, value).destination.value == value


@pytest.mark.parametrize("destination_type,value", [
    ("phone", "4155552671"),
    ("email", "not-an-address"),
    ("application", "   "),
])
def test_rejects_invalid_destinations(destination_type, value):
    with pytest.raises(ValidationError):
        message_input(destination_type, value)


def test_rejects_blank_or_oversized_message():
    with pytest.raises(ValidationError):
        MessageSendInput(destination={"type": "application", "value": "app"}, body="  ")
    with pytest.raises(ValidationError):
        MessageSendInput(destination={"type": "application", "value": "app"}, body="x" * 10_001)
    with pytest.raises(ValidationError):
        MessageSendInput(destination={"type": "application", "value": "app"}, body="Hi", subject="x" * 201)


def test_webhook_sends_contract_and_returns_only_acceptance(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    response = httpx.Response(202, json={"request_id": "gateway-123", "recipient": "private"})
    context = Context()
    with patch("tasks.registered.message_sending.httpx.post", return_value=response) as post:
        result = handle_message_send(context, message_input())

    assert result == {"accepted": True, "request_id": "gateway-123"}
    assert post.call_args.args == ("https://messaging.example.test/send",)
    assert post.call_args.kwargs["json"] == {
        "message_id": "message-id",
        "destination": {"type": "email", "value": "person@example.com"},
        "body": "Hello there",
        "subject": "Greeting",
        "actor_id": "admin-id",
    }
    assert post.call_args.kwargs["headers"] == {"Authorization": "Bearer private-token"}
    assert post.call_args.kwargs["timeout"] == 10.0
    assert context.progress[-1][0] == 100
    assert context.events == [
        ("webhook_attempt", {"request_attempt": 1}),
        ("webhook_response", {"request_attempt": 1, "http_status": 202, "retryable": False}),
    ]


def test_retries_transient_responses_then_succeeds(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    with (
        patch("tasks.registered.message_sending.httpx.post", side_effect=[
            httpx.Response(503), httpx.Response(429), httpx.Response(204),
        ]) as post,
        patch("tasks.registered.message_sending.time.sleep") as sleep,
    ):
        assert handle_message_send(Context(), message_input()) == {"accepted": True}
    assert post.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2]


def test_retries_network_error_with_same_message_id(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    request = httpx.Request("POST", "https://messaging.example.test/send")
    with (
        patch("tasks.registered.message_sending.httpx.post", side_effect=[
            httpx.ConnectError("connection failed", request=request), httpx.Response(200),
        ]) as post,
        patch("tasks.registered.message_sending.time.sleep"),
    ):
        assert handle_message_send(Context(), message_input()) == {"accepted": True}
    assert post.call_count == 2
    assert {call.kwargs["json"]["message_id"] for call in post.call_args_list} == {"message-id"}


def test_cancellation_between_retries_stops_further_requests(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    context = Context()

    def first_attempt(*args, **kwargs):
        context.cancelled = True
        return httpx.Response(503)

    with (
        patch("tasks.registered.message_sending.httpx.post", side_effect=first_attempt) as post,
        patch("tasks.registered.message_sending.time.sleep"),
    ):
        with pytest.raises(TaskCancelled):
            handle_message_send(context, message_input())
    assert post.call_count == 1


def test_permanent_rejection_is_not_retried_or_logged_with_content(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    with patch("tasks.registered.message_sending.httpx.post", return_value=httpx.Response(400)) as post:
        with pytest.raises(MessageWebhookError, match="HTTP 400") as exc:
            handle_message_send(Context(), message_input())
    assert post.call_count == 1
    assert exc.value.status_code == 400
    assert exc.value.retryable is False
    assert "Hello there" not in str(exc.value)
    assert "person@example.com" not in str(exc.value)


def test_cancellation_prevents_webhook_call(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    with patch("tasks.registered.message_sending.httpx.post") as post:
        with pytest.raises(TaskCancelled):
            handle_message_send(Context(cancelled=True), message_input())
    post.assert_not_called()


def test_optional_subject_is_omitted_from_webhook(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "https://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    message = MessageSendInput(destination={"type": "application", "value": "app"}, body="Hi")
    with patch("tasks.registered.message_sending.httpx.post", return_value=httpx.Response(204)) as post:
        handle_message_send(Context(), message)
    assert "subject" not in post.call_args.kwargs["json"]


def test_webhook_configuration_requires_https(monkeypatch):
    monkeypatch.setenv("MESSAGE_WEBHOOK_URL", "http://messaging.example.test/send")
    monkeypatch.setenv("MESSAGE_WEBHOOK_TOKEN", "private-token")
    with pytest.raises(MessageWebhookError, match="HTTPS"):
        handle_message_send(Context(), message_input())


def test_non_admin_cannot_submit_message_task():
    request = TaskCreateRequest(task_type="messages.send", input=message_input().model_dump())
    actor = AuthenticatedActor(user_id="user", username="user", is_admin=False, token="token")
    with patch("api.routes.tasks.get_session") as get_session:
        with pytest.raises(HTTPException) as exc:
            submit_task(request, idempotency_key=None, actor=actor)
    assert exc.value.status_code == 403
    get_session.return_value.__enter__.return_value.add.assert_not_called()


def test_message_task_is_registered_for_api_discovery():
    from api.app import create_app

    create_app()
    definition = get_task_definition("messages.send")
    assert definition is not None
    assert definition.input_model is MessageSendInput
