import subprocess

import pytest

from app.core.config import get_settings
from app.tools.base import CommandTool
from app.tools.policy import ALLOWED_TOOL_NAMES, ToolPolicy
from app.tools.readonly import (
    DiskUsageTool,
    HostnameTool,
    MemoryUsageTool,
    ProcessListingTool,
    SystemdServiceStatusTool,
    UptimeTool,
)


def fake_run(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_hostname_returns_structured_result(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: fake_run("vps-01\n"))
    result = HostnameTool().run()
    assert result.ok is True
    assert result.data == {"hostname": "vps-01"}
    assert result.to_dict() == {
        "tool": "hostname",
        "ok": True,
        "data": {"hostname": "vps-01"},
        "error": None,
        "error_code": None,
        "timed_out": False,
    }


def test_tools_use_fixed_non_shell_commands(monkeypatch):
    calls = []

    def capture(*args, **kwargs):
        calls.append((args, kwargs))
        return fake_run("up 1 minute\n")

    monkeypatch.setattr(subprocess, "run", capture)
    UptimeTool().run()
    args, kwargs = calls[0]
    assert args[0] == ["uptime", "-p"]
    assert kwargs["shell"] is False


def test_timeout_is_structured(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    result = HostnameTool(timeout=1).run()
    assert result.ok is False
    assert result.timed_out is True
    assert result.error == "command timed out"


def test_os_error_is_sanitized(monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("secret path")

    monkeypatch.setattr(subprocess, "run", unavailable)
    result = HostnameTool().run()
    assert result.ok is False
    assert result.error == "command could not be executed"


def test_nonzero_exit_is_sanitized(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: fake_run("", "secret stderr", 7))
    result = HostnameTool().run()
    assert result.ok is False
    assert result.error == "command exited with a non-zero status"


def test_empty_hostname_output_is_error(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: fake_run("\n"))
    result = HostnameTool().run()
    assert result.ok is False
    assert result.error == "command returned empty output"


def test_oversized_output_is_error(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: fake_run("12345"))
    result = HostnameTool(max_output_bytes=4).run()
    assert result.ok is False
    assert result.error == "command output exceeded the configured limit"


def test_timeout_is_passed_to_subprocess(monkeypatch):
    calls = []

    def capture(*args, **kwargs):
        calls.append(kwargs)
        return fake_run("vps-01\n")

    monkeypatch.setattr(subprocess, "run", capture)
    HostnameTool(timeout=2.5).run()
    assert calls[0]["timeout"] == 2.5


def test_invalid_timeout_is_rejected():
    with pytest.raises(ValueError):
        CommandTool(timeout=0)


def test_disk_memory_process_and_systemd_results(monkeypatch):
    outputs = {
        "df": "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/root 100 40 60 40% /\n",
        "free": "              total        used        free      shared  buff/cache   available\nMem:          1000         400         200           0         400         600\n",
        "ps": "PID PPID USER STAT %CPU %MEM COMMAND\n1 0 root S 0.1 1.0 init\n",
        "systemctl": "Id=ssh.service\nDescription=SSH\nLoadState=loaded\nActiveState=active\nSubState=running\nUnitFileState=enabled\n",
    }

    def fake_command(args, **kwargs):
        return fake_run(next(value for key, value in outputs.items() if args[0] == key))

    monkeypatch.setattr(subprocess, "run", fake_command)
    assert DiskUsageTool().run().data["used_percent"] == 40
    assert MemoryUsageTool().run().data["available_bytes"] == 600
    assert ProcessListingTool().run().data["processes"][0]["command"] == "init"
    assert SystemdServiceStatusTool().run(service="ssh.service").data["active_state"] == "active"


def test_systemd_service_name_is_validated_before_execution(monkeypatch):
    called = False

    def unexpected(*args, **kwargs):
        nonlocal called
        called = True
        return fake_run()

    monkeypatch.setattr(subprocess, "run", unexpected)
    result = SystemdServiceStatusTool().run(service="ssh; reboot")
    assert result.ok is False
    assert result.error == "invalid systemd service name"
    assert called is False


def test_systemd_service_name_cannot_start_with_option(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("must not execute"))
    result = SystemdServiceStatusTool().run(service="-status")
    assert result.ok is False
    assert result.error == "invalid systemd service name"


def test_malformed_disk_output_returns_structured_error(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: fake_run("not df output\n"))
    result = DiskUsageTool().run()
    assert result.ok is False
    assert result.data is None
    assert result.error.startswith("could not parse disk usage:")


def test_policy_explicitly_allows_only_read_only_tools():
    policy = ToolPolicy()
    assert set(policy.tools) == ALLOWED_TOOL_NAMES == {
        "hostname",
        "uptime",
        "disk_usage",
        "memory_usage",
        "processes",
        "systemd_service_status",
    }
    assert policy.allows("restart_service") is False
    with pytest.raises(PermissionError):
        policy.get("restart_service")


def test_policy_dispatches_only_registered_tools(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: fake_run("vps-01\n"))
    result = ToolPolicy().run("hostname")
    assert result.ok is True
    assert result.data == {"hostname": "vps-01"}
    with pytest.raises(PermissionError):
        ToolPolicy().run("shell", command="id")


def test_policy_uses_environment_timeout(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("NEXUS_TOOL_TIMEOUT", "1.25")
    policy = ToolPolicy()
    assert policy.tools["hostname"].timeout == 1.25
    get_settings.cache_clear()
