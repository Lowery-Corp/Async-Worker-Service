from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable, Type
from pydantic import BaseModel

@dataclass(frozen=True)
class TaskDefinition:
    task_type: str
    description: str
    input_model: Type[BaseModel]
    handler: Callable[..., dict[str, Any]]

_REGISTRY: dict[str, TaskDefinition] = {}

def register_task(definition: TaskDefinition) -> TaskDefinition:
    if definition.task_type in _REGISTRY:
        raise ValueError(f"Task type already registered: {definition.task_type}")
    _REGISTRY[definition.task_type] = definition
    return definition

def get_task_definition(task_type: str) -> TaskDefinition | None:
    return _REGISTRY.get(task_type)

def all_task_definitions() -> list[TaskDefinition]:
    return list(_REGISTRY.values())
