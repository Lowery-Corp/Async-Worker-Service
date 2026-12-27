"""Send one message through the configured delivery webhook."""

from __future__ import annotations

import os
import re
import time
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from tasks.context import TaskCancelled, TaskContext
from tasks.registry import TaskDefinition


PHONE_PATTERN = re.compile(r"^\+[1-9][0-9]{1,14}$")
EMAIL_LOCAL_PATTERN = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+$")
DOMAIN_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def normalize_email(value: str) -> str:
    local, separator, domain = value.rpartition("@")
    if (
        not separator or not local or len(local) > 64
        or local.startswith(".") or local.endswith(".") or ".." in local
        or not EMAIL_LOCAL_PATTERN.fullmatch(local)
    ):
        raise ValueError("invalid email address")
    try:
        normalized_domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise ValueError("invalid email address") from exc
    labels = normalized_domain.split(".")
    if (
        len(local) + 1 + len(normalized_domain) > 254
        or len(labels) < 2
        or any(not DOMAIN_LABEL_PATTERN.fullmatch(label) for label in labels)
    ):
        raise ValueError("invalid email address")
    return f"{local}@{normalized_domain}"


class MessageDestination(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["application", "phone", "email"]
    value: str = Field(min_length=1, max_length=254)

    @model_validator(mode="after")
    def validate_destination(self) -> "MessageDestination":
        value = self.value.strip()
        if not value:
            raise ValueError("destination value must not be blank")
        if self.type == "email":
            value = normalize_email(value)
        elif self.type == "phone" and not PHONE_PATTERN.fullmatch(value):
            raise ValueError("phone number must use E.164 format")
        self.value = value
        return self


class MessageSendInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    destination: MessageDestination
    body: str = Field(min_length=1, max_length=10_000)
    subject: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("body", "subject")
    @classmethod
    def reject_blank_text(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("text must not be blank")
        return value


class MessageWebhookError(RuntimeError):
    """A safe failure message that excludes recipient and message content."""

    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


def webhook_config() -> tuple[str, str]:
    url = os.getenv("MESSAGE_WEBHOOK_URL", "")
    token = os.getenv("MESSAGE_WEBHOOK_TOKEN", "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise MessageWebhookError("MESSAGE_WEBHOOK_URL must be an HTTPS endpoint")
    if not token:
        raise MessageWebhookError("MESSAGE_WEBHOOK_TOKEN must be configured")
    return url, token


def handle_message_send(context: TaskContext, input_data: MessageSendInput) -> dict[str, Any]:
    url, token = webhook_config()
    payload: dict[str, Any] = {
        "message_id": context.task_id,
        "destination": input_data.destination.model_dump(),
        "body": input_data.body,
        "actor_id": context.actor_id,
    }
    if input_data.subject is not None:
        payload["subject"] = input_data.subject

    for attempt in range(3):
        if context.is_cancelled():
            raise TaskCancelled()
        context.report_progress(10, "Sending message", {"attempt": attempt + 1})
        context.record_event("webhook_attempt", {"request_attempt": attempt + 1})
        try:
            response = httpx.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
                timeout=10.0,
            )
        except httpx.RequestError as exc:
            context.record_event("webhook_network_error", {
                "request_attempt": attempt + 1,
                "error_type": type(exc).__name__,
                "retryable": True,
            })
            if attempt == 2:
                raise MessageWebhookError("Messaging endpoint unavailable", retryable=True) from None
        else:
            retryable = response.status_code in (408, 429) or 500 <= response.status_code < 600
            context.record_event("webhook_response", {
                "request_attempt": attempt + 1,
                "http_status": response.status_code,
                "retryable": retryable,
            })
            if 200 <= response.status_code < 300:
                result: dict[str, Any] = {"accepted": True}
                try:
                    response_data = response.json()
                except ValueError:
                    response_data = None
                if isinstance(response_data, dict) and isinstance(response_data.get("request_id"), str):
                    result["request_id"] = response_data["request_id"]
                context.report_progress(100, "Message accepted", None)
                return result
            if not retryable or attempt == 2:
                raise MessageWebhookError(
                    f"Messaging endpoint returned HTTP {response.status_code}",
                    status_code=response.status_code,
                    retryable=retryable,
                )
        time.sleep(2 ** attempt)

    raise MessageWebhookError("Messaging endpoint unavailable")


definition = TaskDefinition(
    task_type="messages.send",
    description="Send one message to an application, phone number, or email address",
    input_model=MessageSendInput,
    handler=handle_message_send,
)
