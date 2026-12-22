# Async Task API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add a private FastAPI task API backed by PostgreSQL/Alembic and Celery while preserving the existing document-processing task and making future async tasks registry-driven.

**Architecture:** FastAPI validates Vaults bearer tokens, validates a stable registered task type, writes durable task metadata to a dedicated PostgreSQL database, and dispatches a Celery task through RabbitMQ. Workers update the same task record with lifecycle and progress state. The API binds only to the configured private host interface and receives no public proxy route.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, SQLAlchemy async, asyncpg, Alembic, Celery, RabbitMQ, PostgreSQL, pytest/httpx.

**Spec:** `docs/superpowers/specs/2026-12-06-async-task-api-design.md`

## Global Constraints

- Expose only the stable `documents.process` task type in the first release.
- Reject arbitrary Celery task names at the API boundary.
- Require `Idempotency-Key` for duplicate-safe submission; requests without it create independent tasks.
- Store task metadata in a dedicated PostgreSQL database/schema owned by this service.
- Validate `Authorization: Bearer <token>` through Vaults `GET /api/v1/auth/me`; never persist the token.
- Use cooperative cancellation; do not force-kill worker processes.
- Do not add a public domain-forward proxy route.
- Preserve existing document-processing Celery entry points and external API behavior.
- Do not expose secrets in logs, task payloads, results, or documentation.

## Review Focus

- A caller retry with the same authenticated actor and `Idempotency-Key` returns one task rather than dispatching a duplicate; test in API task-submission tests.
- A broker publish failure leaves a durable `dispatch_failed` record and does not return a false queued response; test in the dispatch service tests.
- A worker crash or retry cannot overwrite a terminal task state; test repository state-transition tests.
- A cancellation race results in cooperative cancellation only and never marks a successfully completed task cancelled; test cancellation service tests.
- Vaults failure, malformed identity, missing bearer header, and cross-owner task access produce safe HTTP responses; test auth/API tests.

## Implementation Recommendations

- Use an API-owned task table as the source of truth; treat Celery state and RabbitMQ delivery as execution details.
- Use a transactional dispatch protocol: create the task row and an outbox row in one PostgreSQL transaction, then publish pending outbox messages from a small dispatcher/reconciler. Mark the task `dispatch_failed` only after bounded publish retries; never report a task as running solely from a broker acknowledgement.
- Use explicit state-transition guards. `queued` may become `running`, `cancellation_requested`, or `dispatch_failed`; `running` may become `succeeded`, `failed`, `cancellation_requested`, or `cancelled`; terminal states never change. A cancellation observed after successful completion must not rewrite `succeeded`.
- Use Celery `acks_late=True`, reject/requeue on worker loss, and bounded task retries. A reconciler marks stale `running` records failed or retryable after a configurable timeout rather than leaving them indefinitely active.
- Make progress monotonic by default: percentages cannot decrease, and every update carries the API task UUID for correlation. Store the Celery task ID and existing document/file-job IDs separately for diagnostics.
- Store only validated input, bounded result/error data, and safe actor fields. Reject known secret-like input keys and redact error strings before persistence/logging. Add configurable task-record retention and a cleanup task.
- Use a dedicated PostgreSQL database/schema and an independent Alembic chain. Startup should verify the migration head rather than silently auto-migrating production data.
- Bind Uvicorn to `API_HOST` with a private default such as `100.79.167.31`, not `0.0.0.0`; expose port `8001` only where the private network requires it. Do not modify the public proxy configuration.
- Use a standard response envelope for task records and safe errors, ISO-8601 UTC timestamps, UUID strings, `202` for accepted submissions, `200` for reads/cancellation, `401` for auth failures, `403` for ownership failures, `404` for unknown tasks/types, and `422` for invalid input.
- Make readiness verify database connectivity, migration-head compatibility, and broker connectivity/configuration; keep liveness process-only.

### Task 1: Dependencies and persistence foundation

**Files:**
- Modify: `requirements.txt`
- Create: `db/base.py`, `db/models.py`, `db/session.py`
- Create: `alembic.ini`, `alembic/env.py`, `alembic/script.py.mako`
- Create: `alembic/versions/0001_create_tasks.py`
- Test: `tests/db/test_task_model.py`, `tests/db/test_migrations.py`

- [ ] Write failing model and migration tests for task columns, statuses, indexes, and empty-database upgrade.
- [ ] Run focused tests and confirm they fail because the persistence layer is missing.
- [ ] Add SQLAlchemy async engine/session configuration, typed task model, enums/constants, and Alembic metadata wiring.
- [ ] Add the initial migration for task records, actor-scoped idempotency, timestamps, progress, result/error JSON, and indexes.
- [ ] Run focused tests against SQLite for model behavior and disposable PostgreSQL for migration behavior when available.
- [ ] Commit the persistence foundation.

