from unittest.mock import ANY, patch
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pymupdf

from tasks.registered.document_processing import DocumentProcessInput, handle_document_process
from tasks.file_tasks import mark_job_error, process_file_job, set_job_status, start_job
from repositories.process_documents import build_file_chunks, extract_pdf_to_markdown, push_chunks, update_file_status
from schemas.file_chunk import FileChunkCreate
from repositories.litellmProvider import create_local_embeddings
from repositories.embeddings import create_embeddings
from schemas.api_request_errors import ApiRequestError


class Context:
    def __init__(self):
        self.events = []

    def is_cancelled(self):
        return False

    def report_progress(self, *args):
        return None

    def record_event(self, event, details=None):
        self.events.append((event, details))


def test_document_handler_uses_shared_process_file_job(monkeypatch):
    expected = {"final_status": "complete", "chunk_count": 1}
    context = Context()
    with patch("tasks.file_tasks.process_file_job", return_value=expected) as process:
        result = handle_document_process(
            context,
            DocumentProcessInput(
                file_id="file",
                storage_key="home/file.pdf",
                user_id="user",
                file_job_id="job",
                auth_token="session",
                embedding_model="text-embedding-qwen3-embedding-0.6b",
            ),
        )
    assert result == expected
    process.assert_called_once_with(
        file_id="file",
        file_job_id="job",
        bucket_name="user-user-bucket",
        storage_key="home/file.pdf",
        auth_token="session",
        embedding_model="text-embedding-qwen3-embedding-0.6b",
        is_cancelled=context.is_cancelled,
        record_step=ANY,
    )
    process.call_args.kwargs["record_step"]("parse_file", "step_started")
    assert context.events == [("step_started", {"step": "parse_file"})]


def test_document_handler_marks_failed_file_and_job_when_processing_fails():
    context = Context()
    file_id, job_id = str(uuid4()), str(uuid4())
    with (
        patch("tasks.file_tasks.process_file_job", side_effect=ValueError("No extractable text")),
        patch("tasks.file_tasks.mark_job_error") as mark_job,
        patch("tasks.file_tasks.mark_file_error") as mark_file,
    ):
        with pytest.raises(ValueError, match="No extractable text"):
            handle_document_process(
                context,
                DocumentProcessInput(
                    file_id=file_id, storage_key="home/empty.pdf", user_id="owner",
                    file_job_id=job_id, auth_token="session", embedding_model="qwen3-embedding-0.6b",
                ),
            )
    mark_job.assert_called_once_with(job_id, "session")
    mark_file.assert_called_once_with(file_id, "session")


def test_markdown_extractor_reads_a_simple_text_pdf(tmp_path):
    path = tmp_path / "text.pdf"
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Scrappy processing check. Verification phrase: silver orchard 73. This document is used only for the production upload and chat test.")
    document.save(path)
    document.close()
    assert "silver orchard 73" in extract_pdf_to_markdown(str(path))


def test_process_file_job_uses_file_stages_and_api_job_statuses():
    file_id = uuid4()
    job_id = uuid4()
    events = []

    with (
        patch("tasks.file_tasks.authenticate_token", return_value=SimpleNamespace(user_id="owner")),
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="pending")),
        patch("tasks.file_tasks.update_file_status", side_effect=lambda **kwargs: events.append(("file", kwargs["new_status"]))),
        patch("tasks.file_tasks.update_job_status", side_effect=lambda **kwargs: events.append(("job", kwargs["new_status"]))),
        patch("tasks.file_tasks.parse_file", side_effect=lambda **kwargs: events.append(("parse", None)) or {"chunks": [{"content": "hello"}], "token_count": 1}),
        patch("tasks.file_tasks.build_file_chunks", side_effect=lambda **kwargs: events.append(("embed", kwargs["embedding_model"])) or [SimpleNamespace(embedding=[0.1, 0.2])]),
        patch("tasks.file_tasks.push_chunks", return_value={"ok": True}),
    ):
        result = process_file_job(
            file_id=file_id,
            file_job_id=job_id,
            bucket_name="user-owner-bucket",
            storage_key="file.pdf",
            auth_token="token",
            embedding_model="requested-model",
        )

    assert result["final_status"] == "complete"
    assert result["embedding_model"] == "requested-model"
    assert result["embedding_dimensions"] == 2
    assert result["chunk_count"] == 1
    assert result["token_count"] == 1
    assert events == [
        ("job", "queued"),
        ("job", "running"),
        ("job", "processing"),
        ("file", "processing"),
        ("file", "chunking"),
        ("parse", None),
        ("file", "embedding"),
        ("embed", "requested-model"),
        ("file", "complete"),
        ("job", "chunked"),
    ]


