import os
import re
import uuid
import tempfile
import hashlib
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import pymupdf4llm
import pymupdf
import tiktoken
from langchain_text_splitters import RecursiveCharacterTextSplitter

from helpers.dependencies import logger
from http_request.http_helpers import request_json
from helpers.dependencies import join_url
from schemas.api_request_errors import ApiRequestError
from schemas.file_job import FileJob
from schemas.file_chunk import FileChunkCreate
from repositories.minio import get_file_from_minio
from repositories.embeddings import create_embeddings


SCRAPPYS_SCRAPYARD_URL = os.getenv("SCRAPPYS_SCRAPYARD_URL", None)
FILE_JOBS_PATH = os.getenv("FILE_JOBS_PATH", "/api/v1/file-jobs")
FILES_PATH = os.getenv("FILES_PATH", "/api/v1/files")
FILE_CHUNKS_PATH = os.getenv("FILE_CHUNKS_PATH", "/api/v1/data/file-chunks")
SCRAPPY_COOKIE_NAME = os.getenv("SCRAPPY_COOKIE_NAME", "lowery_corp_access_token")
VISIBLE_FILE_STATUS_MAP = {
    "uploaded": "uploaded",
    "pending": "processing",
    "queued": "processing",
    "processing": "processing",
    "running": "processing",
    "cancellation_requested": "processing",
    "chunking": "processing",
    "embedding": "processing",
    "succeeded": "complete",
    "chunked": "complete",
    "ready": "complete",
    "complete": "complete",
    "dispatch_failed": "failed",
    "cancelled": "failed",
    "error": "failed",
    "failed": "failed",
}


def auth_headers(auth_token: str) -> dict[str, str]:
    return {"Cookie": f"{SCRAPPY_COOKIE_NAME}={auth_token}"}

# file parsing and chunking settings
ENCODING_NAME = "cl100k_base"
CHUNK_SIZE = 800
CHUNK_OVERLAP = 120
MAX_DOCUMENT_BYTES = int(os.getenv("MAX_DOCUMENT_BYTES", str(50 * 1024 * 1024)))
CHUNK_UPLOAD_WORKERS = max(1, min(16, int(os.getenv("CHUNK_UPLOAD_WORKERS", "4"))))


def require_scrappyard_config() -> tuple[str, str]:
    if SCRAPPYS_SCRAPYARD_URL is None:
        raise RuntimeError("SCRAPPYS_SCRAPYARD_URL must be configured")
    return SCRAPPYS_SCRAPYARD_URL, FILE_JOBS_PATH


def retrieve_job(job_id: str, auth_token: str) -> FileJob:
    scrappyard_url, file_jobs_path = require_scrappyard_config()
    url = join_url(scrappyard_url, f"{file_jobs_path}/{job_id}")
    headers = auth_headers(auth_token)
    response = request_json(method="GET", url=url, headers=headers)
    return FileJob(**response[0])


def update_job_status(job_id: str, new_status: str, auth_token: str) -> FileJob:
    scrappyard_url, file_jobs_path = require_scrappyard_config()
    url = join_url(scrappyard_url, f"{file_jobs_path}/{job_id}")

    headers = auth_headers(auth_token)
    payload = {"status": new_status}
    response = request_json(method="PATCH", url=url, headers=headers, body=payload)
    updated_job = FileJob(**response[0])

    if updated_job.status != new_status:
        raise RuntimeError(
            f"Expected job {job_id} to be {new_status}, got {updated_job.status}"
        )

    return updated_job


