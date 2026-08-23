from __future__ import annotations

import subprocess
import math
import os
import select
import signal
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Mapping, Sequence, Type

from pydantic import BaseModel, ValidationError


MAX_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_OUTPUT_BYTES = 1_048_576


@dataclass(frozen=True)
class ToolResult:
    """The stable result envelope returned by every VPS tool."""

    tool: str
    ok: bool
    data: Any = None
    error: str | None = None
    error_code: str | None = None
    timed_out: bool = False

    def __post_init__(self) -> None:
        if not self.tool or not isinstance(self.tool, str):
            raise ValueError("tool name is required")
        if self.ok and (self.error is not None or self.timed_out):
            raise ValueError("successful results cannot contain errors")
        if not self.ok and (self.error is None or self.data is not None):
            raise ValueError("failed results require an error and no data")
        if self.ok and self.error_code is not None:
            raise ValueError("successful results cannot contain an error code")
        if not self.ok and self.error_code is None:
            raise ValueError("failed results require an error code")
        if self.timed_out and self.ok:
            raise ValueError("timed out results must fail")

    def to_dict(self) -> dict[str, Any]:
        """Return the result in the shape used by API boundaries."""
        return {
            "tool": self.tool,
            "ok": self.ok,
            "data": self.data,
            "error": self.error,
            "error_code": self.error_code,
            "timed_out": self.timed_out,
        }


class Tool(ABC):
    name: str
    description: str
    argument_model: Type[BaseModel]
    result_model: Type[BaseModel]
    safety: str = "read_only"

    def validate_arguments(self, arguments: dict[str, Any]) -> None:
        self.argument_model.model_validate(arguments)

    @property
    def catalog_entry(self) -> Mapping[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "arguments": self.argument_model.model_json_schema(),
            "result": self.result_model.model_json_schema(),
            "safety": self.safety,
        }

    @abstractmethod
    def run(self, **kwargs: Any) -> ToolResult:
        """Run the tool without accepting arbitrary command input."""


class CommandTool(Tool):
    def __init__(self, timeout: float = 5.0, max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES) -> None:
        if not math.isfinite(timeout) or timeout <= 0 or timeout > MAX_TIMEOUT_SECONDS:
            raise ValueError("timeout must be finite and between zero and the maximum")
        if max_output_bytes <= 0:
            raise ValueError("max_output_bytes must be greater than zero")
        self._timeout = timeout
        self.max_output_bytes = max_output_bytes

    @property
    def timeout(self) -> float:
        return self._timeout

    def _command(self, args: Sequence[str]) -> tuple[str | None, str | None, bool, str]:
        process = None
        stdout = bytearray()
        stderr = bytearray()
        deadline = time.monotonic() + self._timeout
        try:
            process = subprocess.Popen(
                list(args),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                start_new_session=True,
            )
            streams = {process.stdout, process.stderr}
            while streams:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                readable, _, _ = select.select(list(streams), [], [], remaining)
                if not readable:
                    raise TimeoutError
                for stream in readable:
                    chunk = os.read(stream.fileno(), 4096)
                    if not chunk:
                        streams.remove(stream)
                        continue
                    target = stdout if stream is process.stdout else stderr
                    target.extend(chunk[: max(0, self.max_output_bytes - len(stdout) - len(stderr))])
                    if len(stdout) + len(stderr) > self.max_output_bytes or len(chunk) > max(0, self.max_output_bytes - len(stdout) - len(stderr)):
                        self._terminate(process)
                        process.wait(timeout=1)
                        return None, "command output exceeded the configured limit", False, "output_limit"
            try:
                returncode = process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise TimeoutError
        except TimeoutError:
            if process is not None:
                self._terminate(process)
                process.wait(timeout=1)
            return None, "command timed out", True, "timeout"
        except OSError:
            if process is not None:
                self._terminate(process)
            return None, "command could not be executed", False, "os_error"
        if returncode != 0:
            return None, "command exited with a non-zero status", False, "exit_code"
        return bytes(stdout).decode("utf-8", errors="replace"), None, False, ""

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            process.kill()

    def _result(
        self,
        data: Any = None,
        error: str | None = None,
        error_code: str | None = None,
        timed_out: bool = False,
    ) -> ToolResult:
        if error is None:
            try:
                normalized = self.result_model.model_validate(data)
                data = normalized.model_dump()
            except ValidationError:
                return ToolResult(
                    tool=self.name,
                    ok=False,
                    error="tool returned invalid data",
                    error_code="invalid_result",
                )
        return ToolResult(tool=self.name, ok=error is None, data=data if error is None else None,
                          error=error, error_code=error_code, timed_out=timed_out)
