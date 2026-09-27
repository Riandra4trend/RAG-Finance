"""Signed, expiring session tokens (HMAC-SHA256) carried in an HttpOnly cookie."""

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class TokenPayload:
    user_id: str
    role: str
    expires_at: int


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def sign_token(*, user_id: str, role: str, secret: bytes, ttl_seconds: int) -> str:
    payload = {"uid": user_id, "role": role, "exp": int(time.time()) + ttl_seconds}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    signature = _b64(hmac.new(secret, body.encode(), hashlib.sha256).digest())
    return f"{body}.{signature}"


def verify_token(token: str, *, secret: bytes) -> TokenPayload | None:
    try:
        body, signature = token.split(".", 1)
    except ValueError:
        return None
    expected = _b64(hmac.new(secret, body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return TokenPayload(user_id=str(payload["uid"]), role=str(payload["role"]), expires_at=int(payload["exp"]))
