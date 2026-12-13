"""Domain errors. The API layer maps these to RFC 9457 problem+json responses."""

from __future__ import annotations


class VeriGraphError(Exception):
    status: int = 500
    code: str = "internal_error"

    def __init__(self, message: str, *, detail: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail or {}


class ValidationFailed(VeriGraphError):
    status, code = 422, "validation_failed"


class Unauthorized(VeriGraphError):
    status, code = 401, "unauthorized"


class Forbidden(VeriGraphError):
    status, code = 403, "forbidden"


class RateLimited(VeriGraphError):
    status, code = 429, "rate_limited"


class GuardrailBlocked(VeriGraphError):
    status, code = 400, "guardrail_blocked"


class NotFound(VeriGraphError):
    status, code = 404, "not_found"


class WorkspaceGone(VeriGraphError):
    """The browser's private workspace expired or the server restarted without it."""

    status, code = 404, "workspace_gone"


class QuotaExceeded(VeriGraphError):
    status, code = 413, "quota_exceeded"


class ProviderError(VeriGraphError):
    """A single LLM provider failed (timeout, 5xx, rate limit, malformed output)."""

    status, code = 502, "provider_error"

    def __init__(self, provider: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(f"{provider}: {message}")
        self.provider = provider
        self.reason = message
        self.retryable = retryable


class AllProvidersFailed(VeriGraphError):
    status, code = 503, "all_providers_failed"
