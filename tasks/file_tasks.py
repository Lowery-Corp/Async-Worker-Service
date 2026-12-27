import socket
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from api.auth import authenticate_token
from helpers.dependencies import logger
from repositories.process_documents import (
    build_file_chunks,
    parse_file,
    push_chunks,
    retrieve_job,
    update_file_status,
    update_job_status,
)
from repositories.embeddings import resolve_embedding_model
from schemas.api_request_errors import ApiRequestError
from tasks.context import TaskCancelled
from worker.celery_app import celery_app


RETRYABLE_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504}
RETRYABLE_ERRORS = (ApiRequestError, TimeoutError, ConnectionError)


def update_required_status(operation: Callable[[], Any]) -> None:
    for attempt in range(3):
        try:
            operation()
            return
        except ApiRequestError as exc:
            if attempt == 2 or (exc.status_code is not None and exc.status_code not in RETRYABLE_HTTP_STATUSES):
                raise
            time.sleep(2 ** attempt)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_uuid(value: uuid.UUID | str, field_name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid UUID") from exc


def retry_if_transient(task: Any, exc: Exception) -> None:
    if not isinstance(exc, RETRYABLE_ERRORS):
        return

    if isinstance(exc, ApiRequestError):
        status_code = exc.status_code
        if status_code is not None and status_code not in RETRYABLE_HTTP_STATUSES:
            return

    retry_count = getattr(task.request, "retries", 0)
    max_retries = getattr(task, "max_retries", 3)
    if retry_count >= max_retries:
        return

    countdown = min(60, 2 ** retry_count)
    raise task.retry(exc=exc, countdown=countdown)


def set_job_status(
    *,
    job_id: uuid.UUID,
    status: str,
    auth_token: str,
    required: bool = True,
) -> None:
    try:
        operation = lambda: update_job_status(job_id=str(job_id), new_status=status, auth_token=auth_token)
        if required:
            update_required_status(operation)
        else:
            operation()
    except Exception:
        if required:
            raise
        logger.warning(
            "Optional job status update failed",
            extra={"job_id": str(job_id), "status": status},
            exc_info=True,
        )


def mark_job_error(job_id: uuid.UUID, auth_token: str) -> None:
    try:
        set_job_status(job_id=job_id, status="failed", auth_token=auth_token)
    except Exception:
        logger.exception("Failed to mark job as error", extra={"job_id": str(job_id)})


def set_file_status(
    *,
    user_file_id: int | str | uuid.UUID,
    status: str,
    auth_token: str,
    required: bool = True,
    embedding_model: str | None = None,
    embedding_dimensions: int | None = None,
    chunk_count: int | None = None,
    token_count: int | None = None,
    parsed_at: str | None = None,
    indexed_at: str | None = None,
    ready_at: str | None = None,
) -> None:
    try:
        operation = lambda: update_file_status(
            user_file_id=str(user_file_id), new_status=status, auth_token=auth_token,
            embedding_model=embedding_model, embedding_dimensions=embedding_dimensions,
            chunk_count=chunk_count, token_count=token_count, parsed_at=parsed_at,
            indexed_at=indexed_at, ready_at=ready_at,
        )
        if required:
            update_required_status(operation)
        else:
            operation()
    except Exception:
        if required:
            raise
        logger.warning(
            "Optional file status update failed",
            extra={"user_file_id": str(user_file_id), "status": status},
            exc_info=True,
        )


def mark_file_error(user_file_id: int | str | uuid.UUID, auth_token: str) -> None:
    try:
        set_file_status(user_file_id=user_file_id, status="failed", auth_token=auth_token)
    except Exception:
        logger.exception(
            "Failed to mark file as error",
            extra={"user_file_id": str(user_file_id)},
        )


def start_job(job_id: uuid.UUID, auth_token: str) -> None:
    current_status = retrieve_job(job_id=str(job_id), auth_token=auth_token).status
    if current_status == "failed":
        set_job_status(job_id=job_id, status="pending", auth_token=auth_token)
        current_status = "pending"
    if current_status == "pending":
        set_job_status(job_id=job_id, status="queued", auth_token=auth_token)
        current_status = "queued"
    if current_status == "queued":
        set_job_status(job_id=job_id, status="running", auth_token=auth_token)
        current_status = "running"
    if current_status == "running":
        set_job_status(job_id=job_id, status="processing", auth_token=auth_token)
    elif current_status not in {"processing", "chunked"}:
        raise ValueError(f"Cannot process job {job_id} in status {current_status}")


def process_file_job(
    *,
    file_id: uuid.UUID | str,
    file_job_id: uuid.UUID | str,
    bucket_name: str,
    storage_key: str,
    auth_token: str,
    user_file_id: int | str | uuid.UUID | None = None,
    embedding_model: str | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    record_step: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    file_uuid = normalize_uuid(file_id, "file_id")
    job_uuid = normalize_uuid(file_job_id, "file_job_id")

    if not bucket_name:
        raise ValueError(f"Job {job_uuid} is missing bucket_name")
    if not storage_key:
        raise ValueError(f"Job {job_uuid} is missing storage_key")

    def run_step(name: str, operation: Callable[[], Any]) -> Any:
        if record_step is not None:
            record_step(name, "step_started")
        try:
            result = operation()
        except Exception:
            if record_step is not None:
                record_step(name, "step_failed")
            raise
        if record_step is not None:
            record_step(name, "step_completed")
        return result

    owner_id = run_step("authenticate", lambda: authenticate_token(auth_token).user_id)
    if bucket_name != f"user-{owner_id}-bucket":
        raise PermissionError("Document bucket does not match authenticated user")

    file_status_id = user_file_id if user_file_id is not None else file_uuid

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            set_job_status(job_id=job_uuid, status="cancelled", auth_token=auth_token, required=False)
            set_file_status(user_file_id=file_status_id, status="cancelled", auth_token=auth_token, required=False)
            raise TaskCancelled()

    check_cancelled()
    run_step("start_job", lambda: start_job(job_id=job_uuid, auth_token=auth_token))
    set_file_status(
        user_file_id=file_status_id,
        status="processing",
        auth_token=auth_token,
        required=False,
    )

    set_file_status(user_file_id=file_status_id, status="chunking", auth_token=auth_token, required=False)
    parsed_file = run_step("parse_file", lambda: parse_file(bucket_name=bucket_name, storage_key=storage_key))
    check_cancelled()
    if not parsed_file.get("chunks"):
        raise ValueError("Document contains no extractable text")

    set_file_status(
        user_file_id=file_status_id, status="embedding", auth_token=auth_token,
        parsed_at=utc_now(), required=False,
    )
    selected_embedding_model = run_step("resolve_embedding_model", lambda: resolve_embedding_model(embedding_model))
    new_chunks = run_step("build_chunks", lambda: build_file_chunks(file_id=file_uuid, file_chunk_data=parsed_file, embedding_model=selected_embedding_model))
    check_cancelled()
    create_status = run_step("push_chunks", lambda: push_chunks(new_chunks=new_chunks, auth_token=auth_token, check_cancelled=check_cancelled))
    check_cancelled()
    if not create_status.get("ok"):
        raise RuntimeError(
            f"Failed to push chunks for job {job_uuid}: {create_status.get('error')}"
        )

    completed_at = utc_now()
    def finish_job() -> None:
        set_file_status(
            user_file_id=file_status_id, status="complete", auth_token=auth_token,
            embedding_model=selected_embedding_model,
            embedding_dimensions=len(new_chunks[0].embedding) if new_chunks else None,
            chunk_count=len(new_chunks), token_count=parsed_file.get("token_count", 0),
            indexed_at=completed_at, ready_at=completed_at,
        )
        set_job_status(job_id=job_uuid, status="chunked", auth_token=auth_token)

    run_step("finish_job", finish_job)

    return {
        "file_id": str(file_uuid),
        "file_job_id": str(job_uuid),
        "bucket_name": bucket_name,
        "storage_key": storage_key,
        "chunk_count": len(new_chunks),
        "token_count": parsed_file.get("token_count", 0),
        "embedding_model": selected_embedding_model,
        "embedding_dimensions": len(new_chunks[0].embedding) if new_chunks else None,
        "final_status": "complete",
    }


@celery_app.task(name="tasks.file_tasks.remote_trigger", bind=True, max_retries=3)  # type: ignore
def remote_trigger(
    self: Any,
    file_id: uuid.UUID | str,
    storage_key: str,
    user_id: uuid.UUID | str,
    file_job_id: uuid.UUID | str,
    auth_token: str,
) -> dict[str, Any]:
    job_uuid: uuid.UUID | None = None
    file_uuid: uuid.UUID | None = None
    user_file_id: int | None = None

    try:
        job_uuid = normalize_uuid(file_job_id, "file_job_id")
        file_uuid = normalize_uuid(file_id, "file_id")
        user_uuid = normalize_uuid(user_id, "user_id")
        if not auth_token:
            raise ValueError("auth_token is required")

        current_job = retrieve_job(job_id=str(job_uuid), auth_token=auth_token)
        user_file_id = current_job.user_file_id
        if current_job.status == "chunked":
            return {
                "ok": True,
                "message": "Remote trigger skipped; job is already chunked",
                "worker_id": socket.gethostname(),
                "triggered_at": utc_now(),
                "file_id": str(file_uuid),
                "file_job_id": str(job_uuid),
                "final_status": "complete",
                "skipped": True,
            }

        result = process_file_job(
            file_id=file_uuid,
            file_job_id=job_uuid,
            bucket_name=f"user-{user_uuid}-bucket",
            storage_key=storage_key,
            auth_token=auth_token,
            user_file_id=current_job.user_file_id,
        )

        return {
            "ok": True,
            "message": "Remote trigger task processed file job",
            "worker_id": socket.gethostname(),
            "triggered_at": utc_now(),
            **result,
        }
    except Exception as exc:
        job_id_text = str(job_uuid or file_job_id)
        retry_if_transient(self, exc)
        if auth_token and job_uuid is not None:
            mark_job_error(job_uuid, auth_token)
        if auth_token and file_uuid is not None:
            mark_file_error(user_file_id or file_uuid, auth_token)
        raise RuntimeError(f"Error processing job {job_id_text}: {exc}") from exc


@celery_app.task(name="tasks.file_tasks.cleanup_old_results")  # type: ignore
def cleanup_old_results() -> dict[str, Any]:
    return {
        "ok": True,
        "message": "Cleanup task ran",
    }
