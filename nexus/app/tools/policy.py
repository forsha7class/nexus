from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from app.core.config import get_settings
from app.tools.base import Tool
from app.tools.readonly import _READ_ONLY_TOOLS


ALLOWED_TOOL_NAMES = frozenset(tool.name for tool in _READ_ONLY_TOOLS)


class ToolPolicy:
    """Explicit registry for the only tools that may be invoked."""

    def __init__(self, timeout: float | None = None, max_output_bytes: int | None = None) -> None:
        settings = get_settings()
        configured_timeout = get_settings().tool_timeout if timeout is None else timeout
        configured_output = settings.tool_max_output_bytes if max_output_bytes is None else max_output_bytes
        self._tools = MappingProxyType(
            {tool().name: tool(timeout=configured_timeout, max_output_bytes=configured_output) for tool in _READ_ONLY_TOOLS}
        )

    @property
    def tools(self) -> Mapping[str, Tool]:
        return self._tools

    def allows(self, name: str) -> bool:
        return name in self._tools

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise PermissionError(f"tool is not allowed: {name}") from exc

    def run(self, name: str, **kwargs: object):
        """Run a registered tool; no unregistered command can be dispatched."""
        tool = self.get(name)
        tool.validate_arguments(kwargs)
        return tool.run(**kwargs)

    def catalog(self) -> tuple[Mapping[str, object], ...]:
        return tuple(tool.catalog_entry for tool in self._tools.values())


DEFAULT_POLICY = ToolPolicy()
