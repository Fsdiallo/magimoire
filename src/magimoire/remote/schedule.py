"""Remote schedule controllers: typed handlers over harness services."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from magimoire.goal.types import GoalRef
from magimoire.remote.shared import (
    RemoteState,
    require_owner,
    require_string,
    workspace_session,
)


class ScheduleControllers:
    def __init__(
        self,
        *,
        state: RemoteState,
        schedule: Any,
        plan_mode: Any,
        goals: Any,
        permission_presets: Any,
        sessions: Any,
        deliver: Any,
    ) -> None:
        self._state = state
        self._schedule = schedule
        self._plan_mode = plan_mode
        self._goals = goals
        self._permission_presets = permission_presets
        self._sessions = sessions
        self._deliver = deliver

    @property
    def handlers(self) -> dict[str, Any]:
        return {
            "schedule/list": self.schedule_list,
            "schedule/create": self.schedule_create,
            "schedule/edit": self.schedule_edit,
            "schedule/run": self.schedule_run,
            "plan/status": self.plan_status,
            "plan/set": self.plan_set,
            "goal/get": self.goal_get,
            "goal/apply": self.goal_apply,
            "permission/catalog": self.permission_catalog,
            "permission/set": self.permission_set,
        }

    async def schedule_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """List scheduled automations, optionally filtered and paged."""
        require_owner(params)
        service = self._schedule_service()
        active = params.get("active")
        if active is not None and not isinstance(active, bool):
            raise ValueError("active must be a boolean")
        limit = params.get("limit")
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit < 1
        ):
            raise ValueError("limit must be a positive integer")
        offset = params.get("offset")
        if offset is not None and (
            isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
        ):
            raise ValueError("offset must be a non-negative integer")
        result = service.schedule_list(active=active, limit=limit, offset=offset)
        return {"tasks": list(result["tasks"])}

    async def schedule_create(self, params: dict[str, Any]) -> dict[str, Any]:
        """Create one scheduled automation."""
        require_owner(params)
        name = require_string(params, "name")
        instruction = require_string(params, "instruction")
        timing = params.get("timing")
        if not isinstance(timing, Mapping) or "kind" not in timing:
            raise ValueError("timing must be a record with a kind")
        target = params.get("target")
        if target is not None and not isinstance(target, Mapping):
            raise ValueError("target must be a record")
        create_input: dict[str, Any] = {
            "name": name,
            "instruction": instruction,
            "timing": dict(timing),
        }
        if target is not None:
            create_input["target"] = dict(target)
        task = self._schedule_service().schedule_create(create_input)
        return {"task": dict(task)}

    async def schedule_edit(self, params: dict[str, Any]) -> dict[str, Any]:
        """Update, pause, resume or delete one scheduled automation."""
        require_owner(params)
        task_id = require_string(params, "taskId")
        action = params.get("action")
        if action not in ("update", "pause", "resume", "delete"):
            raise ValueError("action must be update, pause, resume or delete")
        service = self._schedule_service()
        if service.schedule_view(task_id) is None:
            raise ValueError(f"unknown schedule task: {task_id}")
        edit_input: dict[str, Any] = {"id": task_id, "action": action}
        if action == "update":
            patch = params.get("patch")
            if not isinstance(patch, Mapping) or not patch:
                raise ValueError("update requires a patch record")
            edit_input["patch"] = dict(patch)
            expected = params.get("expectedUpdatedAt")
            if expected is not None:
                edit_input["expected_updated_at"] = str(expected)
        task = service.schedule_edit(edit_input)
        if action == "delete":
            return {"taskId": task_id, "deleted": True}
        return {"task": dict(task)} if task is not None else {"task": None}

    async def schedule_run(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run one scheduled automation now by delivering its prompt."""
        require_owner(params)
        task_id = require_string(params, "taskId")
        task = self._schedule_service().schedule_view(task_id)
        if task is None:
            raise ValueError(f"unknown schedule task: {task_id}")
        prompt = str(task.get("prompt", "") or "").strip()
        if not prompt:
            raise ValueError("scheduled task has no prompt to deliver")
        target = task.get("target") or {}
        kind = str(target.get("kind", "new_once"))
        if kind == "session":
            session_id = str(target.get("session_id", "") or "")
            if not session_id:
                raise ValueError("session target requires a session_id")
        else:
            # The agent factory materializes the fresh session on first
            # delivery; pre-creating it live would claim the write handle.
            session_id = uuid.uuid4().hex
        delivered = await self._deliver(
            session_id, [{"type": "text", "text": prompt}], {}
        )
        self._schedule_service().record_delivery(task_id, session_id=session_id)
        return {"taskId": task_id, **delivered}

    async def plan_status(self, params: dict[str, Any]) -> dict[str, Any]:
        """Read current and logged plan mode status for one session."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        plan = self._plan_service()
        handle = self._state.agents.get(session_id)
        if handle is not None:
            agent = handle["agent"]
            return {
                "sessionId": session_id,
                "active": bool(plan.selected_active(agent)),
                "loggedActive": bool(plan.logged_active(agent)),
                "entered": bool(plan.entered(agent)),
            }
        session = workspace_session(self._sessions, session_id)
        state = (
            plan._handle.state_of(session)
            if getattr(plan, "_handle", None) is not None
            else {"active": False, "entered": False}
        )
        return {
            "sessionId": session_id,
            "active": bool(state.get("active", False)),
            "loggedActive": bool(state.get("active", False)),
            "entered": bool(state.get("entered", False)),
        }

    async def plan_set(self, params: dict[str, Any]) -> dict[str, Any]:
        """Toggle plan mode on a live session agent."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        active = params.get("active")
        if not isinstance(active, bool):
            raise TypeError("active must be a boolean")
        narrate = params.get("narrate", True)
        if not isinstance(narrate, bool):
            raise TypeError("narrate must be a boolean")
        plan = self._plan_service()
        handle = self._state.agents.get(session_id)
        if handle is None:
            raise ValueError(f"no live agent for session: {session_id}")
        agent = handle["agent"]
        outcome = plan.set(agent, active, narrate=narrate)
        return {
            "sessionId": session_id,
            "active": bool(plan.selected_active(agent)),
            "loggedActive": bool(plan.logged_active(agent)),
            "outcome": outcome,
        }

    async def goal_get(self, params: dict[str, Any]) -> dict[str, Any]:
        """Read the current goal of one UI-owned session."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        handle = self._state.agents.get(session_id)
        if handle is None:
            return {"goal": None}
        view = self._goal_service().get(handle["agent"])
        return {"goal": self._goal_view(view) if view is not None else None}

    async def goal_apply(self, params: dict[str, Any]) -> dict[str, Any]:
        """Create, edit, pause, resume or clear the goal of a UI session."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        handle = self._state.agents.get(session_id)
        if handle is None:
            raise ValueError(f"no live agent for session: {session_id}")
        goals = self._goal_service()
        agent = handle["agent"]
        action = params.get("action")
        if action not in (None, "set", "clear"):
            raise ValueError("action must be set or clear")
        current = goals.get(agent)
        if action == "clear":
            if current is not None:
                goals.clear(agent, GoalRef(id=current.id, revision=current.revision))
            return {"goal": None}
        objective = params.get("objective")
        if not isinstance(objective, str) or not objective.strip():
            raise ValueError("objective must be a non-empty string")
        objective = objective.strip()
        paused = params.get("paused")
        if paused is not None and not isinstance(paused, bool):
            raise ValueError("paused must be a boolean")
        if current is None:
            view: Any = goals.create(agent, objective)
        else:
            view = current
            if view.objective != objective:
                view = goals.edit(
                    agent,
                    GoalRef(id=view.id, revision=view.revision),
                    objective=objective,
                )
            if paused is True and view.phase == "active":
                view = goals.pause(agent, GoalRef(id=view.id, revision=view.revision))
            elif paused is False and view.phase == "paused":
                view = goals.resume(agent, GoalRef(id=view.id, revision=view.revision))
        return {"goal": self._goal_view(view)}

    async def permission_catalog(self, params: dict[str, Any]) -> dict[str, Any]:
        """The preset catalog, plus the live session's current selection."""
        service = self._permission_service()
        current: str | None = None
        session_id = params.get("sessionId")
        if isinstance(session_id, str) and session_id:
            session = self._sessions.get(session_id)
            if session is not None:
                current = service.current(session)
        return {**service.catalog(), "current": current}

    async def permission_set(self, params: dict[str, Any]) -> dict[str, Any]:
        """Settle one live session's permission preset for an owner."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        preset = require_string(params, "preset")
        result = self._permission_service().set_preset(session_id, preset)
        return {
            "sessionId": session_id,
            "preset": preset,
            "currentValue": result["currentValue"],
        }

    def _schedule_service(self) -> Any:
        service = self._schedule
        if service is None:
            raise RuntimeError("schedule service is unavailable")
        return service

    def _plan_service(self) -> Any:
        service = self._plan_mode
        if service is None:
            raise RuntimeError("plan mode service is unavailable")
        return service

    def _goal_service(self) -> Any:
        service = self._goals
        if service is None:
            raise RuntimeError("goal service is unavailable")
        return service

    @staticmethod
    def _goal_view(view: Any) -> dict[str, Any]:
        return {
            "id": str(view.id),
            "revision": int(view.revision),
            "objective": str(view.objective),
            "phase": str(view.phase),
            "activation": str(view.activation),
        }

    def _permission_service(self) -> Any:
        service = self._permission_presets
        if service is None:
            raise RuntimeError("permission preset service is unavailable")
        return service