def update_file_status(
    user_file_id: str,
    new_status: str,
    auth_token: str,
    embedding_model: str | None = None,
    embedding_dimensions: int | None = None,
    chunk_count: int | None = None,
    token_count: int | None = None,
    parsed_at: str | None = None,
    indexed_at: str | None = None,
    ready_at: str | None = None,
) -> dict[str, Any]:
    scrappyard_url, _ = require_scrappyard_config()
    url = join_url(scrappyard_url, f"{FILES_PATH}/{user_file_id}")

    headers = auth_headers(auth_token)
    payload = {"status": new_status}
    if embedding_model:
        payload["embedding_model"] = embedding_model
        payload["embedding_provider"] = "openai" if embedding_model.startswith("openai:") else "local"
    if embedding_dimensions is not None:
        payload["embedding_dimensions"] = embedding_dimensions
    if chunk_count is not None:
        payload["chunk_count"] = chunk_count
    if token_count is not None:
        payload["token_count"] = token_count
    if parsed_at:
        payload["parsed_at"] = parsed_at
    if indexed_at:
        payload["indexed_at"] = indexed_at
    if ready_at:
        payload["ready_at"] = ready_at
    response = request_json(method="PATCH", url=url, headers=headers, body=payload)
    updated_file = response[0]

    if (
        isinstance(updated_file, dict)
        and "status" in updated_file
        and updated_file["status"] != VISIBLE_FILE_STATUS_MAP.get(new_status, new_status)
    ):
        raise RuntimeError(
            f"Expected file {user_file_id} to be {new_status}, got {updated_file['status']}"
        )

    return updated_file if isinstance(updated_file, dict) else {}


def extract_pdf_to_markdown(file_path: str) -> str:
    markdown = pymupdf4llm.to_markdown(file_path)
    if markdown.strip():
        return markdown
    # The layout extractor can discard simple text PDFs with long lines.
    # Keep the readable text when layout analysis returns an empty result.
    with pymupdf.open(file_path) as document:
        return "\n\n".join(page.get_text("text") for page in document)


def normalize_chunk_text(text: str) -> str:
    # Normalize line endings
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    # Strip leading/trailing whitespace from the whole chunk
    text = text.strip()

    # Remove trailing spaces from each line
    text = "\n".join(line.rstrip() for line in text.split("\n"))

    # Collapse excessive blank lines, but preserve paragraph breaks
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text


def get_token_count(text: str) -> int:
    encoding = tiktoken.get_encoding(ENCODING_NAME)
    return len(encoding.encode(text))


def get_content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_markdown(markdown_text: str) -> list[str]:
    splitter = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
        encoding_name=ENCODING_NAME,
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
        separators=[
            "\n## ",
            "\n### ",
            "\n#### ",
            "\n\n",
            "\n",
            " ",
            "",
        ],
    )

    return splitter.split_text(markdown_text)


def parse_file(
    bucket_name: str,
    storage_key: str,
) -> dict[str, Any]:
    job_file = get_file_from_minio(
        bucket_name=bucket_name,
        file_path=storage_key,
        max_bytes=MAX_DOCUMENT_BYTES,
    )

    if not job_file.get("ok"):
        logger.error(f"Failed to retrieve file from MinIO: {job_file.get('error')}")
        raise Exception(f"Failed to retrieve file from MinIO: {job_file.get('error')}")

    logger.info(f"Parsing file from bucket '{bucket_name}' with storage key '{storage_key}'")

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=True) as tmp_file:
        file_data = job_file.get("file_data")
        if not isinstance(file_data, bytes):
            raise ValueError("Expected 'file_data' to be of type 'bytes'")
        tmp_file.write(file_data)
        tmp_file.flush()

        markdown_text = extract_pdf_to_markdown(tmp_file.name)

    if not markdown_text.strip():
        raise ValueError("Document contains no extractable text")

    raw_chunks: list[str] = split_markdown(markdown_text)

    clean_chunks: list[str] = []

    for chunk in raw_chunks:
        clean_chunk = normalize_chunk_text(chunk)

        if clean_chunk:
            clean_chunks.append(clean_chunk)

    parsed_chunks: list[dict[str, Any]] = [
        {
            "chunk_index": index,
            "content": chunk,
            "content_hash": get_content_hash(chunk),
            "token_count": get_token_count(chunk),
            "chunk_size": CHUNK_SIZE,
            "chunk_overlap": CHUNK_OVERLAP,
            "encoding_name": ENCODING_NAME,
        }
        for index, chunk in enumerate(clean_chunks)
    ]

    return {
        "bucket_name": bucket_name,
        "storage_key": storage_key,
        "extractor_name": "pymupdf4llm",
        "extraction_format": "markdown",
        "extraction_text": markdown_text,
        "extraction_hash": get_content_hash(markdown_text),
        "token_count": get_token_count(markdown_text),
        "chunk_count": len(parsed_chunks),
        "chunks": parsed_chunks,
    }


