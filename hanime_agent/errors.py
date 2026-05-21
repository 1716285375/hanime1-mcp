from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class HanimeAgentError(Exception):
    message: str
    code: str = "hanime_agent_error"
    status_code: int = 500
    details: dict[str, Any] | None = None

    def __str__(self) -> str:
        return self.message

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


class AgentConfigurationError(HanimeAgentError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message=message, code="agent_configuration_error", status_code=500, details=details)


class AgentLLMError(HanimeAgentError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message=message, code="agent_llm_error", status_code=502, details=details)


class AgentSelectionError(HanimeAgentError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message=message, code="agent_selection_error", status_code=400, details=details)


class AgentStateError(HanimeAgentError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message=message, code="agent_state_error", status_code=500, details=details)


class AgentValidationError(HanimeAgentError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message=message, code="agent_validation_error", status_code=400, details=details)


class ResourceNotFoundError(HanimeAgentError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message=message, code="resource_not_found", status_code=404, details=details)


class DownloadError(HanimeAgentError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message=message, code="download_error", status_code=502, details=details)
