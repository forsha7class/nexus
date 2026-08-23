from __future__ import annotations

import re
from typing import Any

from app.schemas.tools import (
    DiskUsageResult, EmptyArguments, HostnameResult, MemoryUsageResult,
    ProcessListResult, SystemdServiceArguments, SystemdServiceResult,
    UptimeResult,
)

from app.tools.base import CommandTool, ToolResult


class HostnameTool(CommandTool):
    name = "hostname"
    description = "Read the host name."
    argument_model = EmptyArguments
    result_model = HostnameResult

    def run(self, **kwargs: Any) -> ToolResult:
        self.validate_arguments(kwargs)
        output, error, timed_out, _ = self._command(["hostname"])
        if error:
            return self._result(error=error, error_code="timeout" if timed_out else "execution_failed", timed_out=timed_out)
        if not output.strip():
            return self._result(error="command returned empty output", error_code="empty_output")
        return self._result({"hostname": output.strip()})


class UptimeTool(CommandTool):
    name = "uptime"
    description = "Read system uptime."
    argument_model = EmptyArguments
    result_model = UptimeResult

    def run(self, **kwargs: Any) -> ToolResult:
        self.validate_arguments(kwargs)
        output, error, timed_out, _ = self._command(["uptime", "-p"])
        if error:
            return self._result(error=error, error_code="timeout" if timed_out else "execution_failed", timed_out=timed_out)
        if not output.strip():
            return self._result(error="command returned empty output", error_code="empty_output")
        return self._result({"pretty": output.strip()})


class DiskUsageTool(CommandTool):
    name = "disk_usage"
    description = "Read root filesystem usage."
    argument_model = EmptyArguments
    result_model = DiskUsageResult

    def run(self, **kwargs: Any) -> ToolResult:
        self.validate_arguments(kwargs)
        output, error, timed_out, _ = self._command(["df", "-P", "-k", "/"])
        if error:
            return self._result(error=error, error_code="timeout" if timed_out else "execution_failed", timed_out=timed_out)
        try:
            fields = output.strip().splitlines()[-1].split()
            if len(fields) < 6:
                raise ValueError("unexpected df output")
            used_percent = int(fields[4].rstrip("%"))
            return self._result(
                {
                    "filesystem": fields[0],
                    "total_kib": int(fields[1]),
                    "used_kib": int(fields[2]),
                    "available_kib": int(fields[3]),
                    "used_percent": used_percent,
                    "mountpoint": fields[5],
                }
            )
        except (ValueError, IndexError):
            return self._result(error="could not parse disk usage", error_code="parse_error")


class MemoryUsageTool(CommandTool):
    name = "memory_usage"
    description = "Read system memory usage."
    argument_model = EmptyArguments
    result_model = MemoryUsageResult

    def run(self, **kwargs: Any) -> ToolResult:
        self.validate_arguments(kwargs)
        output, error, timed_out, _ = self._command(["free", "-b"])
        if error:
            return self._result(error=error, error_code="timeout" if timed_out else "execution_failed", timed_out=timed_out)
        try:
            memory_line = next(line for line in output.splitlines() if line.lower().startswith("mem:"))
            fields = memory_line.split()
            return self._result(
                {
                    "total_bytes": int(fields[1]),
                    "used_bytes": int(fields[2]),
                    "free_bytes": int(fields[3]),
                    "available_bytes": int(fields[6]),
                }
            )
        except (StopIteration, ValueError, IndexError):
            return self._result(error="could not parse memory usage", error_code="parse_error")


class ProcessListingTool(CommandTool):
    name = "processes"
    description = "List running processes."
    argument_model = EmptyArguments
    result_model = ProcessListResult

    def run(self, **kwargs: Any) -> ToolResult:
        self.validate_arguments(kwargs)
        output, error, timed_out, _ = self._command(
            ["ps", "-eo", "pid,ppid,user,stat,%cpu,%mem,comm", "--sort=-%cpu"]
        )
        if error:
            return self._result(error=error, error_code="timeout" if timed_out else "execution_failed", timed_out=timed_out)
        lines = output.splitlines()
        if not lines:
            return self._result({"processes": []})
        header = lines[0].split()
        processes = []
        for line in lines[1:]:
            fields = line.split(None, len(header) - 1)
            if len(fields) == len(header):
                try:
                    processes.append({
                        "pid": int(fields[0]), "ppid": int(fields[1]), "user": fields[2],
                        "state": fields[3], "cpu_percent": float(fields[4]),
                        "memory_percent": float(fields[5]), "command": fields[6],
                    })
                except (ValueError, IndexError):
                    continue
        return self._result({"processes": processes})


class SystemdServiceStatusTool(CommandTool):
    name = "systemd_service_status"
    description = "Read the status of one systemd service."
    argument_model = SystemdServiceArguments
    result_model = SystemdServiceResult
    _service_pattern = re.compile(r"^[A-Za-z0-9_@.:-]+(?:\.service)?$")

    def run(self, service: str, **kwargs: Any) -> ToolResult:
        self.validate_arguments({"service": service, **kwargs})
        if not isinstance(service, str) or service.startswith("-") or not self._service_pattern.fullmatch(service):
            return self._result(error="invalid systemd service name", error_code="invalid_arguments")
        output, error, timed_out, _ = self._command(
            [
                "systemctl",
                "show",
                service,
                "--no-page",
                "--property=Id,Description,LoadState,ActiveState,SubState,UnitFileState",
            ]
        )
        if error:
            return self._result(error=error, error_code="timeout" if timed_out else "execution_failed", timed_out=timed_out)
        properties = {}
        for line in output.splitlines():
            key, separator, value = line.partition("=")
            if separator:
                properties[key] = value
        required = {"Id", "Description", "LoadState", "ActiveState", "SubState", "UnitFileState"}
        if not required.issubset(properties):
            return self._result(error="systemd returned incomplete service status", error_code="parse_error")
        return self._result({
            "service": service, "description": properties["Description"],
            "load_state": properties["LoadState"], "active_state": properties["ActiveState"],
            "sub_state": properties["SubState"], "unit_file_state": properties["UnitFileState"],
        })


_READ_ONLY_TOOLS = (
    HostnameTool,
    UptimeTool,
    DiskUsageTool,
    MemoryUsageTool,
    ProcessListingTool,
    SystemdServiceStatusTool,
)
