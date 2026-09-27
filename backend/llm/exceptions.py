class LlmError(Exception):
    """Base exception for LLM provider failures."""


class LlmAuthenticationError(LlmError):
    """Raised when the LLM provider rejects the configured API key."""


class LlmProviderError(LlmError):
    """Raised when the LLM provider returns an invalid or failing response."""