### Task 2: Vaults authentication and API schemas

**Files:**
- Create: `api/auth.py`, `api/schemas.py`, `api/dependencies.py`
- Modify: `auth/dependencies.py` only where shared client behavior is safely reusable
- Test: `tests/api/test_auth.py`, `tests/api/test_schemas.py`

- [ ] Write failing tests for bearer extraction, Vaults `/api/v1/auth/me` calls, malformed identity, 401 mapping, and request/response validation.
- [ ] Run focused tests and confirm expected RED failures.
- [ ] Implement a reusable async Vaults auth client and typed actor context; redact tokens from all errors and logs.
- [ ] Implement task request, progress, task response, task-type, and safe-error schemas with bounded JSON fields.
- [ ] Run focused tests and confirm GREEN.
- [ ] Commit authentication and schema support.

### Task 3: Registry and durable task service

**Files:**
- Create: `tasks/registry.py`, `tasks/context.py`, `services/task_service.py`, `repositories/tasks.py`
- Modify: `worker/celery_app.py`
- Test: `tests/tasks/test_registry.py`, `tests/services/test_task_service.py`, `tests/repositories/test_tasks.py`

- [ ] Write failing tests for registration, unknown types, typed input validation, progress updates, owner checks, idempotency, terminal-state protection, and cancellation requests.
- [ ] Run focused tests and confirm RED.
- [ ] Implement registry descriptors and handler context with progress reporter and cancellation checker.
- [ ] Implement transactional task repository/service operations and safe state transition rules.
- [ ] Add a generic internal Celery dispatch task that resolves only registered task descriptors.
- [ ] Run focused tests and confirm GREEN.
- [ ] Commit registry and task service.

### Task 4: FastAPI endpoints and health checks

**Files:**
- Create: `api/app.py`, `api/routes/tasks.py`, `api/routes/health.py`
- Create: `main.py`
- Test: `tests/api/test_tasks.py`, `tests/api/test_health.py`

- [ ] Write failing API tests for authentication, task creation, idempotency, status lookup, cross-owner denial, cancellation, task types, and health endpoints.
- [ ] Run the focused API tests and confirm RED.
- [ ] Implement FastAPI dependency wiring, routes, status codes, exception mapping, and private-host configuration.
- [ ] Implement ready checks for PostgreSQL, RabbitMQ configuration, and Alembic current-head readiness.
- [ ] Run focused API tests and confirm GREEN.
- [ ] Commit the API.

### Task 5: Preserve and adapt document processing

**Files:**
- Create: `tasks/registered/document_processing.py`
- Modify: `tasks/file_tasks.py`, `tasks/__init__.py`
- Test: `tests/tasks/test_document_processing_registration.py`, existing document tests as discovered

- [ ] Write failing tests proving `documents.process` is registered with a typed input schema and preserves the current processing result contract.
- [ ] Run focused tests and confirm RED.
- [ ] Adapt the current processing pipeline behind the registry handler without removing legacy Celery entry points.
- [ ] Add progress checkpoints and cooperative cancellation checks around retrieval, parsing, chunking, embedding, and final status updates.
- [ ] Run focused task tests and confirm GREEN.
- [ ] Commit the document task adapter.

### Task 6: Compose, configuration, and runtime integration

**Files:**
- Modify: `docker-compose.yaml`, `Dockerfile`, `requirements.txt`, `.env.example` or create it if absent
- Modify: `worker/celery_app.py`, `worker/worker.py`, `worker/beat.py`
- Test: `tests/test_compose_config.py`

- [ ] Write configuration tests for explicit broker credentials, API/database URLs, private bind address, and service commands.
- [ ] Run them RED against the current Compose configuration.
- [ ] Add API and PostgreSQL services, explicit environment wiring, migration startup behavior, corrected broker configuration, and internal-only API binding.
- [ ] Validate Compose syntax and run the available service-level smoke checks.
- [ ] Commit runtime integration.

### Task 7: Documentation and final verification

**Files:**
- Modify: `README.md`, `APP_STRUCTURE_BLUEPRINT.md`, `instructions.md`
- Create: `docs/api.md`, `docs/adding-a-task.md`, `.env.example`

- [ ] Write documentation checks for required endpoint, task registry, auth, migration, and private-deployment claims.
- [ ] Update all docs from the obsolete FastAPI/app layout to the implemented architecture.
- [ ] Run the complete test suite, migration gate, Compose config validation, compile/lint checks, and private API smoke test if dependencies are available.
- [ ] Review diff, scan additions for secrets, verify branch and worktree state, and commit documentation.
