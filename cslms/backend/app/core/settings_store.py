"""Runtime system settings (security policy, mail sender, branding).

Stored as JSON documents in ``system_settings`` (one row per section), edited by
System Administrators, every change audited. Reads go through a short in-process
cache so per-request policy checks stay cheap; writes invalidate it.
"""

from __future__ import annotations

import json
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

DEFAULTS: dict[str, dict[str, Any]] = {
    "security": {"password_min_length": 12, "login_max_failures": 5, "lockout_minutes": 15,
                 "staff_mfa_required": False, "invite_valid_hours": 72, "reset_valid_minutes": 60},
    "mail": {"from_name": "CSLMS", "from_address": ""},
    "branding": {"product_name": "CSLMS", "portal_title": "Customer Portal", "support_email": "",
                 "portal_welcome": "Track and submit your requests."},
    # Phase 8.4. 0 = keep forever. deactivated_user_days auto-anonymises people deactivated that long ago.
    "retention": {"session_days": 90, "notification_days": 365, "token_days": 30, "deactivated_user_days": 0},
    # Phase 9.6: AI assistance. Off until an administrator enables it; organisations must also consent.
    "ai": {"enabled": False, "model": "claude-opus-5-5", "effort": "medium"},
}
_TTL = 15.0
_cache: dict[str, Any] = {"at": 0.0, "data": None}


def invalidate() -> None:
    _cache["at"], _cache["data"] = 0.0, None


async def load(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """All sections merged over defaults. Requires a context that can read system_settings
    (staff or system); callers in customer/anonymous context wrap this in ``elevated``."""
    if _cache["data"] is not None and time.monotonic() - _cache["at"] < _TTL:
        return _cache["data"]
    rows = (await db.execute(text("SELECT key, value FROM system_settings WHERE key = ANY(:k)"),
                             {"k": list(DEFAULTS)})).all()
    data = {k: dict(v) for k, v in DEFAULTS.items()}
    for key, value in rows:
        stored = value if isinstance(value, dict) else json.loads(value)
        data[key].update({k: v for k, v in stored.items() if k in DEFAULTS[key]})
    _cache["at"], _cache["data"] = time.monotonic(), data
    return data


async def section(db: AsyncSession, name: str) -> dict[str, Any]:
    return (await load(db))[name]
