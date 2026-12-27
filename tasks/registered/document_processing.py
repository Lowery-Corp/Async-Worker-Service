from __future__ import annotations
from typing import Any
from pydantic import BaseModel, Field
from tasks.context import TaskContext
from tasks.registry import TaskDefinition

class DocumentProcessInput(BaseModel):
    file_id: str
    storage_key: str
    user_id: str
    file_job_id: str
    auth_token: str
    embedding_model: str | None = Field(default=None, min_length=1)

def handle_document_process(context: TaskContext, input_data: DocumentProcessInput) -> dict[str, Any]:
    from tasks.file_tasks import process_file_job
    if context.is_cancelled():
        return {"cancelled": True}
    context.report_progress(10, "Authenticating", None)
    token = input_data.auth_token
    context.report_progress(20, "Processing document", None)
    result = process_file_job(file_id=input_data.file_id, file_job_id=input_data.file_job_id, bucket_name=f"user-{input_data.user_id}-bucket", storage_key=input_data.storage_key, auth_token=token, embedding_model=input_data.embedding_model, is_cancelled=context.is_cancelled, record_step=lambda step, event: context.record_event(event, {"step": step}))
    context.report_progress(100, "Completed", {"file_job_id": input_data.file_job_id})
    return result

definition = TaskDefinition(task_type="documents.process", description="Process a document asynchronously and create its chunks", input_model=DocumentProcessInput, handler=handle_document_process)
