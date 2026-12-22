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

{"task_type":"documents.process","input":{"file_id":"...","storage_key":"...","user_id":"...","file_job_id":"..."}}
```

Returns `202` and a task UUID. Reusing the same idempotency key for the same actor returns the existing task.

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
