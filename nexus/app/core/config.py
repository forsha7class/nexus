import os
import math
from dataclasses import dataclass
from functools import lru_cache


def _bounded_float(value: str, default: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except ValueError:
        return default
    return parsed if math.isfinite(parsed) and 0 < parsed <= maximum else default


def _positive_int(value: str, default: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except ValueError:
        return default
    return parsed if 0 < parsed <= maximum else default


@dataclass(frozen=True)
class Settings:
    app_name: str = "NEXUS"
    environment: str = "development"
    log_level: str = "INFO"
    api_prefix: str = "/api/v1"
    request_id_header: str = "X-Request-ID"
    tool_timeout: float = 5.0
    tool_max_output_bytes: int = 1_048_576
    llm_provider: str = "openai_compatible"
    llm_model: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_timeout: float = 15.0


@lru_cache
def get_settings() -> Settings:
    return Settings(
        app_name=os.getenv("NEXUS_APP_NAME", "NEXUS"),
        environment=os.getenv("NEXUS_ENVIRONMENT", "development"),
        log_level=os.getenv("NEXUS_LOG_LEVEL", "INFO").upper(),
        api_prefix=os.getenv("NEXUS_API_PREFIX", "/api/v1"),
        request_id_header=os.getenv("NEXUS_REQUEST_ID_HEADER", "X-Request-ID"),
        tool_timeout=_bounded_float(os.getenv("NEXUS_TOOL_TIMEOUT", "5.0"), 5.0, 30.0),
        tool_max_output_bytes=_positive_int(
            os.getenv("NEXUS_TOOL_MAX_OUTPUT_BYTES", "1048576"), 1_048_576, 10_485_760
        ),
        llm_provider=os.getenv("NEXUS_LLM_PROVIDER", "openai_compatible"),
        llm_model=os.getenv("NEXUS_LLM_MODEL", ""),
        llm_base_url=os.getenv("NEXUS_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        llm_api_key=os.getenv("NEXUS_LLM_API_KEY", ""),
        llm_timeout=_bounded_float(os.getenv("NEXUS_LLM_TIMEOUT", "15.0"), 15.0, 120.0),
    )
