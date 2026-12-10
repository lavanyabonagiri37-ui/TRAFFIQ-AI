"""
NEXUS AI / TRAFFIQ AI - Administrative operation protection helper.
If NEXUS_ADMIN_TOKEN is configured in environment, administrative mutations
require matching X-Admin-Token or Bearer token. When unset (local dev), operations
are permitted with an explicit audit actor label.
"""

from __future__ import annotations

import hmac
import os
from fastapi import Header, HTTPException


def verify_admin_access(
    x_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> str:
    """Validate optional NEXUS_ADMIN_TOKEN on administrative endpoints."""
    configured = os.getenv("NEXUS_ADMIN_TOKEN", "").strip()
    if not configured:
        return "operator"

    provided = (x_admin_token or "").strip()
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()

    if not provided or not hmac.compare_digest(provided, configured):
        raise HTTPException(
            status_code=401,
            detail="Administrative authorization required (invalid or missing admin token).",
        )
    return "admin"
