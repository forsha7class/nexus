import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.health import router as health_router
from app.api.v1 import router as v1_router
from app.core.config import get_settings
from app.core.logging import configure_logging


settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger(__name__)

app = FastAPI(title=settings.app_name)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    correlation_id = getattr(request.state, "correlation_id", str(uuid.uuid4()))
    if request.url.path.endswith("/agent/execute"):
        return JSONResponse(status_code=422, content={
            "status": "error", "intent": None, "selected_tool": None,
            "tool_arguments": {}, "result": None,
            "error": {"code": "invalid_arguments", "message": "request validation failed"},
            "request_id": correlation_id, "correlation_id": correlation_id,
        })
    return JSONResponse(status_code=422, content={
        "tool": None, "ok": False, "data": None,
        "error": "request validation failed", "error_code": "invalid_arguments",
        "timed_out": False, "correlation_id": correlation_id,
    })


@app.middleware("http")
async def add_correlation_id(request: Request, call_next):
    correlation_id = (
        request.headers.get("X-Correlation-ID")
        or request.headers.get(settings.request_id_header)
        or str(uuid.uuid4())
    )
    request.state.correlation_id = correlation_id

    try:
        response = await call_next(request)
    except Exception:
        logger.exception("request_failed", extra={"correlation_id": correlation_id})
        response = JSONResponse(status_code=500, content={
            "tool": None, "ok": False, "data": None,
            "error": "internal server error", "error_code": "internal_error",
            "timed_out": False, "correlation_id": correlation_id,
        })

    response.headers[settings.request_id_header] = correlation_id
    response.headers["X-Correlation-ID"] = correlation_id
    return response


app.include_router(health_router)
app.include_router(v1_router, prefix=settings.api_prefix)

@app.get("/")
def root():
    return {
        "name": "NEXUS",
        "status": "online",
    }
