from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AgentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    capability: str | None = Field(default=None, min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)
    conversation_id: str | None = None


class AgentPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: str = Field(min_length=1, max_length=200)
    selected_tool: str = Field(min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)
    reasoning: str = Field(min_length=1, max_length=1000)


class AgentError(BaseModel):
    code: str
    message: str


class AgentResponse(BaseModel):
    status: Literal["success", "error"]
    intent: str | None = None
    selected_tool: str | None = None
    tool_arguments: dict[str, Any] = Field(default_factory=dict)
    result: Any = None
    error: AgentError | None = None
    request_id: str
    correlation_id: str
