"""Shared state and helpers for the remote controller domains."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RemoteState:
    """Live state shared across remote controller domains (one dispatch)."""

    agents: dict[str, Any] = field(default_factory=dict)
    locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    change_feeds: dict[str, Any] = field(default_factory=dict)
    llm_config_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    llm_config_revision: int = 0


# The outcomes a UI principal may settle an approval with. "unavailable" is a
# system verdict produced when no answerer is live, never a user decision.
USER_APPROVAL_OUTCOMES = frozenset(
    {"allowed-once", "allowed-session", "rejected", "cancelled"}
)


def require_owner(params: Mapping[str, Any]) -> None:
    """Fail closed unless the call carries an explicit owner principal."""
    principal = params.get("principal")
    if not isinstance(principal, Mapping) or principal.get("kind") != "owner":
        raise PermissionError("an explicit owner principal is required")


def require_string(params: Mapping[str, Any], key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} must be a non-empty string")
    return value


def workspace_session(sessions: Any, session_id: str) -> Any:
    session = sessions.read(session_id)
    if session is None:
        raise ValueError(f"session not found: {session_id}")
    return session


def desktop_file_manager() -> str:
    if sys.platform == "darwin":
        return "Finder"
    if sys.platform == "win32":
        return "Explorer"
    return "File Manager"


def profile_context(raw: Any) -> Mapping[str, Any]:
    """The profile-context mapping carried by a host, or ``{}``."""
    return raw if isinstance(raw, Mapping) else {}


def is_desktop_host(profile: Any, desktop_host: Any) -> bool:
    """Whether the connected host is the desktop app."""
    normalized = profile_context(profile)
    return (
        normalized.get("name") == "desktop"
        or bool(normalized.get("desktop"))
        or desktop_host is not None
    )
