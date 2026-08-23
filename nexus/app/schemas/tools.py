from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=100)
    arguments: "ToolArguments" = Field(default_factory=lambda: EmptyArguments())


class EmptyArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SystemdServiceArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str = Field(min_length=1, max_length=255)


ToolArguments = Annotated[EmptyArguments | SystemdServiceArguments, Field(union_mode="smart")]


class HostnameResult(BaseModel):
    hostname: str


class UptimeResult(BaseModel):
    pretty: str


class DiskUsageResult(BaseModel):
    filesystem: str
    total_kib: int
    used_kib: int
    available_kib: int
    used_percent: int
    mountpoint: str


class MemoryUsageResult(BaseModel):
    total_bytes: int
    used_bytes: int
    free_bytes: int
    available_bytes: int


class ProcessResult(BaseModel):
    pid: int
    ppid: int
    user: str
    state: str
    cpu_percent: float
    memory_percent: float
    command: str


class ProcessListResult(BaseModel):
    processes: list[ProcessResult]


class SystemdServiceResult(BaseModel):
    service: str
    description: str
    load_state: str
    active_state: str
    sub_state: str
    unit_file_state: str


class ToolCatalogEntry(BaseModel):
    name: str
    description: str
    arguments: dict[str, Any]
    result: dict[str, Any]
    safety: Literal["read_only"]


class ToolCatalogResponse(BaseModel):
    tools: list[ToolCatalogEntry]


class ToolExecutionResponse(BaseModel):
    tool: str | None
    ok: bool
    data: Any = None
    error: str | None = None
    error_code: str | None = None
    timed_out: bool = False
    correlation_id: str
