import subprocess

from fastapi.testclient import TestClient

from app.main import app
from app.tools.policy import ToolPolicy
import app.api.v1.routes as tool_routes


client = TestClient(app)


def completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_valid_tool_execution_uses_structured_api(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed("vps-01\n"))
    response = client.post("/api/v1/tools/execute", json={"tool": "hostname", "arguments": {}})
    assert response.status_code == 200
    assert response.json()["data"] == {"hostname": "vps-01"}
    assert response.json()["ok"] is True
    assert response.json()["error"] is None


def test_unknown_tool_is_rejected():
    response = client.post("/api/v1/tools/execute", json={"tool": "shell", "arguments": {"command": "id"}})
    assert response.status_code == 403
    assert response.json()["error_code"] == "tool_not_allowed"


def test_policy_is_called_by_api(monkeypatch):
    called = []
    original = ToolPolicy.run

    def capture(self, name, **kwargs):
        called.append(name)
        return original(self, name, **kwargs)

    monkeypatch.setattr(ToolPolicy, "run", capture)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed("vps-01\n"))
    client.post("/api/v1/tools/execute", json={"tool": "hostname"})
    assert called == ["hostname"]


def test_malformed_arguments_are_rejected():
    response = client.post("/api/v1/tools/execute", json={"tool": "hostname", "arguments": {"command": "id"}})
    assert response.status_code == 422
    assert response.json()["error_code"] == "invalid_arguments"


def test_api_maps_timeout(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    response = client.post("/api/v1/tools/execute", json={"tool": "hostname"})
    assert response.status_code == 504
    assert response.json()["error_code"] == "tool_timeout"
    assert response.json()["timed_out"] is True


def test_api_maps_os_error(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("secret")))
    response = client.post("/api/v1/tools/execute", json={"tool": "hostname"})
    assert response.status_code == 502
    assert response.json()["error_code"] == "tool_execution_failed"
    assert "secret" not in response.text


def test_api_maps_nonzero_exit(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed("", "secret", 1))
    response = client.post("/api/v1/tools/execute", json={"tool": "hostname"})
    assert response.status_code == 502
    assert response.json()["error_code"] == "tool_execution_failed"
    assert "secret" not in response.text


def test_api_maps_empty_output(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed("\n"))
    response = client.post("/api/v1/tools/execute", json={"tool": "hostname"})
    assert response.status_code == 502
    assert response.json()["error_code"] == "tool_execution_failed"


def test_api_maps_oversized_output(monkeypatch):
    monkeypatch.setattr(tool_routes, "DEFAULT_POLICY", ToolPolicy(max_output_bytes=4))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed("12345"))
    response = client.post("/api/v1/tools/execute", json={"tool": "hostname"})
    assert response.status_code == 502
    assert response.json()["error_code"] == "tool_execution_failed"


def test_api_preserves_correlation_id():
    response = client.post(
        "/api/v1/tools/execute",
        headers={"X-Request-ID": "tool-request"},
        json={"tool": "shell"},
    )
    assert response.headers["X-Request-ID"] == "tool-request"
    assert response.json()["correlation_id"] == "tool-request"


def test_no_arbitrary_shell_endpoint_is_exposed():
    paths = {route.path for route in app.routes}
    assert "/api/v1/shell" not in paths
    assert "/api/v1/exec" not in paths


def test_catalog_exposes_each_typed_contract():
    response = client.get("/api/v1/tools/catalog")
    assert response.status_code == 200
    entries = {entry["name"]: entry for entry in response.json()["tools"]}
    assert entries["hostname"]["arguments"]["additionalProperties"] is False
    assert entries["hostname"]["result"]["properties"]["hostname"]["type"] == "string"
    assert entries["systemd_service_status"]["arguments"]["required"] == ["service"]
    assert entries["systemd_service_status"]["safety"] == "read_only"


def test_request_validation_uses_stable_envelope_and_correlation_id():
    response = client.post(
        "/api/v1/tools/execute",
        headers={"X-Request-ID": "invalid-request"},
        json={"tool": "hostname", "arguments": {"unexpected": True}},
    )
    body = response.json()
    assert response.status_code == 422
    assert set(body) == {"tool", "ok", "data", "error", "error_code", "timed_out", "correlation_id"}
    assert body["error"] == "request validation failed"
    assert body["error_code"] == "invalid_arguments"
    assert body["correlation_id"] == "invalid-request"


def test_catalog_is_not_a_mutable_registry():
    catalog = tool_routes.DEFAULT_POLICY.catalog()
    assert isinstance(catalog, tuple)
    try:
        catalog[0]["name"] = "changed"
    except TypeError:
        pass
    assert tool_routes.DEFAULT_POLICY.allows("hostname")
