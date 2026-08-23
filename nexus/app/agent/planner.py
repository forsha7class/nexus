from __future__ import annotations

import json
import logging
import re
from typing import Any, Mapping, Protocol
from urllib import error, request as urllib_request

from pydantic import ValidationError

from app.agent.schemas import AgentPlan, AgentRequest
from app.core.config import get_settings

logger = logging.getLogger(__name__)

_PROVIDER_ERROR_BODY_BYTES = 4096
_PROVIDER_ERROR_MESSAGE_LENGTH = 1000
_SECRET_PATTERN = re.compile(
    r"(?i)(\b(?:authorization|api[-_ ]?key|token|password|secret)\b\s*[:=]\s*)([^\s,;}]+)"
)
_URL_CREDENTIAL_PATTERN = re.compile(r"(?i)(https?://)([^/@\s]+)@")


class ProviderFailure(RuntimeError):
    """Normalized provider failure; raw transport/provider details stay internal."""

    CODES = frozenset({
        "provider_not_configured", "provider_timeout", "provider_unavailable",
        "provider_http_error", "provider_invalid_response", "provider_invalid_plan",
    })

    def __init__(self, code: str, message: str, *, provider_http_status: int | None = None,
                 response_content_type: str | None = None,
                 sanitized_provider_message: str | None = None) -> None:
        if code not in self.CODES:
            raise ValueError("unsupported provider failure code")
        super().__init__(message)
        self.code = code
        self.provider_http_status = provider_http_status
        self.response_content_type = response_content_type
        self.sanitized_provider_message = sanitized_provider_message


PlannerFailure = ProviderFailure


class Planner(Protocol):
    """Agent-facing planning abstraction. It has no execution or policy access."""

    def plan(self, request: AgentRequest, tool_catalog: tuple[Mapping[str, Any], ...]) -> AgentPlan:
        ...


class ProviderTransport(Protocol):
    """Provider adapter transport seam; implementations only exchange provider bytes."""

    def send(self, payload: bytes, *, url: str, headers: Mapping[str, str], timeout: float) -> bytes:
        ...


class UrllibProviderTransport:
    def send(self, payload: bytes, *, url: str, headers: Mapping[str, str], timeout: float) -> bytes:
        http_request = urllib_request.Request(url, data=payload, headers=dict(headers), method="POST")
        try:
            with urllib_request.urlopen(http_request, timeout=timeout) as response:
                return response.read(2_000_000)
        except TimeoutError:
            raise ProviderFailure("provider_timeout", "planner provider timed out") from None
        except error.HTTPError as exc:
            raise _provider_http_failure(exc) from None
        except (error.URLError, OSError):
            raise ProviderFailure("provider_unavailable", "planner provider is unavailable") from None


class ProviderAdapter(Planner, Protocol):
    """Provider boundary: construct request, transport it, parse and validate AgentPlan."""

    def build_request(self, request: AgentRequest, tool_catalog: tuple[Mapping[str, Any], ...]) -> bytes:
        ...

    def parse_response(self, response: bytes) -> AgentPlan:
        ...


def _catalog_for_model(catalog: tuple[Mapping[str, Any], ...]) -> list[dict[str, Any]]:
    return [
        {"name": item["name"], "description": item["description"],
         "arguments": item["arguments"], "result": item["result"], "safety": item["safety"]}
        for item in catalog
    ]


def _sanitize_provider_message(body: bytes) -> str | None:
    if not body:
        return None
    message = body.decode("utf-8", errors="replace")
    message = " ".join(message.split())
    message = _URL_CREDENTIAL_PATTERN.sub(r"\1[redacted]@", message)
    message = _SECRET_PATTERN.sub(r"\1[redacted]", message)
    return message[:_PROVIDER_ERROR_MESSAGE_LENGTH] or None


def _provider_http_failure(exc: error.HTTPError) -> ProviderFailure:
    try:
        body = exc.read(_PROVIDER_ERROR_BODY_BYTES)
    except (OSError, ValueError):
        body = b""
    content_type = exc.headers.get("Content-Type") if exc.headers else None
    return ProviderFailure(
        "provider_http_error",
        "planner provider returned an HTTP error",
        provider_http_status=exc.code,
        response_content_type=content_type,
        sanitized_provider_message=_sanitize_provider_message(body),
    )


class OpenAICompatibleAdapter:
    """OpenAI-compatible adapter. It cannot access Policy, Registry, or Executor."""

    def __init__(self, provider: str | None = None, model: str | None = None,
                 base_url: str | None = None, api_key: str | None = None,
                 timeout: float | None = None, transport: ProviderTransport | None = None) -> None:
        settings = get_settings()
        self.provider = provider or settings.llm_provider
        self.model = model or settings.llm_model
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = settings.llm_api_key if api_key is None else api_key
        self.timeout = timeout or settings.llm_timeout
        self.transport = transport or UrllibProviderTransport()

    def build_request(self, request: AgentRequest, tool_catalog: tuple[Mapping[str, Any], ...]) -> bytes:
        if self.provider != "openai_compatible":
            raise ProviderFailure("provider_unavailable", "configured planner provider is unavailable")
        if not self.api_key or not self.model:
            raise ProviderFailure("provider_not_configured", "LLM planner is not configured")
        body = {
            "model": self.model, "temperature": 0,
            "messages": [
                {"role": "system", "content": (
                    "You are a NEXUS read-only VPS planner. Select exactly one tool from the supplied "
                    "catalog. Never invent tools, commands, executables, shell options, or extra arguments. "
                    "Return only the requested JSON object."
                )},
                {"role": "user", "content": json.dumps({"request": request.model_dump(), "tools": _catalog_for_model(tool_catalog)})},
            ],
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "agent_plan", "strict": True, "schema": AgentPlan.model_json_schema()
            }},
        }
        return json.dumps(body).encode("utf-8")

    def parse_response(self, response: bytes) -> AgentPlan:
        try:
            envelope = json.loads(response.decode("utf-8"))
            content = envelope["choices"][0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            raise ProviderFailure("provider_invalid_response", "planner provider returned an invalid response") from None
        try:
            return AgentPlan.model_validate(json.loads(content))
        except (json.JSONDecodeError, TypeError, ValidationError):
            raise ProviderFailure("provider_invalid_plan", "planner provider returned an invalid plan") from None

    def plan(self, request: AgentRequest, tool_catalog: tuple[Mapping[str, Any], ...]) -> AgentPlan:
        logger.info("planner_provider_request", extra={"planner_provider": self.provider, "planner_model": self.model})
        payload = self.build_request(request, tool_catalog)
        try:
            response = self.transport.send(
                payload, url=f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                timeout=self.timeout,
            )
        except ProviderFailure:
            raise
        except TimeoutError:
            raise ProviderFailure("provider_timeout", "planner provider timed out") from None
        except error.HTTPError as exc:
            raise _provider_http_failure(exc) from None
        except (error.URLError, OSError):
            raise ProviderFailure("provider_unavailable", "planner provider is unavailable") from None
        return self.parse_response(response)


class LLMPlanner(OpenAICompatibleAdapter):
    """Compatibility name for the configured default Planner implementation."""
