"""Encryption of the LLM provider API keys stored in the database (``llm_connections``).

Keys are encrypted with Fernet (AES-128-CBC + HMAC) under a key derived from SECRET_KEY, so
a database dump alone does not reveal them. Without SECRET_KEY nothing can be stored; if
SECRET_KEY changes, stored keys can no longer be decrypted and must be entered again.
"""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from backend.config.settings import Settings

_CONTEXT = b"rag-finance/llm-api-keys\0"


def key_cipher(settings: Settings) -> Fernet | None:
    """The cipher for stored API keys, or None when SECRET_KEY is not set."""
    if settings.secret_key is None or not settings.secret_key.get_secret_value():
        return None
    digest = hashlib.sha256(_CONTEXT + settings.secret_key.get_secret_value().encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_key(cipher: Fernet, api_key: str) -> str:
    return cipher.encrypt(api_key.encode()).decode()


def decrypt_key(cipher: Fernet | None, token: str) -> str | None:
    """The API key, or None when it cannot be decrypted (no or another SECRET_KEY)."""
    if cipher is None:
        return None
    try:
        return cipher.decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None


def key_hint(api_key: str) -> str:
    """The last characters of a key, for display ("…a1B2")."""
    return "…" + api_key.strip()[-4:] if len(api_key.strip()) >= 8 else "…"
