from __future__ import annotations
from datetime import datetime
from typing import Any
from uuid import UUID
from pydantic import BaseModel, Field, ConfigDict

class TaskCreateRequest(BaseModel):
    task_type: str = Field(min_length=1, max_length=120)
    input: dict[str, Any] = Field(default_factory=dict)

class ProgressResponse(BaseModel):
    percent: int
    message: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    task_id: UUID
    task_type: str
    attempt_count: int
    status: str
    progress: ProgressResponse
    result: dict[str, Any] | None = None
    error: dict[str, str] | None = None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None

class TaskTypeResponse(BaseModel):
    task_type: str
    description: str
    input_schema: dict[str, Any]


class TaskLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    attempt: int
    event: str
    details: dict[str, Any]
    created_at: datetime

class Actor(BaseModel):
    user_id: str
    username: str
    is_admin: bool = False
