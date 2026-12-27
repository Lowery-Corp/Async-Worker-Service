# Message sending task

`messages.send` uses `POST /api/v1/tasks` and requires an authenticated admin. Each task sends one plain-text message to one typed destination. The service sends one outbound webhook to the configured messaging endpoint; it does not send email or SMS directly.

```json
{
  "task_type": "messages.send",
  "input": {
    "destination": {"type": "email", "value": "person@example.com"},
    "body": "Hello there",
    "subject": "Greeting"
  }
}
```

Destination `type` is `application`, `phone`, or `email`. Application values are nonempty IDs recognized by the messaging endpoint. Phone values use E.164 format (for example, `+14155552671`). Email addresses are syntax-checked and normalized. The body is required, nonblank, and at most 10,000 characters; the optional subject is nonblank when supplied and at most 200 characters. Submit separate tasks for multiple recipients.

Set `MESSAGE_WEBHOOK_URL` to one HTTPS endpoint and `MESSAGE_WEBHOOK_TOKEN` to its bearer secret in the deployment `.env`. The worker sends a POST with a 10-second timeout:

```json
{
  "message_id": "task-uuid",
  "destination": {"type": "email", "value": "person@example.com"},
  "body": "Hello there",
  "subject": "Greeting",
  "actor_id": "submitting-user-id"
}
```

The `subject` key is omitted when absent. The endpoint must deduplicate by `message_id`, because a timeout can occur after it accepts a message. The worker retries network failures, HTTP 408, 429, and 5xx up to three attempts with 1- and 2-second backoff. Other responses outside 2xx fail immediately. A 2xx response means the endpoint accepted responsibility, regardless of final SMS or email delivery. A successful task result contains only `{"accepted": true}` and, when returned by the endpoint as JSON, `request_id`.

The worker checks cancellation before each attempt. Once the endpoint accepts a message, cancellation cannot undo it. Message content and destination remain in the task input row under the service's current retention approach, but are omitted from task results and worker logs. The submitting user's bearer token is never sent to the messaging endpoint.

Failed tasks can be retried through `POST /api/v1/tasks/{task_id}/retry`. The same task ID is used as `message_id` on every attempt. Check `GET /api/v1/tasks/{task_id}/logs` for timestamped webhook attempts, HTTP outcomes, and failure diagnostics before retrying.
