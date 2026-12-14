"""Remote jobs controllers: typed handlers over harness services."""

from __future__ import annotations

from typing import Any

from magimoire.remote.shared import (
    RemoteState,
    require_owner,
    require_string,
)
from magimoire.subagent.service import ROOT_AGENT_NAME


class JobControllers:
    def __init__(
        self,
        *,
        state: RemoteState,
        jobs: Any,
        subagents: Any,
        agent_loop: Any,
        shell: Any,
        agent_teams: Any,
    ) -> None:
        self._state = state
        self._jobs_svc = jobs
        self._subagents = subagents
        self._agent_loop = agent_loop
        self._shell = shell
        self._agent_teams = agent_teams

    @property
    def handlers(self) -> dict[str, Any]:
        return {
            "job/list": self.job_list,
            "job/get": self.job_get,
            "job/read": self.job_read,
            "job/kill": self.job_kill,
            "workflow/list": self.workflow_list,
            "workflow/cancel": self.workflow_cancel,
            "subagent/list": self.subagent_list,
            "subagent/setLimits": self.subagent_set_limits,
            "agentLoop/setMaxParallel": self.agent_loop_set_max_parallel,
            "shell/setLimits": self.shell_set_limits,
            "team/task/list": self.team_task_list,
            "team/setEnabled": self.team_set_enabled,
        }

    async def job_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"jobs": self._jobs().list()}

    async def job_get(self, params: dict[str, Any]) -> dict[str, Any]:
        job_id = require_string(params, "jobId")
        return {"job": self._jobs().get(job_id)}

    async def job_read(self, params: dict[str, Any]) -> dict[str, Any]:
        job_id = require_string(params, "jobId")
        return dict(self._jobs().read(job_id))

    async def job_kill(self, params: dict[str, Any]) -> dict[str, Any]:
        job_id = require_string(params, "jobId")
        self._jobs().kill(job_id)
        return {"jobId": job_id, "killed": True}

    async def workflow_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """List workflow jobs from the live job registry."""
        require_owner(params)
        jobs = self._jobs().list()
        return {
            "jobs": [
                dict(job)
                for job in jobs
                if isinstance(job, dict) and job.get("kind") == "workflow"
            ]
        }

    async def workflow_cancel(self, params: dict[str, Any]) -> dict[str, Any]:
        """Cancel one owned workflow job."""
        require_owner(params)
        job_id = require_string(params, "jobId")
        reason = params.get("reason")
        if reason is not None and not isinstance(reason, str):
            raise ValueError("reason must be a string")
        self._jobs().kill(job_id, reason=str(reason) if reason else None)
        return {"jobId": job_id, "cancelled": True}

    async def subagent_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """Expose the live subagent tree to the UI's subagent panel."""
        require_owner(params)
        service = self._subagents
        if service is None:
            return {"subagents": [], "available": False}
        rows = await service.list_descendants(ROOT_AGENT_NAME)
        return {"subagents": rows, "available": True}

    async def subagent_set_limits(self, params: dict[str, Any]) -> dict[str, Any]:
        """Update live subagent delegation limits."""
        require_owner(params)
        svc = self._subagents
        if svc is None:
            raise ValueError("subagents service is unavailable")
        max_active, max_depth = svc.set_limits(
            max_active_subagents=params.get("maxActiveSubagents"),
            max_depth=params.get("maxDepth"),
        )
        return {"maxActiveSubagents": max_active, "maxDepth": max_depth}

    async def agent_loop_set_max_parallel(
        self, params: dict[str, Any]
    ) -> dict[str, Any]:
        """Update the live agent-loop parallel tool-call cap."""
        require_owner(params)
        svc = self._agent_loop
        if svc is None:
            raise ValueError("agentLoop service is unavailable")
        value = svc.set_max_parallel_tool_calls(params.get("maxParallelToolCalls"))
        return {"maxParallelToolCalls": value}

    async def shell_set_limits(self, params: dict[str, Any]) -> dict[str, Any]:
        """Update live shell executor defaults (timeout and output cap)."""
        require_owner(params)
        svc = self._shell
        if svc is None or not hasattr(svc, "set_timeout_ms"):
            raise ValueError("shell executor does not expose live limits")
        applied: dict[str, Any] = {}
        if "timeoutMs" in params:
            applied["timeoutMs"] = svc.set_timeout_ms(params["timeoutMs"])
        if "maxOutputBytes" in params:
            applied["maxOutputBytes"] = svc.set_max_output_bytes(
                params["maxOutputBytes"]
            )
        if not applied:
            raise ValueError("shell/setLimits requires timeoutMs and/or maxOutputBytes")
        return applied

    async def team_task_list(self, params: dict[str, Any]) -> dict[str, Any]:
        """List the shared task board for one live session agent."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        team = self._agent_teams
        handle = self._state.agents.get(session_id)
        if team is None or handle is None:
            return {"sessionId": session_id, "tasks": [], "available": False}
        return {
            "sessionId": session_id,
            "tasks": team.list_tasks(handle["agent"]),
            "available": True,
        }

    async def team_set_enabled(self, params: dict[str, Any]) -> dict[str, Any]:
        """Toggle the composer's Agent Teamwork switch through the host."""
        require_owner(params)
        session_id = require_string(params, "sessionId")
        enabled = params.get("enabled")
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be a boolean")
        team = self._agent_teams
        handle = self._state.agents.get(session_id)
        if team is None or handle is None:
            return {
                "sessionId": session_id,
                "enabled": False,
                "available": False,
            }
        if enabled:
            team.enable(handle["agent"])
        else:
            team.disable(handle["agent"])
        return {"sessionId": session_id, "enabled": enabled, "available": True}

    def _jobs(self) -> Any:
        jobs = self._jobs_svc
        if jobs is None:
            raise ValueError("job registry is unavailable")
        return jobs
