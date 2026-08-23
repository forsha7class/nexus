from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.agent.schemas import AgentRequest, AgentResponse
from app.agent.planner import LLMPlanner
from app.agent.service import AgentService
from app.schemas.tools import ToolCatalogResponse, ToolExecutionRequest, ToolExecutionResponse
from app.tools.policy import DEFAULT_POLICY

router = APIRouter(tags=["api-v1"])
AGENT_SERVICE = AgentService(planner=LLMPlanner())


@router.post(
    "/agent/execute",
    response_model=AgentResponse,
    tags=["agent"],
    responses={400: {"model": AgentResponse}, 403: {"model": AgentResponse},
               422: {"model": AgentResponse}, 502: {"model": AgentResponse},
               504: {"model": AgentResponse}},
)
def execute_agent(request: Request, payload: AgentRequest):
    correlation_id = request.state.correlation_id
    response, status_code = AGENT_SERVICE.execute(payload, correlation_id)
    if status_code != 200:
        return JSONResponse(status_code=status_code, content=response.model_dump())
    return response


@router.get("/")
def api_root() -> dict[str, str]:
    return {"name": "NEXUS", "version": "v1"}


@router.get("/tools/catalog", response_model=ToolCatalogResponse)
def tool_catalog() -> ToolCatalogResponse:
    return ToolCatalogResponse(tools=list(DEFAULT_POLICY.catalog()))


@router.post("/tools/execute", response_model=ToolExecutionResponse)
def execute_tool(request: Request, payload: ToolExecutionRequest):
    correlation_id = request.state.correlation_id
    try:
        result = DEFAULT_POLICY.run(payload.tool, **payload.arguments.model_dump())
    except PermissionError:
        return JSONResponse(
            status_code=403,
            content={
                "tool": payload.tool,
                "ok": False,
                "data": None,
                "error": "tool is not allowed",
                "error_code": "tool_not_allowed",
                "timed_out": False,
                "correlation_id": correlation_id,
            },
        )
    except (TypeError, ValueError):
        return JSONResponse(
            status_code=422,
            content={
                "tool": payload.tool,
                "ok": False,
                "data": None,
                "error": "invalid tool arguments",
                "error_code": "invalid_arguments",
                "timed_out": False,
                "correlation_id": correlation_id,
            },
        )

    if result.ok:
        return ToolExecutionResponse(
            **result.to_dict(), correlation_id=correlation_id
        )

    public_error_code = (
        "invalid_arguments"
        if result.error_code == "invalid_arguments"
        else "tool_timeout"
        if result.timed_out
        else "tool_output_limit"
        if result.error_code == "output_limit"
        else "tool_execution_failed"
    )
    status_code = 422 if public_error_code == "invalid_arguments" else 504 if result.timed_out else 502
    return JSONResponse(
        status_code=status_code,
        content={
            **result.to_dict(),
            "error_code": public_error_code,
            "correlation_id": correlation_id,
        },
    )