def test_process_file_job_rejects_empty_text_before_embedding():
    with (
        patch("tasks.file_tasks.authenticate_token", return_value=SimpleNamespace(user_id="owner")),
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="processing")),
        patch("tasks.file_tasks.update_job_status"),
        patch("tasks.file_tasks.update_file_status") as update_file,
        patch("tasks.file_tasks.parse_file", return_value={"chunks": [], "token_count": 0}),
        patch("tasks.file_tasks.build_file_chunks") as build,
        patch("tasks.file_tasks.push_chunks") as push,
    ):
        with pytest.raises(ValueError, match="no extractable text"):
            process_file_job(
                file_id=uuid4(), file_job_id=uuid4(), bucket_name="user-owner-bucket",
                storage_key="empty.pdf", auth_token="token", embedding_model="qwen3-embedding-0.6b",
            )
    build.assert_not_called()
    push.assert_not_called()
    assert "complete" not in [call.kwargs["new_status"] for call in update_file.call_args_list]


def test_process_file_job_records_failed_step_without_private_inputs():
    steps = []
    with (
        patch("tasks.file_tasks.authenticate_token", return_value=SimpleNamespace(user_id="owner")),
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="processing")),
        patch("tasks.file_tasks.update_file_status"),
        patch("tasks.file_tasks.parse_file", side_effect=RuntimeError("private parse detail")),
    ):
        with pytest.raises(RuntimeError, match="private parse detail"):
            process_file_job(
                file_id=uuid4(), file_job_id=uuid4(), bucket_name="user-owner-bucket",
                storage_key="private/file.pdf", auth_token="private-token",
                record_step=lambda step, event: steps.append((step, event)),
            )
    assert steps == [
        ("authenticate", "step_started"),
        ("authenticate", "step_completed"),
        ("start_job", "step_started"),
        ("start_job", "step_completed"),
        ("parse_file", "step_started"),
        ("parse_file", "step_failed"),
    ]


def test_process_file_job_rejects_bucket_for_other_user():
    with (
        patch("tasks.file_tasks.authenticate_token", return_value=SimpleNamespace(user_id="owner")),
        patch("tasks.file_tasks.parse_file") as parse,
    ):
        with pytest.raises(PermissionError, match="bucket"):
            process_file_job(
                file_id=uuid4(), file_job_id=uuid4(), bucket_name="user-other-bucket",
                storage_key="file.pdf", auth_token="token",
            )
    parse.assert_not_called()


def test_process_file_job_stops_before_parsing_when_cancelled():
    with (
        patch("tasks.file_tasks.authenticate_token", return_value=SimpleNamespace(user_id="owner")),
        patch("tasks.file_tasks.update_job_status"),
        patch("tasks.file_tasks.update_file_status"),
        patch("tasks.file_tasks.parse_file") as parse,
    ):
        from tasks.context import TaskCancelled

        with pytest.raises(TaskCancelled):
            process_file_job(
                file_id=uuid4(), file_job_id=uuid4(), bucket_name="user-owner-bucket",
                storage_key="file.pdf", auth_token="token", is_cancelled=lambda: True,
            )
    parse.assert_not_called()


def test_mark_job_error_uses_failed_status():
    with patch("tasks.file_tasks.update_job_status") as update:
        mark_job_error(uuid4(), "token")

    assert update.call_args.kwargs["new_status"] == "failed"


def test_required_job_status_retries_transient_api_failure():
    with (
        patch("tasks.file_tasks.update_job_status", side_effect=[ApiRequestError("temporary", status_code=503), None]) as update,
        patch("tasks.file_tasks.time.sleep") as sleep,
    ):
        set_job_status(job_id=uuid4(), status="chunked", auth_token="token")
    assert update.call_count == 2
    sleep.assert_called_once_with(1)


def test_start_job_resumes_queued_job_without_resetting_it():
    job_id = uuid4()
    with (
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="queued")),
        patch("tasks.file_tasks.update_job_status") as update,
    ):
        start_job(job_id, "token")

    assert [call.kwargs["new_status"] for call in update.call_args_list] == ["running", "processing"]


def test_start_job_can_retry_failed_or_already_chunked_job():
    job_id = uuid4()
    with (
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="failed")),
        patch("tasks.file_tasks.update_job_status") as update,
    ):
        start_job(job_id, "token")
    assert [call.kwargs["new_status"] for call in update.call_args_list] == [
        "pending", "queued", "running", "processing",
    ]

    with (
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="chunked")),
        patch("tasks.file_tasks.update_job_status") as update,
    ):
        start_job(job_id, "token")
    update.assert_not_called()


def test_file_status_update_accepts_visible_api_status():
    with (
        patch("repositories.process_documents.require_scrappyard_config", return_value=("https://example.test", "/jobs")),
        patch("repositories.process_documents.request_json", return_value=({"status": "processing"}, {})) as request,
    ):
        update_file_status("file-id", "embedding", "token")

    assert request.call_args.kwargs["body"] == {"status": "embedding"}


