# App Structure Blueprint

## Runtime boundaries

- `api/`: FastAPI application, authentication dependency, request/response schemas, routes.
- `db/`: SQLAlchemy model and database session configuration.
- `alembic/`: versioned PostgreSQL schema migrations.
- `repositories/`: external integrations and task-record persistence.
- `services/`: task submission and lifecycle orchestration.
- `tasks/registry.py`: stable task-type registry; the API never accepts arbitrary Celery names.
- `tasks/context.py`: handler context for progress and cooperative cancellation.
- `tasks/registered/`: public registered task handlers, including `documents.process`.
- `tasks/file_tasks.py`: legacy document-processing Celery entry points retained for compatibility.
- `worker/`: Celery app, generic registered-task dispatcher, worker and Beat entry points.

## Task lifecycle

`queued -> running -> succeeded|failed|cancelled`

A queued task may become `cancellation_requested` or `dispatch_failed`. A running task may receive a cancellation request. Terminal states are immutable. Progress is monotonic from 0 to 100 and is persisted with a safe message and metadata.

## Persistence

PostgreSQL stores task UUID, stable task type, owner identity, validated input, bounded result/error data, progress, Celery task ID, idempotency key, and lifecycle timestamps. Tokens must not be stored. Alembic owns the migration chain: add a versioned migration for schema changes and apply it with `alembic upgrade head`. Do not edit the schema manually or create tables during application import.

## Extension contract

To add a long-running process:

1. Define a Pydantic input model.
2. Implement a handler accepting `TaskContext` and the validated input.
3. Report meaningful progress and check `context.is_cancelled()` at safe checkpoints.
4. Register a stable task type with `TaskDefinition`.
5. Add unit/API tests and documentation.

No API route, database table, or broker redesign is required for a new task type.
