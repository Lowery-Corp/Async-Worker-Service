# Codebase review — 2026-12-26

## Scope

Static review of the current FastAPI, Celery, document processing, persistence, Compose, and test paths. Findings describe behavior visible in this repository; they do not assume a particular production database, broker, or upstream API configuration. No application code was changed for this review.

## Findings

### Critical

1. **Caller-controlled bucket selection can read another user's document.** The submit route replaces `auth_token` with the authenticated token, but accepts the caller's `user_id` and `storage_key` without tying them to that actor (`api/routes/tasks.py:63-66`, `tasks/registered/document_processing.py:7-22`). The handler constructs a bucket from that `user_id`, and `parse_file` reads it through the MinIO root client (`repositories/process_documents.py:212-219`, `repositories/minio.py:15-25,88-97`). A caller who knows another user's ID and object key could make this worker read and send that document to an embedding provider before any downstream file API authorization is checked. **Action:** derive the bucket owner from the authenticated actor or resolve the file and job through an authorized API before reading MinIO; verify that the file, job, storage key, and actor all match.

2. **Local Docker builds can package `.env` secrets.** The repository has a local `.env` and no `.dockerignore`, while the Dockerfile runs `COPY . .` (`Dockerfile:22-23`). Git ignore rules do not exclude files from a Docker build context. A local image can therefore contain credentials even if the production CI checkout does not. **Action:** add a `.dockerignore` excluding `.env`, `.git`, caches, and local artifacts; verify the built image contains no `.env`.

### High

3. **A task can be persisted without a durable dispatch request.** Submission commits a queued row, publishes to RabbitMQ, then commits the Celery ID separately (`services/task_service.py:21-32`, `api/routes/tasks.py:69-76`). A process crash between these steps leaves a queued row that is never published, or a published message whose task row lacks the Celery ID. The latter can be published again on an idempotent request. **Action:** use a transactional outbox and reconciler, or another explicit recovery protocol; make the worker claim idempotent.

4. **Duplicate delivery can execute terminal tasks again.** The worker loads a task and calls `update_status(...RUNNING)` without an atomic claim or a terminal-state exit (`worker/dispatch.py:25-42`). `update_status` returns unchanged for terminal rows, but the worker proceeds to the handler (`repositories/tasks.py:17-20`, `worker/dispatch.py:51-55`). Celery late acknowledgements and repeated publishes can therefore repeat parsing, embedding, and chunk writes. **Action:** atomically transition only `queued` tasks to `running`, check the affected row count, and skip already claimed or terminal tasks.

5. **Cancellation does not stop an active document job.** The document handler checks cancellation only before it calls `process_file_job` (`tasks/registered/document_processing.py:17-23`). Parsing, embeddings, and per-chunk uploads run without another check (`tasks/file_tasks.py:169-192`). A cancellation request can mark the task cancelled after the file and job have been completed. **Action:** pass the task context into processing and check cancellation between retrieval, parsing, embedding, and upload batches; define how upstream file/job states are reconciled on cancellation.

6. **Session tokens are retained in task records.** The submit route injects the bearer token into document input, and `create_task` persists the validated input as JSON (`api/routes/tasks.py:63-66`, `services/task_service.py:16-21`, `db/models.py:38`). This keeps a reusable credential in the task table for its retention lifetime, even though the API response omits it. **Action:** exchange it for a scoped, short-lived worker credential or a secret reference; set a retention limit and remove existing stored tokens as part of migration.

7. **Remote job and file completion is not atomic.** The worker uploads chunks, marks the file `complete`, then marks the job `chunked` (`tasks/file_tasks.py:178-192`). If the job update fails, the file remains complete while the job does not. A retry can also encounter previously uploaded chunks and conflict handling treats every 409 as a valid duplicate (`repositories/process_documents.py:322-345`). **Action:** define one authoritative completion state, verify duplicate content on conflicts, and add a reconciliation step for partial completion.

### Medium

8. **A legacy Celery entry point fails immediately with `NameError`.** `process_document` calls `get_auth_token()` (`tasks/file_tasks.py:267-271`), but the function is defined only in `auth/dependencies.py` and is never imported into `tasks/file_tasks.py`. **Action:** import it or retire this entry point, and add one test that invokes it.

9. **Chunk uploads are serialized into one HTTP request per chunk.** `push_chunks` loops over chunks and posts each one in sequence (`repositories/process_documents.py:322-345`). Large documents incur one network round trip per chunk and can hold a Celery worker for a long time. Parsing also reads the full object into memory (`repositories/minio.py:88-97`). **Action:** add a bulk chunk endpoint or bounded concurrency with retry checkpoints; bound document size and memory use.

10. **Readiness reports success when the database is unavailable.** `/health/ready` catches a database exception and returns `{"status":"not_ready"}` with HTTP 200 (`api/routes/health.py:7-13`). HTTP health probes will treat that response as ready. **Action:** return 503 on dependency failure and test both paths.

11. **Operational checks and documentation do not cover the current behavior.** Tests largely mock the document workflow, while no test exercises the database claim, publish race, cancellation during processing, or the legacy entry point (`tests/test_document_task.py`, `tests/test_registry.py`). `docs/api.md:29` still says vectors are padded to 1536, but `repositories/process_documents.py:296-315` retains native lengths and allows up to 16000. **Action:** add focused integration tests for lifecycle boundaries and update the API document to match the current vector contract.

## Recommended order

1. Bind document ownership to the authenticated actor and exclude secrets from Docker images and task rows.
2. Make dispatch and worker claiming recoverable and idempotent.
3. Add cancellation checkpoints and a reconciliation policy for partial document completion.
4. Fix the legacy entry point and readiness response; then improve chunk throughput and coverage.

## Implementation follow-up

The review above describes the pre-fix snapshot. Subsequent changes enforce token-derived bucket ownership, exclude `.env` from Docker builds, add atomic task claiming and queued-task redispatch, add cancellation checkpoints, return HTTP 503 from readiness failures, retire the legacy polling task, bound PDF reads, upload chunks in bounded batches, and expand tests. The user chose to retain the current task-row token storage for worker restart recovery; finding 6 is an accepted risk. Required file and job status writes now retry transient API failures. Completion remains a two-request operation and needs an upstream transaction or reconciliation contract to guarantee atomicity.
