import json
import subprocess
from io import BytesIO
from urllib.error import HTTPError
from email.message import Message

from fastapi.testclient import TestClient

from app.agent.planner import OpenAICompatibleAdapter, PlannerFailure, ProviderFailure
from app.agent.schemas import AgentPlan, AgentRequest
from app.agent.service import AgentService, DeterministicSelector
from app.main import app
from app.tools.policy import ToolPolicy
import app.api.v1.routes as routes


client = TestClient(app)


def completed(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class FakeTransport:
    def __init__(self, response=None, failure=None):
        self.response = response
        self.failure = failure
        self.calls = []

    def send(self, payload, *, url, headers, timeout):
        self.calls.append((payload, url, headers, timeout))
        if self.failure:
            raise self.failure
        return self.response


def http_failure(status, body, content_type="application/json"):
    headers = Message()
    headers["Content-Type"] = content_type
    return HTTPError("https://provider.invalid/chat/completions", status, "error", headers, BytesIO(body))


class RecordingBody(BytesIO):
    def __init__(self, value):
        super().__init__(value)
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(size)


def plan_payload(plan=None):
    plan = plan or AgentPlan(intent="read hostname", selected_tool="hostname", arguments={}, reasoning="read-only")
    return json.dumps({"choices": [{"message": {"content": json.dumps(plan.model_dump())}}]}).encode()


def adapter(transport, **kwargs):
    return OpenAICompatibleAdapter(model="test-model", api_key="test-key", transport=transport, **kwargs)


def test_provider_contract_valid_structured_plan_and_request_construction():
    transport = FakeTransport(plan_payload())
    provider = adapter(transport)
    plan = provider.plan(AgentRequest(message="hostname"), ToolPolicy().catalog())
    assert plan.selected_tool == "hostname"
    payload, url, headers, timeout = transport.calls[0]
    body = json.loads(payload)
    assert url.endswith("/chat/completions")
    assert body["response_format"]["json_schema"]["strict"] is True
    assert "Authorization" in headers
    assert timeout > 0
    assert b"test-key" not in payload


def test_provider_contract_malformed_response_and_invalid_json():
    for response, expected in ((b"not-json", "provider_invalid_response"),
                               (b'{"choices": []}', "provider_invalid_response"),
                               (b'{"choices":[{"message":{"content":"not-json"}}]}', "provider_invalid_plan")):
        try:
            adapter(FakeTransport(response)).plan(AgentRequest(message="host"), ToolPolicy().catalog())
            assert False
        except ProviderFailure as exc:
            assert exc.code == expected


def test_provider_contract_normalizes_configuration_timeout_and_http_failures():
    cases = [
        (OpenAICompatibleAdapter(model="", api_key="", transport=FakeTransport()), "provider_not_configured"),
        (adapter(FakeTransport(failure=ProviderFailure("provider_timeout", "internal"))), "provider_timeout"),
        (adapter(FakeTransport(failure=ProviderFailure("provider_http_error", "internal"))), "provider_http_error"),
        (adapter(FakeTransport(failure=ProviderFailure("provider_unavailable", "internal"))), "provider_unavailable"),
    ]
    for provider, expected in cases:
        try:
            provider.plan(AgentRequest(message="host"), ToolPolicy().catalog())
            assert False
        except ProviderFailure as exc:
            assert exc.code == expected


def test_provider_http_diagnostics_capture_status_type_and_sanitized_bounded_body():
    body = (b'{"error":"password=super-secret token=secret-token detail="' + b"x" * 5000 + b'"}')
    for status in (400, 401, 404, 429, 500):
        try:
            adapter(FakeTransport(failure=http_failure(status, body))).plan(
                AgentRequest(message="host"), ToolPolicy().catalog()
            )
            assert False
        except ProviderFailure as exc:
            assert exc.code == "provider_http_error"
            assert exc.provider_http_status == status
            assert exc.response_content_type == "application/json"
            assert exc.sanitized_provider_message is not None
            assert len(exc.sanitized_provider_message) <= 1000
            assert "super-secret" not in exc.sanitized_provider_message
            assert "secret-token" not in exc.sanitized_provider_message
            assert "[redacted]" in exc.sanitized_provider_message


def test_provider_http_error_reads_only_bounded_response_body():
    body = RecordingBody(b"x" * 10_000)
    headers = Message()
    headers["Content-Type"] = "text/plain"
    failure = HTTPError("https://provider.invalid/chat/completions", 500, "error", headers, body)
    try:
        adapter(FakeTransport(failure=failure)).plan(AgentRequest(message="host"), ToolPolicy().catalog())
        assert False
    except ProviderFailure as exc:
        assert exc.provider_http_status == 500
    assert body.read_sizes == [4096]


def test_provider_http_error_public_response_stays_generic_and_preserves_correlation():
    service = AgentService(planner=adapter(FakeTransport(
        failure=http_failure(429, b'{"error":"api_key=do-not-return"}')
    )))
    response, status = service.execute(AgentRequest(message="hostname"), "diagnostic-id")
    assert status == 502
    assert response.correlation_id == "diagnostic-id"
    assert response.error.code == "provider_http_error"
    assert response.error.message == "planner provider returned an HTTP error"
    assert "do-not-return" not in response.model_dump_json()


def test_provider_contract_rejects_unknown_tool_and_invalid_arguments_at_agent_boundary():
    unknown = AgentPlan(intent="shell", selected_tool="shell", arguments={}, reasoning="bad")
    invalid = AgentPlan(intent="host", selected_tool="hostname", arguments={"command": "id"}, reasoning="bad")
    for plan, expected in ((unknown, "unknown_tool"), (invalid, "invalid_arguments")):
        service = AgentService(planner=adapter(FakeTransport(plan_payload(plan))))
        response, status = service.execute(AgentRequest(message="request"), "contract-id")
        assert status == (400 if expected == "unknown_tool" else 422)
        assert response.error.code == expected


def test_invalid_provider_output_never_reaches_executor(monkeypatch):
    called = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: called.append(args))
    service = AgentService(planner=adapter(FakeTransport(b"not-json")))
    response, status = service.execute(AgentRequest(message="hostname"), "closed-id")
    assert status == 502
    assert response.error.code == "provider_invalid_response"
    assert called == []


