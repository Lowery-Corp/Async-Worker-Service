from pydantic import BaseModel
from tasks.registry import TaskDefinition, register_task, get_task_definition

class Input(BaseModel): value: int

def test_registry_rejects_unknown_and_registers_stable_type():
    definition=TaskDefinition("test.example", "test", Input, lambda context, value: {})
    register_task(definition)
    assert get_task_definition("test.example") is definition
    assert get_task_definition("missing") is None
