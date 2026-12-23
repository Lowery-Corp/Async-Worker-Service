from unittest.mock import patch
from uuid import uuid4

from tasks.registered.document_processing import DocumentProcessInput, handle_document_process
from tasks.file_tasks import mark_job_error, process_file_job


class Context:
    def is_cancelled(self):
        return False

    def report_progress(self, *args):
        return None


def test_document_handler_uses_shared_process_file_job(monkeypatch):
    expected = {"final_status": "complete", "chunk_count": 1}
    with patch("tasks.file_tasks.process_file_job", return_value=expected) as process:
        result = handle_document_process(
            Context(),
            DocumentProcessInput(
                file_id="file",
                storage_key="home/file.pdf",
                user_id="user",
                file_job_id="job",
                auth_token="session",
            ),
        )
    assert result == expected
    process.assert_called_once_with(
        file_id="file",
        file_job_id="job",
        bucket_name="user-user-bucket",
        storage_key="home/file.pdf",
        auth_token="session",
    )


def test_process_file_job_uses_file_stages_and_api_job_statuses():
    file_id = uuid4()
    job_id = uuid4()
    events = []

    with (
        patch("tasks.file_tasks.update_file_status", side_effect=lambda **kwargs: events.append(("file", kwargs["new_status"]))),
        patch("tasks.file_tasks.update_job_status", side_effect=lambda **kwargs: events.append(("job", kwargs["new_status"]))),
        patch("tasks.file_tasks.parse_file", side_effect=lambda **kwargs: events.append(("parse", None)) or {"chunks": [], "token_count": 0}),
        patch("tasks.file_tasks.build_file_chunks", side_effect=lambda **kwargs: events.append(("embed", None)) or []),
        patch("tasks.file_tasks.push_chunks", return_value={"ok": True}),
    ):
        result = process_file_job(
            file_id=file_id,
            file_job_id=job_id,
            bucket_name="bucket",
            storage_key="file.pdf",
            auth_token="token",
        )

    assert result["final_status"] == "complete"
    assert events == [
        ("file", "processing"),
        ("job", "queued"),
        ("job", "processing"),
        ("file", "chunking"),
        ("parse", None),
        ("file", "embedding"),
        ("embed", None),
        ("file", "complete"),
        ("job", "chunked"),
    ]


def test_mark_job_error_uses_failed_status():
    with patch("tasks.file_tasks.update_job_status") as update:
        mark_job_error(uuid4(), "token")

    assert update.call_args.kwargs["new_status"] == "failed"
