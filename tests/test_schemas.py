import pytest
from pydantic import ValidationError
from api.schemas import TaskCreateRequest

def test_task_request_requires_task_type():
    with pytest.raises(ValidationError): TaskCreateRequest(input={})

def test_task_request_accepts_json_input():
    request = TaskCreateRequest(task_type="documents.process", input={"file_id": "x"})
    assert request.task_type == "documents.process"
