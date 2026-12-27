# Adding a Task Type

1. Create a Pydantic input model with only the fields the handler needs.
2. Implement a handler with this shape:

```python
def handle(context: TaskContext, input_data: InputModel) -> dict[str, Any]:
    context.report_progress(10, "Started", None)
    context.record_event("step_started", {"step": "prepare"})
    if context.is_cancelled():
        return {"cancelled": True}
    ...
    context.report_progress(100, "Completed", None)
    context.record_event("step_completed", {"step": "prepare"})
    return {"result": "..."}
```

3. Register it with `TaskDefinition` using a stable name such as `reports.generate`.
4. Import the registration during API and worker startup.
5. Add registry, handler, API, cancellation, and failure tests.
6. Document the task input and result contract.

The dispatcher records task creation, dispatch, progress, attempt start, and terminal events in PostgreSQL. Celery also writes structured lifecycle lines for every task. Handlers should report progress at useful checkpoints and raise safe errors; neither logs nor results should contain input data or credentials. Failed registered tasks can be retried with the same task ID and input, so external side effects must be idempotent.

Do not accept arbitrary Celery task names from callers. Do not put bearer tokens in task results or logs. The current document task stores its bearer token in the task input row and refreshes it on manual retry; a future credential handoff should remove that stored secret.
