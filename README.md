# Async Worker Service

Private asynchronous task service for long-running work. Internal services submit registered task types through FastAPI; Celery workers execute them through RabbitMQ; PostgreSQL stores durable task status and progress; Alembic versions the schema.

## Architecture

- FastAPI: private task submission/status API
- Vaults: bearer-token validation through `GET /api/v1/auth/me`
- PostgreSQL: durable task metadata and progress
- Alembic: database migration ownership
- RabbitMQ: Celery broker
- Celery worker and Beat: execution and scheduled maintenance
- Flower: local/private monitoring only

The API is published on the private development host at port `8001` by Compose. It is intentionally not added to the public domain-forward proxy.

## API flow

1. A service sends `Authorization: Bearer <Vaults token>` and an `Idempotency-Key`.
2. `POST /api/v1/tasks` validates the token and registered input schema, persists a task, and returns `202` with a UUID.
3. The caller polls `GET /api/v1/tasks/{task_id}` for status and progress.
4. The caller may request cooperative cancellation with `POST /api/v1/tasks/{task_id}/cancel`.

The first public task type is `documents.process`. See `docs/api.md` and `docs/adding-a-task.md`.

## Development

```bash
cp .env.example .env
# Set private database/broker passwords and Vaults settings.
docker compose up -d --build
curl http://100.79.167.31:8001/health/ready
```

The API, database, and broker are bound to private/local interfaces. Do not put `.env` under version control.

## Existing document processing

The existing Celery document-processing entry points remain available. The registry adapter exposes the same processing behavior as `documents.process`, including MinIO retrieval, PDF parsing, chunking, embeddings, Scrappyard updates, and final status updates.

## Adding async work

New processes implement a typed registered task handler and report progress through the task context. The API and persistence layer do not change. Follow `docs/adding-a-task.md`.
