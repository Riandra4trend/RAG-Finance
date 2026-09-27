class MrscraperMcpError(Exception):
    """Base exception for Mrscraper MCP integration failures."""


class MrscraperAuthenticationError(MrscraperMcpError):
    """Raised when Mrscraper rejects the configured API token."""


class MrscraperToolError(MrscraperMcpError):
    """Raised when an MCP tool returns an error payload or invalid response."""

