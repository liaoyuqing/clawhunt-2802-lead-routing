"""Gateway authentication for the lead-assignment slice.

Two explicit modes:

- production (default): every request must carry an HMAC-SHA256 signature over
  METHOD, PATH, TIMESTAMP and the SHA-256 of the body, produced with the shared
  gateway secret. Timestamps outside the 300 s window are rejected, so a captured
  header cannot be replayed later. The secret comes from CRM_GATEWAY_SECRET and
  is never written to the repository; a missing secret stops the process at
  start-up instead of silently accepting bare headers.
- dev: bare X-Org-Id / X-Operator-Id headers are accepted for local wiring only.

S2-IAM will replace the shared secret with a signed service token; the canonical
string and the 401 semantics stay the same, so only resolve_auth() changes.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from dataclasses import dataclass

from fastapi import HTTPException

SUPPORTED_MODES = ("production", "dev")
SIGNATURE_WINDOW_SECONDS = 300
TIMESTAMP_HEADER = "X-Gateway-Timestamp"
SIGNATURE_HEADER = "X-Gateway-Signature"


class AuthConfigError(RuntimeError):
    """Raised when the authentication configuration cannot be served safely."""


@dataclass(frozen=True)
class GatewayAuth:
    mode: str
    secret: str | None
    window_seconds: int = SIGNATURE_WINDOW_SECONDS


def resolve_auth(mode: str | None = None, secret: str | None = None) -> GatewayAuth:
    """Resolve the mode from arguments first, then from the environment."""
    resolved_mode = (mode or os.environ.get("CRM_AUTH_MODE") or "production").strip().lower()
    if resolved_mode not in SUPPORTED_MODES:
        raise AuthConfigError(f"CRM_AUTH_MODE 只支持 {SUPPORTED_MODES}，当前值: {resolved_mode}")
    if resolved_mode == "production":
        resolved_secret = secret if secret is not None else os.environ.get("CRM_GATEWAY_SECRET")
        if not resolved_secret or not resolved_secret.strip():
            raise AuthConfigError("生产模式必须配置 CRM_GATEWAY_SECRET（网关共享密钥），拒绝以裸头启动")
        return GatewayAuth("production", resolved_secret)
    return GatewayAuth("dev", None)


def _body_digest(body: bytes) -> str:
    return hashlib.sha256(body or b"").hexdigest()


def canonical_string(method: str, path: str, timestamp: str, body: bytes) -> str:
    return f"{method.upper()}\n{path}\n{timestamp}\n{_body_digest(body)}"


def sign_request(secret: str, method: str, path: str, timestamp: str, body: bytes = b"") -> str:
    message = canonical_string(method, path, timestamp, body).encode("utf-8")
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_signature(
    auth: GatewayAuth,
    *,
    method: str,
    path: str,
    timestamp: str | None,
    signature: str | None,
    body: bytes = b"",
    now: float | None = None,
) -> None:
    """Raise HTTP 401 unless the request is correctly signed inside the window."""
    if auth.mode == "dev":
        return
    if auth.secret is None:
        raise AuthConfigError("生产模式缺少网关密钥，无法验签")
    if not timestamp or not signature:
        raise HTTPException(status_code=401, detail="缺少网关签名或时间戳")
    try:
        issued_at = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="网关时间戳格式不合法") from exc
    current = time.time() if now is None else now
    if abs(current - issued_at) > auth.window_seconds:
        raise HTTPException(status_code=401, detail="网关签名已过期")
    expected = sign_request(auth.secret, method, path, timestamp, body)
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=401, detail="网关签名校验失败")
