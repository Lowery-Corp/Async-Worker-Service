# Async Worker Service

Private asynchronous task service for long-running work. Internal services submit registered task types through FastAPI; Celery workers execute them through RabbitMQ; PostgreSQL stores durable task status and progress; Alembic versions the schema.

## Architecture

- FastAPI: private task submission/status API
- Vaults: bearer-token validation through `/api/v1/auth/me`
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
   A queued-task reconciler retries broker publication after transient failures.
3. The caller polls `GET /api/v1/tasks/{task_id}` for status and progress.
4. The caller may request cooperative cancellation with `POST /api/v1/tasks/{task_id}/cancel`.
5. The owner reads timestamped attempt history at `GET /api/v1/tasks/{task_id}/logs` and may retry failed tasks at `POST /api/v1/tasks/{task_id}/retry`.

Registered task types include `documents.process` and admin-only `messages.send`. See `docs/api.md`, `docs/message-sending.md`, and `docs/adding-a-task.md`.

## Authentication and privacy

Internal callers send a Vaults token in the `Authorization: Bearer <token>`
header. The API validates it through the configured Vaults
`/api/v1/auth/me` endpoint. Keep tokens and service credentials out of logs,
task results, and committed files. This service is private; do not add a public
proxy route for it.

Document task rows retain the submitting user's token so a worker can resume
after a restart. Restrict database access and backups accordingly.

## Development

```bash
cp .env.example .env
# Set private database/broker passwords and Vaults settings.
docker compose up -d --build
curl http://100.79.167.31:8001/health/ready
```

The development API mounts the local source tree and reloads when Python files
change. Restart the API container once after updating the Compose file:
`docker compose up -d --force-recreate api`.

The API, database, and broker are bound to private/local interfaces. Do not put `.env` under version control.
Compose runs `alembic upgrade head` in the one-shot `migrate` service before
starting the API, worker, and Beat. Existing tasks receive one
`historical_snapshot` log entry when the execution-log migration runs.

## Production deployment

The production node is `async-worker-node` (`100.92.3.100`). Its deployment
uses both Compose files and an image tag built by CI. With the node's `.env`
present, a manual run looks like:

```bash
export OFFLOAD_TASKS_IMAGE=your-dockerhub-user/offload-tasks:your-commit-sha
docker compose -f docker-compose.yaml -f docker-compose.deploy.yml config --quiet
docker compose -f docker-compose.yaml -f docker-compose.deploy.yml pull migrate api worker beat flower
docker compose -f docker-compose.yaml -f docker-compose.deploy.yml up -d --no-build
```

The deploy override publishes the API on `100.92.3.100:8001` and RabbitMQ
on `100.92.3.100:5672`. It pins production Vaults at `http://100.97.236.10:8002`
and production Scrappy at `http://100.101.118.49:8010`, including the file,
job, and chunk API paths. The deployment workflow verifies Tailscale and SSH,
prepares the target directory, copies both Compose files, deploys the image
built in CI, and checks container connectivity and API readiness.
If Docker has less than 4 GiB free, deployment removes old `offload-tasks`
image tags whose image IDs are not used by any running container before pulling
the new image. It leaves other images and persistent volumes alone.

## Existing document processing

The `documents.process` task handles document ingestion. The legacy cross-user polling task has been retired; the direct `remote_trigger` entry point remains available with a user token.

The `documents.process` input carries the selected `embedding_model`. `repositories/embeddings.py` routes local model IDs to LiteLLM and `openai:text-embedding-3-small` to direct OpenAI. Configure `LITE_LLM_BASE_URL` and `LITE_LLM_KEY` for local embeddings and `OPENAI_API_KEY` for direct OpenAI embeddings. Chunks retain the native vector size; completion saves the provider, model, dimensions, chunk and token totals, and processing timestamps on the Scrappy file record. Deploy the Scrappy backend migrations before this worker version.

## Adding async work

New processes implement a typed registered task handler and report progress through the task context. The API and persistence layer do not change. Follow `docs/adding-a-task.md`.
