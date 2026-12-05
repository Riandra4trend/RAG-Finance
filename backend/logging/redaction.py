import re
from collections.abc import Mapping
from typing import Any, Final

REDACTED: Final = "[REDACTED]"
MASK: Final = "***"
SQL_PARAMETERS_REDACTED: Final = "[parameters: REDACTED]"

SENSITIVE_KEYS: Final = frozenset({
    "authorization", "proxy_authorization", "cookie", "set_cookie", "password", "passwd", "pwd", "secret",
    "token", "api_key", "apikey", "x_api_key", "credential", "credentials", "private_key", "secret_key",
    "access_key", "client_secret", "connection_string", "dsn",
})
SENSITIVE_SUFFIXES: Final = (
    "_password", "_passwd", "_secret", "_token", "_api_key", "_apikey", "_secret_key", "_private_key",
    "_access_key", "_credentials",
)
PLAIN_TYPES: Final = (bool, int, float, type(None))

_URL_CREDENTIALS = re.compile(
    r"(?P<scheme>\b[A-Za-z][A-Za-z0-9+.-]*://)(?P<user>[^\s/:@]+)(?::(?P<password>[^\s/@]*))?@"
)
_QUERY_SECRET = re.compile(
    r"(?P<name>[?&;](?:api[_-]?key|key|token|access[_-]?token|secret|password|passwd|signature|sig|auth)=)[^&#\s]+",
    re.IGNORECASE,
)
_AUTH_SCHEME = re.compile(r"\b(?P<scheme>Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}", re.IGNORECASE)
_API_KEY = re.compile(
    r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}|\bAIza[0-9A-Za-z_-]{30,}|\bgsk_[A-Za-z0-9]{20,}"
    r"|\bxai-[A-Za-z0-9]{20,}|\bhf_[A-Za-z0-9]{20,}"
)
_SQL_PARAMETERS = re.compile(r"\[parameters: [^\n]*\]")
_EMAIL = re.compile(
    r"(?P<first>[A-Za-z0-9])[A-Za-z0-9._%+-]*@(?P<domain>[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})"
)
_PHONE = re.compile(
    r"(?<![\w+.-])(?:\+\d{1,3}[ .-]?\d{2,4}[ .-]?\d{3,4}[ .-]?\d{3,5}|0[1-9]\d{1,3}[ .-]?\d{3,4}[ .-]?\d{3,5})(?![\w-])"
)


def is_sensitive_key(key: str) -> bool:
    name = key.strip().lower().replace("-", "_")
    return name in SENSITIVE_KEYS or name.endswith(SENSITIVE_SUFFIXES)


def mask_email(email: str | None) -> str | None:
    if not email:
        return email
    local, separator, domain = email.strip().rpartition("@")
    if not separator or not local:
        return MASK
    return f"{local[0]}{MASK}@{domain}"


def _mask_url_credentials(match: re.Match[str]) -> str:
    credentials = f"{MASK}:{MASK}" if match.group("password") is not None else MASK
    return f"{match.group('scheme')}{credentials}@"


def redact_text(text: str) -> str:
    text = _URL_CREDENTIALS.sub(_mask_url_credentials, text)
    text = _QUERY_SECRET.sub(rf"\g<name>{REDACTED}", text)
    text = _AUTH_SCHEME.sub(rf"\g<scheme> {REDACTED}", text)
    text = _API_KEY.sub(REDACTED, text)
    text = _SQL_PARAMETERS.sub(SQL_PARAMETERS_REDACTED, text)
    text = _EMAIL.sub(rf"\g<first>{MASK}@\g<domain>", text)
    return _PHONE.sub(REDACTED, text)


def redact(value: Any, key: str | None = None) -> Any:
    if key is not None and value is not None and is_sensitive_key(key):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, PLAIN_TYPES):
        return value
    if isinstance(value, Mapping):
        return {str(name): redact(item, str(name)) for name, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact(item) for item in value]
    return redact_text(str(value))
