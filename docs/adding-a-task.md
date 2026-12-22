# Adding a Task Type

1. Create a Pydantic input model with only the fields the handler needs.
2. Implement a handler with this shape:

```python
def handle(context: TaskContext, input_data: InputModel) -> dict[str, Any]:
    context.report_progress(10, "Started", None)
    if context.is_cancelled():
        return {"cancelled": True}
    ...
    context.report_progress(100, "Completed", None)
    return {"result": "..."}
```

3. Register it with `TaskDefinition` using a stable name such as `reports.generate`.
4. Import the registration during API and worker startup.
5. Add registry, handler, API, cancellation, and failure tests.
6. Document the task input and result contract.

Do not accept arbitrary Celery task names from callers. Do not put bearer tokens in input data, task results, logs, or database rows.
