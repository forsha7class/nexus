from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Mapping

from pydantic import ValidationError

from app.agent.planner import Planner, ProviderFailure
from app.agent.schemas import AgentError, AgentPlan, AgentRequest, AgentResponse
from app.tools.base import ToolResult
from app.tools.policy import DEFAULT_POLICY, ToolPolicy

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Plan:
    intent: str
    selected_tool: str
    arguments: dict[str, Any]
    reasoning: str = "deterministic selection"


class UnknownCapabilityError(ValueError):
    pass


class DeterministicSelector:
    """Offline Planner implementation useful for deterministic tests and embedding."""

    _CAPABILITIES = {
        "hostname": {"hostname", "host name", "what is the hostname"},
        "uptime": {"uptime", "system uptime", "what is the uptime"},
        "disk_usage": {"disk usage", "disk", "filesystem usage"},
        "memory_usage": {"memory usage", "memory", "ram usage"},
        "processes": {"processes", "process list", "running processes"},
        "systemd_service_status": {"systemd service status", "service status"},
    }

    def plan(self, request: AgentRequest, tool_catalog: tuple[Mapping[str, Any], ...]) -> AgentPlan:
        requested = (request.capability or request.message).strip().lower()
        for tool, aliases in self._CAPABILITIES.items():
            if requested == tool or requested in aliases:
                return AgentPlan(intent=tool, selected_tool=tool, arguments=request.arguments, reasoning="explicit offline capability")
        raise UnknownCapabilityError(requested)


class AgentService:
    def __init__(self, planner: Planner, policy: ToolPolicy = DEFAULT_POLICY) -> None:
        self.policy = policy
        self.planner = planner

    def execute(self, request: AgentRequest, correlation_id: str) -> tuple[AgentResponse, int]:
        catalog = self.policy.catalog()
        try:
            logger.info("planner_invocation", extra={"correlation_id": correlation_id})
            candidate = self.planner.plan(request, catalog)
            plan = AgentPlan.model_validate(candidate)
        except UnknownCapabilityError:
            return self._error(correlation_id, "unknown_capability", "requested capability is not supported", 400)
        except ProviderFailure as exc:
            logger.warning("planner_failed", extra={
                "correlation_id": correlation_id,
                "failure_category": exc.code,
                "provider_http_status": exc.provider_http_status,
                "response_content_type": exc.response_content_type,
                "sanitized_provider_message": exc.sanitized_provider_message,
            })
            status = 504 if exc.code == "provider_timeout" else 502
            return self._error(correlation_id, exc.code, exc.args[0], status)
        except (TimeoutError, ConnectionError, OSError):
            logger.warning("planner_failed", extra={"correlation_id": correlation_id, "failure_category": "provider_unavailable"})
            return self._error(correlation_id, "provider_unavailable", "planner provider is unavailable", 502)
        except (TypeError, ValueError, ValidationError):
            logger.warning("planner_invalid_plan", extra={"correlation_id": correlation_id, "failure_category": "invalid_plan"})
            return self._error(correlation_id, "invalid_plan", "planner returned invalid structured output", 502)

        if not any(item["name"] == plan.selected_tool for item in catalog):
            return self._error(correlation_id, "unknown_tool", "planner selected an unknown tool", 400, plan)
        if not self.policy.allows(plan.selected_tool):
            logger.warning("agent_policy_rejection", extra={"correlation_id": correlation_id, "selected_tool": plan.selected_tool, "failure_category": "tool_not_allowed"})
            return self._error(correlation_id, "tool_not_allowed", "selected tool is not allowed", 403, plan)

        try:
            tool = self.policy.get(plan.selected_tool)
            tool.argument_model.model_validate(plan.arguments)
        except (PermissionError, TypeError, ValueError, ValidationError):
            return self._error(correlation_id, "invalid_arguments", "invalid tool arguments", 422, plan)

        try:
            result = self.policy.run(plan.selected_tool, **plan.arguments)
        except PermissionError:
            return self._error(correlation_id, "tool_not_allowed", "selected tool is not allowed", 403, plan)
        except (TypeError, ValueError, ValidationError):
            return self._error(correlation_id, "invalid_arguments", "invalid tool arguments", 422, plan)

        if not isinstance(result, ToolResult):
            return self._error(correlation_id, "tool_execution_failed", "tool returned an invalid result", 502, plan)
        logger.info("agent_tool_outcome", extra={"correlation_id": correlation_id, "selected_tool": plan.selected_tool, "tool_ok": result.ok})
        if not result.ok:
            code = "tool_timeout" if result.timed_out else "tool_execution_failed"
            return self._error(correlation_id, code, result.error or "tool execution failed", 504 if result.timed_out else 502, plan)
        return AgentResponse(status="success", intent=plan.intent, selected_tool=plan.selected_tool,
                             tool_arguments=plan.arguments, result=result.to_dict(),
                             request_id=correlation_id, correlation_id=correlation_id), 200

    @staticmethod
    def _error(correlation_id: str, code: str, message: str, status: int,
               plan: AgentPlan | None = None) -> tuple[AgentResponse, int]:
        return AgentResponse(status="error", intent=plan.intent if plan else None,
                             selected_tool=plan.selected_tool if plan else None,
                             tool_arguments=plan.arguments if plan else {},
                             error=AgentError(code=code, message=message),
                             request_id=correlation_id, correlation_id=correlation_id), status
