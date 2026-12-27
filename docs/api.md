# Private Task API

Base URL: `http://100.79.167.31:8001`

All task endpoints require `Authorization: Bearer <Vaults token>`. The service validates the token with Vaults and only permits an actor to read or cancel that actor's tasks.

## List task types

```http
GET /api/v1/task-types
```

## Submit a task

```http
POST /api/v1/tasks
Authorization: Bearer <token>
Idempotency-Key: unique-caller-key
Content-Type: application/json

{"task_type":"documents.process","input":{"file_id":"b7f4c6a1-8d2e-4f35-9a61-13d8c09a7e42","storage_key":"home/reports/example.pdf","user_id":"a52d31b8-9cb7-4b71-ae18-45e50f0d3c96","file_job_id":"c891e0f2-ec83-4964-86a5-5c80cb571ed4","embedding_model":"text-embedding-qwen3-embedding-0.6b"}}
```

Returns `202` and a task UUID. Reusing the same idempotency key for the same actor returns the existing task.
For `documents.process`, `user_id` must match the user identified by the bearer token. The worker verifies the token again before reading that user's bucket.
Queued tasks are retried by the dispatch reconciler if broker publication is interrupted.
The service supplies `auth_token` from the bearer token. `embedding_model` selects the model for this task; when omitted, the worker uses `LITE_LLM_EMBEDDING_MODEL`.
Bare model names use LiteLLM's `openai/` provider for the configured OpenAI-compatible endpoint. Provider-prefixed names such as `ollama/nomic-embed-text` are used as given.
The worker resolves `text-embedding-qwen3-embedding-0.6b` to the `qwen3-embedding-0.6b` model ID available to its LiteLLM key.
The worker reads `LITE_LLM_BASE_URL` and `LITE_LLM_KEY` from its environment for embedding requests.
File chunks retain the embedding model's native vector dimensions.

## Read status

For the admin-only `messages.send` task, see [Message sending](message-sending.md).

```http
GET /api/v1/tasks/{task_id}
Authorization: Bearer <token>
```

Statuses: `queued`, `running`, `cancellation_requested`, `succeeded`, `failed`, `cancelled`, `dispatch_failed`.
Responses include `attempt_count`, incremented each time a worker claims the task.

## Read execution logs

```http
GET /api/v1/tasks/{task_id}/logs
Authorization: Bearer <token>
```

Only the task owner can read its durable, timestamped events. Events record attempts, status changes, progress percentages, document processing steps, webhook attempts and HTTP outcomes, and safe error codes or exception types. Use the last failed step and `retryable` flag to decide whether to retry. They omit task input, credentials, message bodies, and destinations. Every Celery task also writes structured lifecycle lines to worker logs with task name, ID, timestamp, attempt, and terminal state.
Tasks created before the log migration have a single `historical_snapshot` event at their last update time; earlier execution steps cannot be reconstructed.

## Retry a failed task

```http
POST /api/v1/tasks/{task_id}/retry
Authorization: Bearer <token>
```

Only the task owner may retry a `failed` or `dispatch_failed` task. Retrying `messages.send` also requires current admin access. The task keeps its ID and input, receives a new execution attempt, and is queued again. Document retries refresh the stored auth token from the retry request so a stale token does not block the next attempt. The same `message_id` is sent on message retries so the messaging endpoint can deduplicate an earlier accepted delivery. Other states return `409`.

## Request cancellation

```http
POST /api/v1/tasks/{task_id}/cancel
Authorization: Bearer <token>
```

Cancellation is cooperative; it does not kill a worker process.

## Health

- `GET /health/live`: process liveness.
- `GET /health/ready`: database readiness.