def build_file_chunks(
    file_id: uuid.UUID,
    file_chunk_data: dict[str, Any],
    embedding_model: str | None = None,
) -> list[FileChunkCreate]:

    raw_chunks = file_chunk_data.get("chunks")
    if not isinstance(raw_chunks, list):
        raise ValueError("Parsed file data is missing a valid 'chunks' list")

    valid_chunks: list[dict[str, Any]] = []
    for chunk in raw_chunks:
        if not isinstance(chunk, dict):
            raise ValueError(f"Expected parsed chunk to be a dict, got {type(chunk)}")
        if str(chunk.get("content", "")).strip():
            valid_chunks.append(chunk)

    texts: list[str] = []
    for chunk in valid_chunks:
        content = chunk.get("content")
        if not isinstance(content, str):
            raise ValueError(f"Expected chunk content to be of type 'str', got {type(content)}")
        texts.append(content)

    embeddings = create_embeddings(texts, embedding_model=embedding_model)
    if len(embeddings) != len(valid_chunks):
        raise RuntimeError("Embedding count did not match chunk count")
    if embeddings and any(len(embedding) != len(embeddings[0]) for embedding in embeddings):
        raise RuntimeError("Embedding dimensions differed between document chunks")

    file_chunks: list[FileChunkCreate] = []
    for chunk, embedding in zip(valid_chunks, embeddings):
        if not embedding or len(embedding) > 16000:
            raise ValueError(
                f"Embedding for chunk {chunk.get('chunk_index', 0)} has {len(embedding)} dimensions; "
                "expected 1 to 16000"
            )
        file_chunks.append(
            FileChunkCreate(
                file_id=str(file_id),
                chunk_index=chunk.get("chunk_index", 0),
                chunk_text=chunk["content"],
                embedding=embedding,
                token_count=chunk.get("token_count", 0),
            )
        )

    return file_chunks


def push_chunks(
    new_chunks: list[FileChunkCreate],
    auth_token: str,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    scrappyard_url, _ = require_scrappyard_config()

    def post_chunk(chunk: FileChunkCreate) -> bool:
        try:
            request_json(
                method="POST",
                url=join_url(scrappyard_url, FILE_CHUNKS_PATH),
                headers=auth_headers(auth_token),
                body=chunk.model_dump(),
            )
        except ApiRequestError as exc:
            if exc.status_code != 409:
                raise
            logger.info(
                "File chunk already exists; skipping duplicate create",
                extra={
                    "file_id": chunk.file_id,
                    "chunk_index": chunk.chunk_index,
                },
            )
            return True
        return False

    skipped_conflicts = 0
    with ThreadPoolExecutor(max_workers=CHUNK_UPLOAD_WORKERS) as executor:
        for offset in range(0, len(new_chunks), CHUNK_UPLOAD_WORKERS):
            if check_cancelled is not None:
                check_cancelled()
            batch = new_chunks[offset:offset + CHUNK_UPLOAD_WORKERS]
            skipped_conflicts += sum(executor.map(post_chunk, batch))

    created_count = len(new_chunks) - skipped_conflicts
    return {
        "ok": True,
        "message": f"Pushed {created_count} chunks to the API; skipped {skipped_conflicts} existing chunks",
        "created_count": created_count,
        "skipped_conflicts": skipped_conflicts,
    }