def test_mocked_end_to_end_executes_exactly_one_approved_tool(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: (calls.append(args[0]) or completed("vps-01\n")))
    routes.AGENT_SERVICE = AgentService(planner=adapter(FakeTransport(plan_payload())))
    response = client.post("/api/v1/agent/execute", headers={"X-Request-ID": "e2e-id"}, json={"message": "hostname"})
    assert response.status_code == 200
    assert response.json()["selected_tool"] == "hostname"
    assert response.json()["correlation_id"] == "e2e-id"
    assert calls == [["hostname"]]


def test_agent_request_validation_preserves_correlation_header():
    response = client.post(
        "/api/v1/agent/execute",
        headers={"X-Correlation-ID": "live-luna-001"},
        json={"request": "Get the hostname of this VPS."},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_arguments"
    assert response.json()["correlation_id"] == "live-luna-001"


def test_deterministic_selector_remains_a_valid_planner():
    plan = DeterministicSelector().plan(AgentRequest(message="uptime"), ToolPolicy().catalog())
    assert plan.selected_tool == "uptime"


def test_policy_rejection_and_tool_failures_remain_structured(monkeypatch):
    class RestrictedPolicy(ToolPolicy):
        def allows(self, name):
            return False
    service = AgentService(policy=RestrictedPolicy(), planner=adapter(FakeTransport(plan_payload())))
    response, status = service.execute(AgentRequest(message="host"), "policy-id")
    assert status == 403
    assert response.error.code == "tool_not_allowed"
    routes.AGENT_SERVICE = AgentService(planner=adapter(FakeTransport(plan_payload())))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("secret")))
    failure = client.post("/api/v1/agent/execute", json={"message": "host"})
    assert failure.status_code == 502
    assert failure.json()["error"]["code"] == "tool_execution_failed"
    assert "secret" not in failure.text


def test_provider_layer_has_no_subprocess_or_tool_execution_dependency():
    import app.agent.planner as planner_module
    assert "subprocess" not in planner_module.__dict__
    assert "ToolPolicy" not in planner_module.__dict__
    assert "ToolResult" not in planner_module.__dict__


def test_openapi_and_routes_remain_stable():
    operation = app.openapi()["paths"]["/api/v1/agent/execute"]["post"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("AgentResponse")
    paths = {route.path for route in app.routes if hasattr(route, "path")}
    assert "/api/v1/shell" not in paths
    assert "/api/v1/exec" not in paths
