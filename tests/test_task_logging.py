import json
import logging

from worker.task_logging import log_event


def test_celery_lifecycle_log_contains_retry_fields_without_arguments(caplog):
    with caplog.at_level(logging.INFO, logger="worker.task_events"):
        log_event("failed", "celery-id", "tasks.file_tasks.remote_trigger", 2, "TimeoutError")

    record = json.loads(caplog.records[-1].message)
    assert record == {
        "event": "failed",
        "task_id": "celery-id",
        "task_name": "tasks.file_tasks.remote_trigger",
        "attempt": 2,
        "at": record["at"],
        "error_type": "TimeoutError",
    }
