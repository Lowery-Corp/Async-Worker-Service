from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tasks.registered.document_processing import DocumentProcessInput, handle_document_process
from tasks.file_tasks import mark_job_error, process_file_job, start_job
from repositories.process_documents import build_file_chunks, update_file_status
from repositories.litellmProvider import create_local_embeddings
from repositories.embeddings import create_embeddings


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
    )


def test_process_file_job_uses_file_stages_and_api_job_statuses():
    file_id = uuid4()
    job_id = uuid4()
    events = []

    with (
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="pending")),
        patch("tasks.file_tasks.update_file_status", side_effect=lambda **kwargs: events.append(("file", kwargs["new_status"]))),
        patch("tasks.file_tasks.update_job_status", side_effect=lambda **kwargs: events.append(("job", kwargs["new_status"]))),
        patch("tasks.file_tasks.parse_file", side_effect=lambda **kwargs: events.append(("parse", None)) or {"chunks": [], "token_count": 0}),
        patch("tasks.file_tasks.build_file_chunks", side_effect=lambda **kwargs: events.append(("embed", kwargs["embedding_model"])) or []),
        patch("tasks.file_tasks.push_chunks", return_value={"ok": True}),
    ):
        result = process_file_job(
            file_id=file_id,
            file_job_id=job_id,
            bucket_name="bucket",
            storage_key="file.pdf",
            auth_token="token",
            embedding_model="requested-model",
        )

    assert result["final_status"] == "complete"
    assert result["embedding_model"] == "requested-model"
    assert result["embedding_dimensions"] is None
    assert result["chunk_count"] == 0
    assert result["token_count"] == 0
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


def test_mark_job_error_uses_failed_status():
    with patch("tasks.file_tasks.update_job_status") as update:
        mark_job_error(uuid4(), "token")

    assert update.call_args.kwargs["new_status"] == "failed"


def test_start_job_resumes_queued_job_without_resetting_it():
    job_id = uuid4()
    with (
        patch("tasks.file_tasks.retrieve_job", return_value=SimpleNamespace(status="queued")),
        patch("tasks.file_tasks.update_job_status") as update,
    ):
        start_job(job_id, "token")

    assert [call.kwargs["new_status"] for call in update.call_args_list] == ["running", "processing"]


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
