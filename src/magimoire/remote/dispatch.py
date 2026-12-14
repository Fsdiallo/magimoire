"""Remote dispatch: the thin facade over the remote controller domains.

``RemoteDispatch.call(method, params)`` is the entire host-facing
interface (ADR D-029): wire keys and dict param shapes are frozen, while
the Python surface is the domain modules constructed here with typed
dependencies snapshot from the host context. Underscore method spellings
(``session_list``) normalize to slash wire keys (``session/list``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from animas import Context

from magimoire.remote.host import HostControllers
from magimoire.remote.interactions import InteractionBridge
from magimoire.remote.jobs import JobControllers
from magimoire.remote.llm import LlmControllers
from magimoire.remote.plugins import PluginControllers
from magimoire.remote.schedule import ScheduleControllers
from magimoire.remote.session import SessionControllers
from magimoire.remote.shared import RemoteState
from magimoire.session.stats import inspect_runtime_tree


def _resolve(ctx: Any, slot: str) -> Any:
    """Snapshot one context slot at dispatch construction (``None`` if absent).

    A real ``Context`` is authoritative through ``get`` (a ``None`` answer
    means the slot is absent, even if an attribute shim exists); plain
    fake contexts without that contract fall back to attribute access.
    """
    get = getattr(ctx, "get", None)
    if callable(get):
        try:
            value = get(slot, None, strict=False)
        except TypeError:
            value = get(slot, None)
        if value is not None or isinstance(ctx, Context):
            return value
    return getattr(ctx, slot, None)


class RemoteDispatch:
    """Host-facing remote surface: one ``call`` over six controller domains."""

    def __init__(self, ctx: Any, *, interactions: bool = False) -> None:
        self._ctx = ctx
        self._state = RemoteState()
        self._bridge: InteractionBridge | None = None
        if interactions:
            self._bridge = InteractionBridge(
                getattr(ctx, "on", None),
                _resolve(ctx, "userQuestions"),
                self._state.agents,
            )
            self._bridge.attach()
        self._session_ctrl = SessionControllers(
            state=self._state,
            sessions=_resolve(ctx, "sessions"),
            fs=_resolve(ctx, "fs"),
            attachments=_resolve(ctx, "attachments"),
            agent_registry=_resolve(ctx, "agents"),
            agent_presets=_resolve(ctx, "agentPresets"),
            commands=_resolve(ctx, "commands"),
            skills_registry=_resolve(ctx, "skills_registry"),
            session_title=_resolve(ctx, "sessionTitle"),
            session_lists=_resolve(ctx, "sessionLists"),
            session_feedback=_resolve(ctx, "sessionFeedback"),
            profile_context_value=_resolve(ctx, "profileContext"),
            desktop_host=_resolve(ctx, "desktopHost"),
            working_directory=_resolve(ctx, "workingDirectory"),
            bridge=self._bridge,
        )
        self._llm_ctrl = LlmControllers(
            state=self._state,
            llm=_resolve(ctx, "llm"),
            loader=_resolve(ctx, "loader"),
            credentials=_resolve(ctx, "credentials"),
            profile_context_value=_resolve(ctx, "profileContext"),
            flush=getattr(ctx, "flush", None),
        )
        self._plugins_ctrl = PluginControllers(
            plugin_manager_svc=_resolve(ctx, "pluginManager"),
            mcp_manager_svc=_resolve(ctx, "mcpManager"),
            liveshare_owner_svc=_resolve(ctx, "liveshareOwner"),
            loader=_resolve(ctx, "loader"),
            components=_resolve(ctx, "components"),
        )
        self._schedule_ctrl = ScheduleControllers(
            state=self._state,
            schedule=_resolve(ctx, "schedule"),
            plan_mode=_resolve(ctx, "planMode"),
            goals=_resolve(ctx, "goals"),
            permission_presets=_resolve(ctx, "permissionPresets"),
            sessions=_resolve(ctx, "sessions"),
            deliver=self._session_ctrl._deliver_text,
        )
        self._jobs_ctrl = JobControllers(
            state=self._state,
            jobs=_resolve(ctx, "jobs"),
            subagents=_resolve(ctx, "subagents"),
            agent_loop=_resolve(ctx, "agentLoop"),
            shell=_resolve(ctx, "shell"),
            agent_teams=_resolve(ctx, "agentTeams"),
        )
        self._host_ctrl = HostControllers(
            state=self._state,
            sessions=_resolve(ctx, "sessions"),
            settings=_resolve(ctx, "settings"),
            terminal_svc=_resolve(ctx, "terminal"),
            oidc_account=_resolve(ctx, "oidcAccount"),
            action_cards=_resolve(ctx, "actionCards"),
            worktrees=_resolve(ctx, "worktrees"),
            working_directory=_resolve(ctx, "workingDirectory"),
            agent_registry=_resolve(ctx, "agents"),
            github_forge=_resolve(ctx, "githubForge"),
            voice=_resolve(ctx, "voice"),
            timeline=_resolve(ctx, "timeline"),
            profile_context_value=_resolve(ctx, "profileContext"),
            desktop_host=_resolve(ctx, "desktopHost"),
            inspect_runtime=lambda: inspect_runtime_tree(ctx),
            probes={"browser": _resolve(ctx, "browser")},
            agent_teams=_resolve(ctx, "agentTeams"),
            components=_resolve(ctx, "components"),
            llm=_resolve(ctx, "llm"),
            liveshare_owner_svc=_resolve(ctx, "liveshareOwner"),
            schedule=_resolve(ctx, "schedule"),
            subagents=_resolve(ctx, "subagents"),
            jobs=_resolve(ctx, "jobs"),
            mcp_manager_svc=_resolve(ctx, "mcpManager"),
            plugin_manager_svc=_resolve(ctx, "pluginManager"),
        )
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[Any]]] = {}
        for domain in (
            self._session_ctrl,
            self._llm_ctrl,
            self._plugins_ctrl,
            self._schedule_ctrl,
            self._jobs_ctrl,
            self._host_ctrl,
        ):
            self._handlers.update(domain.handlers)
        # Short aliases used by tests for the domain instances.
        self._session = self._session_ctrl
        self._llm = self._llm_ctrl
        self._plugins = self._plugins_ctrl
        self._schedule = self._schedule_ctrl
        self._jobs = self._jobs_ctrl
        self._host = self._host_ctrl

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        """Dispatch one wire method (underscore spellings normalize to slashes)."""
        handler = self._handlers.get(method)
        if handler is None:
            handler = self._handlers.get(method.replace("_", "/"))
        if handler is None:
            raise ValueError(f"unknown remote method: {method}")
        return await handler(dict(params or {}))


__all__ = ["RemoteDispatch"]
