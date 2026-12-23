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
The service supplies `auth_token` from the bearer token. `embedding_model` selects the model for this task; when omitted, the worker uses `LITE_LLM_EMBEDDING_MODEL`.
Bare model names use LiteLLM's `openai/` provider for the configured OpenAI-compatible endpoint. Provider-prefixed names such as `ollama/nomic-embed-text` are used as given.
The worker resolves `text-embedding-qwen3-embedding-0.6b` to the `qwen3-embedding-0.6b` model ID available to its LiteLLM key.
The worker reads `LITE_LLM_BASE_URL` and `LITE_LLM_KEY` from its environment for embedding requests.
The file chunk API requires 1536 embedding dimensions. The worker pads shorter model vectors with zeros before upload.

## Read status

```http
GET /api/v1/tasks/{task_id}
Authorization: Bearer <token>
```

Statuses: `queued`, `running`, `cancellation_requested`, `succeeded`, `failed`, `cancelled`, `dispatch_failed`.

## Request cancellation

```http
POST /api/v1/tasks/{task_id}/cancel
Authorization: Bearer <token>
```

Cancellation is cooperative; it does not kill a worker process.

## Health

- `GET /health/live`: process liveness.
- `GET /health/ready`: database readiness.
