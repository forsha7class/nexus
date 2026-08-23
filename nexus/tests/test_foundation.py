from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.schemas.agent import AgentRequest


client = TestClient(app)


def test_root_and_health_are_preserved():
    assert client.get("/").json() == {"name": "NEXUS", "status": "online"}
    assert client.get("/health").json() == {"status": "healthy"}


def test_api_v1_root_exists():
    response = client.get("/api/v1/")
    assert response.status_code == 200
    assert response.json() == {"name": "NEXUS", "version": "v1"}


def test_correlation_id_is_generated_and_returned():
    response = client.get("/health")
    assert response.headers["X-Request-ID"]


def test_correlation_id_is_preserved():
    response = client.get("/health", headers={"X-Request-ID": "test-request"})
    assert response.headers["X-Request-ID"] == "test-request"
    assert response.headers["X-Correlation-ID"] == "test-request"


def test_correlation_header_is_preserved_end_to_end():
    response = client.get("/health", headers={"X-Correlation-ID": "live-luna-001"})
    assert response.headers["X-Correlation-ID"] == "live-luna-001"
    assert response.headers["X-Request-ID"] == "live-luna-001"


def test_agent_request_schema_requires_message():
    assert AgentRequest(message="status").conversation_id is None
    assert AgentRequest.model_validate({"message": "status", "conversation_id": "abc"})


def test_settings_use_environment(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("NEXUS_ENVIRONMENT", "test")
    monkeypatch.setenv("NEXUS_LOG_LEVEL", "debug")
    settings = get_settings()
    assert settings.environment == "test"
    assert settings.log_level == "DEBUG"
    get_settings.cache_clear()
