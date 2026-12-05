class LlmError(Exception):
    """Base exception for LLM provider failures.

    The message names the provider and the HTTP status only; ``detail`` keeps what the provider
    or the transport said (a response body, a connection error) for the logs and the admin trace.
    Neither is ever sent to a chat user (backend.core.error_mapping).
    """

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.detail = detail


class LlmAuthenticationError(LlmError):
    """Raised when the LLM provider rejects the configured API key."""


class LlmNotConfiguredError(LlmAuthenticationError):
    """Raised when no API key is configured for any chat model."""


class LlmProviderError(LlmError):
    """Raised when the LLM provider returns an invalid or failing response."""


class UnknownModelError(LlmError):
    """Raised when a requested chat model is not offered by any configured provider."""


class AttemptFailed(Exception):
    """A request to one endpoint that produced no output.

    ``status`` is the HTTP status (None: no answer in time or a dropped connection); the
    router then retries, moves to the next key or model, or raises ``error``.
    """

    def __init__(self, status: int | None, error: Exception) -> None:
        super().__init__(str(error))
        self.status = status
        self.error = error
