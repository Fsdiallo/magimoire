"""Remote host controllers: typed handlers over harness services."""

from __future__ import annotations

import base64
import os
from collections.abc import Mapping
from typing import Any, cast

from magimoire.remote.shared import (
    RemoteState,
    is_desktop_host,
    profile_context,
    require_owner,
    require_string,
)
from magimoire.session.stats import (
    derive_session_stats_detail,
    extract_llm_fetches,
)


class HostControllers:
    def __init__(
        self,
        *,
        state: RemoteState,
        sessions: Any,
        settings: Any,
        terminal_svc: Any,
        oidc_account: Any,
        action_cards: Any,
        worktrees: Any,
        working_directory: Any,
        agent_registry: Any,
        github_forge: Any,
        voice: Any,
        timeline: Any,
        profile_context_value: Any,
        desktop_host: Any,
        inspect_runtime: Any,
        probes: dict[str, Any],
        agent_teams: Any = None,
        components: Any = None,
        llm: Any = None,
        liveshare_owner_svc: Any = None,
        schedule: Any = None,
        subagents: Any = None,
        jobs: Any = None,
        mcp_manager_svc: Any = None,
        plugin_manager_svc: Any = None,
    ) -> None:
        self._state = state
        self._sessions = sessions
        self._settings = settings
        self._terminal_svc = terminal_svc
        self._oidc_account_svc = oidc_account
        self._action_cards_svc = action_cards
        self._worktrees = worktrees
        self._working_directory = working_directory
        self._agent_registry = agent_registry
        self._github_forge_svc = github_forge
        self._voice = voice
        self._timeline = timeline
        self._profile_context_value = profile_context_value
        self._desktop_host = desktop_host
        self._inspect_runtime = inspect_runtime
        self._probes = probes
        self._agent_teams = agent_teams
        self._components = components
        self._llm = llm
        self._liveshare_owner_svc = liveshare_owner_svc
        self._schedule = schedule
        self._subagents = subagents
        self._jobs = jobs
        self._mcp_manager_svc = mcp_manager_svc
        self._plugin_manager_svc = plugin_manager_svc

    def _action_cards(self) -> Any:
        service = self._action_cards_svc
        if service is None:
            raise ValueError("actionCards service is unavailable")
        return service

    @property
    def handlers(self) -> dict[str, Any]:
        return {
            "host/capabilities": self.host_capabilities,
            "recommendations/list": self.recommendations_list,
            "settings/get": self.settings_get,
            "settings/set": self.settings_set,
            "terminal/open": self.terminal_open,
            "terminal/read": self.terminal_read,
            "terminal/write": self.terminal_write,
            "terminal/reconnect": self.terminal_reconnect,
            "terminal/close": self.terminal_close,
            "account/status": self.account_status,
            "account/authorizeUrl": self.account_authorize_url,
            "account/complete": self.account_complete,
            "account/refresh": self.account_refresh,
            "account/signOut": self.account_sign_out,
            "actionCards/view": self.action_cards_view,
            "actionCards/act": self.action_cards_act,
            "session/stats": self.session_stats,
            "inspector/runtime": self.inspector_runtime,
            "inspector/session": self.inspector_session,
            "worktree/list": self.worktree_list,
            "worktree/create": self.worktree_create,
            "worktree/enter": self.worktree_enter,
            "worktree/exit": self.worktree_exit,
            "worktree/remove": self.worktree_remove,
            "forge/status": self.forge_status,
            "forge/rerunChecks": self.forge_rerun_checks,
            "voice/status": self.voice_status,
            "voice/transcribe": self.voice_transcribe,
            "voice/speak": self.voice_speak,
            "timeline/state": self.timeline_state,
            "timeline/annotate": self.timeline_annotate,
        }

    async def host_capabilities(self, _params: dict[str, Any]) -> dict[str, Any]:
        """Truthful capability flags derived from live mounted Animas services."""
        profile_name = profile_context(self._profile_context_value).get("name")
        team = self._agent_teams
        components = self._components
        mounted_names = (
            set(components.mounted_components.keys())
            if components is not None and hasattr(components, "mounted_components")
            else set()
        )
        team_enabled = bool(getattr(team, "_default_enabled", False)) or (
            "agent-team" in mounted_names
        )
        llm = self._llm
        models_configured = bool(llm.list_providers()) if llm is not None else False
        app_origin = str(os.environ.get("MAGI_WEB_URL") or "").strip()
        is_desktop = is_desktop_host(self._profile_context_value, self._desktop_host)
        return {
            "profile": profile_name if isinstance(profile_name, str) else None,
            "appOrigin": app_origin,
            "liveshare": self._liveshare_owner_svc is not None,
            "automations": self._schedule is not None,
            "browser": is_desktop or self._probes.get("browser") is not None,
            "subagents": self._subagents is not None,
            "agentTeam": team_enabled,
            "trajectory": self._sessions is not None,
            "jobs": self._jobs is not None,
            "terminal": self._terminal_svc is not None,
            "mcpAccounts": self._mcp_manager_svc is not None,
            "account": self._oidc_account_svc is not None,
            "pluginManager": self._plugin_manager_svc is not None,
            "modelsConfigured": models_configured,
            "actionCards": self._action_cards_svc is not None,
            "worktrees": self._worktrees is not None,
            "githubForge": self._github_forge_svc is not None,
            "voice": self._voice is not None,
            "timeline": self._timeline is not None,
            "inspector": self._sessions is not None,
        }

    async def recommendations_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """Derive UI recommendations from live Action Cards and capability state."""
        require_owner(params)
        capabilities = await self.host_capabilities({})
        items: list[dict[str, Any]] = []

        action_cards = self._action_cards_svc
        sessions = self._sessions
        if action_cards is not None and sessions is not None:
            requested_sid = params.get("sessionId")
            candidate_ids = (
                [requested_sid]
                if isinstance(requested_sid, str) and requested_sid
                else list(sessions.list_sessions())
            )
            for sid in candidate_ids:
                session = sessions.read(sid)
                if session is None:
                    continue
                view = action_cards.view(session)
                decisions = view.get("decisions", {})
                for card_id, proposal in view.get("proposals", {}).items():
                    if card_id in decisions:
                        continue
                    items.append(
                        {
                            "id": f"action-card:{card_id}",
                            "cardId": card_id,
                            "sessionId": sid,
                            "title": str(proposal.get("title") or card_id),
                            "reason": str(proposal.get("brief") or ""),
                            "action": str(proposal.get("action") or ""),
                            "details": dict(proposal.get("details") or {}),
                        }
                    )

        if not capabilities.get("modelsConfigured"):
            items.append(
                {
                    "id": "configure-model",
                    "title": "Configure a model provider",
                    "reason": "No model route is available yet.",
                    "action": "settings",
                }
            )
        return {"recommendations": items}

    async def settings_get(self, params: dict[str, Any]) -> dict[str, Any]:
        key = require_string(params, "key")
        return cast(dict[str, Any], self._settings_service().get(key))

    async def settings_set(self, params: dict[str, Any]) -> dict[str, Any]:
        key = require_string(params, "key")
        if "value" not in params:
            raise ValueError("value is required")
        return cast(
            dict[str, Any],
            self._settings_service().set(
                key, params["value"], params.get("expectedRevision")
            ),
        )

    async def terminal_open(self, params: dict[str, Any]) -> dict[str, Any]:
        path = params.get("path", ".")
        if not isinstance(path, str) or not path:
            raise ValueError("path must be a non-empty string")
        return cast(dict[str, Any], self._terminal().open(path))

    async def terminal_read(self, params: dict[str, Any]) -> dict[str, Any]:
        terminal_id = require_string(params, "terminalId")
        since = params.get("sinceSeq", 0)
        if isinstance(since, bool) or not isinstance(since, int) or since < 0:
            raise ValueError("sinceSeq must be a non-negative integer")
        return cast(dict[str, Any], self._terminal().read(terminal_id, since))

    async def terminal_write(self, params: dict[str, Any]) -> dict[str, Any]:
        terminal_id = require_string(params, "terminalId")
        data = params.get("data")
        if not isinstance(data, str):
            raise TypeError("data must be a string")
        return cast(dict[str, Any], self._terminal().write(terminal_id, data))

    async def terminal_reconnect(self, params: dict[str, Any]) -> dict[str, Any]:
        terminal_id = require_string(params, "terminalId")
        return cast(dict[str, Any], self._terminal().reconnect(terminal_id))

    async def terminal_close(self, params: dict[str, Any]) -> dict[str, Any]:
        terminal_id = require_string(params, "terminalId")
        return cast(dict[str, Any], self._terminal().close(terminal_id))

    async def account_status(self, params: dict[str, Any]) -> dict[str, Any]:
        """Describe the mounted provider and the redacted account projection."""
        require_owner(params)
        service = self._oidc_account_svc
        view = service.view() if service is not None else None
        return {
            "configured": service is not None,
            "signedIn": isinstance(view, dict),
            "account": dict(view) if isinstance(view, dict) else None,
        }

    async def account_authorize_url(self, params: dict[str, Any]) -> dict[str, str]:
        """Begin a PKCE sign-in by returning the issuer's authorize URL."""
        require_owner(params)
        state = params.get("state")
        if not isinstance(state, str) or not state:
            raise ValueError("state must be a string")
        remember = params.get("remember", True)
        if not isinstance(remember, bool):
            raise TypeError("remember must be a bool")
        url = self._oidc_account().authorization_url(state, remember)
        return {"url": str(url)}

    async def account_complete(self, params: dict[str, Any]) -> dict[str, Any]:
        """Finish a sign-in with the one-time code bound to ``state``."""
        require_owner(params)
        state = params.get("state")
        if not isinstance(state, str) or not state:
            raise ValueError("state must be a string")
        code = params.get("code")
        if not isinstance(code, str) or not code:
            raise ValueError("code must be a string")
        view = self._oidc_account().complete(state, code)
        return {"account": dict(view) if isinstance(view, dict) else {}}

    async def account_refresh(self, params: dict[str, Any]) -> dict[str, Any]:
        """Refresh the durable account credential in place."""
        require_owner(params)
        view = self._oidc_account().refresh()
        return {"account": dict(view) if isinstance(view, dict) else {}}

    async def account_sign_out(self, params: dict[str, Any]) -> dict[str, Any]:
        """Drop the durable account record without leaking its contents."""
        require_owner(params)
        self._oidc_account().sign_out()
        return {"signedIn": False}

    async def action_cards_view(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        return cast(dict[str, Any], self._action_cards().view(session))

    async def action_cards_act(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        card_id = require_string(params, "cardId")
        verb = require_string(params, "verb")
        payload = params.get("payload")
        if payload is not None and not isinstance(payload, Mapping):
            raise TypeError("payload must be a mapping")
        service = self._action_cards()
        handle = self._state.agents.get(session_id)
        if handle is None:
            agents = self._agent_registry
            if agents is None:
                raise ValueError("agent registry is unavailable")
            if self._sessions.read(session_id) is None:
                raise ValueError(f"session not found: {session_id}")
            handle = await agents.resume({"resumeSessionId": session_id})
            self._state.agents[session_id] = handle
        return cast(
            dict[str, Any],
            await service.act(handle["agent"], card_id, verb, payload),
        )

    async def session_stats(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        snapshot = self._sessions.read_projections(session_id)
        proj_values = (
            dict(snapshot.get("values") or {}) if isinstance(snapshot, Mapping) else {}
        )
        return derive_session_stats_detail(session, projections=proj_values)

    async def inspector_runtime(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        runtime: dict[str, Any] = self._inspect_runtime()
        return runtime

    async def inspector_session(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        since_seq = params.get("sinceSeq", 0)
        if (
            isinstance(since_seq, bool)
            or not isinstance(since_seq, int)
            or since_seq < 0
        ):
            raise ValueError("sinceSeq must be a non-negative integer")
        limit = params.get("limit", 200)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer")
        type_filter = params.get("typeFilter")
        snapshot = self._sessions.read_projections(session_id)
        events = [
            {
                "seq": event.seq,
                "id": event.id,
                "type": event.type,
                "timestamp": event.timestamp,
                "payload": event.payload,
            }
            for event in session.events
            if event.seq >= since_seq
            and (
                not isinstance(type_filter, str)
                or not type_filter.strip()
                or type_filter.strip().lower() in event.type.lower()
            )
        ]
        if len(events) > limit:
            events = events[-limit:]
        return {
            "sessionId": session_id,
            "projections": snapshot
            if snapshot is not None
            else {"as_of_seq": 0, "values": {}},
            "events": events,
            "llmFetches": extract_llm_fetches(session, limit=limit),
        }

    async def worktree_list(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        service = self._worktrees_service()
        session_id = params.get("sessionId")
        cwd = params.get("cwd") or self._resolve_session_cwd(
            session_id if isinstance(session_id, str) else None
        )
        return cast(dict[str, Any], await service.list_worktrees(str(cwd)))

    async def worktree_create(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        service = self._worktrees_service()
        agent = await self._require_agent_for_session(session_id)
        return cast(
            dict[str, Any],
            await service.create(
                agent,
                slug=params.get("slug") or params.get("name"),
                base_ref=params.get("baseRef"),
                branch=params.get("branch"),
            ),
        )

    async def worktree_enter(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        target = require_string(params, "target")
        service = self._worktrees_service()
        agent = await self._require_agent_for_session(session_id)
        return cast(dict[str, Any], await service.enter(agent, target))

    async def worktree_exit(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        service = self._worktrees_service()
        agent = await self._require_agent_for_session(session_id)
        return cast(
            dict[str, Any],
            await service.exit(agent, remove=bool(params.get("remove", False))),
        )

    async def worktree_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        target = require_string(params, "target")
        service = self._worktrees_service()
        session_id = params.get("sessionId")
        cwd = params.get("cwd") or self._resolve_session_cwd(
            session_id if isinstance(session_id, str) else None
        )
        return cast(
            dict[str, Any],
            await service.remove(
                str(cwd), target, force=bool(params.get("force", False))
            ),
        )

    async def forge_status(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        service = self._github_forge()
        session_id = params.get("sessionId")
        cwd = params.get("cwd") or self._resolve_session_cwd(
            session_id if isinstance(session_id, str) else None
        )
        return cast(dict[str, Any], await service.inspect_workspace(str(cwd)))

    async def forge_rerun_checks(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        service = self._github_forge()
        session_id = params.get("sessionId")
        cwd = params.get("cwd") or self._resolve_session_cwd(
            session_id if isinstance(session_id, str) else None
        )
        pr_number = params.get("prNumber")
        return cast(
            dict[str, Any],
            await service.rerun_failed_checks(
                str(cwd),
                pr_number=int(pr_number) if pr_number is not None else None,
            ),
        )

    async def voice_status(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        service = self._voice
        if service is None:
            return {
                "available": False,
                "sttAvailable": False,
                "ttsAvailable": False,
                "reason": "voice service is not mounted",
            }
        return cast(dict[str, Any], service.status())

    async def voice_transcribe(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        audio_b64 = require_string(params, "audioBase64")
        service = self._voice
        if service is None:
            raise ValueError("voice service is unavailable")
        try:
            audio_bytes = base64.b64decode(audio_b64, validate=True)
        except Exception as exc:
            raise ValueError("audioBase64 must be valid base64") from exc
        return cast(dict[str, Any], await service.transcribe_bytes(audio_bytes))

    async def voice_speak(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        text = require_string(params, "text")
        service = self._voice
        if service is None:
            raise ValueError("voice service is unavailable")
        voice = params.get("voice")
        wav_bytes = await service.synthesize_wav_bytes(
            text, voice=str(voice) if isinstance(voice, str) and voice else None
        )
        return {
            "mimeType": "audio/wav",
            "audioBase64": base64.b64encode(wav_bytes).decode("ascii"),
        }

    async def timeline_state(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        return cast(dict[str, Any], self._timeline_service().view(session))

    async def timeline_annotate(self, params: dict[str, Any]) -> dict[str, Any]:
        require_owner(params)
        session_id = require_string(params, "sessionId")
        text = require_string(params, "text")
        task_id = params.get("taskId")
        session = self._sessions.read(session_id)
        if session is None:
            raise ValueError(f"session not found: {session_id}")
        return cast(
            dict[str, Any],
            self._timeline_service().annotate(
                session,
                text,
                task_id=str(task_id) if isinstance(task_id, str) and task_id else None,
            ),
        )

    def _settings_service(self) -> Any:
        service = self._settings
        if service is None:
            raise ValueError("settings service is unavailable")
        return service

    def _terminal(self) -> Any:
        service = self._terminal_svc
        if service is None:
            raise ValueError("terminal service is unavailable")
        return service

    def _oidc_account(self) -> Any:
        """Return the opt-in identity provider or fail closed when unmounted."""
        service = self._oidc_account_svc
        if service is None:
            raise RuntimeError("identity provider is not configured")
        return service

    def _worktrees_service(self) -> Any:
        service = self._worktrees
        if service is None:
            raise ValueError("worktrees service is unavailable")
        return service

    def _resolve_session_cwd(self, session_id: str | None) -> str:
        working_dir = self._working_directory
        if session_id:
            session = self._sessions.read(session_id)
            if session is not None and working_dir is not None:
                return str(working_dir.get(session))
        if working_dir is not None:
            return str(working_dir.default_directory)
        return os.getcwd()

    async def _require_agent_for_session(self, session_id: str) -> Any:
        handle = self._state.agents.get(session_id)
        if handle is None:
            agents = self._agent_registry
            if agents is None:
                raise ValueError("agent registry is unavailable")
            if self._sessions.read(session_id) is None:
                handle = await agents.create({"sessionId": session_id})
            else:
                handle = await agents.resume({"resumeSessionId": session_id})
            self._state.agents[session_id] = handle
        return handle["agent"]

    def _github_forge(self) -> Any:
        service = self._github_forge_svc
        if service is None:
            raise ValueError("githubForge service is unavailable")
        return service

    def _timeline_service(self) -> Any:
        service = self._timeline
        if service is None:
            raise ValueError("timeline service is unavailable")
        return service
