from unittest.mock import patch

from tasks.registered.document_processing import DocumentProcessInput, handle_document_process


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
