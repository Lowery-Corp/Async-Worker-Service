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

The regular Compose file publishes the API on the development node's Tailscale
address, `100.79.167.31:8001`. The deploy override publishes it on the
production node at `100.92.3.100:8001`.
It is intentionally not added to the public domain-forward proxy.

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

## Production deployment

The production node is `async-worker-node` (`100.92.3.100`). Its deployment
uses both Compose files and an image tag built by CI. With the node's `.env`
present, a manual run looks like:

```bash
export OFFLOAD_TASKS_IMAGE=your-dockerhub-user/offload-tasks:your-commit-sha
docker compose -f docker-compose.yaml -f docker-compose.deploy.yml config --quiet
docker compose -f docker-compose.yaml -f docker-compose.deploy.yml pull api worker beat flower
docker compose -f docker-compose.yaml -f docker-compose.deploy.yml up -d --no-build
```

The deploy override publishes the API on `100.92.3.100:8001` and RabbitMQ
on `100.92.3.100:5672`. The deployment workflow copies both files and uses
the commit tagged image built in CI.

The development override publishes the API and RabbitMQ on
`100.79.167.31:8004` and `100.79.167.31:5673` respectively.

## Existing document processing

The existing Celery document-processing entry points remain available. The registry adapter exposes the same processing behavior as `documents.process`, including MinIO retrieval, PDF parsing, chunking, embeddings, Scrappyard updates, and final status updates.

## Adding async work

New processes implement a typed registered task handler and report progress through the task context. The API and persistence layer do not change. Follow `docs/adding-a-task.md`.
