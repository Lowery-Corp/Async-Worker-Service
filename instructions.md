# Async Worker Service Instructions

This is a private service. Do not add public proxy routes or expose credentials.

## API authentication

Internal callers send a Vaults bearer token:

```text
Authorization: Bearer <token>
```

The API validates it with the configured Vaults `GET /api/v1/auth/me` endpoint. Never store or log the token.

## Adding a task

Use the stable task registry described in `docs/adding-a-task.md`. Do not expose Celery task names directly. Every task needs a typed input model, a handler, progress checkpoints, cooperative cancellation checks, tests, and documentation.

## Database

Task metadata uses PostgreSQL. Run Alembic migrations with `alembic upgrade head`; do not edit the database schema manually or auto-migrate production from application import code.