def test_completed_file_saves_actual_embedding_details():
    with (
        patch("repositories.process_documents.require_scrappyard_config", return_value=("https://example.test", "/jobs")),
        patch("repositories.process_documents.request_json", return_value=({"status": "complete"}, {})) as request,
    ):
        update_file_status(
            "file-id", "complete", "token",
            embedding_model="openai:text-embedding-3-small", embedding_dimensions=1536,
            chunk_count=4, token_count=128,
            parsed_at="2026-12-26T12:00:00+00:00",
            indexed_at="2026-12-26T12:01:00+00:00",
            ready_at="2026-12-26T12:01:00+00:00",
        )

    assert request.call_args.kwargs["body"] == {
        "status": "complete", "embedding_model": "openai:text-embedding-3-small",
        "embedding_provider": "openai", "embedding_dimensions": 1536,
        "chunk_count": 4, "token_count": 128,
        "parsed_at": "2026-12-26T12:00:00+00:00",
        "indexed_at": "2026-12-26T12:01:00+00:00",
        "ready_at": "2026-12-26T12:01:00+00:00",
    }


def test_local_embeddings_helper_returns_vectors_synchronously(monkeypatch):
    monkeypatch.setenv("LITE_LLM_EMBEDDING_MODEL", "default-model")
    monkeypatch.setenv("LITE_LLM_BASE_URL", "http://localhost:1234")
    monkeypatch.setenv("LITE_LLM_KEY", "sk-test-key")
    with patch("repositories.litellmProvider.embedding", return_value=SimpleNamespace(data=[{"embedding": [1.0, 2.0]}])) as embed:
        assert create_local_embeddings(["hello"], embedding_model="text-embedding-qwen3-embedding-0.6b") == [[1.0, 2.0]]
        assert create_local_embeddings(["hello"], embedding_model="ollama/nomic-embed-text") == [[1.0, 2.0]]

    assert [call.kwargs["model"] for call in embed.call_args_list] == [
        "openai/qwen3-embedding-0.6b",
        "ollama/nomic-embed-text",
    ]
    assert all(call.kwargs["api_key"] == "sk-test-key" for call in embed.call_args_list)


def test_build_file_chunks_passes_requested_embedding_model():
    with patch("repositories.process_documents.create_embeddings", return_value=[[1.0] * 1024]) as embed:
        chunks = build_file_chunks(
            uuid4(),
            {"chunks": [{"chunk_index": 0, "content": "hello", "token_count": 1}]},
            embedding_model="requested-model",
        )

    assert len(chunks) == 1
    assert len(chunks[0].embedding) == 1024
    assert chunks[0].embedding == [1.0] * 1024
    embed.assert_called_once_with(["hello"], embedding_model="requested-model")


def test_build_file_chunks_rejects_oversized_embedding():
    with patch("repositories.process_documents.create_embeddings", return_value=[[1.0] * 16001]):
        with pytest.raises(ValueError, match="16001 dimensions"):
            build_file_chunks(uuid4(), {"chunks": [{"chunk_index": 0, "content": "hello"}]})


def test_chunk_upload_checks_cancellation_between_batches():
    chunks = [FileChunkCreate(
        file_id=str(uuid4()), chunk_index=index, chunk_text="hello",
        embedding=[1.0], token_count=1,
    ) for index in range(5)]
    checks = []
    with (
        patch("repositories.process_documents.require_scrappyard_config", return_value=("https://example.test", "/jobs")),
        patch("repositories.process_documents.request_json", return_value=({}, {})) as request,
    ):
        result = push_chunks(chunks, "token", check_cancelled=lambda: checks.append(True))

    assert result["created_count"] == 5
    assert request.call_count == 5
    assert len(checks) == 2


def test_embedding_router_uses_selected_provider():
    with patch("repositories.embeddings.create_local_embeddings", return_value=[[1.0]]) as local:
        assert create_embeddings(["hello"], "qwen3-embedding-0.6b") == [[1.0]]
    local.assert_called_once_with(["hello"], embedding_model="qwen3-embedding-0.6b")

    with patch("repositories.openai.create_openai_embeddings", return_value=[[2.0]]) as direct:
        assert create_embeddings(["hello"], "openai:text-embedding-3-small") == [[2.0]]
    direct.assert_called_once_with(["hello"], model="text-embedding-3-small")


def test_openai_embeddings_use_selected_model_without_padding(monkeypatch):
    from repositories.openai import create_openai_embeddings

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    response = SimpleNamespace(data=[SimpleNamespace(embedding=[0.25] * 1536)])
    with patch("repositories.openai.OpenAI") as client:
        client.return_value.embeddings.create.return_value = response
        vectors = create_openai_embeddings(["hello"], "text-embedding-3-small")

    assert len(vectors[0]) == 1536
    assert client.return_value.embeddings.create.call_args.kwargs["model"] == "text-embedding-3-small"
    assert "dimensions" not in client.return_value.embeddings.create.call_args.kwargs
